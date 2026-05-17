"""
filter_bot.py — Main Filter Bot + Affiliate Link Injector + Parent/Child Orchestrator
======================================================================================

Flow:
    1. Main bot listens to source_chat_ids via long-poll updates.
    2. For each incoming message it runs all FilterRules.
    3. Matching messages pass through the AffiliateProcessor which rewrites
       any links to affiliate links (EarnKaro, Amazon Associates, Flipkart, etc.)
    4. The rewritten message is forwarded to each rule's target_chats.
    5. The message is also dispatched to child bots (if configured).
    6. Admin commands: /status /filters /enable /disable /affiliate
"""

import asyncio
import logging
from typing import Optional

from telegram import Bot, Update, Message
from telegram.ext import (
    Application,
    ApplicationBuilder,
    ContextTypes,
    MessageHandler,
    CommandHandler,
    filters,
)

from config import Config, FilterRule
from child_bot_manager import ChildBotManager
from affiliate_processor import AffiliateProcessor

logger = logging.getLogger(__name__)


class FilterBot:
    """Orchestrates the entire filter → affiliate rewrite → forward pipeline."""

    def __init__(self, config: Config):
        self.config = config
        self.child_manager: Optional[ChildBotManager] = None

        # Build affiliate processor from config (optional)
        aff_cfg = getattr(config, "affiliate_config", None)
        self.affiliate_processor = AffiliateProcessor(aff_cfg) if aff_cfg else None

        self.app = (
            ApplicationBuilder()
            .token(config.main_bot_token)
            .build()
        )
        self._register_handlers()

    # ── Lifecycle ────────────────────────────────────────────────────────────

    async def start(self):
        if self.config.parent_bot_token and self.config.child_bots:
            self.child_manager = ChildBotManager(
                parent_token=self.config.parent_bot_token,
                child_configs=self.config.child_bots,
                filter_rules=self.config.filter_rules,
                forward_mode=self.config.forward_mode,
                affiliate_config=getattr(self.config, "affiliate_config", None),
            )
            await self.child_manager.start()
            logger.info(
                "ChildBotManager started with %d child bot(s).",
                len(self.config.child_bots),
            )

        logger.info("Main filter bot starting (polling)…")
        await self.app.run_polling(allowed_updates=["message", "channel_post"])

    async def stop(self):
        if self.affiliate_processor:
            await self.affiliate_processor.close()
        if self.child_manager:
            await self.child_manager.stop()

    # ── Handler registration ─────────────────────────────────────────────────

    def _register_handlers(self):
        app = self.app
        app.add_handler(CommandHandler("status",    self._cmd_status))
        app.add_handler(CommandHandler("filters",   self._cmd_list_filters))
        app.add_handler(CommandHandler("enable",    self._cmd_enable))
        app.add_handler(CommandHandler("disable",   self._cmd_disable))
        app.add_handler(CommandHandler("affiliate", self._cmd_affiliate_status))
        app.add_handler(MessageHandler(filters.ALL, self._on_message))

    # ── Core message handler ─────────────────────────────────────────────────

    async def _on_message(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        msg: Optional[Message] = update.effective_message
        if msg is None:
            return

        if msg.chat_id not in self.config.source_chat_ids:
            return

        if self.config.log_all_messages:
            logger.info("[RAW] chat=%s msg_id=%s", msg.chat_id, msg.message_id)

        msg_type = _detect_type(msg)
        text = msg.text or msg.caption or ""

        matched_rules = [
            r for r in self.config.filter_rules if r.matches(msg_type, text)
        ]
        if not matched_rules:
            return

        logger.info(
            "Message %s matched %d rule(s): %s",
            msg.message_id, len(matched_rules), [r.name for r in matched_rules],
        )

        # ── Affiliate link rewriting ──────────────────────────────────────────
        affiliate_text = text
        if self.affiliate_processor and text:
            affiliate_text = await self.affiliate_processor.process(text)

        # ── Forward via main bot ──────────────────────────────────────────────
        await self._forward_via_main_bot(
            msg, matched_rules, ctx.bot, affiliate_text
        )

        # ── Dispatch to child bots ────────────────────────────────────────────
        if self.child_manager:
            await self.child_manager.dispatch(msg, matched_rules, affiliate_text)

    # ── Forwarding ────────────────────────────────────────────────────────────

    async def _forward_via_main_bot(
        self,
        msg: Message,
        matched_rules: list,
        bot: Bot,
        affiliate_text: str,
    ):
        """
        Send the (optionally rewritten) message to every target chat.
        De-duplicates target chats across multiple matched rules.

        - If affiliate text was rewritten  → send as fresh message with new text.
        - Otherwise use native forward or copy per forward_mode.
        """
        seen_targets: set[int] = set()
        text_was_rewritten = affiliate_text != (msg.text or msg.caption or "")

        for rule in matched_rules:
            for target_chat in rule.target_chats:
                if target_chat in seen_targets:
                    continue
                seen_targets.add(target_chat)

                try:
                    if text_was_rewritten:
                        await _send_with_rewritten_text(bot, msg, target_chat, affiliate_text)
                    elif self.config.forward_mode == "copy":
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
                        "Sent msg %s → %s (rule: %s, affiliate: %s)",
                        msg.message_id, target_chat, rule.name, text_was_rewritten,
                    )
                except Exception as exc:
                    logger.error(
                        "Failed to send msg %s → %s: %s",
                        msg.message_id, target_chat, exc,
                    )

    # ── Admin commands ───────────────────────────────────────────────────────

    async def _cmd_status(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        rules = self.config.filter_rules
        enabled = sum(1 for r in rules if r.enabled)
        aff = self.affiliate_processor
        aff_status = "✅ Active" if aff else "❌ Disabled"
        if aff:
            platforms = []
            if aff.config.earnkaro_enabled:  platforms.append("EarnKaro")
            if aff.config.amazon_enabled:    platforms.append("Amazon")
            if aff.config.flipkart_enabled:  platforms.append("Flipkart")
            if aff.config.custom_rules:      platforms.append(f"{len(aff.config.custom_rules)} custom")
            aff_status += f" [{', '.join(platforms) or 'none configured'}]"

        await update.message.reply_text(
            f"✅ <b>Filter Bot Running</b>\n\n"
            f"📋 Rules: {len(rules)} total ({enabled} enabled)\n"
            f"👁 Sources: {self.config.source_chat_ids}\n"
            f"🤖 Child bots: {len(self.config.child_bots)}\n"
            f"📤 Forward mode: {self.config.forward_mode}\n"
            f"🔗 Affiliate: {aff_status}",
            parse_mode="HTML",
        )

    async def _cmd_list_filters(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        if not self.config.filter_rules:
            await update.message.reply_text("No filter rules configured.")
            return
        lines = []
        for r in self.config.filter_rules:
            status = "✅" if r.enabled else "❌"
            kw = ", ".join(r.keywords) if r.keywords else "(any)"
            lines.append(
                f"{status} <b>{r.name}</b>\n"
                f"   Keywords: {kw}\n"
                f"   Types: {', '.join(r.message_types)}\n"
                f"   → {r.target_chats}"
            )
        await update.message.reply_text("\n\n".join(lines), parse_mode="HTML")

    async def _cmd_enable(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        await self._toggle_rule(update, ctx, enable=True)

    async def _cmd_disable(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        await self._toggle_rule(update, ctx, enable=False)

    async def _cmd_affiliate_status(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        if not self.affiliate_processor:
            await update.message.reply_text("Affiliate rewriting is not configured.")
            return
        cfg = self.affiliate_processor.config
        lines = [
            "🔗 <b>Affiliate Configuration</b>\n",
            f"EarnKaro:  {'✅' if cfg.earnkaro_enabled else '❌'}  "
            f"(user_id: {cfg.earnkaro_user_id or '—'})",
            f"Amazon:    {'✅' if cfg.amazon_enabled else '❌'}  "
            f"(tag: {cfg.amazon_associate_tag or '—'})",
            f"Flipkart:  {'✅' if cfg.flipkart_enabled else '❌'}  "
            f"(affid: {cfg.flipkart_affiliate_id or '—'})",
            f"Custom rules: {len(cfg.custom_rules)}",
            f"Footer: {cfg.message_footer!r}" if cfg.message_footer else "Footer: (none)",
        ]
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")

    async def _toggle_rule(
        self, update: Update, ctx: ContextTypes.DEFAULT_TYPE, enable: bool
    ):
        args = ctx.args
        if not args:
            verb = "enable" if enable else "disable"
            await update.message.reply_text(f"Usage: /{verb} <rule_name>")
            return
        rule_name = args[0]
        for rule in self.config.filter_rules:
            if rule.name == rule_name:
                rule.enabled = enable
                state = "enabled ✅" if enable else "disabled ❌"
                await update.message.reply_text(
                    f"Rule <b>{rule_name}</b> {state}.", parse_mode="HTML"
                )
                return
        await update.message.reply_text(f"Rule '{rule_name}' not found.")

    def _is_admin(self, update: Update) -> bool:
        return (
            update.effective_chat is not None
            and update.effective_chat.id == self.config.admin_chat_id
        )


# ── Helpers ───────────────────────────────────────────────────────────────────

def _detect_type(msg: Message) -> str:
    if msg.text:       return "text"
    if msg.photo:      return "photo"
    if msg.video:      return "video"
    if msg.document:   return "document"
    if msg.audio:      return "audio"
    if msg.voice:      return "voice"
    if msg.sticker:    return "sticker"
    if msg.animation:  return "animation"
    if msg.poll:       return "poll"
    return "other"


async def _send_with_rewritten_text(
    bot: Bot, msg: Message, target_chat: int, new_text: str
):
    """
    Send the message to target_chat with affiliate-rewritten text.
    Preserves media (photo, video, document, audio) with the new caption.
    """
    if msg.photo:
        await bot.send_photo(
            chat_id=target_chat,
            photo=msg.photo[-1].file_id,
            caption=new_text[:1024],
        )
    elif msg.video:
        await bot.send_video(
            chat_id=target_chat,
            video=msg.video.file_id,
            caption=new_text[:1024],
        )
    elif msg.document:
        await bot.send_document(
            chat_id=target_chat,
            document=msg.document.file_id,
            caption=new_text[:1024],
        )
    elif msg.audio:
        await bot.send_audio(
            chat_id=target_chat,
            audio=msg.audio.file_id,
            caption=new_text[:1024],
        )
    else:
        await bot.send_message(
            chat_id=target_chat,
            text=new_text[:4096],
            disable_web_page_preview=False,
        )
