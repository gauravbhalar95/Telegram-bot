"""
pipeline.py — Pipeline (Wiring Layer)
======================================
Connects FilterBot → ParentBot.
This is the ONLY file that imports from both filter_bot and parent_bot.
No other file does this, eliminating all circular import risks.

Import tree (all one-directional):
    main.py
      └── pipeline.py
            ├── config.py
            ├── filter_bot.py
            │     ├── config.py
            │     ├── helpers.py
            │     └── affiliate.py
            │           └── config.py
            └── parent_bot.py
                  ├── config.py
                  └── child_bot.py
                        ├── config.py
                        └── helpers.py
"""

import asyncio
import logging
from typing import List

from telegram import Message
from config import Config, FilterRule
from filter_bot import FilterBot
from .parent_bot import ParentBot

logger = logging.getLogger(__name__)


class Pipeline:

    def __init__(self, config: Config):
        self.config = config

        # Build parent bot (hub + children)
        self.parent = ParentBot(config.child_bots, config.filter_rules)

        # Build filter bot, inject dispatch callback
        self.filter_bot = FilterBot(config, dispatch_callback=self._dispatch)

    async def _dispatch(self, msg: Message, matched_rules: List[FilterRule], affiliate_text: str):
        """
        Called by FilterBot when a message passes filtering.
        Hands off to ParentBot which routes to the correct child bots.
        """
        await self.parent.dispatch(msg, matched_rules, affiliate_text)

    async def start(self):
        # Start parent + all child bots first (verify tokens)
        await self.parent.start()
        logger.info("✅ Parent + child bots ready.")

        # Start filter bot polling (blocking — runs until stopped)
        await self.filter_bot.start()

    async def stop(self):
        await self.filter_bot.stop()