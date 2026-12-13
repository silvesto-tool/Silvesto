"""Optional demo user of a fresh installation, shared by install.ps1 and install.sh.

    python -m tradinglib.install_demo <db_dir> <python> [<username>]

The installers ask for a password of the demo user after the admin; an empty
answer skips it. The installers write the user into config.yaml themselves
(``admin: false`` -- it works on an own sample depot, see tradinglib.depot);
here is the part they share: the scheduler jobs of its briefing.

The jobs mirror the admins' briefing jobs but run with ``/dry /noai``: the push
would go to the admins' Pushover device, and the AI summary would send the depot
to an outside service (briefing.run enforces both for non-admins anyway).
Idempotent: a job that exists under the same name is left alone. Exit code 0
also when scheduler.db is missing -- an installer never stops here.
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

DEMO_USER = 'silvesto'
WEEKDAYS = 'monday,tuesday,wednesday,thursday,friday'


def jobs(username: str = DEMO_USER) -> list[tuple]:
    """(time, silvesto.py command, extra args, frequency, job name) of the demo user's briefing."""
    tag = username.upper()
    return [
        ('07:40', 'briefing', f'/user:{username} /dry /noai', WEEKDAYS,
         f'BRIEFING_DAILY_{tag}'),
        ('08:10', 'briefing', f'/user:{username} /weekly /dry /noai', 'saturday',
         f'BRIEFING_WEEKLY_{tag}'),
    ]


def add_jobs(db_dir, python: str, username: str = DEMO_USER, root=None) -> int:
    """Insert the briefing jobs of *username* into scheduler.db; returns how many were added."""
    db = Path(db_dir) / 'scheduler.db'
    if not db.exists():
        return 0
    root = Path(root) if root else Path(__file__).resolve().parent.parent
    entry = os.path.join(str(root), 'silvesto.py')
    con = sqlite3.connect(db)
    try:
        have = {r[0] for r in con.execute('SELECT job_name FROM jobs')}
        n = 0
        for t, cli, extra, freq, name in jobs(username):
            if name in have:
                continue
            command = f'"{python}" "{entry}" {cli} {extra}'
            con.execute('INSERT INTO jobs (time, command, frequency, job_name, end_time, time_range, '
                        'allowed_days, enabled, last_run) VALUES (?,?,?,?,?,?,?,?,NULL)',
                        (t, command, freq, name, '', '', '', 1))
            n += 1
        con.commit()
        return n
    finally:
        con.close()


def main(argv=None) -> int:
    args = (argv if argv is not None else sys.argv)[1:]
    if len(args) < 2:
        print('usage: python -m tradinglib.install_demo <db_dir> <python> [<username>]')
        return 0
    try:
        n = add_jobs(args[0], args[1], args[2] if len(args) > 2 else DEMO_USER)
        print(f'{n} Briefing-Jobs fuer den Demo-Nutzer angelegt')
    except Exception as exc:          # never stop an installer
        print(f'Briefing-Jobs fuer den Demo-Nutzer nicht angelegt: {exc}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
