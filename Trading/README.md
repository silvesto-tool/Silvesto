# Silvesto Tool — Erstinstallation

---

## ⚖️ Rechtlicher Hinweis / Legal Notice

**DE** — Diese App ist ein persönliches Werkzeug zur Information und Analyse und stellt
**keine Anlage-, Finanz-, Rechts- oder Steuerberatung** dar. Signale, Kennzahlen und Simulationen sind Rechenergebnisse
aus historischen Daten und keine Empfehlung zum Kauf oder Verkauf; frühere Wertentwicklung sagt nichts über die künftige aus.
Handlungen auf Basis der angezeigten Daten erfolgen auf eigene Verantwortung und eigenes Risiko.

Die App enthält **keine Marktdaten**. Kurse und Stammdaten kommen zur Laufzeit aus einer Quelle, die du selbst einrichtest:
Financial Modeling Prep (FMP) oder EODHD mit eigenem API-Schlüssel oder eigene CSV-Dateien.
Jeder Nutzer ist **selbst verantwortlich** für die Einhaltung der Nutzungsbedingungen dieser Anbieter, insbesondere der
[FMP Terms of Service](https://site.financialmodelingprep.com/terms-of-service) und der
[EODHD Terms & Conditions](https://eodhd.com/financial-apis/terms-conditions).
Je nach Einstellung nutzt die App weitere Dienste (z. B. FRED, EZB, OECD, BIS, Eurostat, CFTC, Pushover), für die jeweils eigene Bedingungen gelten.
**Vollständige Linkliste: [THIRD_PARTY_TERMS.md](THIRD_PARTY_TERMS.md)** – in der App unter Hilfe (❓) → ⚖️ Rechtliches.

**EN** — This app is a personal tool for information and analysis and does
**not constitute investment, financial, legal or tax advice**. Signals, metrics and simulations are calculations based on
historical data, not a recommendation to buy or sell; past performance is no guide to future results.
Any action taken on the basis of the information displayed is at your own responsibility and risk.

The app contains **no market data**. Prices and master data come at runtime from a source you set up yourself:
Financial Modeling Prep (FMP) or EODHD with your own API key, or your own CSV files.
Each user is **solely responsible** for complying with the terms of those providers, in particular the
[FMP Terms of Service](https://site.financialmodelingprep.com/terms-of-service) and the
[EODHD Terms & Conditions](https://eodhd.com/financial-apis/terms-conditions).
Depending on your settings the app uses further services (e.g. FRED, ECB, OECD, BIS, Eurostat, CFTC, Pushover), each with its own terms.
**Full list of links: [THIRD_PARTY_TERMS.md](THIRD_PARTY_TERMS.md)** – in the app under Help (❓) → ⚖️ Legal.

> **Lizenz / Licence:** [GNU AGPL v3.0](../LICENSE), ohne jede Gewährleistung / without any warranty.

---

Diese Anleitung erklärt Schritt für Schritt, wie du das Silvesto Tool auf einem neuen PC installierst und startest.

- [Windows-Installation](#windows-installation)
- [Linux-Installation](#linux-installation)
- [Debian unter WSL (mit uv)](#debian-unter-wsl-mit-uv)
- [Daten laden](#daten-laden)
- [Neuer Rechner ohne Zugriff auf die bisherige Installation](#neuer-rechner-ohne-zugriff-auf-die-bisherige-installation)

---

---

## Windows-Installation

## Was du brauchst

- Windows 10 oder 11
- Internetverbindung
- Eine Datenquelle: kostenloses Konto bei [Financial Modeling Prep](https://site.financialmodelingprep.com/register) oder eigene CSV-Dateien (siehe [Daten laden](#daten-laden))
- Ca. 30 Minuten Zeit

---

## Schritt 1 — Python installieren

1. Öffne deinen Browser und gehe auf:
   **https://www.python.org/downloads/**

2. Klicke auf den großen gelben Button **„Download Python 3.11.x"**

3. Starte die heruntergeladene Datei (`python-3.11.x-amd64.exe`)

4. **WICHTIG:** Aktiviere ganz unten das Häkchen **„Add python.exe to PATH"**  
   *(ohne dieses Häkchen funktioniert die Installation nicht!)*

5. Klicke auf **„Install Now"** und warte bis die Installation abgeschlossen ist

6. Klicke auf **„Close"**

---

## Schritt 2 — Code herunterladen

1. Öffne deinen Browser und gehe auf:
   **https://github.com/silvesto-tool/Silvesto**

2. Klicke auf den grünen Button **„Code"**

3. Klicke auf **„Download ZIP"**

4. Entpacke die ZIP-Datei an einen Ort deiner Wahl, z.B. `C:\Trading`

5. Öffne den entpackten Ordner — du siehst darin einen Unterordner **„Trading"**  
   Wechsle in diesen Unterordner (dort liegt die Datei `asset_analyzer.py`)

---

## Schritt 3 — Installation ausführen

1. Halte die **Shift-Taste** gedrückt und klicke mit der **rechten Maustaste** in den Ordner (auf eine leere Stelle)

2. Wähle **„PowerShell-Fenster hier öffnen"**  
   *(oder: „In Terminal öffnen")*

3. Gib folgenden Befehl ein und drücke Enter:

   ```
   Set-ExecutionPolicy -ExecutionPolicy Bypass -Scope Process
   ```

4. Gib dann folgenden Befehl ein und drücke Enter:

   ```
   .\install.ps1 -Seed
   ```

   `-Seed` legt dabei gleich die Liste der auswählbaren Wertpapiere an (DAX-Familie, S&P 500, NASDAQ-100, Dow u. a.), noch ohne Kurse.

5. Das Skript startet jetzt und arbeitet automatisch. Du siehst laufende Meldungen in blauer, grüner und grauer Schrift.  
   **Bitte warte, das kann einige Minuten dauern.**

---

## Schritt 4 — Admin-Benutzer anlegen

Das Skript fragt dich nach einem Benutzernamen und Passwort für die App:

```
Admin-Benutzername (Standard: admin):
```
→ Drücke einfach Enter um „admin" zu übernehmen, oder tippe einen eigenen Namen

```
E-Mail-Adresse (Standard: admin@localhost):
```
→ Drücke Enter oder gib deine E-Mail-Adresse ein

```
Passwort:
Passwort bestätigen:
```
→ Tippe ein Passwort (mindestens 8 Zeichen), das Passwort wird **nicht angezeigt** — das ist normal

Am Ende siehst du:

```
===========================================
 Installation abgeschlossen!
===========================================
```

---

## Schritt 5 — App starten

Doppelklicke auf die Datei **`start.bat`** im Trading-Ordner.

Ein schwarzes Fenster öffnet sich kurz, danach startet automatisch dein Browser mit dem Silvesto Tool.

> Falls der Browser nicht automatisch öffnet: Gib manuell `http://localhost:8080` in die Adressleiste ein.

---

## Schritt 6 — Daten laden

Öffne **Admin → API Credentials** und lege deinen Datenzugang an, danach lädst du deine Titel: siehe [Daten laden](#daten-laden).

> ⚠️ **Ohne diesen Schritt zeigt die App keine Kurse an.**

---

## App beenden

Schließe das schwarze PowerShell/Terminal-Fenster, das beim Start geöffnet wurde.

---

## Übersicht der Installationsschritte

| Schritt | Befehl | Dauer |
|---|---|---|
| Umgebung, Login, Wertpapierliste | `.\install.ps1 -Seed` | ~10 Min |
| App starten | `start.bat` | sofort |
| Eigene Titel laden | siehe [Daten laden](#daten-laden) | wenige Minuten |

---

## Häufige Probleme

### „python wird nicht erkannt" oder „py wird nicht erkannt"
Python wurde ohne PATH-Eintrag installiert. Lösung:
1. Python deinstallieren (Windows-Einstellungen → Apps)
2. Schritt 1 wiederholen — diesmal **unbedingt** das Häkchen „Add python.exe to PATH" setzen

### „running scripts is disabled on this system"
Du hast Schritt 3.3 übersprungen. Führe zuerst diesen Befehl aus:
```
Set-ExecutionPolicy -ExecutionPolicy Bypass -Scope Process
```
Danach nochmal `.\install.ps1 -Seed`

### Die App öffnet sich, aber ich komme nicht rein
Du hast Benutzername und Passwort aus Schritt 4 verwendet? Groß-/Kleinschreibung beachten.

### „Port already in use" oder die App startet nicht
Ein anderes Programm blockiert Port 8080. Starte den PC neu und versuche es erneut.

---

## Ab dem nächsten Mal

Für jeden weiteren Start reicht ein Doppelklick auf **`start.bat`**.  
Die Installation (Schritte 1–4) muss nur einmal gemacht werden.

---

## Linux-Installation

### Was du brauchst

- Ubuntu 20.04+ / Debian 11+ / Fedora 36+ oder eine vergleichbare Distribution
- Internetverbindung
- Eine Datenquelle: kostenloses Konto bei [Financial Modeling Prep](https://site.financialmodelingprep.com/register) oder eigene CSV-Dateien (siehe [Daten laden](#daten-laden))
- Ca. 30 Minuten Zeit

---

### Schritt 1 — Python installieren

**Ubuntu / Debian:**

```bash
sudo apt update && sudo apt install -y python3.11 python3.11-venv python3-pip git
```

> „Unable to locate package python3.11“, z. B. unter **Debian 13** oder in einem Debian unter **WSL**: weiter mit [Debian unter WSL (mit uv)](#debian-unter-wsl-mit-uv).

**Fedora / RHEL:**

```bash
sudo dnf install -y python3.11 git
```

Prüfen, ob die Installation geklappt hat:

```bash
python3.11 --version
```

Es sollte `Python 3.11.x` erscheinen. Python 3.10, 3.12 und 3.13 funktionieren ebenfalls.

---

### Schritt 2 — Code herunterladen

```bash
git clone https://github.com/silvesto-tool/Silvesto
cd Silvesto/Trading
```

Alternativ: ZIP von GitHub herunterladen und entpacken, dann in den `Trading`-Unterordner wechseln (dort liegt `asset_analyzer.py`).

---

### Schritt 3 — Installation ausführen

Mach das Script erst ausführbar, dann starte es:

```bash
chmod +x install.sh
./install.sh --seed
```

Das Script läuft automatisch durch und gibt laufende Meldungen aus. `--seed` legt dabei gleich die Liste der auswählbaren Wertpapiere an, noch ohne Kurse.  
**Bitte warte, das kann einige Minuten dauern.**

---

### Schritt 4 — Admin-Benutzer anlegen

Das Script fragt dich nach einem Benutzernamen und Passwort:

```
Admin-Benutzername (Standard: admin):
```
→ Enter drücken um „admin" zu übernehmen, oder einen eigenen Namen eingeben

```
E-Mail-Adresse (Standard: admin@localhost):
```
→ Enter drücken oder eigene E-Mail eingeben

```
Passwort:
Passwort bestätigen:
```
→ Passwort eingeben (mindestens 8 Zeichen) — die Eingabe wird **nicht angezeigt**, das ist normal

Am Ende erscheint:

```
===========================================
 Installation abgeschlossen!
===========================================
```

---

### Schritt 5 — App starten

```bash
.venv/bin/streamlit run asset_analyzer.py
```

Die App öffnet sich automatisch im Browser unter `http://localhost:8080`.

> Falls der Browser nicht öffnet: Adresse manuell in die Adressleiste eingeben.

---

### Schritt 6 — Daten laden

Öffne **Admin → API Credentials** und lege deinen Datenzugang an, danach lädst du deine Titel: siehe [Daten laden](#daten-laden).

> ⚠️ **Ohne diesen Schritt zeigt die App keine Kurse an.**

---

### App beenden

`Strg + C` im Terminal-Fenster drücken.

---

### Übersicht der Installationsschritte (Linux)

| Schritt | Befehl | Dauer |
|---|---|---|
| Umgebung, Login, Wertpapierliste | `./install.sh --seed` | ~10 Min |
| App starten | `.venv/bin/streamlit run asset_analyzer.py` | sofort |
| Eigene Titel laden | siehe [Daten laden](#daten-laden) | wenige Minuten |

---

### Häufige Probleme (Linux)

#### „python3.11: command not found"

Python ist nicht installiert oder heißt anders auf dem System:

```bash
# Welche Python-Version ist verfügbar?
python3 --version

# Falls 3.10 oder neuer: direkt nutzen
python3 -m venv .venv
```

Das `install.sh` findet automatisch die neueste verfügbare Version (3.10–3.13).

#### TA-Lib lässt sich nicht installieren

Normalerweise lädt `pip` ein fertiges Paket. Nur wenn es für dein System keines gibt, braucht TA-Lib die C-Bibliothek (nicht jede Distribution bietet sie an, Debian 13 zum Beispiel nicht):

```bash
# Ubuntu/Debian:
sudo apt install libta-lib-dev

# Fedora/RHEL:
sudo dnf install ta-lib-devel
```

Danach `./install.sh` erneut ausführen. Die App läuft auch ohne TA-Lib; einige Indikatoren sind dann nicht verfügbar.

#### „Port already in use"

Ein anderer Streamlit-Prozess läuft noch. Beenden und neu starten:

```bash
pkill -f streamlit
.venv/bin/streamlit run asset_analyzer.py
```

Oder einen anderen Port verwenden:

```bash
.venv/bin/streamlit run asset_analyzer.py --server.port 8081
```

---

### Ab dem nächsten Mal (Linux)

```bash
cd Silvesto/Trading
.venv/bin/streamlit run asset_analyzer.py
```

Die Installation muss nur einmal gemacht werden.

---

### Debian unter WSL (mit uv)

Für Windows-Rechner, auf denen die App in einem Debian unter WSL laufen soll. Debian 13 bringt kein Python 3.11 in den Paketquellen mit. Python und `pip` kommen deshalb von [uv](https://docs.astral.sh/uv/), ganz ohne Eingriff ins System. Der Weg funktioniert genauso auf einem normalen Debian 13.

**1. Debian einrichten** – in der PowerShell unter Windows, danach Benutzername und Passwort für Debian vergeben. Ist WSL neu, verlangt Windows einen Neustart.

```powershell
wsl --install -d Debian
```

Alle weiteren Befehle laufen im Debian-Fenster.

**2. Werkzeuge und uv installieren**

```bash
sudo apt update && sudo apt install -y git curl ca-certificates
curl -LsSf https://astral.sh/uv/install.sh | sh
source "$HOME/.local/bin/env"
uv --version
```

**3. Code herunterladen**

```bash
cd ~
git clone https://github.com/silvesto-tool/Silvesto
cd Silvesto/Trading
```

> Den Ordner im Linux-Bereich lassen (`~`), nicht unter `/mnt/c/…`. Dort sind Zugriffe auf die Datenbanken deutlich langsamer.

**4. Umgebung mit Python 3.11 und pip anlegen**

```bash
uv python install 3.11
uv venv --python 3.11 --seed .venv
.venv/bin/python -m pip --version
```

`--seed` legt `pip` in die Umgebung, der Installer braucht es. Die letzte Zeile muss `python 3.11` nennen.

**5. Installation ausführen** – der Installer erkennt die fertige Umgebung, lädt die Pakete und fragt nach dem Admin-Benutzer (siehe [Schritt 4](#schritt-4--admin-benutzer-anlegen)).

```bash
bash install.sh --seed
```

**6. App starten**

```bash
.venv/bin/streamlit run asset_analyzer.py
```

Im Browser unter Windows `http://localhost:8080` öffnen; von selbst geht er unter WSL meist nicht auf. Anderer Port: `--server.port 8082` anhängen.

**7. Daten laden** – siehe [Daten laden](#daten-laden). Solange keine Titel geladen sind, zeigen die Seiten einen Hinweis mit den nötigen Befehlen.

**Später**

| Was | Befehl (in `~/Silvesto/Trading`) |
|---|---|
| App starten | `.venv/bin/streamlit run asset_analyzer.py` |
| Scheduler für die tägliche Aktualisierung, zweites Debian-Fenster | `.venv/bin/python schedserver.py` |
| Programm aktualisieren (App und Scheduler vorher beenden) | `git pull` und danach `.venv/bin/python -m pip install -r requirements.txt` |

- Beide Fenster offen lassen: Windows beendet ein Debian ohne offenes Fenster nach kurzer Zeit.
- `git pull` meldet geänderte Dateien bei `install.sh`: Das kommt von `chmod +x`. Mit `git restore install.sh` zurücksetzen und erneut aktualisieren.
- `uv: command not found`: neues Debian-Fenster öffnen oder `source "$HOME/.local/bin/env"` ausführen.
- `No module named pip`: Umgebung mit `uv venv --python 3.11 --seed --clear .venv` neu anlegen, dann `bash install.sh` erneut starten.
- `ensurepip is not available` (Ubuntu/Debian mit System-Python): `sudo apt install python3.X-venv` (X = eigene Python-Version, `python3 --version`), eine halb angelegte `.venv` mit `rm -rf .venv` entfernen, dann `bash install.sh` erneut starten. `install.sh` nennt den passenden Paketnamen selbst.

---

## Daten laden

Die App lädt nichts, bevor du eine Quelle eingerichtet hast. Sie ist für kleine Depots ausgelegt: Lade nur die Titel, die du wirklich beobachtest. Befehle unten für Windows; unter Linux statt `.venv\Scripts\python.exe` einfach `.venv/bin/python` schreiben. Ausführen im Ordner `Trading`.

### Weg A — Financial Modeling Prep (FMP)

1. Kostenloses Konto auf [financialmodelingprep.com](https://site.financialmodelingprep.com/register) anlegen und den API-Schlüssel kopieren.
2. In der App unter **Admin → API Credentials** einen Eintrag mit dem Namen `fmp` anlegen, Schlüssel ins Feld „User / API Key“.
3. In den Einstellungen bei **Datenprovider** auf **🔌 Verbindung testen** klicken.
4. Eigene Titel laden, z. B.:

   ```
   .venv\Scripts\python.exe get_asset_data.py /tickers:AAPL,MSFT,KO 1d:max 1mo:max
   .venv\Scripts\python.exe get_asset_info.py /tickers:AAPL,MSFT,KO
   ```

   Der erste Befehl holt die Kurse, der zweite Name, Sektor und Fundamentaldaten. Erst danach erscheint die Firma in der Auswahl.

5. Optional Signale und Kennzahlen für diese Titel berechnen (Screener, Buy/Sell-Formeln):

   ```
   .venv\Scripts\python.exe asset_perf2.py init /tickers:AAPL,MSFT,KO
   ```

**Was der kostenlose Tarif kann** (Stand Dezember 2026): 250 Abrufe am Tag, Tageskurse und Stammdaten für US-Aktien, Indizes und Devisen. Ein Titel braucht beim ersten Laden rund 13 Abrufe, die tägliche Aktualisierung der Kurse einen. Das reicht für etwa 20 Titel. **Nicht enthalten** sind Aktien außerhalb der USA (z. B. `SAP.DE`), Minuten- und Stundenkurse sowie Nachrichten; dafür braucht es einen bezahlten Tarif oder Weg B.

> Die Befehle `-InitInfo` und `-Init` des Installers laden alle rund 890 Titel der Liste. Das ist nur mit einem bezahlten Tarif sinnvoll.

### Weg B — eigene CSV-Dateien

Für Titel ohne Datenabo, z. B. aus dem Export deines Depots oder eines Börsenportals. Beides lässt sich mischen: Ein Titel mit Datei kommt immer aus der Datei, alle anderen aus der ersten Quelle.

1. Im Ordner `database` einen Ordner `csv` anlegen, je Titel eine Datei, z. B. `SAP.DE.csv`:

   ```
   Date,Open,High,Low,Close,Volume
   2026-12-10,240.10,243.50,239.80,242.95,1834500
   2026-12-11,242.90,244.20,241.30,243.70,1512300
   ```

2. Optional `info.csv` im selben Ordner, damit der Titel einen Namen bekommt:

   ```
   ticker,longName,sector,currency
   SAP.DE,SAP SE,Technology,EUR
   ```

3. In den Einstellungen bei **Datenprovider** den Eintrag **CSV files** in die Reihenfolge aufnehmen.
4. Einlesen, nach jeder Änderung an den Dateien erneut:

   ```
   .venv\Scripts\python.exe get_asset_data.py /tickers:SAP.DE 1d:max 1mo:max
   .venv\Scripts\python.exe get_asset_info.py /tickers:SAP.DE
   ```

Für Herkunft und Nutzungsrechte der Daten in den Dateien bist du selbst verantwortlich. Aus CSV-Dateien kommen nur Kurse und die Angaben der `info.csv`, keine Fundamentaldaten.

### Täglich aktualisieren

Der Installer legt dafür einen Job an: `PRICES_DAILY` holt dienstags bis samstags um 8:00 Uhr die Tageskurse aller Titel, die du schon geladen hast – ein Abruf je Titel. Damit er läuft, muss der Scheduler gestartet sein:

```
.venv\Scripts\python.exe schedserver.py
```

Uhrzeit ändern oder Job abschalten: **Admin → Scheduler**. Von Hand geht es jederzeit mit:

```
.venv\Scripts\python.exe get_asset_data.py 1d:1mo /loaded
```

Alle Werkzeuge auf der Kommandozeile zeigt die Übersicht, `help` erklärt einen einzelnen Befehl, ohne etwas zu starten:

```
.venv\Scripts\python.exe silvesto.py
.venv\Scripts\python.exe silvesto.py help prices
```

Stundenkurse holt der Job nicht: Sie wären ein zweiter Abruf je Titel und sind im kostenlosen FMP-Tarif nicht enthalten. Monatskurse, Stammdaten und Signale aktualisierst du bei Bedarf mit den Befehlen oben.

---

## Neuer Rechner ohne Zugriff auf die bisherige Installation

Programm und Marktdaten lassen sich vollständig neu aufbauen: den Code liefert dieses öffentliche Repo, Kurse und Stammdaten lädst du neu aus deiner Datenquelle. Der Ablauf ist derselbe wie bei einer Erstinstallation. Beispiel Linux (Ubuntu/Debian):

```bash
sudo apt update && sudo apt install -y python3.11 python3.11-venv python3-pip git libta-lib-dev
git clone https://github.com/silvesto-tool/Silvesto
cd Silvesto/Trading
chmod +x install.sh && ./install.sh --seed   # Umgebung, Pakete, Admin-Login, Wertpapierliste
.venv/bin/streamlit run asset_analyzer.py
```

Debian 13 und Debian unter WSL: Python kommt dort von `uv`, siehe [Debian unter WSL (mit uv)](#debian-unter-wsl-mit-uv).

Danach wie unter [Daten laden](#daten-laden).

Unter Windows entsprechend `.\install.ps1 -Seed` und `start.bat` (siehe [Windows-Installation](#windows-installation)).

### Was dabei nicht wiederhergestellt wird

| Was | Folge / was zu tun ist |
|---|---|
| Benutzer (`config.yaml`) | Der Installer legt einen neuen Admin an; weitere Benutzer neu anlegen. |
| Einstellungen (`database/config.db`) | Es gelten die Vorgaben. Eigene Buy/Sell-Formeln, Overlays, Risikoprofil, Kandidaten-Filter usw. neu einrichten. |
| Zugänge (`credentials.json` + `secret.key`) | API-Schlüssel für Datenquelle und Pushover neu eingeben. |
| Eigene Transaktionen (`database/trades.db`) | Leer. Transaktionen aus Scalable lassen sich per CSV-Import unter „Eigene Transaktionen" neu einlesen. |
| Historien aus dem laufenden Betrieb | Fundamentaldaten-Historie, Qualitäts-Score-Historie und die Zeitstempel der Indexmitgliedschaften entstehen nur, während die Jobs laufen – sie beginnen am Installationstag neu. |
| Ältere Intraday-Kurse | Datenquellen liefern Minuten- und Stundenkerzen nur für einen kurzen Zeitraum zurück. Tages- und Monatskurse kommen mit `1d:max 1mo:max` so weit zurück, wie der Tarif reicht. |
| Backtest-Jahre (`asset_simulation_<JAHR>.db`) | Je Jahr neu berechnen, z. B. `.venv/bin/python asset_perf2.py init /year:2025 /worker:2`. |
| Ticker-Universum | `seed_db.py` legt die gepflegte Liste an (DAX, MDAX, SDAX, S&P 500, NASDAQ-100, Dow sowie Indizes, Futures, Währungen, Krypto und eine ETF-Auswahl). Zusätzlich importierte Märkte oder Gruppen erneut laden, z. B. `get_asset_data.py /group:ETP 1d:max` und danach `get_asset_info.py /group:ETP`. |

> **Ist der alte Rechner doch noch einmal erreichbar**, diese Dateien mitnehmen – sie ersparen fast die ganze Neueinrichtung: `config.yaml`, `database/config.db`, `database/secret.key` zusammen mit `database/credentials.json` (nur gemeinsam lesbar) und `database/trades.db`. Wer den ganzen Ordner `database/` kopiert, spart sich auch die stundenlangen Downloads. Datenbanken nur bei beendeter App und gestopptem Scheduler kopieren und die zugehörigen `-wal`/`-shm`-Dateien mitnehmen.

Ausführlicher: Hilfeseite „Installationsanleitung" in der App (Hilfe → CLI-Skripte) bzw. [HELP/installation.html](HELP/installation.html), Abschnitt 13.
