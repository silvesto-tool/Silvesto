"""Run the commands behind missing data from the web page.

Several pages need data that the scheduler normally prepares (index prices,
the correlation index, simulation values ...). When it is missing they used to
print a command for the command line. Admins can now start that command from a
pop-up instead (tradinglib/run_dialog.py); this module does the work and has no
Streamlit dependency, so the scheduler can ask it as well.

A job is a fixed list of steps, each the arguments of one ``silvesto.py``
command (or ``-m module ...``). Nothing typed into the page reaches a command
line: the steps come from the factories at the end of this file.

How a run is kept apart from the rest:

* It runs in its own process (``python -m tradinglib.data_jobs run <id>``),
  detached from the server, so closing the browser or reloading the page does
  not stop it. Output goes to ``<database>/ui_jobs/<id>.log``, the state to
  ``<id>.json``; the pop-up reads both.
* The same job never runs twice: the worker holds ``<id>.lock`` (an OS file
  lock, gone with the process).
* Commands in ``EXCLUSIVE`` rewrite the same tables on every run. They do not
  start while the scheduler runs the same command, and the scheduler skips its
  turn while a page run of it is active (``Scheduler.run_task``).
* ``simulate`` needs no entry there: asset_perf2 locks each simulation
  database itself and exits when another run writes it. The pop-up reports
  that case as "skipped". ``prices`` neither: price jobs run side by side all
  day long.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Commands that rewrite the same tables on each run (see module docstring).
EXCLUSIVE = frozenset({'info', 'correlation', 'fear-greed', 'risk-barometer',
                       'edge-scores', 'tradinglib.market_context'})

# The line asset_perf2 logs when another run holds its database.
_PERF2_SKIPPED = 'Another asset_perf2 run is writing'

_SAFE_ARG = re.compile(r'[A-Za-z0-9_/:.,=+-]+')


@dataclass(frozen=True)
class Job:
    """Steps of one run; each step = silvesto.py arguments or ('-m', module, *args)."""
    steps: tuple

    @property
    def id(self) -> str:
        return hashlib.sha1(json.dumps(self.steps).encode('utf-8')).hexdigest()[:12]

    def command_lines(self) -> list[str]:
        """The steps as they are typed in the folder Trading on this system."""
        return [display_line(step) for step in self.steps]

    def signatures(self) -> set[str]:
        return {step_signature(step) for step in self.steps}


def python_display() -> str:
    return r'.venv\Scripts\python.exe' if os.name == 'nt' else '.venv/bin/python'


def _quote(arg: str) -> str:
    return arg if _SAFE_ARG.fullmatch(arg) else f'"{arg}"'


def display_line(step) -> str:
    step = list(step)
    if step and step[0] == '-m':
        return ' '.join([python_display(), '-m', *map(_quote, step[1:])])
    return ' '.join([python_display(), 'silvesto.py', *map(_quote, step)])


def step_argv(step) -> list[str]:
    """What the worker starts for one step (the server's Python, i.e. the .venv)."""
    step = list(step)
    if step and step[0] == '-m':
        return [sys.executable, *step]
    return [sys.executable, str(ROOT / 'silvesto.py'), *step]


def step_signature(step) -> str:
    step = list(step)
    if step and step[0] == '-m':
        return step[1] if len(step) > 1 else ''
    return step[0] if step else ''


# ── Signature of a scheduler command line ────────────────────────────────────

def _silvesto_table() -> dict:
    try:
        sys.path.insert(0, str(ROOT))
        import silvesto
        return silvesto.commands()
    except Exception:
        return {}
    finally:
        if sys.path and sys.path[0] == str(ROOT):
            sys.path.pop(0)


def signature(command: str) -> str:
    """The silvesto command (or module) a scheduler command line runs, '' if unknown.

    Jobs call either ``... silvesto.py <command> ...``, a script directly
    (``python get_asset_data.py ...``) or a module (``python -m pkg.mod``).
    """
    try:
        # Non-POSIX on Windows: unquoted backslashes in paths must survive.
        tokens = [tok.strip('"\'') for tok in shlex.split(command, posix=os.name != 'nt')]
    except ValueError:
        tokens = command.split()
    table = None
    for i, tok in enumerate(tokens):
        base = re.split(r'[\\/]', tok)[-1].lower()
        if base == 'silvesto.py':
            return tokens[i + 1].lower() if i + 1 < len(tokens) else ''
        if tok == '-m':
            return tokens[i + 1] if i + 1 < len(tokens) else ''
        if base.endswith('.py'):
            table = _silvesto_table() if table is None else table
            for name, (_, target) in table.items():
                if target.lower() == base:
                    return name
            return base
    return ''


# ── Files ────────────────────────────────────────────────────────────────────

def _dir() -> str:
    from tradinglib.tools import Tools
    base = os.path.dirname(Tools().get_path(path='database', file_name='scheduler.db'))
    return os.path.join(base, 'ui_jobs')


def _path(job_id: str, ext: str) -> str:
    return os.path.join(_dir(), f'{job_id}.{ext}')


def read_state(job_id: str) -> dict:
    try:
        with open(_path(job_id, 'json'), encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _write_state(job_id: str, state: dict) -> None:
    os.makedirs(_dir(), exist_ok=True)
    tmp = _path(job_id, 'json.tmp')
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(state, fh)
    os.replace(tmp, _path(job_id, 'json'))


def _update_state(job_id: str, **changes) -> None:
    state = read_state(job_id)
    state.update(changes)
    _write_state(job_id, state)


def log_tail(job_id: str, lines: int = 40) -> list[str]:
    try:
        with open(_path(job_id, 'log'), 'rb') as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 64_000))
            text = fh.read().decode('utf-8', errors='replace')
    except OSError:
        return []
    # Progress bars rewrite their line with \r: keep the last version only.
    out = [ln.rsplit('\r', 1)[-1] for ln in text.splitlines()]
    return [ln for ln in out if ln.strip()][-lines:]


