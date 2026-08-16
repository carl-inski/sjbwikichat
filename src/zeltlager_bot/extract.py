"""Textextraktion aus heruntergeladenen Wiki-Dateien.

Unterstuetzt PDF, DOCX, XLSX/XLSM, CSV/TSV, TXT/Markdown, HTML und RTF.
Rueckgabe ist immer (text, hinweis) – bei nicht lesbaren Formaten ist der
Text leer und der Hinweis erklaert, warum.
"""

from __future__ import annotations

import csv
import io
import logging
from typing import Tuple

logger = logging.getLogger(__name__)

MAX_PDF_PAGES = 60
MAX_SHEET_ROWS = 500


def _decode(data: bytes) -> str:
    for encoding in ("utf-8", "utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _from_pdf(data: bytes) -> Tuple[str, str]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception:  # noqa: BLE001 - kaputte/geschuetzte PDFs sind kein Absturzgrund
            return "", "PDF ist passwortgeschuetzt und konnte nicht gelesen werden."

    pages = reader.pages[:MAX_PDF_PAGES]
    parts = []
    for index, page in enumerate(pages, start=1):
        try:
            content = page.extract_text() or ""
        except Exception as exc:  # noqa: BLE001
            logger.debug("Seite %s nicht lesbar: %s", index, exc)
            content = ""
        if content.strip():
            parts.append(f"--- Seite {index} ---\n{content.strip()}")

    note = ""
    if len(reader.pages) > MAX_PDF_PAGES:
        note = f"Nur die ersten {MAX_PDF_PAGES} von {len(reader.pages)} Seiten ausgelesen."
    if not parts:
        note = (
            "Aus diesem PDF liess sich kein Text extrahieren – vermutlich ein "
            "Scan/Bild-PDF ohne Texterkennung."
        )
    return "\n\n".join(parts), note


def _from_docx(data: bytes) -> Tuple[str, str]:
    import docx

    document = docx.Document(io.BytesIO(data))
    parts = [p.text.strip() for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts), ""


def _from_xlsx(data: bytes) -> Tuple[str, str]:
    import openpyxl

    workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts = []
    truncated = False
    for sheet in workbook.worksheets:
        parts.append(f"--- Tabellenblatt: {sheet.title} ---")
        for index, row in enumerate(sheet.iter_rows(values_only=True)):
            if index >= MAX_SHEET_ROWS:
                truncated = True
                break
            cells = ["" if c is None else str(c) for c in row]
            if any(cell.strip() for cell in cells):
                parts.append(" | ".join(cells))
    workbook.close()
    note = f"Pro Tabellenblatt nur die ersten {MAX_SHEET_ROWS} Zeilen." if truncated else ""
    return "\n".join(parts), note


def _from_csv(data: bytes) -> Tuple[str, str]:
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        return text, ""
    rows = list(csv.reader(io.StringIO(text), dialect))
    lines = [" | ".join(row) for row in rows[:MAX_SHEET_ROWS]]
    note = f"Nur die ersten {MAX_SHEET_ROWS} Zeilen." if len(rows) > MAX_SHEET_ROWS else ""
    return "\n".join(lines), note


def _from_html(data: bytes) -> Tuple[str, str]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(_decode(data), "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    return soup.get_text("\n", strip=True), ""


def _from_rtf(data: bytes) -> Tuple[str, str]:
    from striprtf.striprtf import rtf_to_text

    return rtf_to_text(_decode(data), errors="ignore"), ""


def extract_text(data: bytes, mime: str, title: str = "") -> Tuple[str, str]:
    """Extrahiert Text aus Dateibytes anhand von MIME-Typ bzw. Dateiendung."""
    mime = (mime or "").lower()
    name = (title or "").lower()

    def matches(*mimes: str, endings: Tuple[str, ...] = ()) -> bool:
        return any(m in mime for m in mimes) or name.endswith(endings)

    try:
        if matches("pdf", endings=(".pdf",)):
            return _from_pdf(data)
        if matches("wordprocessingml", endings=(".docx",)):
            return _from_docx(data)
        if matches("spreadsheetml", endings=(".xlsx", ".xlsm")):
            return _from_xlsx(data)
        if matches("csv", "tab-separated", endings=(".csv", ".tsv")):
            return _from_csv(data)
        if matches("html", "xhtml", endings=(".html", ".htm")):
            return _from_html(data)
        if matches("rtf", endings=(".rtf",)):
            return _from_rtf(data)
        if matches("text/", "json", "xml", endings=(".txt", ".md", ".json", ".xml", ".srt")):
            return _decode(data), ""
        if matches("image/"):
            return "", (
                "Das ist eine Bilddatei. Ihr Inhalt kann nicht als Text ausgelesen werden – "
                "nutze die Dateibeschreibungsseite im Wiki fuer Kontext."
            )
        if matches("application/msword", endings=(".doc",)):
            return "", "Altes .doc-Format wird nicht unterstuetzt (bitte als .docx oder PDF hochladen)."
    except Exception as exc:  # noqa: BLE001 - defekte Dateien duerfen den Bot nicht stoppen
        logger.warning("Textextraktion fuer %s fehlgeschlagen: %s", title, exc)
        return "", f"Datei konnte nicht ausgelesen werden ({exc.__class__.__name__}: {exc})."

    return "", f"Dateiformat '{mime or 'unbekannt'}' wird nicht zum Auslesen unterstuetzt."
