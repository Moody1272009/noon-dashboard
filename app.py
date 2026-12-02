import importlib
import os
import sys

import streamlit as st

# Streamlit Cloud re-runs the page files after a GitHub update but keeps already-imported
# modules in memory. Reload our own modules when their files change (or on the first run
# after an update) so pages never call functions the old in-memory copy does not have.
_ROOT = os.path.dirname(os.path.abspath(__file__))
for _name in ["core.db", "core.noon_fees", "core.ingest", "core.odoo", "core.calc", "core.ui"]:
    _mod = sys.modules.get(_name)
    if _mod is None:
        continue
    _mtime = os.path.getmtime(os.path.join(_ROOT, *_name.split(".")) + ".py")
    if getattr(_mod, "__loaded_mtime__", None) != _mtime:
        _mod = importlib.reload(_mod)
        _mod.__loaded_mtime__ = _mtime

st.set_page_config(page_title="Noon Dashboard", page_icon="🟡", layout="wide")

nav = st.navigation([
    st.Page("views/dashboard.py", title="Noon Dashboard", icon="🟡", default=True),
    st.Page("views/inventory.py", title="Inventory", icon="📦", url_path="Inventory"),
    st.Page("views/pricing.py", title="Pricing", icon="💰", url_path="Pricing"),
    st.Page("views/upload_odoo.py", title="Upload and Odoo", icon="🔗", url_path="Upload_and_Odoo"),
])
nav.run()