def _alive(pid, created) -> bool:
    if not pid:
        return False
    try:
        import psutil
        proc = psutil.Process(int(pid))
        if created is not None and abs(proc.create_time() - float(created)) > 1.0:
            return False                      # the PID belongs to another process now
        return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
    except Exception:
        return False


def status(job: Job) -> dict:
    """{'state': idle|running|done|failed|skipped, 'started', 'finished', 'code',
    'step', 'steps', 'log'}; started/finished are Unix times."""
    state = read_state(job.id)
    out = {'state': 'idle', 'started': state.get('started'), 'finished': state.get('finished'),
           'code': state.get('code'), 'step': state.get('step', 0),
           'steps': len(job.steps), 'log': log_tail(job.id)}
    if not state:
        return out
    if state.get('finished'):
        if state.get('code') != 0:
            out['state'] = 'failed'
        elif any(_PERF2_SKIPPED in ln for ln in out['log']):
            out['state'] = 'skipped'
        else:
            out['state'] = 'done'
    elif _alive(state.get('pid'), state.get('created')):
        out['state'] = 'running'
    else:
        out['state'] = 'failed'               # process gone without finishing
        out['interrupted'] = True
    return out


# ── Who else is running ──────────────────────────────────────────────────────

def scheduler_running() -> list[tuple[str, str]]:
    """(job name, command) of the scheduler jobs whose process is alive."""
    from tradinglib.tools import Tools
    path = Tools().get_path(path='database', file_name='scheduler.db')
    if not os.path.exists(path):
        return []
    try:
        con = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=5.0)
        try:
            rows = con.execute('SELECT p.pid, p.job_name, j.command FROM processes p '
                               'LEFT JOIN jobs j ON j.job_name = p.job_name').fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return []
    return [(name, cmd or '') for pid, name, cmd in rows if _alive(pid, None)]


def running_jobs() -> list[dict]:
    """States of the page runs that are alive now (with their 'id')."""
    folder = _dir()
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        if not name.endswith('.json'):
            continue
        state = read_state(name[:-5])
        if state and not state.get('finished') and _alive(state.get('pid'), state.get('created')):
            out.append({**state, 'id': name[:-5]})
    return out


def running_exclusive() -> set[str]:
    """Signatures in EXCLUSIVE that a page run executes now (asked by the scheduler)."""
    busy = set()
    for state in running_jobs():
        busy |= {step_signature(s) for s in state.get('steps', [])}
    return busy & EXCLUSIVE


def conflicts(job: Job) -> list[tuple[str, str]]:
    """Why *job* must not start now: ('scheduler', job name) or ('page', command line)."""
    mine = job.signatures() & EXCLUSIVE
    if not mine:
        return []
    out = [('scheduler', name) for name, cmd in scheduler_running() if signature(cmd) in mine]
    for state in running_jobs():
        if state['id'] != job.id and {step_signature(s) for s in state.get('steps', [])} & mine:
            out.append(('page', '; '.join(display_line(s) for s in state.get('steps', []))))
    return out


# ── Start and run ────────────────────────────────────────────────────────────

def start(job: Job) -> list[tuple[str, str]]:
    """Start *job* in its own process; returns the conflicts that kept it from starting."""
    if status(job)['state'] == 'running':
        return []
    found = conflicts(job)
    if found:
        return found
    os.makedirs(_dir(), exist_ok=True)
    with open(_path(job.id, 'log'), 'w', encoding='utf-8'):
        pass
    _write_state(job.id, {'steps': [list(s) for s in job.steps], 'started': time.time(),
                          'finished': None, 'code': None, 'step': 0})
    kwargs = {}
    if os.name == 'nt':
        # Own process group, hidden console that the steps inherit (no windows pop up).
        kwargs['creationflags'] = 0x00000200 | 0x08000000
    else:
        kwargs['start_new_session'] = True
    proc = subprocess.Popen([sys.executable, '-m', 'tradinglib.data_jobs', 'run', job.id],
                            cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, env=_child_env(), **kwargs)
    created = None
    try:
        import psutil
        created = psutil.Process(proc.pid).create_time()
    except Exception:
        pass
    _update_state(job.id, pid=proc.pid, created=created)
    return []


