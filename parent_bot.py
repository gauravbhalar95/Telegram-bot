"""
parent_bot.py — 1-Man Parent Bot (Routing Hub)
===============================================
Imports: config, child_bot only.
NO imports from filter_bot or pipeline.
"""

import asyncio
import logging
from typing import Dict, List

from telegram import Message
from config import FilterRule, ChildBotConfig
from .child_bot import ChildBot

logger = logging.getLogger(__name__)


class ParentBot:

    def __init__(self, child_configs: List[ChildBotConfig], filter_rules: List[FilterRule]):
        # Build child bot instances keyed by name
        self.children: Dict[str, ChildBot] = {
            cfg.name: ChildBot(cfg) for cfg in child_configs
        }

        # Map rule name → child bot name (from FilterRule.child_bot_name)
        self._rule_to_child: Dict[str, str] = {
            rule.name: rule.child_bot_name
            for rule in filter_rules
            if rule.child_bot_name in self.children
        }

        logger.info(
            "ParentBot: %d child bots, %d rule mappings.",
            len(self.children), len(self._rule_to_child),
        )

    async def start(self):
        """Verify all child bot tokens on startup."""
        await asyncio.gather(*(c.start() for c in self.children.values()))

    async def dispatch(self, msg: Message, matched_rules: List[FilterRule], affiliate_text: str):
        """
        Route the message to all child bots responsible for matched rules.
        Each child bot receives the message at most once (de-duplicated).
        """
        responsible: Dict[str, ChildBot] = {}
        for rule in matched_rules:
            child_name = self._rule_to_child.get(rule.name)
            if child_name and child_name in self.children:
                responsible[child_name] = self.children[child_name]
            elif child_name:
                logger.warning(
                    "Rule '%s' → child '%s' not found.", rule.name, child_name
                )

        if not responsible:
            logger.warning(
                "No child bots assigned for rules: %s", [r.name for r in matched_rules]
            )
            return

        logger.info(
            "🔀 Routing msg %s → %s", msg.message_id, list(responsible.keys())
        )

        await asyncio.gather(*(
            child.send(msg, affiliate_text)
            for child in responsible.values()
        ))