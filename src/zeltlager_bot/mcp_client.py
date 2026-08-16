"""Anbindung des MediaWiki-MCP-Servers (Model Context Protocol).

Der MCP-Server wird als Subprozess (stdio) gestartet – standardmaessig
`npx -y @professional-wiki/mediawiki-mcp-server@latest`. Seine Tools werden
per langchain-mcp-adapters in LangChain-Tools uebersetzt und dem Agenten
zusammen mit den eigenen Datei-Tools uebergeben.

Der Server erwartet seine Wiki-Konfiguration als JSON-Datei (Pfad in der
Umgebungsvariable CONFIG). Diese Datei wird hier automatisch aus der .env
erzeugt – Zugangsdaten stehen darin nur als ${PLATZHALTER}, die der Server
selbst aus der Umgebung aufloest. So landen keine Secrets auf der Platte.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import List

from langchain_core.tools import BaseTool

from .config import Config

logger = logging.getLogger(__name__)

CONFIG_FILENAME = "mcp-wiki-config.json"


class McpUnavailable(RuntimeError):
    """Der MCP-Server konnte nicht gestartet oder abgefragt werden."""


def write_server_config(config: Config, path: Path | None = None) -> Path:
    """Schreibt die config.json fuer den MediaWiki-MCP-Server."""
    path = path or Path(os.getenv("MCP_CONFIG_FILE") or CONFIG_FILENAME).resolve()

    wiki: dict = {
        "sitename": "Zeltlager-Wiki",
        "server": config.wiki_base_url,
        "articlepath": "/" + config.wiki_article_path.strip("/"),
        "scriptpath": "/" + config.wiki_script_path.strip("/"),
        # Der Bot liest nur – dadurch blendet der Server alle Schreib-Tools aus.
        "readOnly": True,
    }
    if config.wiki_username and config.wiki_bot_password:
        wiki["username"] = "${WIKI_USERNAME}"
        wiki["password"] = "${WIKI_BOT_PASSWORD}"
        wiki["private"] = True
    if config.wiki_oauth_token:
        wiki["token"] = "${WIKI_OAUTH_TOKEN}"

    payload = {"defaultWiki": config.wiki_server, "wikis": {config.wiki_server: wiki}}
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.debug("MCP-Konfiguration geschrieben: %s", path)
    return path


def _server_env(config: Config, config_path: Path) -> dict:
    """Umgebung fuer den MCP-Subprozess (erbt PATH etc. vom Elternprozess)."""
    env = dict(os.environ)
    env["CONFIG"] = str(config_path)
    env["MCP_TRANSPORT"] = "stdio"
    env.setdefault("MCP_LOG_LEVEL", "warning")
    # Platzhalter aus der config.json
    env["WIKI_USERNAME"] = config.wiki_username
    env["WIKI_BOT_PASSWORD"] = config.wiki_bot_password
    env["WIKI_OAUTH_TOKEN"] = config.wiki_oauth_token
    return env


async def load_mcp_tools(config: Config) -> List[BaseTool]:
    """Startet den MCP-Server und liefert seine Tools als LangChain-Tools."""
    try:
        from langchain_mcp_adapters.client import MultiServerMCPClient
    except ImportError as exc:  # pragma: no cover
        raise McpUnavailable(f"langchain-mcp-adapters fehlt: {exc}") from exc

    command = config.mcp_command
    if not shutil.which(command):
        raise McpUnavailable(
            f"Befehl '{command}' nicht gefunden. Fuer den MediaWiki-MCP-Server wird "
            "Node.js >= 20 (inkl. npx) benoetigt: https://nodejs.org"
        )

    config_path = write_server_config(config)

    client = MultiServerMCPClient(
        {
            "mediawiki": {
                "transport": "stdio",
                "command": command,
                "args": list(config.mcp_args),
                "env": _server_env(config, config_path),
            }
        }
    )

    try:
        tools = await client.get_tools()
    except Exception as exc:  # noqa: BLE001 - jeder Startfehler soll sauber gemeldet werden
        raise McpUnavailable(f"MCP-Server nicht erreichbar: {exc}") from exc

    if not tools:
        raise McpUnavailable("Der MCP-Server hat keine Tools gemeldet.")

    logger.info(
        "MCP-Server bereit – %d Tools geladen: %s",
        len(tools),
        ", ".join(t.name for t in tools),
    )
    return tools


# Tools, die das Wiki veraendern oder Zugangsdaten betreffen. Der Server
# blendet Schreib-Tools bei readOnly bereits aus; das hier ist die zweite
# Sicherung, falls eine Serverversion sich anders verhaelt.
_FORBIDDEN = (
    "update",
    "create",
    "edit",
    "delete",
    "upload",
    "move",
    "undo",
    "revert",
    "oauth",
    "add-wiki",
    "remove-wiki",
)


def filter_readonly_tools(tools: List[BaseTool]) -> List[BaseTool]:
    """Entfernt schreibende Tools – der Bot soll das Wiki nur lesen."""
    kept, dropped = [], []
    for tool in tools:
        if any(word in tool.name.lower() for word in _FORBIDDEN):
            dropped.append(tool.name)
        else:
            kept.append(tool)
    if dropped:
        logger.info("Schreibende MCP-Tools deaktiviert: %s", ", ".join(dropped))
    return kept
