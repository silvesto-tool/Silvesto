"""Shared left sub-menu layout (tradinglib/submenu.py).

Checked headless with AppTest: the menu buttons sit inside the keyed container
whose CSS class scopes the left alignment, buttons outside it are untouched,
the style goes to the event container (no layout space, does not clobber an
st.empty() parent), and the CSS stays theme-neutral (no colours).
"""
import os
import re
import textwrap

from tradinglib import submenu

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run(tmp_path, body):
    from streamlit.testing.v1 import AppTest
    script = tmp_path / "app.py"
    script.write_text(
        f"import sys\nsys.path.insert(0, {ROOT!r})\n" + textwrap.dedent(body),
        encoding="utf-8")
    at = AppTest.from_file(str(script), default_timeout=60).run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def _find_block(node, key_suffix):
    proto = getattr(node, "proto", None)
    if proto is not None and str(getattr(proto, "id", "")).endswith(key_suffix):
        return node
    children = getattr(node, "children", None)
    if isinstance(children, dict):
        for child in children.values():
            found = _find_block(child, key_suffix)
            if found is not None:
                return found
    return None


def _buttons(node):
    out = []
    if getattr(node, "type", "") == "button":
        out.append(node.key)
    children = getattr(node, "children", None)
    if isinstance(children, dict):
        for child in children.values():
            out.extend(_buttons(child))
    return out


def test_ratio_is_narrower_than_before():
    menu, gap, main = submenu.SUBMENU_RATIO
    assert menu / sum(submenu.SUBMENU_RATIO) < 1 / 5.1   # old [1, 0.1, 4]
    assert main / sum(submenu.SUBMENU_RATIO) > 4 / 5.1


def test_css_is_scoped_and_theme_neutral():
    css = re.sub(r"</?style>", "", submenu._CSS)
    # selectors of one rule are separated by comma + newline (commas inside :is() stay)
    selectors = [s.strip() for block in re.findall(r"([^{}]+)\{", css)
                 for s in re.split(r",\s*\n", block)]
    assert selectors and all(s.startswith('[class*="st-key-submenu_"]') for s in selectors)
    declarations = re.findall(r"([a-z-]+)\s*:", re.sub(r"[^{}]*\{", "{", css))
    assert set(declarations) <= {"justify-content", "text-align"}


def test_menu_buttons_inside_keyed_container(tmp_path):
    at = _run(tmp_path, """
        import streamlit as st
        from tradinglib.submenu import submenu_layout
        frame = st.empty()
        menu, main = submenu_layout("probe", frame)
        menu.button("A", key="a", width="stretch", type="primary")
        with menu:
            st.button("B", key="b", width="stretch")
        main.write("main body")
        st.button("outside", key="c")
    """)
    block = _find_block(at._tree, "-submenu_probe")
    assert block is not None
    assert _buttons(block) == ["a", "b"]
    # the st.empty() parent still holds the columns (style did not replace it)
    assert [m.value for m in at.markdown] == ["main body"]
    # style-only html lands in the event container, not in the page
    assert len(at._tree.children[2].children) == 1  # event container
    cols = [c for c in at.columns]
    weights = [round(c.weight, 4) for c in cols]
    total = sum(submenu.SUBMENU_RATIO)
    assert weights == [round(w / total, 4) for w in submenu.SUBMENU_RATIO]


def test_layout_inside_fragment(tmp_path):
    at = _run(tmp_path, """
        import streamlit as st
        from tradinglib.submenu import submenu_layout

        @st.fragment
        def body():
            menu, main = submenu_layout("frag")
            with menu:
                st.button("Job", key="job")
            with main:
                st.write("jobs")
        body()
    """)
    assert _buttons(_find_block(at._tree, "-submenu_frag")) == ["job"]


def test_edge_scores_menu_uses_submenu(tmp_path):
    at = _run(tmp_path, """
        import streamlit as st
        from tradinglib import i18n, edge_scores_page as esp
        i18n.load_language("de")

        def fake(username, side):
            side.button("refresh", key="_side_refresh")
            st.write("card body")

        esp.CARDS[:] = [(k, lk, ic, fake if fn is not None else None)
                        for k, lk, ic, fn in esp.CARDS]
        esp.EdgeScoresPage(username="karl").render()
    """)
    keys = _buttons(_find_block(at._tree, "-submenu_edge"))
    assert "_edge_btn_overview" in keys and "_side_refresh" in keys
    active = [b for b in at.button if b.key == "_edge_btn_overview"][0]
    assert active.proto.type == "primary"
