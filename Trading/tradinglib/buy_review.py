"""How did my buys do against their index? -- every buy lot over the same days.

Each buy in the own depot (``trades.db`` / per-user ``trades_<user>.db``) becomes
a lot; sells close lots first-in-first-out. A lot is compared with the index its
stock belongs to (DAX, MDAX, SDAX, TecDAX, IBEX, FTSE, S&P 500 -- current
membership, else by listing suffix) from the buy day to the sell day, or to the
latest close while still held.

Returns:
* sold lots: sell price / buy price of the trades (system currency, as booked)
* open lots: latest close / close on the buy day (listing currency)
* index:     close ratio over the same days

Also recorded per lot: how far the stock was below its 52-week closing high at
the buy -- to check the idea "buy what fell hard, it will come back".

Why was it bought? Every buy can carry a source (strategy signal, trading tip,
tranche of the allocation plan, briefing, own idea, other), stored per depot file
in the table ``buy_reasons``. Strategy signals (``trades{year}.db``), trading tips
(``banner_notes.db``) and recorded tranches are suggested automatically; what the
user enters wins. ``by_source`` then shows which source paid off, ``adherence``
how far the own buys and sells drifted from the strategy trade they followed.

Not included: dividends (DAX/MDAX/SDAX are performance indices with dividends,
IBEX/FTSE/S&P 500 price indices), fees, taxes, exchange rates of open lots in a
foreign listing currency. Everything but ``save_reasons`` is read-only.
"""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# preferred benchmark when a stock is in several indices
BENCH_PRIORITY = ('^GDAXI', '^MDAXI', '^SDAXI', '^TECDAX', '^IBEX', '^FTSE', '^FCHI', '^SPX',
                  '^NDX', '^N225')
BENCH_BY_SUFFIX = {'.DE': '^GDAXI', '.F': '^GDAXI', '.MC': '^IBEX', '.L': '^FTSE', '.PA': '^FCHI',
                   '.T': '^N225', '': '^SPX'}
DEFAULT_BENCH = '^GDAXI'
HIGH_WINDOW = 252                                   # trading days of the 52-week high
DRAWDOWN_BINS = (-100.0, -40.0, -25.0, -10.0, 1.0)  # % below the 52-week high at the buy


def _ro(path) -> sqlite3.Connection:
    return sqlite3.connect(f'{Path(path).resolve().as_uri()}?mode=ro', uri=True)


# ---------------------------------------------------------------------------
# pure
# ---------------------------------------------------------------------------

def buy_key(row) -> str:
    """Stable key of one buy trade: the broker reference when there is one, else
    timestamp and ticker. The buy reason is stored under this key."""
    ext = str(getattr(row, 'ext_id', '') or '').strip()
    if ext and ext.lower() not in ('none', 'nan'):
        return f'ext:{ext}'
    ts = pd.Timestamp(row.ts).strftime('%Y-%m-%d %H:%M:%S')
    return f'ts:{ts}|{row.ticker}'


