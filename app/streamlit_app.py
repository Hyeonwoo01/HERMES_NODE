"""SYNAPSE-H web app — Streamlit entry point.

Opens on the transfer nurse's page. A quiet link leads to the check area, which holds every other page.

Run from the repository root:  streamlit run app/streamlit_app.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

import common  # noqa: E402
import layout  # noqa: E402

st.set_page_config(page_title="SYNAPSE-H", page_icon="🚑", layout="wide")
common.init_state()
common.inject_css()
st.html(layout.CSS)
common.require_login()

VIEWS = Path(__file__).parent / "views"
user = st.Page(VIEWS / "transfer.py", title="환자 전원", default=True)
checks = [st.Page(VIEWS / file, title=name) for links in layout.MENU.values() for file, name in links]
page = st.navigation([user, *checks], position="hidden")
if page is not user:
    layout.check_area()
page.run()
