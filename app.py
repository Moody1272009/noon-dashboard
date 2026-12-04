import importlib
import os
import sys

import streamlit as st

# Streamlit Cloud re-runs the page files after a GitHub update but keeps already-imported
# modules in memory. Reload our own modules when their files change (or on the first run
# after an update) so pages never call functions the old in-memory copy does not have.
_ROOT = os.path.dirname(os.path.abspath(__file__))
for _name in ["core.db", "core.accounts", "core.auth", "core.noon_fees", "core.ingest", "core.odoo", "core.calc", "core.shipments", "core.ui"]:
    _mod = sys.modules.get(_name)
    if _mod is None:
        continue
    _mtime = os.path.getmtime(os.path.join(_ROOT, *_name.split(".")) + ".py")
    if getattr(_mod, "__loaded_mtime__", None) != _mtime:
        _mod = importlib.reload(_mod)
        _mod.__loaded_mtime__ = _mtime

st.set_page_config(page_title="Noon Dashboard", page_icon="🟡", layout="wide")

from core import accounts, auth  # noqa: E402

PAGE_DEFS = {
    "dashboard": ("views/dashboard.py", "Noon Dashboard", "🟡", None),
    "inventory": ("views/inventory.py", "Inventory", "📦", "Inventory"),
    "pricing": ("views/pricing.py", "Pricing", "💰", "Pricing"),
    "upload": ("views/upload_odoo.py", "Upload and Odoo", "🔗", "Upload_and_Odoo"),
    "users": ("views/users.py", "المستخدمين", "👥", "Users"),
}
user = auth.current_user()
allowed = auth.allowed_pages() if user else []
has_account = user is not None and accounts.current() is not None and accounts.current() in auth.allowed_accounts()
first = next((k for k in PAGE_DEFS if k in allowed and k != "users"), None)

pages = [st.Page("views/accounts.py", title="الحسابات", icon="🏠", url_path="Accounts",
                 default=not (has_account and first))]
for key, (path, title, icon, url) in PAGE_DEFS.items():
    if key in allowed:
        kw = {"url_path": url} if url else {}
        if key == first and has_account:
            kw = {"default": True}
        elif not url:
            kw = {"url_path": key.capitalize()}
        pages.append(st.Page(path, title=title, icon=icon, **kw))
# Until an account is opened only the accounts page is shown in the menu.
nav = st.navigation(pages, position="sidebar" if has_account else "hidden")
nav.run()
