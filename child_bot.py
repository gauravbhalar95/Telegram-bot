"""
child_bot.py — Child Bot
========================
Imports: config, helpers, telegram only.
NO imports from filter_bot, parent_bot, or pipeline.
"""

import logging
from telegram import Bot, Message
from config import ChildBotConfig
from helpers import send_message

logger = logging.getLogger(__name__)


class ChildBot:

    def __init__(self, config: ChildBotConfig):
        self.config = config
        self.bot = Bot(token=config.token)

    async def start(self):
        me = await self.bot.get_me()
        logger.info(
            "✅ Child bot @%s ('%s') ready → targets: %s",
            me.username, self.config.name, self.config.target_chats,
        )

    async def send(self, msg: Message, text: str):
        """Post the affiliate-rewritten message to all target channels."""
        for chat_id in self.config.target_chats:
            try:
                await send_message(self.bot, msg, chat_id, text)
                logger.info(
                    "[%s] ✉️  msg %s → %s",
                    self.config.name, msg.message_id, chat_id,
                )
            except Exception as exc:
                logger.error(
                    "[%s] ❌ msg %s → %s failed: %s",
                    self.config.name, msg.message_id, chat_id, exc,
                )
