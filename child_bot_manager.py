"""
child_bot_manager.py — 1-Man Parent Bot + Child Bot Architecture
================================================================

The "1-man bot" (parent bot) acts as the hub:
  - Routes dispatched messages to the correct child bot(s).
  - Each child bot independently runs affiliate link rewriting
    and forwards to its own target chats.
"""

import asyncio
import logging
from typing import Dict, List, Optional

from telegram import Message
from telegram.ext import Application, ApplicationBuilder

from config import FilterRule, ChildBotConfig
from affiliate_processor import AffiliateProcessor, AffiliateConfig
from filter_bot import _send_with_rewritten_text, _detect_type

logger = logging.getLogger(__name__)


class ChildBot:
    """
    A single child bot that handles a subset of FilterRules.
    Runs its own affiliate link rewriting pipeline independently
    from the main bot — useful for per-child custom affiliate IDs.
    """

    def __init__(
        self,
        config: ChildBotConfig,
        filter_rules: List[FilterRule],
        forward_mode: str,
        affiliate_config: Optional[AffiliateConfig] = None,
    ):
        self.config = config
        self.forward_mode = forward_mode

        self.my_rules: List[FilterRule] = [
            r for r in filter_rules if r.name in config.filter_names
        ]

        self.affiliate_processor = (
            AffiliateProcessor(affiliate_config) if affiliate_config else None
        )

        self.app: Application = (
            ApplicationBuilder()
            .token(config.token)
            .build()
        )

    async def start(self):
        await self.app.initialize()
        await self.app.start()
        logger.info("Child bot '%s' started.", self.config.name)

    async def stop(self):
        if self.affiliate_processor:
            await self.affiliate_processor.close()
        await self.app.stop()
        await self.app.shutdown()
        logger.info("Child bot '%s' stopped.", self.config.name)

    async def forward_message(
        self,
        msg: Message,
        matched_rule_names: List[str],
        affiliate_text: str,
    ):
        """
        Forward a matched message.
        Uses the pre-computed affiliate_text from the main bot,
        or re-processes it if this child has its own affiliate config.
        """
        bot = self.app.bot
        seen_targets: set[int] = set()

        # If child has its own affiliate processor, re-run rewriting
        final_text = affiliate_text
        original_text = msg.text or msg.caption or ""
        if self.affiliate_processor and original_text:
            final_text = await self.affiliate_processor.process(original_text)

        text_was_rewritten = final_text != original_text

        for rule in self.my_rules:
            if rule.name not in matched_rule_names:
                continue
            for target_chat in rule.target_chats:
                if target_chat in seen_targets:
                    continue
                seen_targets.add(target_chat)
                try:
                    if text_was_rewritten:
                        await _send_with_rewritten_text(bot, msg, target_chat, final_text)
                    elif self.forward_mode == "copy":
                        await bot.copy_message(
                            chat_id=target_chat,
                            from_chat_id=msg.chat_id,
                            message_id=msg.message_id,
                        )
                    else:
                        await bot.forward_message(
                            chat_id=target_chat,
                            from_chat_id=msg.chat_id,
                            message_id=msg.message_id,
                        )
                    logger.info(
                        "[%s] msg %s → %s (affiliate: %s)",
                        self.config.name, msg.message_id, target_chat, text_was_rewritten,
                    )
                except Exception as exc:
                    logger.error(
                        "[%s] Failed msg %s → %s: %s",
                        self.config.name, msg.message_id, target_chat, exc,
                    )


class ChildBotManager:
    """
    The "1-man parent bot" managing a fleet of child bots.

    On dispatch:
        1. Identifies which child bots are responsible for the matched rules.
        2. Forwards concurrently to all responsible children.
    """

    def __init__(
        self,
        parent_token: str,
        child_configs: List[ChildBotConfig],
        filter_rules: List[FilterRule],
        forward_mode: str = "forward",
        affiliate_config: Optional[AffiliateConfig] = None,
    ):
        self.forward_mode = forward_mode

        self.parent_app: Application = (
            ApplicationBuilder()
            .token(parent_token)
            .build()
        )

        self.children: List[ChildBot] = [
            ChildBot(cfg, filter_rules, forward_mode, affiliate_config)
            for cfg in child_configs
        ]

        # rule_name → [ChildBot, ...]
        self._rule_to_children: Dict[str, List[ChildBot]] = {}
        for child in self.children:
            for rule in child.my_rules:
                self._rule_to_children.setdefault(rule.name, []).append(child)

    async def start(self):
        await self.parent_app.initialize()
        await self.parent_app.start()
        logger.info("Parent (1-man) bot started.")
        await asyncio.gather(*(child.start() for child in self.children))

    async def stop(self):
        await asyncio.gather(*(child.stop() for child in self.children))
        await self.parent_app.stop()
        await self.parent_app.shutdown()
        logger.info("All child bots and parent bot stopped.")

    async def dispatch(
        self,
        msg: Message,
        matched_rules: List[FilterRule],
        affiliate_text: str,
    ):
        """
        Route a matched message to every responsible child bot concurrently.
        """
        matched_rule_names = [r.name for r in matched_rules]

        responsible: Dict[str, ChildBot] = {}
        for name in matched_rule_names:
            for child in self._rule_to_children.get(name, []):
                responsible[child.config.name] = child

        if not responsible:
            return

        logger.info(
            "Dispatching msg %s to child bot(s): %s",
            msg.message_id, list(responsible.keys()),
        )

        await asyncio.gather(*(
            child.forward_message(msg, matched_rule_names, affiliate_text)
            for child in responsible.values()
        ))