def fifo_lots(trades: pd.DataFrame) -> pd.DataFrame:
    """Buy lots with their FIFO sells. A partly sold buy becomes a sold and an
    open lot. Columns: ticker, name, buy_date, sell_date (NaT = open), shares,
    buy_price, sell_price, buy_key (see :func:`buy_key`), isin."""
    cols = ['ticker', 'name', 'buy_date', 'sell_date', 'shares', 'buy_price', 'sell_price',
            'buy_key', 'isin']
    if trades is None or trades.empty:
        return pd.DataFrame(columns=cols)
    df = trades.copy()
    df['ts'] = pd.to_datetime(df['timestamp'], errors='coerce')
    df = df[df['action'].isin(['buy', 'sell'])].dropna(subset=['ts', 'ticker'])
    df = df.sort_values('ts', kind='stable')
    names = df.groupby('ticker')['longName'].last().to_dict() if 'longName' in df else {}
    open_lots, rows = {}, []
    for r in df.itertuples(index=False):
        q, p = float(r.shares or 0), float(r.price or 0)
        if q <= 0:
            continue
        if r.action == 'buy':
            isin = str(getattr(r, 'isin', '') or '').strip().upper()
            open_lots.setdefault(r.ticker, []).append(
                [r.ts, q, p, buy_key(r), isin if len(isin) == 12 else ''])
            continue
        while q > 1e-9 and open_lots.get(r.ticker):
            lot = open_lots[r.ticker][0]
            take = min(q, lot[1])
            rows.append((r.ticker, lot[0], r.ts, take, lot[2], p, lot[3], lot[4]))
            lot[1] -= take
            q -= take
            if lot[1] <= 1e-9:
                open_lots[r.ticker].pop(0)
    for tk, lots in open_lots.items():
        rows += [(tk, d, pd.NaT, q, p, np.nan, k, i) for d, q, p, k, i in lots if q > 1e-9]
    out = pd.DataFrame(rows, columns=['ticker', 'buy_date', 'sell_date', 'shares', 'buy_price',
                                      'sell_price', 'buy_key', 'isin'])
    out.insert(1, 'name', out['ticker'].map(names).fillna(out['ticker']))
    return out[cols].sort_values(['buy_date', 'ticker']).reset_index(drop=True)


def bench_for(ticker: str, memberships: dict[str, set]) -> str:
    """Benchmark index of *ticker*: current index membership by priority, else the
    market of its listing suffix."""
    names = memberships.get(ticker) or set()
    for b in BENCH_PRIORITY:
        if b in names:
            return b
    if names:
        return sorted(names)[0]
    t = str(ticker)
    suffix = t[t.rfind('.'):] if '.' in t and not t.startswith('^') else ''
    return BENCH_BY_SUFFIX.get(suffix, DEFAULT_BENCH)


def _close_at(s: pd.Series, day) -> float:
    """Last close on or before *day*."""
    if s is None or s.empty:
        return np.nan
    sub = s.loc[:pd.Timestamp(day).normalize()]
    return float(sub.iloc[-1]) if len(sub) else np.nan


def evaluate(lots: pd.DataFrame, load_close, memberships: dict[str, set], today=None) -> pd.DataFrame:
    """One row per lot: own return, index return, difference (pp), how far below the
    52-week high it was bought. ``load_close(ticker)`` returns daily closes."""
    today = pd.Timestamp(today or pd.Timestamp.today()).normalize()
    cache: dict[str, pd.Series] = {}

    def closes(tk):
        if tk not in cache:
            try:
                cache[tk] = load_close(tk)
            except Exception:
                logger.debug('buy review: no closes for %s', tk, exc_info=True)
                cache[tk] = pd.Series(dtype=float)
        return cache[tk]

    rows = []
    for r in lots.itertuples(index=False):
        s = closes(r.ticker)
        bench = bench_for(r.ticker, memberships)
        b = closes(bench)
        sold = pd.notna(r.sell_date)
        end = pd.Timestamp(r.sell_date).normalize() if sold else today
        if sold and r.buy_price > 0:
            own = r.sell_price / r.buy_price - 1
        else:
            c0, c1 = _close_at(s, r.buy_date), _close_at(s, end)
            own = c1 / c0 - 1 if c0 and c0 > 0 else np.nan
        i0, i1 = _close_at(b, r.buy_date), _close_at(b, end)
        idx = i1 / i0 - 1 if i0 and i0 > 0 else np.nan
        hist = s.loc[:pd.Timestamp(r.buy_date).normalize()].tail(HIGH_WINDOW) if not s.empty else s
        below = _close_at(s, r.buy_date) / hist.max() - 1 if len(hist) and hist.max() > 0 else np.nan
        rows.append({'ticker': r.ticker, 'name': r.name, 'buy_date': r.buy_date,
                     'buy_key': getattr(r, 'buy_key', ''), 'isin': getattr(r, 'isin', ''),
                     'sell_date': r.sell_date, 'status': 'sold' if sold else 'open',
                     'shares': r.shares, 'invested': r.shares * r.buy_price,
                     'own': own, 'bench': bench, 'index': idx, 'diff': own - idx,
                     'below_high': below, 'days': (end - pd.Timestamp(r.buy_date).normalize()).days})
    return pd.DataFrame(rows)


