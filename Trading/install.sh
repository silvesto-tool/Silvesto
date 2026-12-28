#!/usr/bin/env bash
# Silvesto Tool Installer fuer Linux/macOS
#
# Verwendung:
#   ./install.sh                 # Umgebung + Config
#   ./install.sh --seed          # + Ticker-DB befuellen
#   ./install.sh --init-info     # + Ticker-DB + Metadaten aller Titel (bezahlter Datentarif)
#   ./install.sh --init          # Vollstaendige Initialisierung (Stunden!)
#
# Aequivalent zu install.ps1 unter Windows.

set -euo pipefail

# ---------------------------------------------------------------------------
# Farben / Hilfsfunktionen
# ---------------------------------------------------------------------------

CYAN='\033[0;36m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
RED='\033[0;31m'
GRAY='\033[0;37m'
WHITE='\033[1;37m'
NC='\033[0m'

step() { echo -e "\n${CYAN}==> $*${NC}"; }
ok()   { echo -e "${GREEN}    OK  $*${NC}"; }
info() { echo -e "${GRAY}    ... $*${NC}"; }
warn() { echo -e "${YELLOW}    WRN $*${NC}"; }
fail() { echo -e "${RED}    ERR $*${NC}"; }

# Rueckfrage vor dem (Neu-)Anlegen einer Datenbankdatei, die bereits existiert.
# Gibt 0 (fortfahren) zurueck wenn die Datei fehlt oder der Nutzer bestaetigt,
# 1 (ueberspringen) wenn die Datei existiert und der Nutzer ablehnt.
confirm_overwrite() {
    local desc="$1" path="$2"
    if [[ -e "$path" ]]; then
        warn "$desc existiert bereits: $path"
        read -rp "  Trotzdem neu anlegen/aktualisieren? (j/N): " REPLY
        if ! echo "$REPLY" | grep -qiE '^[jy]'; then
            info "Uebersprungen -- bestehende Datei bleibt unveraendert."
            return 1
        fi
    fi
    return 0
}

# ---------------------------------------------------------------------------
# Parameter parsen
# ---------------------------------------------------------------------------

DO_SEED=0
DO_INIT=0
DO_INIT_INFO=0

for arg in "$@"; do
    case "$arg" in
        --seed)      DO_SEED=1 ;;
        --init-info) DO_INIT_INFO=1; DO_SEED=1 ;;
        --init)      DO_INIT=1; DO_INIT_INFO=1; DO_SEED=1 ;;
        -h|--help)
            grep '^#' "$0" | head -12 | sed 's/^# \?//'
            exit 0
            ;;
        *)
            fail "Unbekannter Parameter: $arg"
            fail "Erlaubt: --seed | --init-info | --init"
            exit 1
            ;;
    esac
done

# ---------------------------------------------------------------------------
# Verzeichnis-Pruefung
# ---------------------------------------------------------------------------

if [[ ! -f "asset_analyzer.py" ]]; then
    fail "Bitte den Installer aus dem Trading-Verzeichnis heraus starten."
    fail "  cd <Pfad zum Trading-Ordner>  dann  bash install.sh"
    exit 1
fi

ROOT="$(pwd)"
echo -e "\n${WHITE}Silvesto Tool Installer${NC}"
echo -e "Arbeitsverzeichnis: $ROOT\n"

# Datenbank-Verzeichnis -- respektiert TradingDB-Env analog zu tools.get_path()
DB_DIR="${TradingDB:-$ROOT/database}"

# ---------------------------------------------------------------------------
# Phase 1A: Python 3.10+ finden
# ---------------------------------------------------------------------------

step "Phase 1A: Python 3.10+ suchen"

PYTHON=""

# Vorhandene .venv zuerst: mit "uv venv" angelegt braucht sie kein System-Python
# (Debian 13 unter WSL hat von Haus aus keins).
for candidate in "$ROOT/.venv/bin/python" python3.13 python3.12 python3.11 python3.10 python3 python; do
    if command -v "$candidate" &>/dev/null; then
        ver=$("$candidate" --version 2>&1 || true)
        if echo "$ver" | grep -qE 'Python 3\.(10|11|12|13)'; then
            PYTHON="$candidate"
            ok "$candidate gefunden: $ver"
            break
        fi
    fi
done

