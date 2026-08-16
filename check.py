#!/usr/bin/env python3
"""Selbsttest ohne Telegram.

    python check.py                    # Konfiguration, Wiki-API und MCP pruefen
    python check.py "Deine Frage?"     # zusaetzlich den Agenten direkt fragen
"""

import asyncio
import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from zeltlager_bot.agent import ZeltlagerAgent, ensure_sources_section  # noqa: E402
from zeltlager_bot.config import ConfigError, load_config  # noqa: E402
from zeltlager_bot.mcp_client import McpUnavailable, load_mcp_tools  # noqa: E402
from zeltlager_bot.wiki_api import WikiClient  # noqa: E402


def ok(msg: str) -> None:
    print(f"  [ok]   {msg}")


def fail(msg: str) -> None:
    print(f"  [FEHL] {msg}")


async def main() -> int:
    logging.basicConfig(level=logging.WARNING)
    try:
        config = load_config()
    except ConfigError as exc:
        fail(str(exc))
        return 1

    problems = 0
    print("\n1) Konfiguration")
    ok(f"Wiki:   {config.wiki_article_base}")
    ok(f"API:    {config.wiki_api_url}")
    ok(f"Modell: {config.openrouter_model}")

    print("\n2) Wiki-API erreichbar?")
    client = WikiClient(config)
    try:
        pages = await client.all_pages(limit=5)
        ok(f"{len(pages)} Seite(n) gefunden, z.B.: {', '.join(pages[:3]) or '—'}")
    except Exception as exc:  # noqa: BLE001
        fail(f"Wiki nicht erreichbar: {exc}")
        problems += 1

    print("\n3) Dateien im Wiki")
    try:
        files = await client.list_files(limit=5)
        ok(f"{len(files)} Datei(en), z.B.: {', '.join(f['title'] for f in files[:3]) or '—'}")
        readable = next(
            (f for f in files if str(f.get("mime", "")).startswith(("application", "text"))),
            None,
        )
        if readable:
            result = await client.read_file(readable["title"])
            content = (result.get("content") or "").strip()
            if content:
                ok(f"Inhalt von {readable['title']} gelesen ({len(content)} Zeichen).")
            else:
                fail(f"{readable['title']}: {result.get('note') or result.get('error')}")
        else:
            print("  [info] Keine Text-/PDF-Datei zum Testen gefunden.")
    except Exception as exc:  # noqa: BLE001
        fail(f"Dateizugriff fehlgeschlagen: {exc}")
        problems += 1

    print("\n4) MediaWiki-MCP-Server")
    if not config.mcp_enabled:
        print("  [info] MCP ist deaktiviert (MCP_ENABLED=false).")
    else:
        try:
            tools = await load_mcp_tools(config)
            ok(f"{len(tools)} MCP-Tool(s): {', '.join(t.name for t in tools)}")
        except McpUnavailable as exc:
            fail(str(exc))
            problems += 1

    await client.aclose()

    question = " ".join(sys.argv[1:]).strip()
    if question:
        print("\n5) Agent-Testfrage")
        agent = ZeltlagerAgent(config)
        await agent.setup()
        try:
            answer = await agent.ask(question, thread_id="cli-test")
            print("\n" + ensure_sources_section(answer.text, answer.sources) + "\n")
            ok(f"{answer.tool_calls} Tool-Aufruf(e), {len(answer.sources)} Quelle(n)")
        except Exception as exc:  # noqa: BLE001
            fail(f"Agent-Fehler: {exc}")
            problems += 1
        finally:
            await agent.aclose()

    print("\nErgebnis:", "alles in Ordnung ✅" if problems == 0 else f"{problems} Problem(e) ❌")
    return 0 if problems == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