def summary(res: pd.DataFrame) -> dict:
    """Value-weighted own and index return, share of lots/money ahead of the index."""
    ok = res.dropna(subset=['own', 'index']) if not res.empty else res
    if ok.empty or ok['invested'].sum() <= 0:
        return {}
    w = ok['invested']
    ahead = ok['diff'] > 0
    return {'n': len(ok), 'missing': len(res) - len(ok), 'invested': float(w.sum()),
            'own': float((ok['own'] * w).sum() / w.sum()),
            'index': float((ok['index'] * w).sum() / w.sum()),
            'ahead_n': int(ahead.sum()), 'ahead_money': float(w[ahead].sum() / w.sum()),
            'median_diff': float(ok['diff'].median()),
            'gap_money': float((ok['diff'] * w).sum())}


def by_position(res: pd.DataFrame) -> pd.DataFrame:
    """Lots of one ticker together, value-weighted."""
    ok = res.dropna(subset=['own', 'index'])
    if ok.empty:
        return pd.DataFrame(columns=['ticker', 'name', 'invested', 'own', 'index', 'diff'])
    g = ok.assign(_o=ok['own'] * ok['invested'], _i=ok['index'] * ok['invested'])
    out = g.groupby('ticker', as_index=False).agg(name=('name', 'last'), invested=('invested', 'sum'),
                                                  _o=('_o', 'sum'), _i=('_i', 'sum'))
    out['own'] = out['_o'] / out['invested']
    out['index'] = out['_i'] / out['invested']
    out['diff'] = out['own'] - out['index']
    return out.drop(columns=['_o', '_i']).sort_values('diff').reset_index(drop=True)


def by_drawdown(res: pd.DataFrame, bins=DRAWDOWN_BINS) -> pd.DataFrame:
    """Mean and median difference to the index by how far below the 52-week high
    the stock was bought (bins in %)."""
    ok = res.dropna(subset=['diff', 'below_high'])
    if ok.empty:
        return pd.DataFrame(columns=['lo', 'hi', 'n', 'mean', 'median'])
    cut = pd.cut(ok['below_high'] * 100, list(bins))
    rows = []
    for iv, g in ok.groupby(cut, observed=True):
        rows.append({'lo': iv.left, 'hi': iv.right, 'n': len(g),
                     'mean': float(g['diff'].mean()), 'median': float(g['diff'].median())})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# buy reasons: why was it bought, and did the source pay off?
# ---------------------------------------------------------------------------

# 'signal' = a buy signal of the own strategies, 'tip' = the trading tip of the start
# page, 'plan' = a tranche of the allocation plan, 'briefing' = the depot briefing,
# 'own' = own idea, 'other'. '' = not known yet.
SOURCES = ('signal', 'tip', 'plan', 'briefing', 'own', 'other')
MATCH_DAYS = 7          # a signal up to this many calendar days before the buy counts
REASON_TABLE = 'buy_reasons'


