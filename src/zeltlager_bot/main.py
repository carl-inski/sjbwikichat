"""Einstiegspunkt: startet den Bot im Polling-Modus."""

from __future__ import annotations

import asyncio
import logging
import sys

from .agent import ZeltlagerAgent
from .config import ConfigError, load_config
from .telegram_bot import TelegramBot


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        level=getattr(logging, level, logging.INFO),
    )
    for noisy in ("httpx", "httpcore", "telegram.ext.ExtBot", "openai._base_client"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


async def _run() -> None:
    config = load_config()
    _setup_logging(config.log_level)
    logger = logging.getLogger("zeltlager_bot")

    logger.info("Wiki: %s", config.wiki_article_base)

    agent = ZeltlagerAgent(config)
    await agent.setup()

    if not agent.mcp_active:
        logger.warning(
            "Betrieb OHNE MCP-Server (eingebaute Wiki-Tools aktiv). "
            "Fuer MCP: Node.js >= 20 installieren und MCP_ENABLED=true setzen."
        )

    bot = TelegramBot(config, agent)
    application = bot.build_application()

    async with application:
        await application.start()
        await application.updater.start_polling(drop_pending_updates=True)
        me = await application.bot.get_me()
        logger.info("Bot laeuft als @%s – mit Strg+C beenden.", me.username)
        try:
            await asyncio.Event().wait()  # laeuft bis Strg+C
        finally:
            await application.updater.stop()
            await application.stop()
            await agent.aclose()


def main() -> None:
    try:
        asyncio.run(_run())
    except ConfigError as exc:
        print(f"\n[Konfigurationsfehler] {exc}\n", file=sys.stderr)
        sys.exit(1)
    except (KeyboardInterrupt, SystemExit):
        print("\nBot beendet. Servus! 👋")


if __name__ == "__main__":
    main()
