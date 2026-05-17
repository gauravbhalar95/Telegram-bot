"""
affiliate_processor.py — Affiliate Link Injector & Rewriter
============================================================

Supports multiple affiliate platforms:
  - EarnKaro  (earnkaro.com deep-link API)
  - Amazon Associates (tag injection)
  - Flipkart Affiliate
  - Custom URL pattern rewriting

Flow:
  1. Extract all URLs from a message's text/caption.
  2. For each URL, detect the merchant (Amazon, Flipkart, etc.)
  3. Convert to an affiliate link via the configured platform's API or pattern.
  4. Replace the original URL in the message text before forwarding.
  5. Optionally append a custom footer (e.g. "🛍 Grab this deal!").

Usage:
    processor = AffiliateProcessor(affiliate_config)
    new_text, new_entities = await processor.process(text, entities)
"""

import re
import logging
import asyncio
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlparse, urlencode, urlunparse, parse_qs, urljoin

import aiohttp

logger = logging.getLogger(__name__)

# ── URL regex — matches http(s) links including t.me/xxx ──────────────────────
URL_PATTERN = re.compile(
    r"https?://[^\s\)\]\>\"\']+",
    re.IGNORECASE,
)


@dataclass
class AffiliateConfig:
    """
    Configuration for all affiliate platforms.
    Only populate the platforms you actually use.
    """

    # ── EarnKaro ─────────────────────────────────────────────────────────────
    earnkaro_enabled: bool = False
    earnkaro_api_key: str = ""           # Your EarnKaro API key
    earnkaro_user_id: str = ""           # Your EarnKaro user ID
    earnkaro_api_url: str = "https://ekaro.in/api/v1/links/generate"

    # ── Amazon Associates ─────────────────────────────────────────────────────
    amazon_enabled: bool = False
    amazon_associate_tag: str = ""       # e.g. "mystore-21"
    amazon_domains: list = field(default_factory=lambda: [
        "amazon.in", "amzn.in", "amzn.to",
        "amazon.com", "amzn.com",
    ])

    # ── Flipkart Affiliate ────────────────────────────────────────────────────
    flipkart_enabled: bool = False
    flipkart_affiliate_id: str = ""      # e.g. "myaffil123"
    flipkart_tracking_id: str = ""

    # ── Generic affiliate suffix ──────────────────────────────────────────────
    # Append ?ref=YOUR_ID to any URL matching a domain pattern
    custom_rules: list = field(default_factory=list)
    # e.g. [{"domain": "meesho.com", "param": "ref", "value": "myreferral"}]

    # ── Message decoration ────────────────────────────────────────────────────
    message_footer: str = ""             # Appended to every processed message
    # e.g. "🛍 Affiliate deal — buying via this link supports us!"


class AffiliateProcessor:
    """Rewrites URLs in message text to affiliate links."""

    def __init__(self, config: AffiliateConfig):
        self.config = config
        self._session: Optional[aiohttp.ClientSession] = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=8)
            )
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    # ── Public API ────────────────────────────────────────────────────────────

    async def process(self, text: str) -> str:
        """
        Replace all eligible URLs in `text` with affiliate links.
        Returns the rewritten text (with optional footer).
        """
        if not text:
            return text

        urls = URL_PATTERN.findall(text)
        if not urls:
            return self._add_footer(text)

        # Process all URLs concurrently
        replacements = await asyncio.gather(
            *(self._convert_url(url) for url in urls)
        )

        result = text
        for original, affiliate in zip(urls, replacements):
            if affiliate and affiliate != original:
                result = result.replace(original, affiliate, 1)
                logger.info("Affiliate: %s → %s", original[:60], affiliate[:60])

        return self._add_footer(result)

    # ── URL router ────────────────────────────────────────────────────────────

    async def _convert_url(self, url: str) -> str:
        """Route a URL to the right affiliate converter."""
        try:
            domain = urlparse(url).netloc.lower().lstrip("www.")

            # 1. EarnKaro (handles Amazon IN, Flipkart, Myntra, Meesho, etc.)
            if self.config.earnkaro_enabled:
                result = await self._earnkaro_convert(url)
                if result:
                    return result

            # 2. Amazon Associates (direct tag injection — no API needed)
            if self.config.amazon_enabled and any(
                d in domain for d in self.config.amazon_domains
            ):
                return self._amazon_inject_tag(url)

            # 3. Flipkart
            if self.config.flipkart_enabled and "flipkart.com" in domain:
                return self._flipkart_inject(url)

            # 4. Custom rules
            for rule in self.config.custom_rules:
                if rule.get("domain", "") in domain:
                    return self._inject_param(url, rule["param"], rule["value"])

        except Exception as exc:
            logger.warning("URL conversion failed for %s: %s", url, exc)

        return url   # return original if no conversion happened

    # ── EarnKaro ─────────────────────────────────────────────────────────────

    async def _earnkaro_convert(self, url: str) -> Optional[str]:
        """
        Call EarnKaro's link generation API to get a tracked affiliate URL.
        EarnKaro supports 150+ merchants including Amazon IN, Flipkart,
        Myntra, Meesho, Ajio, Nykaa, and more.

        API docs: https://earnkaro.com/developers
        """
        if not self.config.earnkaro_api_key:
            return None

        session = await self._get_session()
        payload = {
            "url": url,
            "api_key": self.config.earnkaro_api_key,
            "user_id": self.config.earnkaro_user_id,
        }
        try:
            async with session.post(
                self.config.earnkaro_api_url, json=payload
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    # EarnKaro returns {"status": "success", "data": {"short_url": "..."}}
                    return data.get("data", {}).get("short_url") or data.get("affiliate_url")
                else:
                    logger.warning("EarnKaro API returned %s for %s", resp.status, url)
        except asyncio.TimeoutError:
            logger.warning("EarnKaro API timeout for %s", url)
        except Exception as exc:
            logger.warning("EarnKaro API error: %s", exc)
        return None

    # ── Amazon Associates ─────────────────────────────────────────────────────

    def _amazon_inject_tag(self, url: str) -> str:
        """
        Inject the Amazon Associates tag into an Amazon URL.
        Handles short links (amzn.in/to) by appending as query param.
        """
        tag = self.config.amazon_associate_tag
        if not tag:
            return url
        return self._inject_param(url, "tag", tag)

    # ── Flipkart ──────────────────────────────────────────────────────────────

    def _flipkart_inject(self, url: str) -> str:
        """Inject Flipkart affiliate ID and tracking ID into URL."""
        url = self._inject_param(url, "affid", self.config.flipkart_affiliate_id)
        if self.config.flipkart_tracking_id:
            url = self._inject_param(url, "affExtParam1", self.config.flipkart_tracking_id)
        return url

    # ── Generic helper ────────────────────────────────────────────────────────

    @staticmethod
    def _inject_param(url: str, param: str, value: str) -> str:
        """Add or replace a query parameter in a URL."""
        from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse
        parsed = urlparse(url)
        params = dict(parse_qsl(parsed.query))
        params[param] = value
        new_query = urlencode(params)
        return urlunparse(parsed._replace(query=new_query))

    def _add_footer(self, text: str) -> str:
        if self.config.message_footer and text:
            return f"{text}\n\n{self.config.message_footer}"
        return text
