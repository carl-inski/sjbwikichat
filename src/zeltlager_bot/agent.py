"""Der LangGraph-Agent: OpenRouter-LLM + MCP-Wiki-Tools + Datei-Tools."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.prebuilt import create_react_agent

from .config import Config
from .mcp_client import McpUnavailable, filter_readonly_tools, load_mcp_tools
from .prompts import build_system_prompt
from .tools import build_wiki_tools
from .wiki_api import WikiClient

logger = logging.getLogger(__name__)

# Tool-Namen, deren Aufruf bedeutet: "Diese Quelle wurde tatsaechlich gelesen".
READ_TOOL_HINTS = ("get-page", "get_page", "getpage", "seite_lesen", "datei_lesen", "get-file",
                   "get_file", "read", "lesen", "fetch")
# Schluessel, unter denen Tools den Titel einer Quelle transportieren.
TITLE_KEYS = (
    "title",
    "page",
    "pageTitle",
    "filename",
    "file",
    "name",
    "seite",
    "titel",
    "titles",
    "pages",
)


@dataclass
class Source:
    title: str
    url: str

    def as_markdown(self) -> str:
        return f"[{self.title}]({self.url})"


@dataclass
class AgentAnswer:
    text: str
    sources: List[Source] = field(default_factory=list)
    tool_calls: int = 0


class ZeltlagerAgent:
    """Kapselt Modell, Tools und Gespraechsverlauf pro Chat."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.wiki = WikiClient(config)
        self._agent = None
        self._tool_names: List[str] = []
        self.mcp_active = False

    # -- Aufbau ------------------------------------------------------------
    async def setup(self) -> None:
        tools: List[BaseTool] = []

        if self.config.mcp_enabled:
            try:
                mcp_tools = await load_mcp_tools(self.config)
                tools.extend(filter_readonly_tools(mcp_tools))
                self.mcp_active = True
            except McpUnavailable as exc:
                if not self.config.mcp_fallback_to_native:
                    raise
                logger.warning(
                    "MCP-Server nicht verfuegbar (%s) – nutze die eingebauten Wiki-Tools.", exc
                )
        else:
            logger.info("MCP ist per Konfiguration deaktiviert – nutze eingebaute Wiki-Tools.")

        # Datei-Tools kommen immer dazu (der MCP-Server kann keine Dateiinhalte
        # auslesen). Ohne aktives MCP zusaetzlich Such-/Seiten-Tools.
        tools.extend(build_wiki_tools(self.wiki, include_search_tools=not self.mcp_active))

        headers = {}
        if self.config.openrouter_app_url:
            headers["HTTP-Referer"] = self.config.openrouter_app_url
        if self.config.openrouter_app_name:
            headers["X-Title"] = self.config.openrouter_app_name

        llm = ChatOpenAI(
            model=self.config.openrouter_model,
            api_key=self.config.openrouter_api_key,
            base_url=self.config.openrouter_base_url,
            temperature=self.config.openrouter_temperature,
            timeout=120,
            max_retries=2,
            default_headers=headers or None,
        )

        self._agent = create_react_agent(
            llm,
            tools,
            prompt=build_system_prompt(self.config.wiki_article_base),
            checkpointer=MemorySaver(),
        )
        self._tool_names = [t.name for t in tools]
        logger.info("Agent bereit. Modell=%s Tools=%s", self.config.openrouter_model,
                    ", ".join(self._tool_names))

    async def aclose(self) -> None:
        await self.wiki.aclose()

    # -- Anfrage -----------------------------------------------------------
    async def ask(self, question: str, thread_id: str) -> AgentAnswer:
        if self._agent is None:
            raise RuntimeError("Agent wurde nicht initialisiert – setup() aufrufen.")

        result = await self._agent.ainvoke(
            {"messages": [HumanMessage(content=question)]},
            config={
                "configurable": {"thread_id": thread_id},
                "recursion_limit": 2 * self.config.agent_max_iterations + 1,
            },
        )
        messages = result["messages"]
        text = _last_text(messages)
        sources, calls = self._collect_sources(messages)
        return AgentAnswer(text=text, sources=sources, tool_calls=calls)

    def reset(self, thread_id: str) -> None:
        """Verlauf eines Chats verwerfen (der Checkpointer haelt ihn im RAM)."""
        checkpointer = getattr(self._agent, "checkpointer", None)
        storage = getattr(checkpointer, "storage", None)
        if isinstance(storage, dict):
            storage.pop(thread_id, None)

    # -- Quellen -----------------------------------------------------------
    def _collect_sources(self, messages: List[Any]) -> Tuple[List[Source], int]:
        """Ermittelt aus dem Nachrichtenverlauf, welche Quellen gelesen wurden."""
        pending: Dict[str, Tuple[str, Dict[str, Any]]] = {}
        calls = 0
        sources: List[Source] = []
        seen: set[str] = set()

        for message in messages:
            if isinstance(message, AIMessage):
                for call in message.tool_calls or []:
                    calls += 1
                    pending[call.get("id") or ""] = (call.get("name", ""), call.get("args") or {})
            elif isinstance(message, ToolMessage):
                name, args = pending.pop(message.tool_call_id or "", ("", {}))
                if not _is_read_tool(name):
                    continue
                title, url = _source_from_result(message.content, args)
                if not title:
                    continue
                # Nur URLs des eigenen Wikis uebernehmen – in Wikitext-Antworten
                # stehen sonst fremde Links, die faelschlich als Quelle gaelten.
                if not url.lower().startswith(self.config.wiki_base_url.lower()):
                    url = ""
                url = url or self._url_for(title)
                key = url.lower()
                if key in seen:
                    continue
                seen.add(key)
                sources.append(Source(title=title, url=url))

        return sources, calls

    def _url_for(self, title: str) -> str:
        return self.config.wiki_article_base + quote(title.replace(" ", "_"), safe="/:()!,'&%")