def suggest(lots: pd.DataFrame, signals: pd.DataFrame | None = None,
            tips: pd.DataFrame | None = None, plan_days=(), days: int = MATCH_DAYS) -> pd.DataFrame:
    """Suggested source per lot from what was known at the buy.

    *signals*: ticker, isin, date, strategy, ret, status -- buy signals of the own
    strategies; the latest one within *days* before (or on) the buy wins. Matched by
    ISIN first (a signal on SAP may be bought as SAP.DE), else by ticker.
    *tips*: ticker, date -- trading tips. *plan_days*: days a tranche was recorded.
    Returns buy_key, suggested, strategy, sys_ret, sys_status.
    """
    out = pd.DataFrame({'buy_key': lots['buy_key'] if 'buy_key' in lots else [],
                        'suggested': '', 'strategy': '', 'sys_ret': np.nan, 'sys_status': ''})
    if lots.empty:
        return out
    win = pd.Timedelta(days=days)
    sig = signals if signals is not None and not signals.empty else None
    if sig is not None:
        sig = sig.assign(date=pd.to_datetime(sig['date'], errors='coerce').dt.normalize())
    tip = tips if tips is not None and not tips.empty else None
    if tip is not None:
        tip = tip.assign(date=pd.to_datetime(tip['date'], errors='coerce').dt.normalize())
    plan = {pd.Timestamp(d).normalize() for d in plan_days if pd.notna(pd.Timestamp(d))}
    for i, r in enumerate(lots.itertuples(index=False)):
        day = pd.Timestamp(r.buy_date).normalize()
        if sig is not None:
            isin = str(getattr(r, 'isin', '') or '')
            same = (sig['isin'] == isin) if isin else pd.Series(False, index=sig.index)
            if not same.any():
                same = sig['ticker'] == r.ticker
            hit = sig[same & (sig['date'] <= day) & (sig['date'] >= day - win)]
            if not hit.empty:
                h = hit.sort_values('date').iloc[-1]
                out.iloc[i, 1:] = ['signal', h.get('strategy', ''), h.get('ret', np.nan),
                                   h.get('status', '')]
                continue
        if tip is not None:
            if ((tip['ticker'] == r.ticker) & (tip['date'] <= day) & (tip['date'] >= day - win)).any():
                out.iloc[i, 1] = 'tip'
                continue
        if any(day - win <= d <= day + pd.Timedelta(days=3) for d in plan):
            out.iloc[i, 1] = 'plan'
    return out


def with_reasons(res: pd.DataFrame, stored: dict, suggested: pd.DataFrame | None = None) -> pd.DataFrame:
    """Add source (stored beats suggested), note, auto (True = only suggested) and the
    matched strategy signal to the evaluated lots."""
    out = res.copy()
    sug = (suggested.drop_duplicates('buy_key').set_index('buy_key')
           if suggested is not None and not suggested.empty else pd.DataFrame())
    keys = out['buy_key'] if 'buy_key' in out else pd.Series('', index=out.index)
    src, note, auto, strat, sret, sstat = [], [], [], [], [], []
    for k in keys:
        s = stored.get(k) or {}
        g = sug.loc[k] if k in sug.index else None
        given = s.get('source') or ''
        guess = '' if g is None else str(g['suggested'] or '')
        src.append(given or guess)
        auto.append(not given and bool(guess))
        note.append(s.get('note') or '')
        strat.append('' if g is None else g['strategy'])
        sret.append(np.nan if g is None else g['sys_ret'])
        sstat.append('' if g is None else g['sys_status'])
    return out.assign(source=src, note=note, auto=auto, strategy=strat, sys_ret=sret,
                      sys_status=sstat)


def by_source(res: pd.DataFrame) -> pd.DataFrame:
    """Per buy source: lots, money, value-weighted own and index return, difference,
    share of lots ahead of the index. Unknown sources form their own row ('')."""
    ok = res.dropna(subset=['own', 'index']) if 'source' in res else pd.DataFrame()
    cols = ['source', 'n', 'invested', 'own', 'index', 'diff', 'ahead']
    if ok.empty:
        return pd.DataFrame(columns=cols)
    rows = []
    for src, g in ok.groupby(ok['source'].fillna(''), sort=False):
        w = g['invested']
        if w.sum() <= 0:
            continue
        own = float((g['own'] * w).sum() / w.sum())
        idx = float((g['index'] * w).sum() / w.sum())
        rows.append({'source': src, 'n': len(g), 'invested': float(w.sum()), 'own': own,
                     'index': idx, 'diff': own - idx, 'ahead': float((g['diff'] > 0).mean())})
    order = {s: i for i, s in enumerate(SOURCES + ('',))}
    return pd.DataFrame(rows, columns=cols).sort_values(
        'source', key=lambda s: s.map(order).fillna(99)).reset_index(drop=True)


