"""Post-install check shared by install.sh and install.ps1.

    python -m tradinglib.install_check <db_dir>

Prints one finding per line as ``LEVEL|message`` (LEVEL = OK, WRN, INFO,
HINT); the installers map the levels onto their own output helpers. HINT
carries no text and tells the installer to print the copy instructions for
the extension files at the end. Only reports, never changes anything, and
always exits 0 so an installer never stops here.

Checks:
  * tradinglib/ext/ -- optional extension modules; silent when the package is
    absent, a warning only when it is present but incomplete;
  * TRADING_EDITION=scalable (extension pages hidden);
  * scheduler.db commands written for the other operating system.
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

# trading_bridge.py is left out: it was tracked in the public repository until 12/2026.
EXT_FILES = ('asset_simulator.py', 'multi_transaction.py', 'trading_page.py',
                 'seasonality.py', 'index_sync_fn.py')


def check(root, db_dir, posix: bool | None = None) -> list[tuple[str, str]]:
    root, db_dir = Path(root), Path(db_dir)
    posix = (os.name != 'nt') if posix is None else posix
    out: list[tuple[str, str]] = []

    pdir = root / 'tradinglib' / 'ext'
    have = [f for f in EXT_FILES if (pdir / f).exists()]
    missing = [f for f in EXT_FILES if f not in have]
    if have and missing:
        out += [('WRN', 'Erweiterungen unvollstaendig, es fehlen: ' + ', '.join(missing)),
                ('HINT', '')]
    elif have:
        out.append(('OK', 'Erweiterungen vorhanden (tradinglib/ext/)'))

    if (os.environ.get('TRADING_EDITION') or '').strip().lower() == 'scalable':
        out.append(('INFO', 'TRADING_EDITION=scalable -- Erweiterungsseiten sind in dieser Ausgabe ausgeblendet'))

    db = db_dir / 'scheduler.db'
    if db.exists():
        try:
            from tradinglib import scheduler_paths as sp
            con = sqlite3.connect('file:%s?mode=ro' % db.as_posix(), uri=True)
            try:
                rows = con.execute('SELECT id, job_name, command FROM jobs').fetchall()
            finally:
                con.close()
            n = sum(1 for _, _, cmd in rows if sp.needs_rewrite(cmd, posix=posix))
            if n:
                other = 'Windows' if posix else 'Linux'
                out += [('WRN', '%d Scheduler-Jobs mit %s-Pfaden (kopierte scheduler.db)' % (n, other)),
                        ('WRN', 'In der App umstellen: Admin -> Scheduler -> "Pfade umstellen"')]
        except Exception as e:
            out.append(('WRN', 'scheduler.db nicht pruefbar: %s' % e))
    return out


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    root = Path(__file__).resolve().parent.parent
    db_dir = Path(argv[0]) if argv else Path(os.environ.get('TradingDB') or root / 'database')
    try:
        # Never silent: the installers read empty output as a failed check.
        for level, msg in list(check(root, db_dir)) or [('OK', 'nichts zu beanstanden')]:
            print('%s|%s' % (level, msg))
    except Exception as e:
        print('WRN|Pruefung abgebrochen: %s' % e)
    return 0


if __name__ == '__main__':
    sys.exit(main())
