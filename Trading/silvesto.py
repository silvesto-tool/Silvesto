"""One entry point for all command line tools.

    python silvesto.py                      # overview of all commands
    python silvesto.py help prices          # what a command does and which options it takes
    python silvesto.py prices 1d:1mo /loaded

Thin on purpose: the scripts stay where they are, and scheduler jobs keep
calling them directly. Every command starts its script as a separate process
with the same command line as a direct call -- sim_repair, for one, recognises a
running simulation by exactly that (sim_repair.running_perf).

Help never imports or starts a script, it only reads the docstring: some of
the scripts begin to work as soon as they are imported. The file uses nothing
but the standard library, so it also runs with a Python other than the one in
.venv and starts the command with the right one.

It is not called cmd.py because that name hides Python's own module ``cmd``.

An extension adds commands through tradinglib/ext/commands.json:
    {"name": ["group", "script.py or module"]}
with the texts under ``cmd.<name>`` in tradinglib/ext/locales/.
"""
from __future__ import annotations

import ast
import difflib
import json
import locale
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

GROUPS = ('app', 'data', 'analysis', 'depot', 'trading', 'maintenance')

# name -> (group, script in this folder | module | streamlit page)
COMMANDS = {
    'app':            ('app', 'asset_analyzer.py'),
    'scheduler':      ('app', 'schedserver.py'),
    'keyring':        ('app', 'tradinglib.ksplib'),

    'seed':           ('data', 'seed_db.py'),
    'prices':         ('data', 'get_asset_data.py'),
    'info':           ('data', 'get_asset_info.py'),
    'isin':           ('data', 'backfill_isin.py'),
    'freshness':      ('data', 'check_freshness.py'),
    'data-quality':   ('data', 'tradinglib.data_quality'),

    'simulate':       ('analysis', 'asset_perf2.py'),
    'simulate-index': ('analysis', 'recalc_index.py'),
    'quality':        ('analysis', 'tradinglib.quality_score'),
    'risk-profile':   ('analysis', 'tradinglib.risk_profile'),
    'score-eval':     ('analysis', 'score_eval.py'),
    'correlation':    ('analysis', 'recalc_correlation.py'),
    'fear-greed':     ('analysis', 'log_fear_greed.py'),
    'edge-scores':    ('analysis', 'log_edge_scores.py'),
    'risk-barometer': ('analysis', 'log_risk_barometer.py'),
    'warm-rotation':  ('analysis', 'warm_rotation.py'),
    'warm-stress':    ('analysis', 'warm_market_stress.py'),
    'market-overview': ('analysis', 'tradinglib.market_overview_archive'),
    'pine-export':    ('analysis', 'tradinglib.pine_strategy_export'),

    'briefing':       ('depot', 'morning_briefing.py'),
    'trailing-stops': ('depot', 'notify_own_trails.py'),

    'sim-repair':     ('maintenance', 'sim_repair.py'),
    'sim-recompute':  ('maintenance', 'recompute_sim_rows.py'),
    'repair-daily':   ('maintenance', 'repair_daily_resample.py'),
    'repair-hourly':  ('maintenance', 'repair_h60_local_copies.py'),
    'repair-tz':      ('maintenance', 'repair_intraday_tz.py'),
    'rollback-tz':    ('maintenance', 'rollback_intraday_tz.py'),
    'refill':         ('maintenance', 'refill_recent.py'),
    'migrate-groups': ('maintenance', 'migrate_asset_groups.py'),
    'migrate-jobs':   ('maintenance', 'tradinglib.scheduler_paths'),
}

# Git Bash turns "/help" into a path like C:/Program Files/Git/help.
_HELP = re.compile(r'-h|--help|/h|/\?|(?:.*/)?help', re.IGNORECASE)


def commands() -> dict[str, tuple[str, str]]:
    """Built-in commands plus those of the extension, only where the target exists."""
    table = dict(COMMANDS)
    ext = ROOT / 'tradinglib' / 'ext' / 'commands.json'
    if ext.exists():
        table.update({k: tuple(v) for k, v in _json(ext).items()})
    return {k: v for k, v in table.items() if target_path(v[1]).exists()}


def target_path(target: str) -> Path:
    """File behind a target: 'x.py' in this folder or the module 'a.b'."""
    if target.endswith('.py'):
        return ROOT / target
    return ROOT.joinpath(*target.split('.')).with_suffix('.py')


