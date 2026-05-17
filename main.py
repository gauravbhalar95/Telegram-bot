"""
main.py — Entry Point
=====================
The ONLY file you run:  python main.py
"""

import asyncio
import logging
from dotenv import load_dotenv
from config import Config
from .pipeline import Pipeline

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def main():
    config = Config.from_env()
    pipeline = Pipeline(config)
    logger.info("🚀 Starting Extrape → Filter → Parent → Child pipeline...")
    await pipeline.start()


if __name__ == "__main__":
    asyncio.run(main())