# --------------------------------------------------------------------------
# Hilfsfunktionen
# --------------------------------------------------------------------------
def _last_text(messages: List[Any]) -> str:
    for message in reversed(messages):
        if isinstance(message, AIMessage):
            content = message.content
            if isinstance(content, list):  # z.B. Anthropic-Content-Bloecke
                content = "".join(
                    part.get("text", "") for part in content if isinstance(part, dict)
                )
            if content and content.strip():
                return content.strip()
    return "Da ist leider keine Antwort herausgekommen. Probier die Frage bitte nochmal anders."


def _is_read_tool(name: str) -> bool:
    low = (name or "").lower()
    return any(hint in low for hint in READ_TOOL_HINTS)


def _source_from_result(content: Any, args: Dict[str, Any]) -> Tuple[str, str]:
    """Titel und URL aus einem Tool-Ergebnis (bevorzugt) oder den Argumenten."""
    title, url = "", ""

    if isinstance(content, list):
        content = " ".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    if isinstance(content, str) and content.strip():
        data: Any = None
        try:
            data = json.loads(content)
        except (ValueError, TypeError):
            data = None
        if isinstance(data, dict):
            if data.get("found") is False or data.get("gefunden") is False:
                return "", ""
            title = _first_str(data, TITLE_KEYS)
            url = str(data.get("url") or data.get("descriptionurl") or "")
        if not url:
            match = re.search(r"https?://[^\s\"'<>)\]]+", content)
            if match:
                url = match.group(0)

    if not title:
        title = _first_str(args, TITLE_KEYS)
    return title.strip(), url.strip()


def _first_str(data: Dict[str, Any], keys: Tuple[str, ...]) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, list):
            value = next((v for v in value if isinstance(v, str) and v.strip()), None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def ensure_sources_section(text: str, sources: List[Source]) -> str:
    """Haengt fehlende Quellen-Links an – Sicherheitsnetz zum System-Prompt."""
    if not sources:
        return text

    missing = [s for s in sources if s.url.lower() not in text.lower() and s.title not in text]
    has_section = re.search(r"(?im)^\s*\**quellen\**\s*:?\s*$", text) is not None

    if has_section and not missing:
        return text
    if has_section and missing:
        return text.rstrip() + "\n" + "\n".join(f"- {s.as_markdown()}" for s in missing)

    lines = "\n".join(f"- {s.as_markdown()}" for s in sources)
    return f"{text.rstrip()}\n\nQuellen:\n{lines}"
