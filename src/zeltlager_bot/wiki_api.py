"""Direkter Zugriff auf die MediaWiki-API (Miraheze).

Der MCP-Server deckt Suche und Seitenabruf ab; dieses Modul liefert
zusaetzlich das, was der MCP-Server nicht kann: das tatsaechliche
*Auslesen von Dateiinhalten* (PDF, DOCX, XLSX, TXT, ...), die im Wiki
hochgeladen sind. Ausserdem dient es als Fallback, falls der MCP-Server
nicht startet.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

from .config import Config
from .extract import extract_text

logger = logging.getLogger(__name__)

USER_AGENT = (
    "ZeltlagerWikiBot/1.0 (Pfarrjugend Zeltlager; https://github.com/carl-inski/sjbwikichat)"
)


@dataclass
class FileInfo:
    title: str
    url: str
    descriptionurl: str
    mime: str
    size: int
    page_count: Optional[int] = None


class WikiClient:
    """Schlanker async-Client fuer die MediaWiki action-API."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(60.0, connect=15.0),
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        )
        self._login_lock = asyncio.Lock()
        self._logged_in = False

    # -- Lebenszyklus ------------------------------------------------------
    async def aclose(self) -> None:
        await self._client.aclose()

    async def ensure_login(self) -> None:
        """Meldet sich mit Bot-Passwort an (nur noetig fuer private Wikis)."""
        if self._logged_in or not self.config.wiki_login_available:
            return
        async with self._login_lock:
            if self._logged_in:
                return
            api = self.config.wiki_api_url
            r = await self._client.get(
                api,
                params={
                    "action": "query",
                    "meta": "tokens",
                    "type": "login",
                    "format": "json",
                },
            )
            r.raise_for_status()
            token = r.json()["query"]["tokens"]["logintoken"]
            r = await self._client.post(
                api,
                data={
                    "action": "login",
                    "lgname": self.config.wiki_username,
                    "lgpassword": self.config.wiki_bot_password,
                    "lgtoken": token,
                    "format": "json",
                },
            )
            r.raise_for_status()
            result = r.json().get("login", {}).get("result")
            if result != "Success":
                raise RuntimeError(f"Wiki-Login fehlgeschlagen: {result}")
            self._logged_in = True
            logger.info("Am Wiki als %s angemeldet.", self.config.wiki_username)

    # -- Hilfsfunktionen ---------------------------------------------------
    async def _api(self, **params: Any) -> Dict[str, Any]:
        await self.ensure_login()
        params.setdefault("format", "json")
        params.setdefault("formatversion", "2")
        r = await self._client.get(self.config.wiki_api_url, params=params)
        r.raise_for_status()
        data = r.json()
        if "error" in data:
            raise RuntimeError(f"MediaWiki-Fehler: {data['error'].get('info', data['error'])}")
        return data

    def page_url(self, title: str) -> str:
        return self.config.wiki_article_base + quote(title.replace(" ", "_"), safe="/:()!,'&%")

    # -- Suche -------------------------------------------------------------
    async def search(
        self, query: str, limit: int = 8, namespaces: str = "0"
    ) -> List[Dict[str, Any]]:
        data = await self._api(
            action="query",
            list="search",
            srsearch=query,
            srlimit=max(1, min(limit, 25)),
            srnamespace=namespaces,
            srprop="snippet|wordcount|timestamp",
        )
        results = []
        for hit in data.get("query", {}).get("search", []):
            snippet = (
                hit.get("snippet", "")
                .replace('<span class="searchmatch">', "")
                .replace("</span>", "")
            )
            results.append(
                {
                    "title": hit["title"],
                    "snippet": snippet,
                    "url": self.page_url(hit["title"]),
                    "last_modified": hit.get("timestamp"),
                }
            )
        return results

    async def all_pages(self, limit: int = 200, namespace: int = 0) -> List[str]:
        data = await self._api(
            action="query",
            list="allpages",
            apnamespace=namespace,
            aplimit=max(1, min(limit, 500)),
        )
        return [p["title"] for p in data.get("query", {}).get("allpages", [])]

    # -- Seiten ------------------------------------------------------------
    async def get_page(self, title: str) -> Dict[str, Any]:
        """Liefert den Klartext einer Wiki-Seite (folgt Weiterleitungen)."""
        data = await self._api(
            action="query",
            prop="extracts|info",
            explaintext=1,
            exsectionformat="plain",
            redirects=1,
            inprop="url",
            titles=title,
        )
        pages = data.get("query", {}).get("pages", [])
        if not pages:
            return {"found": False, "title": title}
        page = pages[0]
        if page.get("missing"):
            return {"found": False, "title": title}
        text = page.get("extract") or ""
        if not text.strip():
            # Fallback: Rohes Wikitext (z.B. bei Seiten ohne TextExtracts-Extract)
            raw = await self._api(
                action="query",
                prop="revisions",
                rvprop="content",
                rvslots="main",
                redirects=1,
                titles=title,
            )
            rpages = raw.get("query", {}).get("pages", [])
            if rpages and rpages[0].get("revisions"):
                text = rpages[0]["revisions"][0]["slots"]["main"].get("content", "")
        return {
            "found": True,
            "title": page["title"],
            "url": page.get("fullurl") or self.page_url(page["title"]),
            "content": text,
        }

    async def page_images(self, title: str) -> List[str]:
        """Alle auf einer Seite eingebundenen/verlinkten Dateien."""
        data = await self._api(
            action="query", prop="images", imlimit=100, redirects=1, titles=title
        )
        pages = data.get("query", {}).get("pages", [])
        if not pages:
            return []
        return [img["title"] for img in pages[0].get("images", [])]

    # -- Dateien -----------------------------------------------------------
    @staticmethod
    def _normalize_file_title(name: str) -> str:
        name = name.strip().replace("_", " ")
        low = name.lower()
        for prefix in ("file:", "datei:", "image:", "bild:"):
            if low.startswith(prefix):
                name = name[len(prefix) :].strip()
                break
        return f"File:{name}"

    async def list_files(self, query: str = "", limit: int = 20) -> List[Dict[str, Any]]:
        """Dateien im Wiki suchen (Volltext im Datei-Namensraum bzw. alle Dateien)."""
        if query.strip():
            data = await self._api(
                action="query",
                list="search",
                srsearch=query,
                srnamespace=6,
                srlimit=max(1, min(limit, 50)),
                srprop="snippet",
            )
            hits = data.get("query", {}).get("search", [])
            return [
                {
                    "title": h["title"],
                    "url": self.page_url(h["title"]),
                    "snippet": (
                        h.get("snippet", "")
                        .replace('<span class="searchmatch">', "")
                        .replace("</span>", "")
                    ),
                }
                for h in hits
            ]

        data = await self._api(
            action="query",
            list="allimages",
            ailimit=max(1, min(limit, 100)),
            aisort="name",
            aiprop="url|mime|size",
        )
        return [
            {
                "title": f"File:{img['name']}" if not img.get("title") else img["title"],
                "url": self.page_url(img.get("title") or f"File:{img['name']}"),
                "file_url": img.get("url"),
                "mime": img.get("mime"),
                "size": img.get("size"),
            }
            for img in data.get("query", {}).get("allimages", [])
        ]

    async def file_info(self, filename: str) -> Optional[FileInfo]:
        title = self._normalize_file_title(filename)
        data = await self._api(
            action="query",
            prop="imageinfo",
            iiprop="url|size|mime",
            redirects=1,
            titles=title,
        )
        pages = data.get("query", {}).get("pages", [])
        if not pages or pages[0].get("missing") or not pages[0].get("imageinfo"):
            # Zweiter Versuch: unscharfe Suche nach dem Dateinamen
            candidates = await self.list_files(filename.replace("File:", ""), limit=1)
            if not candidates:
                return None
            return await self.file_info(candidates[0]["title"])
        page = pages[0]
        info = page["imageinfo"][0]
        return FileInfo(
            title=page["title"],
            url=info["url"],
            descriptionurl=info.get("descriptionurl") or self.page_url(page["title"]),
            mime=info.get("mime", ""),
            size=int(info.get("size") or 0),
        )

    async def read_file(self, filename: str, max_chars: Optional[int] = None) -> Dict[str, Any]:
        """Laedt eine im Wiki hochgeladene Datei und extrahiert deren Text."""
        max_chars = max_chars or self.config.file_max_text_chars
        info = await self.file_info(filename)
        if info is None:
            return {
                "found": False,
                "error": (
                    f"Datei '{filename}' wurde im Wiki nicht gefunden. "
                    "Tipp: zuerst mit wiki_dateien_suchen nach dem genauen Namen suchen."
                ),
            }

        if info.size and info.size > self.config.file_max_download_bytes:
            return {
                "found": True,
                "title": info.title,
                "url": info.descriptionurl,
                "error": (
                    f"Datei ist mit {info.size / 1_048_576:.1f} MB zu gross zum Auslesen "
                    "(Limit siehe FILE_MAX_DOWNLOAD_BYTES)."
                ),
            }

        await self.ensure_login()
        resp = await self._client.get(info.url)
        resp.raise_for_status()
        payload = resp.content

        text, note = extract_text(payload, info.mime, info.title)
        truncated = False
        if len(text) > max_chars:
            text = text[:max_chars]
            truncated = True

        return {
            "found": True,
            "title": info.title,
            "url": info.descriptionurl,
            "file_url": info.url,
            "mime": info.mime,
            "size_bytes": info.size,
            "content": text,
            "truncated": truncated,
            "note": note,
        }
