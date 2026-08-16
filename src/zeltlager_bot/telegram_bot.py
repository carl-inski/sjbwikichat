"""Telegram-Frontend (Polling) fuer den Zeltlager-Wiki-Bot."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Dict

from telegram import Update, constants
from telegram.error import BadRequest
from telegram.ext import (
    AIORateLimiter,
    Application,
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .agent import ZeltlagerAgent, ensure_sources_section
from .config import Config
from .formatting import TELEGRAM_LIMIT, split_message, to_telegram_markdown

logger = logging.getLogger(__name__)

WELCOME = (
    "Servus! 👋 Ich bin die KI-Auskunft fuers Zeltlager.\n\n"
    "Stell mir einfach eine Frage – ich schaue live im Zeltlager-Wiki nach "
    "(inklusive der hochgeladenen PDFs und Dokumente) und haenge dir die "
    "Quellen zum Nachlesen an.\n\n"
    "Beispiele:\n"
    "• Wann ist Nachtruhe fuer die Kleinen?\n"
    "• Was steht auf der Packliste?\n"
    "• Wer ist dieses Jahr fuer die Kueche zustaendig?\n\n"
    "/neu – Gespraech zuruecksetzen\n"
    "/hilfe – diese Uebersicht"
)

_THINKING = "Ich schau im Wiki nach… 🔎"

# Rohtext-Stueckgroesse: durch das MarkdownV2-Escaping waechst der Text,
# deshalb deutlich unter dem Telegram-Limit bleiben.
PLAIN_CHUNK = 2500


class TelegramBot:
    def __init__(self, config: Config, agent: ZeltlagerAgent) -> None:
        self.config = config
        self.agent = agent
        self._locks: Dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    # -- Aufbau ------------------------------------------------------------
    def build_application(self) -> Application:
        app = (
            ApplicationBuilder()
            .token(self.config.telegram_token)
            .rate_limiter(AIORateLimiter())
            .concurrent_updates(True)
            .build()
        )
        app.add_handler(CommandHandler(["start", "hilfe", "help"], self.cmd_start))
        app.add_handler(CommandHandler(["neu", "reset"], self.cmd_reset))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.on_message))
        app.add_error_handler(self.on_error)
        return app

    # -- Zugriffskontrolle -------------------------------------------------
    def _is_allowed(self, update: Update) -> bool:
        user = update.effective_user
        chat = update.effective_chat
        if self.config.allowed_user_ids and (
            user is None or user.id not in self.config.allowed_user_ids
        ):
            if not (chat and chat.id in self.config.allowed_chat_ids):
                return False
        if self.config.allowed_chat_ids and (
            chat is None or chat.id not in self.config.allowed_chat_ids
        ):
            if not (user and user.id in self.config.allowed_user_ids):
                return False
        return True

    async def _should_answer(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
        chat = update.effective_chat
        message = update.effective_message
        if chat is None or message is None or not message.text:
            return False
        if chat.type == constants.ChatType.PRIVATE:
            return True
        if not self.config.group_require_mention:
            return True

        bot_username = (context.bot.username or "").lower()
        text = message.text.lower()
        if bot_username and f"@{bot_username}" in text:
            return True
        reply = message.reply_to_message
        if reply and reply.from_user and reply.from_user.id == context.bot.id:
            return True
        return False

    # -- Handler -----------------------------------------------------------
    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_allowed(update):
            return
        await update.effective_message.reply_text(WELCOME)

    async def cmd_reset(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_allowed(update):
            return
        self.agent.reset(self._thread_id(update))
        await update.effective_message.reply_text(
            "Alles klar, ich habe unser bisheriges Gespraech vergessen. Was moechtest du wissen?"
        )

    @staticmethod
    def _thread_id(update: Update) -> str:
        chat = update.effective_chat
        topic = getattr(update.effective_message, "message_thread_id", None)
        return f"{chat.id}:{topic}" if topic else str(chat.id)

    async def on_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._is_allowed(update):
            logger.info("Nachricht von nicht freigeschaltetem Nutzer ignoriert.")
            return
        if not await self._should_answer(update, context):
            return

        message = update.effective_message
        question = message.text.strip()
        if context.bot.username:
            question = question.replace(f"@{context.bot.username}", "").strip()
        if not question:
            return

        chat_id = update.effective_chat.id
        thread_id = self._thread_id(update)
        logger.info("Frage aus Chat %s: %s", chat_id, question)

        async with self._locks[chat_id]:
            typing = asyncio.create_task(self._keep_typing(context, chat_id, message))
            try:
                answer = await self.agent.ask(question, thread_id=thread_id)
                text = ensure_sources_section(answer.text, answer.sources)
                logger.info(
                    "Antwort fertig (%d Tool-Aufrufe, %d Quellen).",
                    answer.tool_calls,
                    len(answer.sources),
                )
            except Exception as exc:  # noqa: BLE001 - Nutzer soll nie im Dunkeln stehen
                logger.exception("Fehler bei der Beantwortung: %s", exc)
                text = (
                    "Uff, da ist bei mir was schiefgelaufen 😕\n"
                    f"Technischer Hinweis: {exc.__class__.__name__}: {exc}\n\n"
                    "Versuch es bitte gleich nochmal oder formuliere die Frage anders."
                )
            finally:
                typing.cancel()

            await self._send(message, text)

    async def _keep_typing(self, context: ContextTypes.DEFAULT_TYPE, chat_id: int, message) -> None:
        """Zeigt durchgehend 'schreibt…' und nach kurzer Zeit einen Hinweis."""
        notice = None
        elapsed = 0
        try:
            while True:
                await context.bot.send_chat_action(chat_id, constants.ChatAction.TYPING)
                await asyncio.sleep(4)
                elapsed += 4
                if elapsed >= 8 and notice is None:
                    notice = await message.reply_text(_THINKING)
        except asyncio.CancelledError:
            if notice is not None:
                try:
                    await notice.delete()
                except Exception:  # noqa: BLE001
                    pass
            raise

    async def _send(self, message, text: str) -> None:
        """Sendet die Antwort als MarkdownV2 – notfalls als Klartext.

        Es wird zuerst der Rohtext geteilt und erst danach formatiert, damit
        ein Fallback immer genau das betroffene Stueck ersetzt.
        """
        for plain in split_message(text, limit=PLAIN_CHUNK):
            formatted = to_telegram_markdown(plain)
            if len(formatted) <= TELEGRAM_LIMIT:
                try:
                    await message.reply_text(
                        formatted,
                        parse_mode=constants.ParseMode.MARKDOWN_V2,
                        disable_web_page_preview=True,
                    )
                    continue
                except BadRequest as exc:
                    logger.warning("MarkdownV2 abgelehnt (%s) – sende als Klartext.", exc)
            await message.reply_text(plain, disable_web_page_preview=True)

    async def on_error(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        logger.error("Unbehandelter Fehler im Telegram-Handler:", exc_info=context.error)