if [[ -z "$PYTHON" ]]; then
    fail "Python 3.10+ nicht gefunden."
    fail "Ubuntu/Debian:  sudo apt install python3.11 python3.11-venv"
    fail "Debian 13/WSL:  uv venv --python 3.11 --seed .venv   (siehe README, Abschnitt Debian unter WSL)"
    fail "Fedora/RHEL:    sudo dnf install python3.11"
    fail "Oder:           https://www.python.org/downloads/"
    exit 1
fi

# 64-bit pruefen
bits=$("$PYTHON" -c "import struct; print(struct.calcsize('P') * 8)" 2>/dev/null || echo "0")
if [[ "$bits" != "64" ]]; then
    fail "32-bit Python erkannt. Diese App benoetigt 64-bit Python."
    exit 1
fi
ok "64-bit Python bestaetigt"

# ---------------------------------------------------------------------------
# Phase 1B: Virtuelle Umgebung
# ---------------------------------------------------------------------------

step "Phase 1B: Virtuelle Umgebung"

VENV_PYTHON="$ROOT/.venv/bin/python"
VENV_PIP="$ROOT/.venv/bin/pip"

# Debian/Ubuntu liefern ensurepip nur im Paket python3.X-venv. Ohne es bricht
# "python -m venv" ab und hinterlaesst eine halbe .venv ohne pip.
PY_MINOR=$("$PYTHON" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")' 2>/dev/null || echo "3")
venv_hint() {
    fail "Ubuntu/Debian:  sudo apt install python${PY_MINOR}-venv"
    fail "                danach: bash install.sh"
    fail "Ohne sudo:      uv venv --python ${PY_MINOR} --seed .venv   (siehe README)"
}

if [[ -x "$VENV_PYTHON" ]]; then
    ok ".venv bereits vorhanden -- ueberspringe Erstellung"
else
    if ! "$PYTHON" -c 'import ensurepip' &>/dev/null; then
        fail "Python ${PY_MINOR} kann keine virtuelle Umgebung anlegen: das Modul ensurepip fehlt."
        venv_hint
        exit 1
    fi
    info "Erstelle .venv ..."
    if ! "$PYTHON" -m venv .venv || [[ ! -x "$VENV_PYTHON" ]]; then
        rm -rf .venv                     # halbe Umgebung nicht liegen lassen
        fail ".venv wurde nicht korrekt erstellt."
        venv_hint
        exit 1
    fi
    ok ".venv erstellt"
fi

# ---------------------------------------------------------------------------
# Phase 1C: Pakete installieren
# ---------------------------------------------------------------------------

step "Phase 1C: Pakete installieren (requirements.txt + NLTK-Daten)"

if ! "$VENV_PYTHON" -m pip --version &>/dev/null; then
    info "pip fehlt in der .venv (mit uv ohne --seed angelegt) -- wird ergaenzt ..."
    if ! "$VENV_PYTHON" -m ensurepip --upgrade &>/dev/null; then
        fail "pip laesst sich nicht ergaenzen."
        if grep -q '^uv' "$ROOT/.venv/pyvenv.cfg" 2>/dev/null; then
            fail "Bitte: uv venv --python ${PY_MINOR} --seed --clear .venv"
        else
            # meist eine halbe .venv aus einem frueheren Lauf ohne python3.X-venv
            fail "Die .venv ist unvollstaendig. Bitte entfernen und neu anlegen:"
            fail "  rm -rf .venv"
            venv_hint
        fi
        exit 1
    fi
fi

info "pip upgrade ..."
"$VENV_PYTHON" -m pip install --upgrade pip --quiet || warn "pip upgrade fehlgeschlagen -- fahre trotzdem fort."

# TA-Lib benoetigt auf Linux die C-Bibliothek (libta-lib).
# Wir versuchen erst das Binary-Wheel; falls das fehlschlaegt, geben wir
# einen hilfreichen Hinweis aus aber brechen NICHT ab.
info "TA-Lib vorab pruefen ..."
if ! "$VENV_PYTHON" -c "import talib" &>/dev/null 2>&1; then
    info "TA-Lib wird installiert (kann etwas dauern) ..."
    if ! "$VENV_PYTHON" -m pip install "TA-Lib>=0.6.0" --prefer-binary --quiet 2>/dev/null; then
        warn "TA-Lib-Binary-Wheel fehlgeschlagen."
        warn "Fuer einen manuellen Build vorab installieren:"
        warn "  Ubuntu/Debian: sudo apt install libta-lib-dev"
        warn "  Fedora/RHEL:   sudo dnf install ta-lib-devel"
        warn "Die App laeuft ohne TA-Lib; einige Indikatoren sind dann nicht verfuegbar."
    fi
fi

info "Alle anderen Pakete installieren ..."
if ! "$VENV_PYTHON" -m pip install -r requirements.txt --prefer-binary --quiet; then
    fail "pip install fehlgeschlagen."
    fail "Moegliche Ursachen:"
    fail "  1. Keine Internetverbindung"
    fail "  2. Fehlende System-Bibliotheken (z.B. libta-lib-dev, build-essential)"
    fail "  3. Python-Version nicht unterstuetzt (empfohlen: 3.11)"
    exit 1
fi
ok "Pakete installiert"

info "NLTK vader_lexicon herunterladen (Sentiment-Analyse) ..."
if ! "$VENV_PYTHON" -c \
    "import nltk, ssl; ssl._create_default_https_context = ssl._create_unverified_context; nltk.download('vader_lexicon', quiet=False)"; then
    warn "vader_lexicon konnte nicht heruntergeladen werden."
    warn "Die Sentiment-Analyse in der App wird deaktiviert."
else
    ok "vader_lexicon heruntergeladen"
fi

# ---------------------------------------------------------------------------
# Phase 1D: Verzeichnisse anlegen
# ---------------------------------------------------------------------------

step "Phase 1D: Verzeichnisse anlegen"

for dir in database logs; do
    if [[ ! -d "$dir" ]]; then
        mkdir -p "$dir"
        ok "$dir/ erstellt"
    else
        info "$dir/ bereits vorhanden"
    fi
done

# ---------------------------------------------------------------------------
# Phase 1E: Fernet-Schluessel fuer ksplib generieren
# ---------------------------------------------------------------------------

step "Phase 1E: Fernet-Schluessel generieren (database/secret.key)"

if [[ -f "database/secret.key" ]]; then
    info "secret.key bereits vorhanden -- ueberspringe"
else
    info "Generiere neuen Fernet-Schluessel ..."
    if "$VENV_PYTHON" -c "from tradinglib.ksplib import Ksp; Ksp()"; then
        ok "secret.key erstellt"
    else
        warn "secret.key konnte nicht erstellt werden."
        warn "API-Zugangsdaten (Groq, Gemini, Pushover) koennen noch nicht gespeichert werden."
        warn "Der Schluessel wird automatisch beim ersten App-Start nachgeneriert."
    fi
fi

# ---------------------------------------------------------------------------
# Phase 1F: Scheduler-Jobs seeden (Linux-Variante)
# ---------------------------------------------------------------------------
# Befuellt database/scheduler.db mit den Standard-Jobs, sofern die Tabelle noch
# leer ist (idempotent -- eine bestehende Job-Liste wird NIE ueberschrieben).
# Der Python-Pfad ergibt sich aus sys.executable (= diese .venv), die Skript-
# Pfade aus dem aktuellen Installationsverzeichnis -- keine hartcodierten Pfade.

step "Phase 1F: Scheduler-Jobs seeden (database/scheduler.db)"

if "$VENV_PYTHON" - <<'PYEOF'
import os, sys, sqlite3

ROOT = os.getcwd()
PY   = sys.executable                                    # = .venv-Python
DB   = os.path.join(ROOT, "database", "scheduler.db")
# Linux: Standby (nur diese Zeile unterscheidet sich von der Windows-Variante)
STANDBY = "systemctl suspend"
# Aufhol-Laeufe sind PowerShell-Skripte. Unter Linux braucht das pwsh (PowerShell
# Core); fehlt es, scheitert nur der manuelle Knopf mit klarer Meldung - die Jobs
# werden ohnehin nie automatisch eingeplant (frequency 'manual', enabled 0).
PWSH = "pwsh"

os.makedirs(os.path.dirname(DB), exist_ok=True)
conn = sqlite3.connect(DB)
c = conn.cursor()
c.execute("CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY, time TEXT, command TEXT, "
          "frequency TEXT, job_name TEXT, end_time TEXT, time_range TEXT, allowed_days TEXT, "
          "enabled INTEGER DEFAULT 1, last_run TEXT)")
c.execute("CREATE TABLE IF NOT EXISTS processes (id INTEGER PRIMARY KEY, task_id INTEGER, "
          "pid INTEGER, job_name TEXT)")
conn.commit()

c.execute("SELECT COUNT(*) FROM jobs")
if c.fetchone()[0] > 0:
    print("   scheduler.db enthaelt bereits Jobs -- Seed uebersprungen")
    sys.exit(0)

# (time, silvesto.py command or .ps1 file, extra-args, frequency, job_name, end_time, time_range, allowed_days, enabled)
# One daily price request per loaded ticker; the morning run picks up the last US close.
# Hourly prices would be a second request per ticker, so they are not part of it.
JOBS = [
    ("08:00", "prices",                "1d:1mo /loaded", "tuesday,wednesday,thursday,friday,saturday", "PRICES_DAILY", "", "", "", 1),
]


def build(name, extra):
    # .ps1 laeuft ueber die PowerShell, alles andere ueber silvesto.py im venv-Python.
    if name.endswith(".ps1"):
        cmd = '%s -NoProfile -ExecutionPolicy Bypass -File "%s"' % (PWSH, os.path.join(ROOT, name))
    else:
        cmd = '"%s" "%s" %s' % (PY, os.path.join(ROOT, "silvesto.py"), name)
    return cmd + (" " + extra if extra else "")

for (t, cli, extra, freq, name, end, rng, days, en) in JOBS:
    command = STANDBY if cli is None else build(cli, extra)
    c.execute("INSERT INTO jobs (time, command, frequency, job_name, end_time, time_range, "
              "allowed_days, enabled, last_run) VALUES (?,?,?,?,?,?,?,?,NULL)",
              (t, command, freq, name, end, rng, days, en))
conn.commit()
conn.close()
print("   %d Scheduler-Jobs geseedet -> %s" % (len(JOBS), DB))
PYEOF
then
    ok "Scheduler-Jobs bereit"
else
    warn "Scheduler-Seed fehlgeschlagen -- die Jobs koennen spaeter in der App (Tab 'Scheduler') angelegt werden."
fi

# ---------------------------------------------------------------------------
# Phase 1G: Erweiterungen und Scheduler-Pfade pruefen
# ---------------------------------------------------------------------------
# tradinglib/ext/ (optionale Erweiterungen) meldet nur dann etwas, wenn der
# Ordner da, aber unvollstaendig ist. Diese Phase meldet nur (keine Aenderung,
# kein Abbruch). Dazu
# Windows-Pfade in einer von Windows kopierten scheduler.db.

step "Phase 1G: Erweiterungen und Scheduler-Pfade pruefen"

EXT_HINT=0
# Logik in tradinglib/install_check.py (gemeinsam mit install.ps1).
CHECK_OUT="$("$VENV_PYTHON" -m tradinglib.install_check "$DB_DIR" 2>/dev/null || true)"

if [[ -z "$CHECK_OUT" ]]; then
    warn "Pruefung nicht moeglich (Python-Fehler) -- uebersprungen."
else
    while IFS='|' read -r level msg; do
        case "$level" in
            OK)   ok "$msg" ;;
            WRN)  warn "$msg" ;;
            INFO) info "$msg" ;;
            HINT) EXT_HINT=1 ;;
        esac
    done <<< "$CHECK_OUT"
