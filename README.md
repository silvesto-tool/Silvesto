# Silvesto Tool

Eine lokale, Streamlit-basierte App zur technischen Analyse von Aktien, ETFs und Krypto-Assets — mit Indikator-Bibliothek, Portfolio-Tracking, Sektor-Rotation und Pine-Script-Export.

> ⚖️ **Hinweis:** Dieses Projekt ist ein persönliches Werkzeug zur Information und Analyse und stellt **keine Anlageberatung** dar. Es enthält **keine eigenen Marktdaten**: Kurse und Stammdaten kommen zur Laufzeit aus einer Quelle, die du selbst einrichtest – [Financial Modeling Prep](https://financialmodelingprep.com) oder [EODHD](https://eodhd.com) mit eigenem API-Schlüssel oder eigene CSV-Dateien. Nutzung ohne Gewähr und auf eigenes Risiko.
>
> ⚠️ **Die Lizenz- und Nutzungsbedingungen der Datenanbieter muss jede Nutzerin und jeder Nutzer selbst lesen und einhalten.** Linkliste: [Trading/THIRD_PARTY_TERMS.md](Trading/THIRD_PARTY_TERMS.md)
>
> **Notice:** This project is a personal tool for information and analysis and does **not constitute financial advice**. It contains **no market data of its own**: prices and master data come at runtime from a source you set up yourself – Financial Modeling Prep or EODHD with your own API key, or your own CSV files. Use at your own risk, without any warranty.
>
> ⚠️ **Every user must read and comply with the licence and terms of use of the data providers themselves.** List of links: [Trading/THIRD_PARTY_TERMS.md](Trading/THIRD_PARTY_TERMS.md)

---

## Features

- **36 technische Indikatoren** (RSI, MACD, Bollinger Bands, Ichimoku, ADX, Heikin Ashi, Smart-Money-Concepts u. v. m.)
- **Portfolio-Tracking** mit Buy/Sell-Signalen und Performance-Simulation
- **Sektor-Rotation-Dashboard** (Relative Rotation Graphs, Treemap, Industry-Drill-down) für US-, EU- und Schwellenländer-Universen
- **Pine-Script-v5-Export** der Indikatoren für TradingView
- **Earnings-Kalender, Marktübersicht (Market Map), Asset-Vergleich**
- **Mehrsprachig** (Deutsch/Englisch)
- **Scheduler** für automatisierte Datenaktualisierung

## Datenquellen

| Quelle | Geeignet für | Voraussetzung |
|---|---|---|
| **Financial Modeling Prep (FMP)** – Standard | Kurse und Stammdaten. Der kostenlose Tarif reicht für ein kleines Depot mit US-Aktien (rund 20 Titel; 250 Abrufe/Tag, nur Tageskurse) | eigenes Konto mit API-Schlüssel |
| **EODHD** | Kurse vieler Börsen; für regelmäßige Abrufe ist ein bezahlter Tarif nötig | eigenes Konto mit API-Schlüssel |
| **CSV-Dateien** | beliebige Werte, z. B. deutsche Aktien oder Fonds ohne Datenabo (nur Kurse) | je Wert eine Datei `<TICKER>.csv` |

Umfang der Tarife: Stand Dezember 2026, maßgeblich sind die Angaben der Anbieter.

## Quick Start

```bash
git clone https://github.com/silvesto-tool/Silvesto
cd Silvesto/Trading
./install.sh --seed            # Windows: .\install.ps1 -Seed
.venv/bin/streamlit run asset_analyzer.py
```

Danach in der App den FMP-Schlüssel hinterlegen und die eigenen Titel laden. Schritt für Schritt für Windows und Linux: [Trading/README.md](Trading/README.md).

## Lizenz

Copyright (C) 2024–2026 The Silvesto Tool Authors

**GNU Affero General Public License v3.0** – Volltext in [LICENSE](LICENSE). Wer das Programm verändert und weitergibt oder anderen über ein Netzwerk bereitstellt, muss den geänderten Quellcode unter derselben Lizenz zugänglich machen. Die Software kommt **ohne jede Gewährleistung** (Abschnitte 15 und 16 der Lizenz).

Verwendete Bibliotheken: [Trading/LICENSE.md](Trading/LICENSE.md) · Quellen der Algorithmen: [Trading/ATTRIBUTION.md](Trading/ATTRIBUTION.md) · Sicherheitslücken melden: [SECURITY.md](SECURITY.md)
