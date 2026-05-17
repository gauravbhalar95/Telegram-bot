"""
Telegram Filter Bot System - Main Entry Point
=============================================
Run this file to start the entire bot ecosystem.
"""

import asyncio
import logging
from filter_bot import FilterBot
from config import Config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def main():
    config = Config.from_env()
    bot = FilterBot(config)
    logger.info("Starting Telegram Filter Bot System...")
    await bot.start()


if __name__ == "__main__":
    asyncio.run(main())
