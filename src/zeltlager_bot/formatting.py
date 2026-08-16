"""Umwandlung normaler Markdown-Antworten in Telegram-MarkdownV2.

Das LLM schreibt "normales" Markdown (**fett**, - Listen, [Text](URL)).
Telegram MarkdownV2 verlangt dagegen, dass eine ganze Reihe Zeichen escaped
wird – sonst lehnt die API die Nachricht ab. Diese Funktionen uebersetzen
sauber und schneiden zu lange Antworten in mehrere Nachrichten.
"""

from __future__ import annotations

import re
from typing import List

TELEGRAM_LIMIT = 4096
SAFE_CHUNK = 3800

_SPECIAL = r"_*[]()~`>#+-=|{}.!\\"
_ESCAPE_RE = re.compile(f"([{re.escape(_SPECIAL)}])")

_TOKEN_RE = re.compile(
    r"```[ \t]*(?P<lang>[\w+-]*)\n?(?P<code>.*?)```"  # Codeblock
    r"|`(?P<inline>[^`\n]+)`"  # Inline-Code
    # Link – die URL darf ausbalancierte Klammern enthalten (z.B. Datei:Plan_(2025).pdf)
    r"|\[(?P<ltext>[^\]\n]+)\]\((?P<lurl>(?:[^()\s]|\([^()\s]*\))+)\)"
    r"|\*\*(?P<bold>[^*\n]+)\*\*"  # **fett**
    r"|__(?P<bold2>[^_\n]+)__"  # __fett__
    r"|(?<![\w*])\*(?P<bold3>[^*\n]+)\*(?![\w*])"  # *fett* (Telegram-Stil)
    r"|(?<![\w_])_(?P<italic>[^_\n]+)_(?![\w_])",  # _kursiv_
    re.DOTALL,
)


def escape_md(text: str) -> str:
    """Escaped alle MarkdownV2-Sonderzeichen."""
    return _ESCAPE_RE.sub(r"\\\1", text)


def _escape_url(url: str) -> str:
    return url.replace("\\", "\\\\").replace(")", "\\)")


def _normalize_lines(text: str) -> str:
    out: List[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        # Ueberschriften (# ...) werden zu fettem Text
        heading = re.match(r"^#{1,6}\s+(.*)$", stripped)
        if heading:
            out.append(f"**{heading.group(1).strip()}**")
            continue
        # Horizontale Linien entfernen
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
            continue
        # Aufzaehlungszeichen vereinheitlichen
        bullet = re.match(r"^\s*[-*+]\s+(.*)$", line)
        if bullet:
            indent = len(line) - len(line.lstrip())
            out.append(" " * indent + "• " + bullet.group(1).strip())
            continue
        out.append(line)
    return "\n".join(out)


def to_telegram_markdown(text: str) -> str:
    """Wandelt normales Markdown in gueltiges Telegram-MarkdownV2 um."""
    text = _normalize_lines(text)
    parts: List[str] = []
    position = 0

    for match in _TOKEN_RE.finditer(text):
        parts.append(escape_md(text[position : match.start()]))
        position = match.end()

        if match.group("code") is not None:
            lang = match.group("lang") or ""
            code = match.group("code").replace("\\", "\\\\").replace("`", "\\`")
            parts.append(f"```{lang}\n{code}\n```")
        elif match.group("inline") is not None:
            inline = match.group("inline").replace("\\", "\\\\").replace("`", "\\`")
            parts.append(f"`{inline}`")
        elif match.group("ltext") is not None:
            parts.append(f"[{escape_md(match.group('ltext'))}]({_escape_url(match.group('lurl'))})")
        elif match.group("bold") is not None:
            parts.append(f"*{escape_md(match.group('bold'))}*")
        elif match.group("bold2") is not None:
            parts.append(f"*{escape_md(match.group('bold2'))}*")
        elif match.group("bold3") is not None:
            parts.append(f"*{escape_md(match.group('bold3'))}*")
        elif match.group("italic") is not None:
            parts.append(f"_{escape_md(match.group('italic'))}_")

    parts.append(escape_md(text[position:]))
    return "".join(parts)


def split_message(text: str, limit: int = SAFE_CHUNK) -> List[str]:
    """Teilt lange Texte an Absatz-/Zeilengrenzen in versandfertige Stuecke."""
    if len(text) <= limit:
        return [text]

    chunks: List[str] = []
    rest = text
    while len(rest) > limit:
        window = rest[:limit]
        cut = window.rfind("\n\n")
        if cut < limit // 2:
            cut = window.rfind("\n")
        if cut < limit // 2:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = limit
        chunks.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        chunks.append(rest)
    return chunks