fi

# ---------------------------------------------------------------------------
# Phase 2: config.yaml anlegen
# ---------------------------------------------------------------------------

step "Phase 2: Authentifizierungs-Konfiguration"

if [[ -f "config.yaml" ]]; then
    info "config.yaml bereits vorhanden -- ueberspringe"
else
    info "config.yaml fehlt -- neuen Admin-Benutzer anlegen"
    echo ""

    # Benutzername
    while true; do
        read -rp "  Admin-Benutzername (Standard: admin): " USERNAME
        USERNAME="${USERNAME:-admin}"
        if echo "$USERNAME" | grep -qE '^[a-zA-Z0-9_]{3,32}$'; then
            break
        fi
        warn "Nur Buchstaben, Ziffern und _ erlaubt (3-32 Zeichen)."
    done

    # E-Mail
    read -rp "  E-Mail-Adresse (Standard: admin@localhost): " EMAIL
    EMAIL="${EMAIL:-admin@localhost}"

    # Passwort
    while true; do
        read -rsp "  Passwort: " PW1; echo ""
        read -rsp "  Passwort bestaetigen: " PW2; echo ""
        if [[ "$PW1" != "$PW2" ]]; then
            warn "Passwoerter stimmen nicht ueberein."
            continue
        fi
        if [[ ${#PW1} -lt 8 ]]; then
            warn "Mindestens 8 Zeichen erforderlich."
            continue
        fi
        break
    done

    info "bcrypt-Hash wird berechnet ..."
    HASH=$("$VENV_PYTHON" - "$PW1" <<'PYEOF'
import sys, bcrypt
pw = sys.argv[1].encode()
print(bcrypt.hashpw(pw, bcrypt.gensalt(12)).decode())
PYEOF
)
    if [[ -z "$HASH" ]]; then
        fail "Passwort-Hash konnte nicht erstellt werden."
        exit 1
    fi

    # Optionaler Demo-Nutzer: kein Admin, eigenes Musterdepot (tradinglib/depot.py)
    # und ein eigenes Depot-Briefing ohne KI und ohne Push.
    DEMO_USER="silvesto"
    DEMO_BLOCK=""
    echo ""
    info "Optional: Demo-Nutzer '$DEMO_USER' (kein Admin, eigenes Musterdepot, eigenes Briefing)"
    DPW1=""
    while true; do
        read -rsp "  Passwort fuer '$DEMO_USER' (leer = nicht anlegen): " DPW1; echo ""
        [[ -z "$DPW1" ]] && break
        read -rsp "  Passwort bestaetigen: " DPW2; echo ""
        if [[ "$DPW1" != "$DPW2" ]]; then
            warn "Passwoerter stimmen nicht ueberein."
            continue
        fi
        if [[ ${#DPW1} -lt 8 ]]; then
            warn "Mindestens 8 Zeichen erforderlich."
            continue
        fi
        break
    done
    if [[ -n "$DPW1" ]]; then
        DEMO_HASH=$("$VENV_PYTHON" - "$DPW1" <<'PYEOF'
import sys, bcrypt
pw = sys.argv[1].encode()
print(bcrypt.hashpw(pw, bcrypt.gensalt(12)).decode())
PYEOF
)
        if [[ -z "$DEMO_HASH" ]]; then
            warn "Passwort-Hash fuer '$DEMO_USER' fehlgeschlagen -- Demo-Nutzer wird nicht angelegt."
        else
            DEMO_BLOCK="
    ${DEMO_USER}:
      email: ${DEMO_USER}@localhost
      failed_login_attempts: 0
      logged_in: false
      name: ${DEMO_USER}
      password: ${DEMO_HASH}
      admin: false"
        fi
    fi

    COOKIE_KEY=$("$VENV_PYTHON" -c "import secrets; print(secrets.token_hex(32))")

    cat > config.yaml <<YAML
credentials:
  usernames:
    ${USERNAME}:
      email: ${EMAIL}
      failed_login_attempts: 0
      logged_in: false
      name: ${USERNAME}
      password: ${HASH}
      admin: true${DEMO_BLOCK}
pre-authorized:
  emails:
  - ${EMAIL}
cookie:
  expiry_days: 30
  key: ${COOKIE_KEY}
  name: trading_auth
YAML

    ok "config.yaml erstellt (Benutzer: $USERNAME)"
    warn "WICHTIG: config.yaml enthaelt Passwort-Hash -- niemals in Git committen!"
    if [[ -n "$DEMO_BLOCK" ]]; then
        ok "Demo-Nutzer '$DEMO_USER' angelegt (Musterdepot entsteht beim ersten Login bzw. Briefing)"
        info "$("$VENV_PYTHON" -m tradinglib.install_demo "$DB_DIR" "$VENV_PYTHON" "$DEMO_USER")"
    fi
fi

# ---------------------------------------------------------------------------
# Phase 3: Ticker-DB befuellen
# ---------------------------------------------------------------------------

if [[ "$DO_SEED" -eq 1 ]]; then
    step "Phase 3: Ticker-Datenbank befuellen (seed_db.py)"
    if confirm_overwrite "yf_tickers.db" "$DB_DIR/yf_tickers.db"; then
        if "$VENV_PYTHON" seed_db.py; then
            ok "yf_tickers.db befuellt"
        else
            fail "seed_db.py fehlgeschlagen."
            exit 1
        fi
    fi
else
    info "Ticker-DB nicht befuellt (kein --seed / --init / --init-info angegeben)"
    info "Zum Befuellen: bash install.sh --seed"
fi

# ---------------------------------------------------------------------------
# Phase 4: Downloads
# ---------------------------------------------------------------------------

if [[ "$DO_INIT_INFO" -eq 1 ]]; then
    step "Phase 4A: Asset-Metadaten laden (get_asset_info.py)"
    if confirm_overwrite "asset_info.db" "$DB_DIR/asset_info.db"; then
        info "Laedt Ticker-Stammdaten von der Datenquelle ..."
        if "$VENV_PYTHON" get_asset_info.py; then
            ok "asset_info.db befuellt"
        else
            warn "get_asset_info.py mit Fehler beendet (einige Ticker wurden moeglicherweise uebersprungen)."
        fi
    fi
fi

if [[ "$DO_INIT" -eq 1 ]]; then
    step "Phase 4B: OHLC-Kursdaten laden (get_asset_data.py)"
    existing_price_dbs=$(find "$DB_DIR" -maxdepth 1 -name 'yf_*.db' ! -name 'yf_tickers.db' 2>/dev/null | wc -l)
    if [[ "$existing_price_dbs" -gt 0 ]]; then
        warn "$existing_price_dbs vorhandene Kursdaten-Datei(en) (yf_<TICKER>.db) in $DB_DIR gefunden."
        warn "Der Download ergaenzt/aktualisiert bestehende Daten, ueberschreibt sie nicht pauschal."
    fi
    warn "Dies laedt historische Kurse fuer alle Ticker -- kann Stunden dauern!"
    read -rp "  Fortfahren? (j/N): " CONFIRM
    if echo "$CONFIRM" | grep -qiE '^[jy]'; then
        info "Lade Aktien-Kursdaten (/index_member) ..."
        if "$VENV_PYTHON" get_asset_data.py /index_member 1m:7d 60m:60d 1d:max 1mo:max; then
            ok "Aktien-OHLC geladen"
        else
            warn "get_asset_data.py /index_member mit Fehler beendet."
        fi

        info "Lade Index-Kursdaten (/index) ..."
        if "$VENV_PYTHON" get_asset_data.py /index 1m:7d 60m:60d 1d:max 1mo:max; then
            ok "Index-OHLC geladen (^GDAXI, ^GSPC, ...)"
        else
            warn "get_asset_data.py /index mit Fehler beendet."
        fi
    else
        info "OHLC-Download uebersprungen."
        info "Spaeter nachholen:"
        info "  .venv/bin/python get_asset_data.py /index_member 1m:7d 60m:60d 1d:max 1mo:max"
        info "  .venv/bin/python get_asset_data.py /index 1m:7d 60m:60d 1d:max 1mo:max"
    fi

    step "Phase 4C: Performance berechnen (asset_perf2.py init)"
    info "Berechnet Scores fuer alle Ticker ..."
    if "$VENV_PYTHON" asset_perf2.py init /worker:2; then
        ok "Performance-DB befuellt"
    else
        warn "asset_perf2.py mit Fehler beendet."
    fi
fi

# ---------------------------------------------------------------------------
# Abschluss
# ---------------------------------------------------------------------------

echo ""
echo -e "${WHITE}===========================================${NC}"
echo -e "${GREEN} Installation abgeschlossen!${NC}"
echo -e "${WHITE}===========================================${NC}"
echo ""
echo -e "${CYAN} App starten:${NC}"
echo "   .venv/bin/streamlit run asset_analyzer.py"
echo ""

if [[ "$EXT_HINT" -eq 1 ]]; then
    echo -e "${YELLOW}  Erweiterungen: tradinglib/ext/ ist unvollstaendig.${NC}"
    echo -e "${YELLOW}  Vom bestehenden System kopieren, z. B.:${NC}"
    echo "    scp <quelle>/Trading/tradinglib/ext/*.py $ROOT/tradinglib/ext/"
    echo -e "${YELLOW}  Danach die App neu starten (Browser-Reload reicht nicht).${NC}"
    echo ""
fi

if [[ "$DO_INIT" -eq 0 && "$DO_INIT_INFO" -eq 0 ]]; then
    echo -e "${YELLOW}  Naechste Schritte:${NC}"
    if [[ "$DO_SEED" -eq 0 ]]; then
        echo -e "${CYAN}    0. ./install.sh --seed      (legt die Wertpapierliste an, ohne Downloads)${NC}"
    fi
    echo "    1. App starten und unter Admin > API Credentials den Datenzugang anlegen"
    echo "       (z. B. Eintrag 'fmp' mit eigenem Schluessel) oder eigene CSV-Dateien ablegen."
    echo "    2. Eigene Titel laden:"
    echo -e "${CYAN}       .venv/bin/python get_asset_data.py /tickers:AAPL,MSFT 1d:max 1mo:max${NC}"
    echo -e "${CYAN}       .venv/bin/python get_asset_info.py /tickers:AAPL,MSFT${NC}"
    echo -e "${GRAY}  Ausfuehrlich: README.md, Abschnitt 'Daten laden'.${NC}"
    echo ""
fi