def _json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def texts(lang: str | None = None) -> dict[str, str]:
    """The ``cmd.*`` texts in the language of the operating system (de, otherwise en)."""
    if lang is None:
        name = os.environ.get('LC_ALL') or os.environ.get('LANG') or locale.getlocale()[0] or ''
        lang = 'de' if name.lower().startswith(('de', 'german')) else 'en'
    out: dict[str, str] = {}
    for folder in (ROOT / 'locales', ROOT / 'tradinglib' / 'ext' / 'locales'):
        out.update({k: v for k, v in _json(folder / f'{lang}.json').items()
                    if k.startswith('cmd.')})
    return out


def find(name: str, table: dict) -> str | None:
    """Command for *name*; the script name works as well (get_asset_data[.py])."""
    key = name.lower()
    if key in table:
        return key
    stem = key.removesuffix('.py')
    for cmd, (_, target) in table.items():
        if target.removesuffix('.py').rsplit('.', 1)[-1].lower() == stem:
            return cmd
    return None


def overview(table: dict, tx: dict) -> str:
    lines = [tx.get('cmd._usage', 'python silvesto.py <command> [options]'), '']
    width = max(map(len, table)) + 2
    for group in GROUPS:
        names = [n for n, (g, _) in table.items() if g == group]
        if names:
            lines.append(tx.get(f'cmd._group_{group}', group))
            lines += [f'  {n:<{width}}{tx.get(f"cmd.{n}", table[n][1])}' for n in names]
            lines.append('')
    lines.append(tx.get('cmd._hint', 'python silvesto.py help <command>'))
    return '\n'.join(lines)


def describe(cmd: str, table: dict, tx: dict) -> str:
    """Help text of one command, read from the source without running it."""
    target = table[cmd][1]
    path = target_path(target)
    doc = ast.get_docstring(ast.parse(path.read_text(encoding='utf-8-sig'))) or ''
    lines = [f'{cmd}  ({target})', tx.get(f'cmd.{cmd}', '')]
    if doc:
        lines += ['', doc]
    page = ROOT / 'HELP' / f'{path.stem}.html'
    if page.exists():
        lines += ['', f'{tx.get("cmd._page", "Help page:")} HELP/{page.name}']
    return '\n'.join(lines)


def python_exe() -> str:
    """The .venv's Python if there is one, otherwise the running one."""
    if sys.prefix != sys.base_prefix:
        return sys.executable
    for rel in ('.venv/Scripts/python.exe', '.venv/bin/python'):
        if (ROOT / rel).exists():
            return str(ROOT / rel)
    return sys.executable


def command_line(cmd: str, args: list[str], table: dict) -> list[str]:
    target = table[cmd][1]
    if cmd == 'app':
        return [python_exe(), '-m', 'streamlit', 'run', target, *args]
    if target.endswith('.py'):
        return [python_exe(), str(ROOT / target), *args]
    return [python_exe(), '-m', target, *args]


def run(cmd: str, args: list[str], table: dict) -> int:
    """Start the command in the program folder and hand its exit code back."""
    proc = subprocess.Popen(command_line(cmd, args, table), cwd=ROOT)
    while True:
        try:
            return proc.wait()
        except KeyboardInterrupt:
            continue        # Ctrl+C reached the command too; let it finish on its own


def main(argv: list[str]) -> int:
    table, tx = commands(), texts()
    names = [a for a in argv if not _HELP.fullmatch(a)]
    if not names:
        _print(overview(table, tx))
        return 0
    cmd = find(names[0], table)
    if cmd is None:
        near = difflib.get_close_matches(names[0].lower(), table, n=3)
        msg = tx.get('cmd._unknown', 'Unknown command: {name}').format(name=names[0])
        _print(msg + (f' -> {", ".join(near)}?' if near else ''), sys.stderr)
        _print(tx.get('cmd._hint', ''), sys.stderr)
        return 2
    if len(names) < len(argv):
        _print(describe(cmd, table, tx))
        return 0
    return run(cmd, argv[1:], table)


def _print(text: str, stream=None) -> None:
    stream = stream or sys.stdout
    try:
        stream.reconfigure(errors='replace')
    except AttributeError:
        pass
    print(text, file=stream)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