def _child_env() -> dict:
    env = dict(os.environ)
    env['PYTHONUNBUFFERED'] = '1'          # the log should grow while the step runs
    env['PYTHONIOENCODING'] = 'utf-8'      # umlauts in a log file on Windows
    return env


def run(job_id: str) -> int:
    """Worker: execute the steps of *job_id* one after another, stop at the first error."""
    from tradinglib.run_lock import RunLock
    lock = RunLock(_path(job_id, 'lock'), f'ui job {job_id}')
    if not lock.acquire(blocking=False):
        return 0                            # another worker runs this job already
    try:
        state = read_state(job_id)
        steps = state.get('steps') or []
        code = 0
        with open(_path(job_id, 'log'), 'a', encoding='utf-8') as log:
            for i, step in enumerate(steps):
                _update_state(job_id, step=i + 1)
                log.write(f'$ {display_line(step)}\n')
                log.flush()
                try:
                    code = subprocess.call(step_argv(step), cwd=str(ROOT), stdin=subprocess.DEVNULL,
                                           stdout=log, stderr=subprocess.STDOUT, env=_child_env())
                except OSError as exc:
                    log.write(f'{exc}\n')
                    code = 1
                if code != 0:
                    break
        _update_state(job_id, finished=time.time(), code=code)
        return code
    finally:
        lock.release()


# ── The jobs the pages offer ─────────────────────────────────────────────────

# Index prices feed Fear & Greed and the rotation, currencies the euro conversion.
def market_prices() -> Job:
    return Job((('prices', '/group:INDEX,CURRENCIES', '1d:max'),))


def correlation() -> Job:
    return Job((('correlation',),))


def risk_barometer() -> Job:
    return Job((('risk-barometer',),))


def breadth_build() -> Job:
    return Job((('-m', 'tradinglib.market_context', '/build'),))


# Funds of the fund list (group FUNDS in yf_tickers.db), full history.
def fund_prices() -> Job:
    return Job((('prices', '/group:FUNDS', '1d:max'),))


def ticker_prices(ticker: str) -> Job:
    return Job((('prices', f'/tickers:{ticker}', '1d:max'),))


def from_script_command(command: str) -> Job | None:
    """Job for a hint like 'python asset_perf2.py /index:^X /fill /silent' (None if unknown)."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    table = _silvesto_table()
    for i, tok in enumerate(tokens):
        base = re.split(r'[\\/]', tok)[-1].lower()
        for name, (_, target) in table.items():
            if target.lower() == base:
                return Job(((name, *tokens[i + 1:]),))
    return None


_SIM_FLAGS = {'asset_simulation_.db': (), 'asset_simulation_all.db': ('/all',)}


def first_data(index: str, needs, sim_db: str = 'asset_simulation_.db') -> Job | None:
    """Prices, master data and simulation for the members of *index*, as far as *needs* says.

    None when the simulation database is one this button does not fill (a past
    year or the ETP database): those runs are left to the command line.
    """
    steps = []
    if 'prices' in needs:
        steps.append(('prices', f'/group:{index}', '1d:max', '1mo:max'))
    if 'info' in needs:
        steps.append(('info', f'/group:{index}'))
    if 'sim' in needs:
        if sim_db not in _SIM_FLAGS:
            return None
        steps.append(('simulate', 'init', f'/group:{index}', *_SIM_FLAGS[sim_db]))
    return Job(tuple(steps)) if steps else None


def index_members(index: str, db_path: str = 'database') -> int:
    """Number of members *index* has in yf_tickers.db (0 if unknown)."""
    from tradinglib.tools import Tools
    path = Tools().get_path(path=db_path, file_name='yf_tickers.db')
    if not os.path.exists(path):
        return 0
    try:
        con = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=5.0)
        try:
            row = con.execute('SELECT COUNT(*) FROM stock_indices si JOIN indices i '
                              'ON i.id = si.index_id WHERE UPPER(i.name) = UPPER(?)',
                              (index,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return 0
    return int(row[0]) if row else 0


def default_index(username: str = 'admin', db_path: str = 'database') -> tuple[str, int] | None:
    """(index, members) to load on a fresh installation: the user's default chart
    ticker if it is an index with members, otherwise ^GDAXI or ^SPX."""
    candidates = []
    try:
        from tradinglib import system_config as sysconf
        ticker = sysconf.SystemConfig(username=username).get_value('default_ticker', '') or ''
        if str(ticker).startswith('^'):
            candidates.append(str(ticker))
    except Exception:
        pass
    for index in [*candidates, '^GDAXI', '^SPX']:
        n = index_members(index, db_path)
        if n:
            return index, n
    return None


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == 'run':
        return run(argv[1])
    print('usage: python -m tradinglib.data_jobs run <job id>', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
