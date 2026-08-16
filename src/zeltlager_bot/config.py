"""Zentrale Konfiguration, gelesen aus der .env-Datei."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List

from dotenv import load_dotenv

load_dotenv()


def _str(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


def _bool(key: str, default: bool) -> bool:
    raw = _str(key)
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "y", "ja", "on"}


def _int(key: str, default: int) -> int:
    raw = _str(key)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _float(key: str, default: float) -> float:
    raw = _str(key)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _id_list(key: str) -> List[int]:
    raw = _str(key)
    ids: List[int] = []
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            ids.append(int(part))
        except ValueError:
            continue
    return ids


def _csv(key: str, default: str = "") -> List[str]:
    raw = _str(key, default)
    return [p.strip() for p in raw.split(",") if p.strip()]


class ConfigError(RuntimeError):
    """Fehlende oder unbrauchbare Konfiguration."""


@dataclass(frozen=True)
class Config:
    # Telegram
    telegram_token: str
    allowed_user_ids: List[int]
    allowed_chat_ids: List[int]
    group_require_mention: bool

    # OpenRouter
    openrouter_api_key: str
    openrouter_model: str
    openrouter_base_url: str
    openrouter_temperature: float
    openrouter_app_url: str
    openrouter_app_name: str
    agent_max_iterations: int

    # Wiki
    wiki_server: str
    wiki_article_path: str
    wiki_script_path: str
    wiki_username: str
    wiki_bot_password: str
    wiki_oauth_token: str

    # MCP
    mcp_enabled: bool
    mcp_command: str
    mcp_args: List[str] = field(default_factory=list)
    mcp_fallback_to_native: bool = True

    # Dateien
    file_max_download_bytes: int = 25 * 1024 * 1024
    file_max_text_chars: int = 20_000

    log_level: str = "INFO"

    # --- abgeleitete Werte -------------------------------------------------
    @property
    def wiki_base_url(self) -> str:
        return f"https://{self.wiki_server}"

    @property
    def wiki_article_base(self) -> str:
        """z.B. https://deinwiki.miraheze.org/wiki/"""
        path = self.wiki_article_path
        if not path.startswith("/"):
            path = "/" + path
        if not path.endswith("/"):
            path += "/"
        return f"{self.wiki_base_url}{path}"

    @property
    def wiki_api_url(self) -> str:
        """z.B. https://deinwiki.miraheze.org/w/api.php"""
        path = self.wiki_script_path
        if not path.startswith("/"):
            path = "/" + path
        if not path.endswith("/"):
            path += "/"
        return f"{self.wiki_base_url}{path}api.php"

    @property
    def wiki_login_available(self) -> bool:
        return bool(self.wiki_username and self.wiki_bot_password)


def load_config() -> Config:
    token = _str("TELEGRAM_BOT_TOKEN")
    api_key = _str("OPENROUTER_API_KEY")
    wiki_server = _str("WIKI_SERVER")

    missing = [
        name
        for name, value in (
            ("TELEGRAM_BOT_TOKEN", token),
            ("OPENROUTER_API_KEY", api_key),
            ("WIKI_SERVER", wiki_server),
        )
        if not value
    ]
    if missing:
        raise ConfigError(
            "Fehlende Konfiguration in der .env-Datei: "
            + ", ".join(missing)
            + ". Vorlage: .env.example"
        )

    # Haeufiger Fehler: ganze URL statt Host eingetragen.
    wiki_server = (
        wiki_server.replace("https://", "").replace("http://", "").strip("/").split("/")[0]
    )

    return Config(
        telegram_token=token,
        allowed_user_ids=_id_list("TELEGRAM_ALLOWED_USER_IDS"),
        allowed_chat_ids=_id_list("TELEGRAM_ALLOWED_CHAT_IDS"),
        group_require_mention=_bool("TELEGRAM_GROUP_REQUIRE_MENTION", True),
        openrouter_api_key=api_key,
        openrouter_model=_str("OPENROUTER_MODEL", "anthropic/claude-sonnet-4.5"),
        openrouter_base_url=_str("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
        openrouter_temperature=_float("OPENROUTER_TEMPERATURE", 0.2),
        openrouter_app_url=_str("OPENROUTER_APP_URL", ""),
        openrouter_app_name=_str("OPENROUTER_APP_NAME", "Zeltlager Wiki Bot"),
        agent_max_iterations=_int("AGENT_MAX_ITERATIONS", 12),
        wiki_server=wiki_server,
        wiki_article_path=_str("WIKI_ARTICLE_PATH", "/wiki/"),
        wiki_script_path=_str("WIKI_SCRIPT_PATH", "/w/"),
        wiki_username=_str("WIKI_USERNAME"),
        wiki_bot_password=_str("WIKI_BOT_PASSWORD"),
        wiki_oauth_token=_str("WIKI_OAUTH_TOKEN"),
        mcp_enabled=_bool("MCP_ENABLED", True),
        mcp_command=_str("MCP_COMMAND", "npx"),
        mcp_args=_csv("MCP_ARGS", "-y,@professional-wiki/mediawiki-mcp-server@latest"),
        mcp_fallback_to_native=_bool("MCP_FALLBACK_TO_NATIVE", True),
        file_max_download_bytes=_int("FILE_MAX_DOWNLOAD_BYTES", 25 * 1024 * 1024),
        file_max_text_chars=_int("FILE_MAX_TEXT_CHARS", 20_000),
        log_level=_str("LOG_LEVEL", "INFO").upper(),
    )