def adherence(res: pd.DataFrame) -> dict:
    """Bought on a strategy signal: own result against the strategy's own trade.

    The strategy trade starts at the signal and ends at its own sell signal (or is
    still open); the own lot starts at the own buy and ends at the own sell. The gap
    is what timing and own exits added or cost. Value-weighted; {} without signal lots.
    """
    if 'sys_ret' not in res:
        return {}
    ok = res[(res['source'] == 'signal')].dropna(subset=['own', 'sys_ret'])
    if ok.empty or ok['invested'].sum() <= 0:
        return {}
    w = ok['invested']
    own = float((ok['own'] * w).sum() / w.sum())
    sys_ = float((ok['sys_ret'] * w).sum() / w.sum())
    return {'n': len(ok), 'own': own, 'system': sys_, 'gap': own - sys_,
            'better': int((ok['own'] > ok['sys_ret']).sum()),
            'gap_money': float(((ok['own'] - ok['sys_ret']) * w).sum())}


def _rw(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.execute(f'CREATE TABLE IF NOT EXISTS {REASON_TABLE} (buy_key TEXT PRIMARY KEY, '
                'source TEXT, note TEXT, updated TEXT)')
    return con


def load_reasons(path: str) -> dict:
    """{buy_key: {'source', 'note'}} from the depot file; {} when there is none."""
    if not Path(path).exists():
        return {}
    con = _ro(path)
    try:
        rows = con.execute(f'SELECT buy_key, source, note FROM {REASON_TABLE}').fetchall()
    except sqlite3.OperationalError:
        return {}
    finally:
        con.close()
    return {k: {'source': s or '', 'note': n or ''} for k, s, n in rows}


def save_reasons(path: str, reasons: dict) -> int:
    """Write {buy_key: {'source', 'note'}}; an empty source and note deletes the
    entry (back to the suggestion). Returns the number of changed keys."""
    if not reasons:
        return 0
    now = pd.Timestamp.now().strftime('%Y-%m-%d %H:%M:%S')
    con = _rw(path)
    try:
        n = 0
        for k, v in reasons.items():
            src = str(v.get('source') or '')
            if src and src not in SOURCES:
                raise ValueError(f'unknown buy source {src!r}')
            note = str(v.get('note') or '').strip()
            if not src and not note:
                n += con.execute(f'DELETE FROM {REASON_TABLE} WHERE buy_key = ?', (k,)).rowcount
            else:
                con.execute(f'INSERT INTO {REASON_TABLE} (buy_key, source, note, updated) '
                            'VALUES (?, ?, ?, ?) ON CONFLICT(buy_key) DO UPDATE SET '
                            'source = excluded.source, note = excluded.note, '
                            'updated = excluded.updated', (k, src, note, now))
                n += 1
        con.commit()
    finally:
        con.close()
    return n


def load_signals(db_path: str = 'database', years=()) -> pd.DataFrame:
    """Buy signals of the own strategies from ``trades{year}.db`` (the Multi Strategies
    run), read-only: ticker, isin, date, strategy, ret, status ('sold'/'open').

    ``ret`` is the strategy's own trade, sell price / buy price in the listing
    currency; an open trade carries the latest bar as its sell."""
    from tradinglib.tools import Tools
    tools, frames = Tools(), []
    for year in sorted({int(y) for y in years}):
        p = tools.get_path(path=db_path, file_name=f'trades{year}.db')
        if not Path(p).exists():
            continue
        con = _ro(p)
        try:
            df = pd.read_sql_query('SELECT * FROM trades', con)
        except Exception:
            logger.debug('buy review: no strategy trades in %s', p, exc_info=True)
            continue
        finally:
            con.close()
        if df.empty or 'buyDate' not in df:
            continue
        bp = pd.to_numeric(df.get('buyPrice'), errors='coerce')
        sp = pd.to_numeric(df.get('sellPrice'), errors='coerce')
        sold = pd.to_numeric(df.get('sellVolume'), errors='coerce').fillna(0) > 0
        isin = df['isin'].fillna('').astype(str).str.strip().str.upper() if 'isin' in df else ''
        frames.append(pd.DataFrame({
            'ticker': df['ticker'].astype(str), 'isin': isin,
            'date': pd.to_datetime(df['buyDate'].astype(str).str[:10], errors='coerce'),
            'strategy': df['Strategy'].fillna('').astype(str) if 'Strategy' in df else '',
            'ret': (sp / bp - 1).where(bp > 0), 'status': np.where(sold, 'sold', 'open')}))
    if not frames:
        return pd.DataFrame(columns=['ticker', 'isin', 'date', 'strategy', 'ret', 'status'])
    out = pd.concat(frames, ignore_index=True).dropna(subset=['date'])
    out.loc[out['isin'].str.len() != 12, 'isin'] = ''
    return out


def load_tips(db_path: str = 'database') -> pd.DataFrame:
    """Trading tips of the start page (``banner_notes.db``): ticker, date; read-only."""
    from tradinglib.tools import Tools
    p = Tools().get_path(path=db_path, file_name='banner_notes.db')
    if not Path(p).exists():
        return pd.DataFrame(columns=['ticker', 'date'])
    con = _ro(p)
    try:
        df = pd.read_sql_query('SELECT ticker, buyDate AS date FROM banner_notes', con)
    except Exception:
        return pd.DataFrame(columns=['ticker', 'date'])
    finally:
        con.close()
    return df.dropna()


def plan_days(username: str) -> list:
    """Days a tranche of the allocation plan was recorded (empty without a plan)."""
    try:
        from tradinglib import tranche_plan as tp
        plan = tp.settings(username)
    except Exception:
        return []
    return [h.get('date') for h in plan.get('done') or [] if h.get('date')]


# ---------------------------------------------------------------------------
# loaders (read-only)
# ---------------------------------------------------------------------------

def _columns(con, table: str) -> set:
    return {r[1] for r in con.execute(f'PRAGMA table_info({table})')}


def load_trades(path: str) -> pd.DataFrame:
    if not Path(path).exists():
        return pd.DataFrame()
    con = _ro(path)
    try:
        extra = [c for c in ('isin', 'ext_id') if c in _columns(con, 'trades')]
        return pd.read_sql_query("SELECT timestamp, action, ticker, longName, shares, price"
                                 + ''.join(f', {c}' for c in extra)
                                 + " FROM trades WHERE action IN ('buy', 'sell')", con)
    except Exception:
        logger.warning('buy review: trades not readable from %s', path, exc_info=True)
        return pd.DataFrame()
    finally:
        con.close()


def load_memberships(db_path: str = 'database') -> dict[str, set]:
    from tradinglib.tools import Tools
    p = Tools().get_path(path=db_path, file_name='yf_tickers.db')
    if not Path(p).exists():
        return {}
    con = _ro(p)
    try:
        df = pd.read_sql_query(
            "SELECT s.Ticker AS ticker, i.name AS idx FROM stock_indices si "
            "JOIN stocks s ON s.id = si.stock_id JOIN indices i ON i.id = si.index_id "
            "WHERE i.name LIKE '^%'", con)
    except Exception:
        logger.warning('buy review: index membership not readable', exc_info=True)
        return {}
    finally:
        con.close()
    return df.groupby('ticker')['idx'].agg(set).to_dict()


def close_loader(db_path: str = 'database'):
    """``load_close(ticker)``: daily closes from the local yf_<ticker>.db, read-only."""
    from tradinglib.tools import Tools
    tools = Tools()

    def load(ticker: str) -> pd.Series:
        p = tools.get_path(path=db_path, file_name=f'yf_{ticker}.db')
        if not Path(p).exists():
            return pd.Series(dtype=float)
        con = _ro(p)
        try:
            df = pd.read_sql_query('SELECT Date, Close FROM day_data', con)
        finally:
            con.close()
        df['Date'] = pd.to_datetime(df['Date'], errors='coerce')
        df['Close'] = pd.to_numeric(df['Close'], errors='coerce')
        df = df.dropna().sort_values('Date').drop_duplicates('Date', keep='last')
        df = df[df['Date'].dt.dayofweek < 5]
        return df.set_index('Date')['Close']
    return load


def run(trades_path: str, db_path: str = 'database', today=None) -> pd.DataFrame:
    """Everything for the page: lots evaluated against their index."""
    lots = fifo_lots(load_trades(trades_path))
    if lots.empty:
        return pd.DataFrame()
    return evaluate(lots, close_loader(db_path), load_memberships(db_path), today)
