from tradinglib import (
        ticker_tools as tt,
        graph_tools as gt,
        search as sr,
        system_config as sysconf,
        asset_filters as af,
        candidates as cand,
        tiny_chart as tc,
        fetch_data as fd,
    )
from tradinglib.tiny_chart_grid import ChartsGridRenderer
from tradinglib.i18n import t
import pandas as pd
import streamlit as st

BUY, FREE = 'buy', 'free'           # options of the selector besides af.BUILTIN and 'own:<name>'


@st.cache_resource(ttl=600, show_spinner=False, max_entries=4)
def _matcher(sim_db: str, currency: str) -> af.Matcher:
    """Newest row of all tickers, read once in ten minutes."""
    return af.Matcher(af.snapshot(sim_db, system_currency=currency), sim_db)


def _scaled(df: pd.DataFrame) -> pd.DataFrame:
    """Shares as percent for the display (Yahoo stores 0.12)."""
    return df.assign(**{c: df[c] * f for c, f, _ in af.SHORT if c in df and f not in (None, 1)})


def _column_config(df: pd.DataFrame, currency: str) -> dict:
    out = {}
    for c, _, fmt in af.SHORT:
        if c in df:
            label, note = t(f'af.col_{c}', cur=currency), t('af.col_help', name=c)
            out[c] = (st.column_config.NumberColumn(label, format=fmt, help=note) if fmt
                      else st.column_config.TextColumn(label, help=note))
    out['Date'] = st.column_config.DateColumn(t('af.col_Date'), format='YYYY-MM-DD')
    return out

