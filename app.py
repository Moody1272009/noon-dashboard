import importlib
import os
import sys

import streamlit as st

# Streamlit Cloud re-runs the page files after a GitHub update but keeps already-imported
# modules in memory. Reload our own modules when their files change (or on the first run
# after an update) so pages never call functions the old in-memory copy does not have.
_ROOT = os.path.dirname(os.path.abspath(__file__))
for _name in ["core.db", "core.accounts", "core.noon_fees", "core.ingest", "core.odoo", "core.calc", "core.ui"]:
    _mod = sys.modules.get(_name)
    if _mod is None:
        continue
    _mtime = os.path.getmtime(os.path.join(_ROOT, *_name.split(".")) + ".py")
    if getattr(_mod, "__loaded_mtime__", None) != _mtime:
        _mod = importlib.reload(_mod)
        _mod.__loaded_mtime__ = _mtime

st.set_page_config(page_title="Noon Dashboard", page_icon="🟡", layout="wide")

from core import accounts  # noqa: E402

has_account = accounts.current() is not None
pages = [
    st.Page("views/accounts.py", title="الحسابات", icon="🏠", url_path="Accounts", default=not has_account),
    st.Page("views/dashboard.py", title="Noon Dashboard", icon="🟡", default=has_account),
    st.Page("views/inventory.py", title="Inventory", icon="📦", url_path="Inventory"),
    st.Page("views/pricing.py", title="Pricing", icon="💰", url_path="Pricing"),
    st.Page("views/upload_odoo.py", title="Upload and Odoo", icon="🔗", url_path="Upload_and_Odoo"),
]
# Until an account is opened only the accounts page is shown in the menu.
nav = st.navigation(pages, position="sidebar" if has_account else "hidden")
nav.run()
