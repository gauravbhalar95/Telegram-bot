"""
config.py — Configuration for the Filter Bot System
"""

import os
import json
from dataclasses import dataclass, field
from typing import List, Optional

from affiliate_processor import AffiliateConfig


@dataclass
class FilterRule:
    """
    A single filter rule.

    Attributes:
        name         : Human-readable label (e.g. "crypto_news")
        keywords     : List of words/phrases to match (case-insensitive, any match = forward)
        message_types: Types to match: "text", "photo", "video", "document", "audio", "all"
        target_chats : Telegram chat IDs to forward matching messages to
        enabled      : Toggle without deleting
    """
    name: str
    keywords: List[str]
    message_types: List[str]
    target_chats: List[int]
    enabled: bool = True

    def matches(self, message_type: str, text: str) -> bool:
        if not self.enabled:
            return False
        type_ok = "all" in self.message_types or message_type in self.message_types
        if not type_ok:
            return False
        if not self.keywords:
            return True
        text_lower = text.lower()
        return any(kw.lower() in text_lower for kw in self.keywords)


@dataclass
class ChildBotConfig:
    """Configuration for a child bot managed by the 1-man parent bot."""
    token: str
    name: str
    filter_names: List[str]
    target_chats: List[int] = field(default_factory=list)


@dataclass
class Config:
    # ── Core ────────────────────────────────────────────────────────────────
    main_bot_token: str
    source_chat_ids: List[int]
    admin_chat_id: int

    # ── Filter rules ────────────────────────────────────────────────────────
    filter_rules: List[FilterRule] = field(default_factory=list)

    # ── 1-man parent bot + child bots ───────────────────────────────────────
    parent_bot_token: Optional[str] = None
    child_bots: List[ChildBotConfig] = field(default_factory=list)

    # ── Affiliate ───────────────────────────────────────────────────────────
    affiliate_config: Optional[AffiliateConfig] = None

    # ── Behaviour ───────────────────────────────────────────────────────────
    forward_mode: str = "forward"
    log_all_messages: bool = False

    @classmethod
    def from_env(cls) -> "Config":
        """
        Load configuration from environment variables + optional JSON files.

        Required env vars:
            MAIN_BOT_TOKEN      — main filter bot token
            SOURCE_CHAT_IDS     — comma-separated chat IDs
            ADMIN_CHAT_ID       — admin chat ID

        Optional env vars:
            PARENT_BOT_TOKEN
            FILTERS_JSON        — path to filters.json
            CHILD_BOTS_JSON     — path to child_bots.json
            AFFILIATE_JSON      — path to affiliate.json
            FORWARD_MODE        — "forward" or "copy"
            LOG_ALL_MESSAGES    — "true" / "false"

        Inline affiliate env vars (alternative to AFFILIATE_JSON):
            EARNKARO_ENABLED, EARNKARO_API_KEY, EARNKARO_USER_ID
            AMAZON_ENABLED, AMAZON_ASSOCIATE_TAG
            FLIPKART_ENABLED, FLIPKART_AFFILIATE_ID, FLIPKART_TRACKING_ID
            AFFILIATE_FOOTER
        """
        main_token = os.environ["MAIN_BOT_TOKEN"]
        source_ids = [int(x) for x in os.environ["SOURCE_CHAT_IDS"].split(",")]
        admin_id = int(os.environ["ADMIN_CHAT_ID"])

        filters_path = os.environ.get("FILTERS_JSON", "filters.json")
        filter_rules = cls._load_filters(filters_path)

        child_bots_path = os.environ.get("CHILD_BOTS_JSON", "child_bots.json")
        child_bots = cls._load_child_bots(child_bots_path)

        affiliate_config = cls._load_affiliate_config()

        return cls(
            main_bot_token=main_token,
            source_chat_ids=source_ids,
            admin_chat_id=admin_id,
            filter_rules=filter_rules,
            parent_bot_token=os.environ.get("PARENT_BOT_TOKEN"),
            child_bots=child_bots,
            affiliate_config=affiliate_config,
            forward_mode=os.environ.get("FORWARD_MODE", "forward"),
            log_all_messages=os.environ.get("LOG_ALL_MESSAGES", "false").lower() == "true",
        )

    @staticmethod
    def _load_filters(path: str) -> List[FilterRule]:
        if not os.path.exists(path):
            return []
        with open(path) as f:
            data = json.load(f)
        return [FilterRule(**r) for r in data]

    @staticmethod
    def _load_child_bots(path: str) -> List[ChildBotConfig]:
        if not os.path.exists(path):
            return []
        with open(path) as f:
            data = json.load(f)
        return [ChildBotConfig(**b) for b in data]

    @staticmethod
    def _load_affiliate_config() -> Optional[AffiliateConfig]:
        """
        Load affiliate config from affiliate.json if present,
        otherwise fall back to individual environment variables.
        """
        affiliate_path = os.environ.get("AFFILIATE_JSON", "affiliate.json")
        if os.path.exists(affiliate_path):
            with open(affiliate_path) as f:
                data = json.load(f)
            return AffiliateConfig(**data)

        # Inline env var configuration
        earnkaro_enabled = os.environ.get("EARNKARO_ENABLED", "false").lower() == "true"
        amazon_enabled   = os.environ.get("AMAZON_ENABLED", "false").lower() == "true"
        flipkart_enabled = os.environ.get("FLIPKART_ENABLED", "false").lower() == "true"

        if not any([earnkaro_enabled, amazon_enabled, flipkart_enabled]):
            return None   # No affiliate config — rewriting disabled

        return AffiliateConfig(
            earnkaro_enabled=earnkaro_enabled,
            earnkaro_api_key=os.environ.get("EARNKARO_API_KEY", ""),
            earnkaro_user_id=os.environ.get("EARNKARO_USER_ID", ""),
            amazon_enabled=amazon_enabled,
            amazon_associate_tag=os.environ.get("AMAZON_ASSOCIATE_TAG", ""),
            flipkart_enabled=flipkart_enabled,
            flipkart_affiliate_id=os.environ.get("FLIPKART_AFFILIATE_ID", ""),
            flipkart_tracking_id=os.environ.get("FLIPKART_TRACKING_ID", ""),
            message_footer=os.environ.get("AFFILIATE_FOOTER", ""),
        )