class AllAssetsView(tt.TickerTools):

    url="/?details=true&symbol="
    
    def __init__(self, username=None, is_admin=False, db_name="asset_simulation_all"):
        """Initialize the all-assets screener view and immediately render it."""
        self.username = username
        self.is_admin = is_admin
        self.db_name = db_name
        self.sys_config = sysconf.SystemConfig(username=username, is_admin = self.is_admin)
        self.system_currency = self.sys_config.get_value("system_currency",default="EUR")
        self.render()


    @st.dialog('Chart', width='large')
    def overlay_chart(self, selection):
        """Show a tiny_chart overlay for the selected row; keep full-viewer link."""
        try:
            ticker = selection['ticker'].iloc[0]
            longname = selection['longName'].iloc[0] if 'longName' in selection.columns else ticker
        except Exception:
            st.error("No asset selected.")
            return
        viewer_url = f"{self.url}{ticker}"
        st.markdown(f"[{t('assets.view_text')} (Full details) →]({viewer_url})")
        (interval, period, overlays, oszilators) = self.sys_config.get_selectors()
        with st.spinner(t('assets.spinner')):
            t_chart = tc.tiny_chart(
                symbol=ticker,
                longname=longname,
                interval=interval,
                period=period,
                add_overlays=overlays,
                add_sub_plots=oszilators,
                range_breaks=True,
                username=self.username,
                url=self.url,
            )
        if t_chart.fig:
            st.plotly_chart(t_chart.fig, use_container_width=True)
        else:
            st.warning(f"No chart data available for {ticker}.")

    def _filter_bar(self, sk: str) -> tuple[str, bool, bool]:
        """Choose, edit and store a filter; returns (formula, every day, all columns)."""
        own = {f"own:{x['name']}": x for x in af.load(self.sys_config)}
        view = af.ETP if sk.endswith('_etp') else af.STOCKS
        formulas = {BUY: str(self.sys_config.get_value("buy_query", default="(ewo>ewo_ema)"))}
        formulas |= {k: x['formula'] for k, x in own.items()}
        formulas |= {k: f for k, (views, f) in af.BUILTIN.items() if view in views}
        formulas[FREE] = ''
        with st.spinner(t('af.loading')):
            counts = _matcher(f'{sk}.db', self.system_currency).counts(formulas)

        def label(key):
            if key in own:
                name, note = f"★ {own[key]['name']}", own[key]['note']
            else:
                name, note = t(f'af.{key}'), t(f'af.{key}_short')
            n = counts.get(key)
            return name + (f' ({n})' if n is not None and key != FREE else '') + (f' – {note}' if note else '')

        sel_key = f'aa_filter_{sk}'
        chosen = st.session_state.pop(f'aa_filter_next_{sk}', None)     # after saving or deleting
        if chosen:
            st.session_state[sel_key] = chosen
        if st.session_state.get(sel_key) not in formulas:
            st.session_state[sel_key] = BUY
        col_sel, col_save = st.columns([5, 1], vertical_alignment='bottom')
        key = col_sel.selectbox(t('af.choose'), list(formulas), format_func=label, key=sel_key, help=t('af.choose_help'))
        if len(own.get(key, {}).get('note', '')) > 60:                  # cut off in the selector
            st.caption(own[key]['note'])
        if key in af.BUILTIN:
            st.caption(t(f'af.{key}_note') + ' ' + t('af.no_signal'))
        formula = st.text_area(t('assets.filter_label'), formulas[key], key=f'aa_formula_{sk}_{key}', height=110,
                               help=t('af.formula_help'))
        with col_save.popover(t('af.save'), width='stretch'):
            old = own.get(key, {})
            with st.form(f'aa_save_{sk}_{key}', border=False):
                name = st.text_input(t('af.name'), old.get('name', ''), max_chars=af.MAX_NAME)
                note = st.text_area(t('af.note'), old.get('note', ''), max_chars=af.MAX_NOTE, height=80)
                st.caption(t('af.save_help'))
                if st.form_submit_button(t('af.save'), type='primary'):
                    stored = af.save(self.sys_config, name, note, formula)
                    if stored:
                        st.session_state.pop(f'aa_formula_{sk}_own:{stored}', None)
                        st.session_state[f'aa_filter_next_{sk}'] = f'own:{stored}'
                        st.rerun()
                    st.error(t('af.save_missing'))
            if old and st.button(t('af.delete', name=old['name']), key=f'aa_del_{sk}_{key}'):
                af.delete(self.sys_config, old['name'])
                st.session_state[f'aa_filter_next_{sk}'] = BUY
                st.rerun()
        c1, c2 = st.columns(2)
        every_day = c1.toggle(t('af.every_day'), key=f'aa_days_{sk}', help=t('af.every_day_help', n=af.LIMIT))
        full = c2.toggle(t('af.all_columns'), key=f'aa_full_{sk}', help=t('af.all_columns_help'))
        return formula, every_day, full

    def render(self):
        """Render the full screener: filtered asset table, Excel export, and optional mini-chart grid."""
        db_name = self.db_name
        from tradinglib import data_ready
        if not data_ready.require(sim_db=f'{db_name}.db'):
            return
        _sk = db_name  # session-state key suffix — prevents state collisions between All/ETP views
        formula, every_day, full = self._filter_bar(_sk)
        if every_day and cand.needs_pandas(formula):
            st.info(t('af.every_day_series'))
            return
        try:
            # Surface the message (e.g. "no such column") so an invalid filter formula is
            # diagnosable instead of masked behind a generic "no data" notice.
            with st.spinner(t('af.loading')):
                df = (af.history(formula, f'{db_name}.db', system_currency=self.system_currency) if every_day
                      else _matcher(f'{db_name}.db', self.system_currency).select(formula))
        except Exception as exc:
            st.error(t('af.error', error=exc))
            return
        if df.empty:
            st.info(t('assets.no_data_error'))
        else:
            view = df[af.full_columns(df)] if full else df[af.short_columns(df, formula)]
            st.caption(t('af.hits', n=len(df), day=str(df['Date'].max())[:10], cur=self.system_currency)
                       + (' ' + t('af.cut', n=af.LIMIT) if len(df) >= af.LIMIT else ''))
            event = st.dataframe(
                view if full else _scaled(view),
                hide_index=True,
                width='stretch',
                on_select="rerun",
                selection_mode="single-row",
                column_config=None if full else _column_config(view, self.system_currency),
                # a selected row must not survive a change of the rows
                key=f"aa_asset_table_{_sk}_{hash((formula, every_day, full))}",
            )
            if event.selection.rows and event.selection.rows[0] < len(df):
                row = df.iloc[[event.selection.rows[0]]]
                selected_ticker = row['ticker'].iloc[0]
                if st.session_state.get(f"aa_last_shown_{_sk}") != selected_ticker:
                    st.session_state[f"aa_last_shown_{_sk}"] = selected_ticker
                    self.overlay_chart(row)
            else:
                st.session_state.pop(f"aa_last_shown_{_sk}", None)

            self.export_to_excel(view, button_label=t('assets.download_btn'), file_name='Asset_dataset.xlsx', region=st)
            col_chk, col_sel = st.columns([1, 2])
            show_grid = col_chk.checkbox(t('perf.show_grid'), value=False, key=f'aa_show_grid_{_sk}')
            grid_count = col_sel.selectbox(t('perf.grid_count'), [5, 10, 20], index=1, key=f'aa_grid_count_{_sk}') if show_grid else 10
            if show_grid:
                newest = df[df['Date'] == df['Date'].iloc[0]] if every_day else df
                tickers = newest.sort_values('sortino', ascending=False)['ticker'].head(grid_count)

                renderer = ChartsGridRenderer(columns=2)
                (interval, period, overlays, oszilators) = renderer.get_selectors(self.sys_config)

                with st.spinner(t('assets.spinner'), show_time=True):
                    renderer.render(
                        tickers=tickers,
                        tc=tc,
                        period=period,
                        interval=interval,
                        overlays=overlays,
                        oszilators=oszilators,
                        username=self.username,
                        url=self.url,
                        chart_config=gt.chart_config,
                        name_df=df,
                        name_lookup_col='ticker',
                        name_field='longName',
                        log_exceptions=True,
                    )
