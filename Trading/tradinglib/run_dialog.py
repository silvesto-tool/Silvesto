"""Button and pop-up that run the command behind missing data (admins only).

``offer(job)`` replaces a printed command line: admins get a button that opens
a pop-up, starts the job (tradinglib.data_jobs) and shows its output live;
everyone else still sees the command. The command stays available to admins
in a folded section, for runs on another machine or with other options.

The pop-up stays open across reruns of the page (session key ``_OPEN``) until
it is closed. Closing it after a successful run clears ``st.cache_data`` and
rebuilds the page, so the new data show up without restarting the app.
"""
from __future__ import annotations

import time

import streamlit as st

from tradinglib import data_jobs
from tradinglib.i18n import t

_OPEN = '_run_dialog_open'


def is_admin() -> bool:
    return bool(st.session_state.get('is_admin', False))


def offer(job: data_jobs.Job | None, region=st, label: str | None = None,
          note: str | None = None, key: str = '') -> None:
    """Button + pop-up for *job* (admins), otherwise the command line(s)."""
    if job is None:
        return
    lines = job.command_lines()
    if not is_admin():
        region.caption(t('run.cli_intro'))
        for line in lines:
            region.code(line, language=None)
        return
    running = data_jobs.status(job)['state'] == 'running'
    if region.button(t('run.button_running') if running else (label or t('run.button')),
                     key=f'_run_btn_{key or job.id}', type='secondary' if running else 'primary'):
        st.session_state[_OPEN] = job.id
    with region.expander(t('run.command_expander')):
        st.caption(t('run.cli_intro'))
        for line in lines:
            st.code(line, language=None)
    if st.session_state.get(_OPEN) == job.id:
        _open_dialog(job, note)


def _dismiss() -> None:
    st.session_state.pop(_OPEN, None)


def _close(reload: bool) -> None:
    st.session_state.pop(_OPEN, None)
    if reload:
        st.cache_data.clear()
    st.rerun()


def _clock(ts) -> str:
    return time.strftime('%d.%m. %H:%M', time.localtime(ts)) if ts else '–'


def _duration(start, end) -> str:
    if not start or not end:
        return '–'
    minutes, seconds = divmod(int(end - start), 60)
    return f'{minutes} min {seconds:02d} s' if minutes else f'{seconds} s'


def _open_dialog(job: data_jobs.Job, note: str | None) -> None:
    def body():
        st.markdown(t('run.commands'))
        for line in job.command_lines():
            st.code(line, language=None)
        if note:
            st.caption(note)
        _live(job)

    st.dialog(t('run.title'), width='large', on_dismiss=_dismiss)(body)()


def _log(lines) -> None:
    st.code('\n'.join(lines) or t('run.no_output'), language=None, height=320)


def _live(job: data_jobs.Job) -> None:
    @st.fragment(run_every=2)
    def panel():
        s = data_jobs.status(job)
        state = s['state']
        if state == 'running':
            st.info(t('run.running', time=_clock(s['started']), step=s['step'] or 1, n=s['steps']))
            _log(s['log'])
            return
        if state == 'idle':
            _start_button(job, t('run.start'))
            return
        if state == 'done':
            st.success(t('run.done', time=_clock(s['finished']),
                         duration=_duration(s['started'], s['finished'])))
        elif state == 'skipped':
            st.warning(t('run.skipped'))
        elif s.get('interrupted'):
            st.error(t('run.interrupted', time=_clock(s['started'])))
        else:
            st.error(t('run.failed', code=s['code'], time=_clock(s['finished'])))
        _log(s['log'])
        a, b = st.columns(2)
        if a.button(t('run.close_reload') if state == 'done' else t('run.close'),
                    key=f'_run_close_{job.id}', type='primary' if state == 'done' else 'secondary',
                    width='stretch'):
            _close(reload=state == 'done')
        with b:
            _start_button(job, t('run.restart'), primary=False)

    panel()


def _start_button(job: data_jobs.Job, label: str, primary: bool = True) -> None:
    found = data_jobs.conflicts(job)
    for kind, what in found:
        st.warning(t('run.busy_scheduler', job=what) if kind == 'scheduler'
                   else t('run.busy_page', command=what))
    if st.button(label, key=f'_run_start_{job.id}', disabled=bool(found),
                 type='primary' if primary else 'secondary', width='stretch'):
        blocked = data_jobs.start(job)
        if not blocked:
            st.rerun()          # the pop-up reopens (session key _OPEN)
