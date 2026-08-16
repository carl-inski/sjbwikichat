# Zeltlager-Wiki-Bot 🏕️

Telegram-Bot als KI-Auskunft für das Zeltlager der Pfarrjugend. Er beantwortet
Fragen der Betreuerinnen und Betreuer **ausschließlich** auf Basis des
Zeltlager-Wikis (Miraheze) – live abgefragt, inklusive der Inhalte
hochgeladener Dateien (PDF, Word, Excel …) – und hängt an jede Antwort
anklickbare Quellen-Links an.

## Wie es funktioniert

```
Telegram  ──►  python-telegram-bot (Polling)
                      │
                      ▼
              LangGraph-Agent  ──►  OpenRouter (Tool-Calling-Modell)
                      │
        ┌─────────────┴──────────────┐
        ▼                            ▼
  MediaWiki-MCP-Server          Datei-Tools (eingebaut)
  (Suche, Seiten, Kategorien,   Dateien suchen, herunterladen
   Versionen, Dateiinfos)       und Text extrahieren (PDF/DOCX/XLSX/CSV/…)
        └─────────────┬──────────────┘
                      ▼
        https://deinwiki.miraheze.org  (MediaWiki-API)
```

* **MCP:** Der Bot startet den offiziellen
  [MediaWiki-MCP-Server](https://github.com/ProfessionalWiki/MediaWiki-MCP-Server)
  per stdio und zieht sich dessen Tools (`search-page`, `get-page`, `get-file`,
  `get-category-members`, …) über `langchain-mcp-adapters` in den Agenten.
  Das Wiki ist dabei auf **readOnly** gestellt – schreibende Tools werden gar
  nicht erst angeboten.
* **Dateien lesen:** Der MCP-Server liefert Datei-*Metadaten*, aber keinen
  Text aus PDFs. Deshalb bringt der Bot eigene Tools mit, die eine Wiki-Datei
  herunterladen und ihren Inhalt extrahieren (PDF, DOCX, XLSX/XLSM, CSV/TSV,
  TXT/MD, HTML, RTF).
* **Quellen:** Der Bot merkt sich, welche Seiten und Dateien er tatsächlich
  gelesen hat, und ergänzt fehlende Quellenlinks automatisch – auch wenn das
  Modell sie mal vergisst.
* **Kein Halluzinieren:** Der System-Prompt verbietet Antworten ohne
  Wiki-Beleg; findet der Bot nichts, sagt er das klar.

## Voraussetzungen

| | |
|---|---|
| Python | ≥ 3.10 (getestet mit 3.11) |
| Node.js | ≥ 20 – nur für den MCP-Server (`npx`) |
| Telegram | Bot-Token vom [@BotFather](https://t.me/BotFather) |
| OpenRouter | API-Key von [openrouter.ai/keys](https://openrouter.ai/keys) |

## Installation

```bash
git clone https://github.com/carl-inski/sjbwikichat.git
cd sjbwikichat

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env               # jetzt .env ausfüllen
```

## Konfiguration (`.env`)

Mindestens diese drei Werte müssen gesetzt sein:

```dotenv
TELEGRAM_BOT_TOKEN=123456789:AA...      # vom @BotFather
OPENROUTER_API_KEY=sk-or-v1-...         # von openrouter.ai/keys
WIKI_SERVER=deinwiki.miraheze.org       # NUR der Host, ohne https:// !
```

Nützliche weitere Schalter (alle mit Kommentar in `.env.example`):

| Variable | Bedeutung |
|---|---|
| `OPENROUTER_MODEL` | Standard `anthropic/claude-sonnet-4.5`. Alternativen mit gutem Tool-Calling: `openai/gpt-4.1`, `google/gemini-2.5-pro`. |
| `TELEGRAM_ALLOWED_USER_IDS` / `TELEGRAM_ALLOWED_CHAT_IDS` | Zugriff auf bestimmte Personen bzw. die Betreuer-Gruppe beschränken. |
| `TELEGRAM_GROUP_REQUIRE_MENTION` | In Gruppen nur antworten, wenn der Bot mit `@name` erwähnt wird oder jemand auf ihn antwortet (Standard `true`). |
| `WIKI_USERNAME` / `WIKI_BOT_PASSWORD` | Nur nötig, wenn das Wiki **privat** ist. Anlegen unter `Spezial:BotPasswords`. |
| `MCP_ENABLED` | `false` schaltet MCP ab; der Bot nutzt dann seine eingebauten Wiki-Tools. |
| `MCP_FALLBACK_TO_NATIVE` | Wenn der MCP-Server nicht startet (z. B. kein Node.js), läuft der Bot trotzdem weiter. |
| `FILE_MAX_TEXT_CHARS` | Wie viel Text pro Datei ans Modell geht (Standard 20 000 Zeichen). |

Die `config.json` für den MCP-Server erzeugt der Bot beim Start selbst
(`mcp-wiki-config.json`, gitignored). Zugangsdaten stehen darin nur als
`${PLATZHALTER}` und werden vom MCP-Server aus der Umgebung gelesen.

## Selbsttest (empfohlen vor dem ersten Start)

```bash
python check.py
```

Prüft Konfiguration, Erreichbarkeit der Wiki-API, Dateizugriff inkl.
Textextraktion und den Start des MCP-Servers. Mit Frage als Argument wird
zusätzlich der Agent direkt getestet – ganz ohne Telegram:

```bash
python check.py "Wann ist Nachtruhe?"
```

## Starten

```bash
python bot.py
```

Der Bot läuft im Polling-Modus (kein Webserver, kein Port-Forwarding nötig) und
lässt sich mit `Strg+C` beenden.

## Benutzung in Telegram

* **Privatchat:** einfach fragen.
* **Gruppe:** `@deinbot Was steht auf der Packliste?` oder auf eine Antwort des
  Bots antworten. Damit der Bot in Gruppen alle Nachrichten sehen darf, im
  BotFather unter *Group Privacy* → *Turn off* wählen (oder es bei
  Erwähnungen belassen).
* `/neu` – Gesprächsverlauf zurücksetzen
* `/hilfe` – Kurzübersicht

Beispiel für eine Antwort:

> Nachtruhe ist für die Gruppen bis 12 Jahre um **22:00 Uhr**, für die Älteren
> um 23:00 Uhr. Die Betreuer machen bis 22:30 Uhr die Zeltrunde.
>
> Quellen:
> • [Lagerordnung](https://deinwiki.miraheze.org/wiki/Lagerordnung)
> • [Datei:Tagesablauf 2025.pdf](https://deinwiki.miraheze.org/wiki/Datei:Tagesablauf_2025.pdf)

## Projektstruktur

```
bot.py                     Startskript
check.py                   Selbsttest ohne Telegram
requirements.txt
.env.example               Vorlage für die Konfiguration
src/zeltlager_bot/
├── config.py              .env einlesen und validieren
├── prompts.py             System-Prompt (Verhalten, Quellenpflicht)
├── mcp_client.py          MCP-Server starten, config.json erzeugen, Tools laden
├── wiki_api.py            MediaWiki-API: Suche, Seiten, Dateien, Downloads
├── extract.py             Text aus PDF/DOCX/XLSX/CSV/HTML/RTF ziehen
├── tools.py               Wiki- und Datei-Tools für den Agenten
├── agent.py               LangGraph-Agent + Quellen-Erfassung
├── formatting.py          Markdown → Telegram-MarkdownV2, Nachrichten teilen
├── telegram_bot.py        Handler, Zugriffskontrolle, Versand
└── main.py                Polling-Setup
```

## Häufige Stolpersteine

| Symptom | Ursache / Lösung |
|---|---|
| `Konfigurationsfehler: Fehlende Konfiguration` | `.env` fehlt oder Werte sind leer. |
| `Befehl 'npx' nicht gefunden` | Node.js ≥ 20 installieren – oder `MCP_ENABLED=false` setzen, dann laufen die eingebauten Wiki-Tools. |
| Bot findet nichts | `WIKI_SERVER` prüfen (nur Host!) und mit `python check.py` testen; bei privaten Wikis Bot-Passwort hinterlegen. |
| „Kein Text extrahierbar" bei PDFs | Das PDF ist ein Scan ohne Texterkennung. Durchsuchbares PDF hochladen. |
| Bot antwortet in der Gruppe nicht | Erwähnung nutzen, Group Privacy im BotFather ausschalten oder `TELEGRAM_GROUP_REQUIRE_MENTION=false`. |
