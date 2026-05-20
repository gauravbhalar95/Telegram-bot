"""
filter_bot.py — Main Filter Bot
================================
Monitors source channels, filters messages, rewrites affiliate links,
then passes matched messages to the ParentBot for routing.

Imports: config, helpers, affiliate only.
NO imports from parent_bot, child_bot, or pipeline.
"""

import asyncio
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

# Type alias for callback injected by Pipeline
DispatchCallback = Callable[
    [Message, List[FilterRule], str],
    Awaitable[None]
]


class FilterBot:
    """
    Main filtering bot.

    Responsibilities:
    -----------------
    1. Listen to source channels/groups.
    2. Detect message type.
    3. Match filter rules.
    4. Rewrite affiliate links.
    5. Dispatch matched messages to Pipeline.

    Architecture:
    -------------
    FilterBot knows NOTHING about:
        - ParentBot
        - ChildBot
        - Pipeline internals

    This prevents circular imports.
    """

    def __init__(
        self,
        config: Config,
        dispatch_callback: DispatchCallback,
    ):
        self.config = config
        self.dispatch_callback = dispatch_callback

        # Affiliate engine
        self.affiliate = (
            AffiliateRewriter(config.affiliate_config)
            if config.affiliate_config
            else None
        )

        # Telegram Application
        self.app: Application = (
            ApplicationBuilder()
            .token(config.main_bot_token)
            .build()
        )

        self._register_handlers()

    # ─────────────────────────────────────────────
    # Handler Registration
    # ─────────────────────────────────────────────

    def _register_handlers(self):

        # Admin commands
        self.app.add_handler(
            CommandHandler("status", self._cmd_status)
        )

        self.app.add_handler(
            CommandHandler("filters", self._cmd_list_filters)
        )

        self.app.add_handler(
            CommandHandler("enable", self._cmd_enable)
        )

        self.app.add_handler(
            CommandHandler("disable", self._cmd_disable)
        )

        self.app.add_handler(
            CommandHandler("affiliate", self._cmd_affiliate)
        )

        # Main message handler
        self.app.add_handler(
            MessageHandler(
                ~filters.COMMAND,
                self._on_message,
            )
        )

    # ─────────────────────────────────────────────
    # Lifecycle
    # ─────────────────────────────────────────────

    async def start(self):
        """
        Starts telegram polling safely inside existing asyncio loop.
        """

        logger.info("🤖 Main filter bot starting (polling)…")

        await self.app.initialize()

        await self.app.start()

        await self.app.updater.start_polling(
            allowed_updates=["message", "channel_post"]
        )

        logger.info("✅ Filter bot polling started.")

        try:
            # Keep alive forever
            await asyncio.Event().wait()

        finally:
            logger.info("🛑 Shutting down filter bot...")

            await self.app.updater.stop()

            await self.app.stop()

            await self.app.shutdown()

            if self.affiliate:
                await self.affiliate.close()

    async def stop(self):
        """
        Optional external shutdown hook.
        """

        try:
            if self.app.updater.running:
                await self.app.updater.stop()

            await self.app.stop()

            await self.app.shutdown()

        except Exception as e:
            logger.exception("Error during shutdown: %s", e)

        if self.affiliate:
            await self.affiliate.close()

    # ─────────────────────────────────────────────
    # Core Message Handler
    # ─────────────────────────────────────────────

    async def _on_message(
        self,
        update: Update,
        ctx: ContextTypes.DEFAULT_TYPE,
    ):
        """
        Main message processing pipeline.
        """

        msg: Optional[Message] = update.effective_message

        if msg is None:
            return

        # Only monitor configured source chats
        if msg.chat_id not in self.config.source_chat_ids:
            return

        # Detect message type
        msg_type = detect_type(msg)

        # Extract text/caption
        text = msg.text or msg.caption or ""

        # Match rules
        matched_rules = [
            rule
            for rule in self.config.filter_rules
            if rule.matches(msg_type, text)
        ]

        if not matched_rules:
            return

        logger.info(
            "📨 Message %s matched rules: %s",
            msg.message_id,
            [r.name for r in matched_rules],
        )

        # Rewrite affiliate links
        affiliate_text = text

        if self.affiliate and text:
            try:
                affiliate_text = await self.affiliate.rewrite(text)

            except Exception as e:
                logger.exception(
                    "Affiliate rewrite failed: %s",
                    e,
                )

        # Dispatch to Pipeline
        try:
            await self.dispatch_callback(
                msg,
                matched_rules,
                affiliate_text,
            )

        except Exception as e:
            logger.exception(
                "Dispatch callback failed: %s",
                e,
            )

    # ─────────────────────────────────────────────
    # Admin Commands
    # ─────────────────────────────────────────────

    async def _cmd_status(
        self,
        update: Update,
        ctx: ContextTypes.DEFAULT_TYPE,
    ):

        if not self._is_admin(update):
            return

        rules = self.config.filter_rules

        enabled = sum(
            1 for r in rules if r.enabled
        )

        aff = (
            "✅ Active"
            if self.affiliate
            else "❌ Disabled"
        )

        await update.message.reply_text(
            f"✅ <b>Filter Bot Running</b>\n\n"
            f"📋 Rules : {len(rules)} ({enabled} enabled)\n"
            f"👁 Sources: {self.config.source_chat_ids}\n"
            f"🤖 Children: {len(self.config.child_bots)}\n"
            f"🔗 Affiliate: {aff}",
            parse_mode="HTML",
        )

    async def _cmd_list_filters(
        self,
        update: Update,
        ctx: ContextTypes.DEFAULT_TYPE,
    ):

        if not self._is_admin(update):
            return

        if not self.config.filter_rules:
            await update.message.reply_text(
                "No filter rules configured."
            )
            return

        lines = []

        for rule in self.config.filter_rules:

            state = (
                "✅"
                if rule.enabled
                else "❌"
            )

            keywords = (
                ", ".join(rule.keywords)
                if rule.keywords
                else "(any)"
            )

            lines.append(
                f"{state} <b>{rule.name}</b>\n"
                f"Keywords : {keywords}\n"
                f"Types    : {', '.join(rule.message_types)}\n"
                f"ChildBot : {rule.child_bot_name}"
            )

        await update.message.reply_text(
            "\n\n".join(lines),
            parse_mode="HTML",
        )

    async def _cmd_enable(
        self,
        update: Update,
        ctx: ContextTypes.DEFAULT_TYPE,
    ):

        if not self._is_admin(update):
            return

        await self._toggle_rule(
            update,
            ctx,
            enable=True,
        )

    async def _cmd_disable(
        self,
        update: Update,
        ctx: ContextTypes.DEFAULT_TYPE,
    ):

        if not self._is_admin(update):
            return

        await self._toggle_rule(
            update,
            ctx,
            enable=False,
        )

    async def _cmd_affiliate(
        self,
        update: Update,
        ctx: ContextTypes.DEFAULT_TYPE,
    ):

        if not self._is_admin(update):
            return

        if not self.affiliate:
            await update.message.reply_text(
                "Affiliate rewriting disabled."
            )
            return

        cfg = self.affiliate.cfg

        platforms = []

        if cfg.earnkaro_enabled:
            platforms.append(
                f"EarnKaro (uid: {cfg.earnkaro_user_id})"
            )

        if cfg.amazon_enabled:
            platforms.append(
                f"Amazon (tag: {cfg.amazon_tag})"
            )

        if cfg.flipkart_enabled:
            platforms.append(
                f"Flipkart (id: {cfg.flipkart_affiliate_id})"
            )

        if cfg.custom_rules:
            platforms.append(
                f"{len(cfg.custom_rules)} custom rule(s)"
            )

        await update.message.reply_text(
            "🔗 <b>Affiliate Platforms</b>\n\n"
            + "\n".join(f"• {x}" for x in platforms),
            parse_mode="HTML",
        )

    # ─────────────────────────────────────────────
    # Rule Toggle
    # ─────────────────────────────────────────────

    async def _toggle_rule(
        self,
        update: Update,
        ctx: ContextTypes.DEFAULT_TYPE,
        enable: bool,
    ):

        args = ctx.args

        action = (
            "enable"
            if enable
            else "disable"
        )

        if not args:
            await update.message.reply_text(
                f"Usage: /{action} <rule_name>"
            )
            return

        target = args[0]

        for rule in self.config.filter_rules:

            if rule.name == target:

                rule.enabled = enable

                state = (
                    "enabled ✅"
                    if enable
                    else "disabled ❌"
                )

                await update.message.reply_text(
                    f"Rule <b>{target}</b> {state}.",
                    parse_mode="HTML",
                )

                logger.info(
                    "Rule '%s' changed to %s",
                    target,
                    state,
                )

                return

        await update.message.reply_text(
            f"Rule '{target}' not found."
        )

    # ─────────────────────────────────────────────
    # Admin Validation
    # ─────────────────────────────────────────────

    def _is_admin(self, update: Update) -> bool:

        return (
            update.effective_chat is not None
            and update.effective_chat.id
            == self.config.admin_chat_id
        )