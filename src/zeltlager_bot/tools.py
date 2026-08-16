"""LangChain-Tools rund um das Zeltlager-Wiki.

Diese Tools ergaenzen den MediaWiki-MCP-Server um das Auslesen von
Dateiinhalten und dienen zugleich als Fallback, falls der MCP-Server nicht
verfuegbar ist.
"""

from __future__ import annotations

import json
import logging
from typing import List, Optional

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from .wiki_api import WikiClient

logger = logging.getLogger(__name__)


def _dump(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------
# Argument-Schemata
# --------------------------------------------------------------------------
class SearchArgs(BaseModel):
    query: str = Field(description="Suchbegriffe, z.B. 'Lagerordnung Nachtruhe'.")
    limit: int = Field(default=8, description="Maximale Trefferzahl (1-25).")


class PageArgs(BaseModel):
    title: str = Field(description="Exakter Titel der Wiki-Seite.")


class FileSearchArgs(BaseModel):
    query: str = Field(
        default="",
        description="Suchbegriff fuer Dateinamen/Dateibeschreibung. Leer = alle Dateien auflisten.",
    )
    limit: int = Field(default=20, description="Maximale Trefferzahl.")


class FileReadArgs(BaseModel):
    filename: str = Field(
        description=(
            "Name der hochgeladenen Datei, z.B. 'Datei:Packliste 2025.pdf' oder "
            "'Packliste 2025.pdf'."
        )
    )


class PageFilesArgs(BaseModel):
    title: str = Field(description="Titel der Wiki-Seite, deren Dateien gelistet werden sollen.")


# --------------------------------------------------------------------------
# Tool-Fabrik
# --------------------------------------------------------------------------
def build_wiki_tools(client: WikiClient, include_search_tools: bool = True) -> List[StructuredTool]:
    """Baut die Wiki-Tools.

    include_search_tools=False, wenn der MCP-Server bereits Such- und
    Seiten-Tools bereitstellt – dann bleiben nur die Datei-Tools uebrig.
    """

    async def wiki_suchen(query: str, limit: int = 8) -> str:
        results = await client.search(query, limit=limit)
        if not results:
            return _dump(
                {
                    "treffer": 0,
                    "hinweis": (
                        "Keine Treffer. Versuche andere/allgemeinere Begriffe oder suche "
                        "zusaetzlich mit wiki_dateien_suchen nach Dokumenten."
                    ),
                }
            )
        return _dump({"treffer": len(results), "ergebnisse": results})

    async def wiki_seite_lesen(title: str) -> str:
        page = await client.get_page(title)
        if not page.get("found"):
            return _dump(
                {
                    "gefunden": False,
                    "hinweis": f"Seite '{title}' existiert nicht. Bitte zuerst wiki_suchen nutzen.",
                }
            )
        return _dump(page)

    async def wiki_dateien_suchen(query: str = "", limit: int = 20) -> str:
        files = await client.list_files(query, limit=limit)
        if not files:
            return _dump({"treffer": 0, "hinweis": "Keine passenden Dateien im Wiki gefunden."})
        return _dump({"treffer": len(files), "dateien": files})

    async def wiki_datei_lesen(filename: str) -> str:
        result = await client.read_file(filename)
        return _dump(result)

    async def wiki_seite_dateien(title: str) -> str:
        files = await client.page_images(title)
        return _dump(
            {
                "seite": title,
                "dateien": files,
                "hinweis": "Mit wiki_datei_lesen den Inhalt einer dieser Dateien auslesen.",
            }
        )

    file_tools = [
        StructuredTool.from_function(
            coroutine=wiki_dateien_suchen,
            name="wiki_dateien_suchen",
            description=(
                "Sucht im Zeltlager-Wiki nach hochgeladenen DATEIEN (PDFs, Word, Excel, Bilder). "
                "Nutze dies, wenn die Antwort in einem Dokument stecken koennte (Packliste, "
                "Anmeldeformular, Speiseplan, Hygienekonzept ...). Ohne Suchbegriff werden "
                "Dateien aufgelistet."
            ),
            args_schema=FileSearchArgs,
        ),
        StructuredTool.from_function(
            coroutine=wiki_datei_lesen,
            name="wiki_datei_lesen",
            description=(
                "Liest den TEXTINHALT einer im Wiki hochgeladenen Datei aus (PDF, DOCX, XLSX, "
                "CSV, TXT, HTML, RTF) und gibt ihn samt Quell-URL zurueck. Immer verwenden, "
                "bevor du Aussagen ueber den Inhalt eines Dokuments triffst."
            ),
            args_schema=FileReadArgs,
        ),
        StructuredTool.from_function(
            coroutine=wiki_seite_dateien,
            name="wiki_seite_dateien",
            description=(
                "Listet alle Dateien auf, die auf einer bestimmten Wiki-Seite eingebunden oder "
                "verlinkt sind."
            ),
            args_schema=PageFilesArgs,
        ),
    ]

    if not include_search_tools:
        return file_tools

    search_tools = [
        StructuredTool.from_function(
            coroutine=wiki_suchen,
            name="wiki_suchen",
            description=(
                "Volltextsuche im Zeltlager-Wiki. Liefert Seitentitel, Textausschnitt und URL. "
                "Immer der erste Schritt, um herauszufinden, welche Seiten relevant sind."
            ),
            args_schema=SearchArgs,
        ),
        StructuredTool.from_function(
            coroutine=wiki_seite_lesen,
            name="wiki_seite_lesen",
            description=(
                "Liest den kompletten Text einer Wiki-Seite anhand ihres exakten Titels."
            ),
            args_schema=PageArgs,
        ),
    ]
    return search_tools + file_tools


def build_native_fallback_tools(client: WikiClient) -> List[StructuredTool]:
    """Alle Tools inkl. Suche – fuer den Betrieb ohne MCP-Server."""
    return build_wiki_tools(client, include_search_tools=True)
