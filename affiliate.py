"""
affiliate.py — Affiliate Link Rewriter
=======================================
Imports: config, standard library, aiohttp only.
NO imports from other project files.
"""

import re
import asyncio
import logging
from typing import Optional
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse

import aiohttp
from config import AffiliateConfig

logger = logging.getLogger(__name__)

URL_RE = re.compile(r"https?://[^\s\)\]\>\"\'<]+", re.IGNORECASE)


class AffiliateRewriter:

    def __init__(self, config: AffiliateConfig):
        self.cfg = config
        self._session: Optional[aiohttp.ClientSession] = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if not self._session or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=8)
            )
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def rewrite(self, text: str) -> str:
        if not text:
            return text
        urls = URL_RE.findall(text)
        if not urls:
            return self._footer(text)
        converted = await asyncio.gather(*(self._convert(u) for u in urls))
        result = text
        for original, affiliate in zip(urls, converted):
            if affiliate and affiliate != original:
                result = result.replace(original, affiliate, 1)
                logger.info("🔗 %s → %s", original[:60], affiliate[:60])
        return self._footer(result)

    async def _convert(self, url: str) -> str:
        domain = urlparse(url).netloc.lower().lstrip("www.")
        if self.cfg.earnkaro_enabled:
            result = await self._earnkaro(url)
            if result:
                return result
        if self.cfg.amazon_enabled:
            if any(d in domain for d in ["amazon.in", "amzn.in", "amzn.to", "amazon.com"]):
                return self._inject(url, "tag", self.cfg.amazon_tag)
        if self.cfg.flipkart_enabled and "flipkart.com" in domain:
            url = self._inject(url, "affid", self.cfg.flipkart_affiliate_id)
            if self.cfg.flipkart_tracking_id:
                url = self._inject(url, "affExtParam1", self.cfg.flipkart_tracking_id)
            return url
        for rule in self.cfg.custom_rules:
            if rule.get("domain", "") in domain:
                return self._inject(url, rule["param"], rule["value"])
        return url

    async def _earnkaro(self, url: str) -> Optional[str]:
        if not self.cfg.earnkaro_api_key:
            return None
        session = await self._get_session()
        try:
            async with session.post(
                self.cfg.earnkaro_api_url,
                json={
                    "url":     url,
                    "api_key": self.cfg.earnkaro_api_key,
                    "user_id": self.cfg.earnkaro_user_id,
                },
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return (
                        data.get("data", {}).get("short_url")
                        or data.get("affiliate_url")
                    )
                logger.warning("EarnKaro HTTP %s for %s", resp.status, url[:50])
        except asyncio.TimeoutError:
            logger.warning("EarnKaro timeout: %s", url[:50])
        except Exception as e:
            logger.warning("EarnKaro error: %s", e)
        return None

    @staticmethod
    def _inject(url: str, param: str, value: str) -> str:
        parsed = urlparse(url)
        params = dict(parse_qsl(parsed.query))
        params[param] = value
        return urlunparse(parsed._replace(query=urlencode(params)))

    def _footer(self, text: str) -> str:
        if self.cfg.message_footer and text:
            return f"{text}\n\n{self.cfg.message_footer}"
        return text