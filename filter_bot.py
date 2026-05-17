"""
filter_bot.py — Main Filter Bot
================================
Monitors source channels, filters messages, rewrites affiliate links,
then passes matched messages to the ParentBot for routing.

Imports: config, helpers, affiliate only.
NO imports from parent_bot, child_bot, or pipeline.
"""

import logging
from typing import Optional, List, Callable, Awaitable

from telegram import Update, Message
from telegram.ext import (
    ApplicationBuilder,
    Application,
    ContextTypes,
    MessageHandler,
    CommandHandler,
    filters,
)

from config import Config, FilterRule
from helpers import detect_type
from affiliate import AffiliateRewriter

logger = logging.getLogger(__name__)

# Type alias for the dispatch callback injected by Pipeline
DispatchCallback = Callable[[Message, List[FilterRule], str], Awaitable[None]]


class FilterBot:
    """
    Listens to source channels.
    For each message:
      1. Runs all filter rules.
      2. Rewrites affiliate links.
      3. Calls dispatch_callback(msg, matched_rules, affiliate_text)
         so Pipeline can pass it to the ParentBot.

    Does NOT know about ParentBot or ChildBot — no circular imports.
    """

    def __init__(self, config: Config, dispatch_callback: DispatchCallback):
        self.config = config
        self.dispatch_callback = dispatch_callback

        self.affiliate = (
            AffiliateRewriter(config.affiliate.config) if config.affiliate.config else None
        )

        self.app: Application = (
            ApplicationBuilder()
            .token(config.main_bot_token)
            .build()
        )
        self._register_handlers()

    def _register_handlers(self):
        self.app.add_handler(CommandHandler("status",    self._cmd_status))
        self.app.add_handler(CommandHandler("filters",   self._cmd_list_filters))
        self.app.add_handler(CommandHandler("enable",    self._cmd_enable))
        self.app.add_handler(CommandHandler("disable",   self._cmd_disable))
        self.app.add_handler(CommandHandler("affiliate", self._cmd_affiliate))
        self.app.add_handler(MessageHandler(filters.ALL, self._on_message))

    async def start(self):
        logger.info("🤖 Main filter bot starting (polling)…")
        await self.app.run_polling(allowed_updates=["message", "channel_post"])

    async def stop(self):
        if self.affiliate:
            await self.affiliate.close()

    # ── Core handler ─────────────────────────────────────────────────────────

    async def _on_message(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        msg: Optional[Message] = update.effective_message
        if msg is None:
            return

        # Only process messages from monitored source channels
        if msg.chat_id not in self.config.source_chat_ids:
            return

        msg_type = detect_type(msg)
        text = msg.text or msg.caption or ""

        # Run all filter rules
        matched = [r for r in self.config.filter_rules if r.matches(msg_type, text)]
        if not matched:
            return

        logger.info(
            "📨 msg %s matched rules: %s", msg.message_id, [r.name for r in matched]
        )

        # Rewrite affiliate links
        affiliate_text = text
        if self.affiliate and text:
            affiliate_text = await self.affiliate.rewrite(text)

        # Hand off to Pipeline → ParentBot → ChildBots
        await self.dispatch_callback(msg, matched, affiliate_text)

    # ── Admin commands ────────────────────────────────────────────────────────

    async def _cmd_status(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        rules   = self.config.filter_rules
        enabled = sum(1 for r in rules if r.enabled)
        aff     = "✅ Active" if self.affiliate else "❌ Disabled"
        await update.message.reply_text(
            f"✅ <b>Filter Bot Running</b>\n\n"
            f"📋 Rules : {len(rules)} ({enabled} enabled)\n"
            f"👁 Sources: {self.config.source_chat_ids}\n"
            f"🤖 Children: {len(self.config.child_bots)}\n"
            f"🔗 Affiliate: {aff}",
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
            st = "✅" if r.enabled else "❌"
            kw = ", ".join(r.keywords) if r.keywords else "(any)"
            lines.append(
                f"{st} <b>{r.name}</b>\n"
                f"   Keywords : {kw}\n"
                f"   Types    : {', '.join(r.message_types)}\n"
                f"   Child bot: {r.child_bot_name}"
            )
        await update.message.reply_text("\n\n".join(lines), parse_mode="HTML")

    async def _cmd_enable(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        await self._toggle(update, ctx, True)

    async def _cmd_disable(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        await self._toggle(update, ctx, False)

    async def _cmd_affiliate(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not self._is_admin(update):
            return
        if not self.affiliate:
            await update.message.reply_text("Affiliate rewriting is not configured.")
            return
        cfg = self.affiliate.cfg
        platforms = []
        if cfg.earnkaro_enabled:  platforms.append(f"EarnKaro (uid: {cfg.earnkaro_user_id})")
        if cfg.amazon_enabled:    platforms.append(f"Amazon (tag: {cfg.amazon_tag})")
        if cfg.flipkart_enabled:  platforms.append(f"Flipkart (id: {cfg.flipkart_affiliate_id})")
        if cfg.custom_rules:      platforms.append(f"{len(cfg.custom_rules)} custom rule(s)")
        await update.message.reply_text(
            "🔗 <b>Affiliate Platforms</b>\n" + "\n".join(f"• {p}" for p in platforms),
            parse_mode="HTML",
        )

    async def _toggle(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE, enable: bool):
        args = ctx.args
        verb = "enable" if enable else "disable"
        if not args:
            await update.message.reply_text(f"Usage: /{verb} <rule_name>")
            return
        for rule in self.config.filter_rules:
            if rule.name == args[0]:
                rule.enabled = enable
                state = "enabled ✅" if enable else "disabled ❌"
                await update.message.reply_text(
                    f"Rule <b>{args[0]}</b> {state}.", parse_mode="HTML"
                )
                return
        await update.message.reply_text(f"Rule '{args[0]}' not found.")

    def _is_admin(self, update: Update) -> bool:
        return (
            update.effective_chat is not None
            and update.effective_chat.id == self.config.admin_chat_id
        )