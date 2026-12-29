import os
import re
import sqlite3
import pandas as pd
import streamlit as st
from tradinglib import tools
from tradinglib import ticker_tools as tt
from tradinglib.utils import DataUtils
from tradinglib.tools import open_db
from tradinglib.submenu import submenu_layout
from tradinglib.i18n import t
import io


class SQLiteEditor(tt.TickerTools):

    def __init__(self, db_path="asset_simulation_.db"):
        """Initialize the SQLite editor and resolve the full database file path."""
        self.db_path = tools.Tools().get_path(path="database", file_name=db_path)

    def set_database(self, db_path):
        """Resolve and update the active database file path."""
        self.db_path = tools.Tools().get_path(path="database", file_name=db_path)

    @staticmethod
    def _db_alias(file_path: str) -> str:
        """Derive a valid SQLite identifier from a database file path."""
        name = os.path.splitext(os.path.basename(file_path))[0]
        name = re.sub(r'[^a-zA-Z0-9]', '_', name).strip('_') or 'db'
        return ('_' + name) if name[0].isdigit() else name

    def _discover_dbs(self) -> dict:
        """Return {alias: full_path} for all *.db files in the database folder, excluding the primary DB."""
        db_dir = os.path.dirname(self.db_path)
        result = {}
        try:
            for fname in sorted(os.listdir(db_dir)):
                if not fname.endswith('.db'):
                    continue
                full = os.path.join(db_dir, fname)
                if full == self.db_path:
                    continue
                alias = self._db_alias(full)
                base, i = alias, 2
                while alias in result:
                    alias, i = f"{base}_{i}", i + 1
                result[alias] = full
        except Exception:
            pass
        return result

    def list_tables(self):
        """Return a list of all table names in the current database."""
        if not os.path.exists(self.db_path):        # fresh installation
            return []
        try:
            conn = open_db(self.db_path, readonly=True)
        except Exception as e:
            self.main.error(t("sqled.err_generic", e=e))
            return []
        try:
            query = "SELECT name FROM sqlite_master WHERE type='table';"
            tables = pd.read_sql_query(query, conn)["name"].tolist()
            return tables
        except Exception as e:
            self.main.error(t("sqled.err_tables", e=e))
            return []
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def list_columns(self, table_name):
        """Return a list of column names for table_name via PRAGMA table_info."""
        conn = open_db(self.db_path, readonly=True)
        try:
            query = f"PRAGMA table_info({table_name});"
            columns = pd.read_sql_query(query, conn)["name"].tolist()
            return columns
        except Exception as e:
            self.main.error(t("sqled.err_columns", e=e))
            return []
        finally:
            conn.close()

    def _schema_attached(self, alias: str, path: str) -> dict:
        """Return {table: [columns]} for all tables in an attached database."""
        conn = open_db(self.db_path, readonly=True)
        try:
            conn.execute(f"ATTACH DATABASE ? AS {alias}", (path,))
            rows = conn.execute(
                f"SELECT name FROM {alias}.sqlite_master WHERE type='table';"
            ).fetchall()
            schema = {}
            for (tname,) in rows:
                try:
                    col_rows = conn.execute(
                        f"PRAGMA {alias}.table_info('{tname}');"
                    ).fetchall()
                    schema[tname] = [r[1] for r in col_rows]
                except Exception:
                    schema[tname] = []
            return schema
        except Exception:
            return {}
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def execute_query(self, query, attached_dbs=None):
        """Execute a SQL query with optional additional databases ATTACHed."""
        conn = open_db(self.db_path)
        try:
            if attached_dbs:
                for alias, path in attached_dbs.items():
                    conn.execute(f"ATTACH DATABASE ? AS {alias}", (path,))
            if query.strip().upper().startswith(("SELECT", "PRAGMA", "WITH")):
                return pd.read_sql_query(query, conn)
            cursor = conn.cursor()
            cursor.execute(query)
            conn.commit()
            self.main.success(t("sqled.query_ok"))
            return None
        except Exception as e:
            self.main.error(t("sqled.query_failed", e=e))
            return None
        finally:
            conn.close()

    def update_table(self, df, table_name):
        """Replace all rows in table_name with the contents of df."""
        conn = open_db(self.db_path)
        try:
            conn.execute(f"DELETE FROM {table_name}")
            df.to_sql(table_name, conn, if_exists="append", index=False)
            conn.commit()
            self.main.success(t("sqled.saved"))
        except Exception as e:
            self.main.error(t("sqled.save_failed", e=e))
        finally:
            conn.close()

    def _query_templates(self, selected_table: str, attached_dbs: dict, attached_schemas: dict) -> dict:
        """Build cross-DB query templates based on selected table and attached database schemas."""
        pt = selected_table or "table"
        attached = set(attached_dbs.keys())
        known = {"asset_info", "yf_tickers"}
        tpl = {}

        if "asset_info" in attached:
            ai_table = next(iter(attached_schemas.get("asset_info", {"asset_info": []})), "asset_info")
            tpl[t("sqled.tpl_company")] = (
                f"SELECT t.*, ai.longName, ai.sector, ai.country, ai.marketCap\n"
                f"FROM {pt} t\n"
                f"JOIN asset_info.{ai_table} ai ON t.ticker = ai.ticker\n"
                f"ORDER BY ai.longName\n"
                f"LIMIT 50;"
            )

        if "yf_tickers" in attached:
            schema_yf = attached_schemas.get("yf_tickers", {})
            if "stock_indices" in schema_yf and "indices" in schema_yf:
                tpl[t("sqled.tpl_by_index")] = (
                    f"SELECT t.ticker, i.name AS market\n"
                    f"FROM {pt} t\n"
                    f"JOIN yf_tickers.stock_indices si ON t.ticker = si.Ticker\n"
                    f"JOIN yf_tickers.indices i ON si.index_id = i.id\n"
                    f"WHERE i.name = '^SPX'\n"
                    f"LIMIT 50;"
                )
                tpl[t("sqled.tpl_memberships")] = (
                    f"SELECT t.ticker, GROUP_CONCAT(i.name, ', ') AS markets\n"
                    f"FROM {pt} t\n"
                    f"JOIN yf_tickers.stock_indices si ON t.ticker = si.Ticker\n"
                    f"JOIN yf_tickers.indices i ON si.index_id = i.id\n"
                    f"GROUP BY t.ticker\n"
                    f"ORDER BY t.ticker\n"
                    f"LIMIT 50;"
                )

        if "asset_info" in attached and "yf_tickers" in attached:
            ai_table = next(iter(attached_schemas.get("asset_info", {"asset_info": []})), "asset_info")
            schema_yf = attached_schemas.get("yf_tickers", {})
            if "stock_indices" in schema_yf and "indices" in schema_yf:
                tpl[t("sqled.tpl_full")] = (
                    f"SELECT t.ticker, ai.longName, ai.sector, ai.country,\n"
                    f"       GROUP_CONCAT(i.name, ', ') AS markets\n"
                    f"FROM {pt} t\n"
                    f"JOIN asset_info.{ai_table} ai ON t.ticker = ai.ticker\n"
                    f"LEFT JOIN yf_tickers.stock_indices si ON t.ticker = si.Ticker\n"
                    f"LEFT JOIN yf_tickers.indices i ON si.index_id = i.id\n"
                    f"GROUP BY t.ticker\n"
                    f"ORDER BY ai.sector, ai.longName\n"
                    f"LIMIT 100;"
                )

        # Simulation DBs in attached → cross-sim queries
        sim_aliases = [a for a in attached if "simulation" in a or a.startswith("sim_")]
        for sim_alias in sim_aliases[:1]:
            sim_schema = attached_schemas.get(sim_alias, {})
            sim_table = next(iter(sim_schema), None)
            if sim_table and "asset_info" in attached:
                ai_table = next(iter(attached_schemas.get("asset_info", {"asset_info": []})), "asset_info")
                tpl[t("sqled.tpl_top_sortino", db=f"{sim_alias}.{sim_table}")] = (
                    f"SELECT s.ticker, s.Date, ai.longName, ai.sector,\n"
                    f"       s.sortino, s.ewo, s.rsi, s.adx\n"
                    f"FROM {sim_alias}.{sim_table} s\n"
                    f"JOIN asset_info.{ai_table} ai ON s.ticker = ai.ticker\n"
                    f"WHERE s.sortino > 0\n"
                    f"ORDER BY s.sortino DESC\n"
                    f"LIMIT 100;"
                )
            if len(sim_aliases) > 1:
                other = sim_aliases[1]
                other_table = next(iter(attached_schemas.get(other, {})), None)
                if sim_table and other_table:
                    # One row per ticker and day: compare the latest row of each
                    # ticker (SQLite takes bare columns from the MAX(Date) row).
                    # MATERIALIZED: each side is grouped once (40 s -> 17 s measured).
                    tpl[t("sqled.tpl_compare", a=sim_alias, b=other)] = (
                        f"WITH a AS MATERIALIZED (\n"
                        f"  SELECT ticker, sortino, MAX(Date) AS Date\n"
                        f"  FROM {sim_alias}.{sim_table} GROUP BY ticker),\n"
                        f"b AS MATERIALIZED (\n"
                        f"  SELECT ticker, sortino, MAX(Date) AS Date\n"
                        f"  FROM {other}.{other_table} GROUP BY ticker)\n"
                        f"SELECT a.ticker, a.Date AS date_{sim_alias},\n"
                        f"       a.sortino AS sortino_{sim_alias},\n"
                        f"       b.Date AS date_{other}, b.sortino AS sortino_{other},\n"
                        f"       (a.sortino - b.sortino) AS diff\n"
                        f"FROM a JOIN b ON a.ticker = b.ticker\n"
                        f"ORDER BY diff DESC\n"
                        f"LIMIT 50;"
                    )

        # Generic templates for unknown attached DBs (not asset_info/yf_tickers/sim)
        for alias in sorted(attached - known - set(sim_aliases)):
            schema = attached_schemas.get(alias, {})
            for tname in list(schema.keys())[:3]:
                tpl[f"JOIN {alias}.{tname}"] = (
                    f"SELECT t.*, j.*\n"
                    f"FROM {pt} t\n"
                    f"JOIN {alias}.{tname} j ON t.ticker = j.ticker\n"
                    f"LIMIT 50;"
                )

        return tpl

    def render_editor(self, width_pct=None):
        """Render the SQLite editor UI with multi-database ATTACH support.

        *width_pct*: menu width in percent of the page (submenu.menu_ratio);
        None keeps the default narrow menu.
        """
        frame = st.empty()
        (self.sb, self.main) = submenu_layout("sqlite", frame, width_pct=width_pct)

        # --- Primary database ---
        db_path_input = self.main.text_input(t("sqled.primary_db"), value=self.db_path)
        if db_path_input != self.db_path:
            self.set_database(db_path_input)

        tables = self.list_tables()
        selected_table = None
        if tables:
            selected_table = self.sb.selectbox(t("sqled.table"), tables)
            if selected_table:
                columns = self.list_columns(selected_table)
                self.sb.caption(", ".join(columns))

        # --- Attach additional DBs ---
        self.sb.divider()
        self.sb.markdown(t("sqled.attach_header"))
        known_dbs = self._discover_dbs()
        label_to_alias = {
            f"{alias}  ({os.path.basename(path)})": alias
            for alias, path in known_dbs.items()
        }
        chosen_labels = self.sb.multiselect(t("sqled.attach_label"), list(label_to_alias.keys()))
        attached_dbs = {
            label_to_alias[lbl]: known_dbs[label_to_alias[lbl]]
            for lbl in chosen_labels
        }

        # Load schema of all attached DBs once
        attached_schemas = {
            alias: self._schema_attached(alias, path)
            for alias, path in attached_dbs.items()
        }

        # Sidebar: tables + columns per attached DB
        for alias, schema in attached_schemas.items():
            with self.sb.expander(f"[{alias}]", expanded=False):
                for tname, cols in schema.items():
                    st.markdown(f"**{tname}**")
                    st.caption(", ".join(cols) if cols else "–")

        # --- Session state ---
        if 'recent_queries' not in st.session_state:
            st.session_state['recent_queries'] = []
        if 'query_result' not in st.session_state:
            st.session_state['query_result'] = None

        def update_recent_queries(q):
            if q and q not in st.session_state['recent_queries']:
                st.session_state['recent_queries'].insert(0, q)
                if len(st.session_state['recent_queries']) > 10:
                    st.session_state['recent_queries'].pop()

        # --- Query templates (only when DBs are attached) ---
        default_query = f"SELECT * FROM {selected_table} LIMIT 20;" if selected_table else ""
        if attached_dbs:
            templates = self._query_templates(selected_table, attached_dbs, attached_schemas)
            if templates:
                options = [None] + list(templates.keys())
                chosen = self.main.selectbox(t("sqled.template"), options,
                                             format_func=lambda x: t("sqled.own_query") if x is None else x)
                if chosen is not None:
                    default_query = templates[chosen]

        # --- Recent queries ---
        selected_query = self.main.selectbox(
            t("sqled.recent"),
            options=[""] + st.session_state['recent_queries'],
            format_func=lambda x: t("sqled.choose_query") if x == "" else x,
        )

        # --- Query input ---
        query = self.main.text_area(
            t("sqled.query"),
            value=selected_query or default_query,
            height=150,
        )

        if self.main.button(t("sqled.run")):
            update_recent_queries(query)
            data = self.execute_query(query, attached_dbs or None)
            if data is not None:
                st.session_state['query_result'] = data

        # --- Result ---
        if st.session_state['query_result'] is not None:
            self.main.write(t("sqled.result"))
            edited_data = self.main.data_editor(
                st.session_state['query_result'], use_container_width=True
            )
            buffer = DataUtils.get_bin_excel_data(edited_data)
            self.main.download_button(
                label=t("sqled.download"),
                data=buffer,
                file_name="table_backup.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
            table_name = self.main.text_input(t("sqled.save_table"))
            if self.main.button(t("sqled.save")):
                if table_name:
                    self.update_table(edited_data, table_name)
                else:
                    self.main.error(t("sqled.need_table"))
