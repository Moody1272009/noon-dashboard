"""Users, roles and permissions.

Passwords are stored as salted PBKDF2-SHA256 hashes (never in clear text).
APP_PASSWORD in Streamlit secrets always lets user `admin` in as Admin (first login / emergency access).
"""
import hashlib
import hmac
import os

import pandas as pd
import streamlit as st

from core import accounts, db

PAGES = {
    "dashboard": "Noon Dashboard",
    "inventory": "Inventory",
    "pricing": "Pricing",
    "upload": "Upload and Odoo",
}

ROLES = {
    "admin": {"label": "Admin", "pages": list(PAGES) + ["users"],
              "actions": {"upload", "upload_stock", "shipments", "daily", "sku_map", "odoo_sync", "delete",
                          "settings", "users", "stock_settings", "price_comp", "deal"}},
    "manager": {"label": "Manager", "pages": ["inventory", "pricing", "upload"],
                "actions": {"upload", "upload_stock", "shipments", "daily", "sku_map", "stock_settings", "price_comp", "deal"}},
    "pricing": {"label": "Pricing", "pages": ["dashboard", "pricing"], "actions": {"daily", "price_comp", "deal"}},
    "warehouse": {"label": "Warehouse / شحنات", "pages": ["inventory"], "actions": {"upload_stock", "shipments"}},
    "viewer": {"label": "Viewer", "pages": None, "actions": set()},  # pages chosen per user
}

ITERATIONS = 200_000


def hash_password(password, salt=None):
    salt = salt or os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS).hex()
    return f"pbkdf2${ITERATIONS}${salt}${digest}"


def check_password(password, stored):
    try:
        _, it, salt, digest = stored.split("$")
        test = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(it)).hex()
        return hmac.compare_digest(test, digest)
    except Exception:
        return False


# ---------------------------------------------------------------- users table
def list_users():
    return db.read("SELECT username, name, role, accounts, pages, active, created_at, last_login FROM users "
                   "ORDER BY username")


def get_user(username):
    df = db.read("SELECT * FROM users WHERE lower(username) = lower(:u)", u=username.strip())
    return df.iloc[0].to_dict() if len(df) else None


def save_user(username, name, role, accounts_list, pages_list, active, password=None):
    username = username.strip().lower()
    existing = get_user(username)
    pw = hash_password(password) if password else (existing or {}).get("pw_hash")
    if not pw:
        raise ValueError("لازم تكتب باسورد للمستخدم الجديد.")
    row = pd.DataFrame([{
        "username": username, "name": name.strip() or username, "role": role,
        "accounts": ",".join(accounts_list) or "*", "pages": ",".join(pages_list),
        "active": 1 if active else 0, "pw_hash": pw,
        "created_at": (existing or {}).get("created_at") or db.now(),
        "last_login": (existing or {}).get("last_login"),
    }])
    db.upsert(row, "users", "username")


# ---------------------------------------------------------------- session
def current_user():
    return st.session_state.get("user")


def login(username, password):
    username = (username or "").strip().lower()
    master = db._secret("APP_PASSWORD")
    if username == "admin" and master and hmac.compare_digest(password, master):
        user = {"username": "admin", "name": "Admin", "role": "admin", "accounts": "*", "pages": ""}
    else:
        u = get_user(username) if username else None
        if not u or not int(u.get("active") or 0) or not check_password(password, u.get("pw_hash") or ""):
            return False
        user = {k: u[k] for k in ["username", "name", "role", "accounts", "pages"]}
        with db.get_engine().begin() as con:  # no cache clear for a login timestamp
            con.execute(db.text("UPDATE users SET last_login = :t WHERE username = :u"), dict(t=db.now(), u=username))
    st.session_state["user"] = user
    st.session_state["auth_ok"] = True
    return True


def logout():
    for k in ["user", "auth_ok", "account"]:
        st.session_state.pop(k, None)


def require_login():
    if current_user():
        return
    if not db._secret("APP_PASSWORD") and db.read("SELECT COUNT(*) AS n FROM users").iloc[0, 0] == 0:
        # local / first run without any password configured
        st.session_state["user"] = {"username": "admin", "name": "Admin", "role": "admin", "accounts": "*",
                                    "pages": ""}
        return
    st.markdown("## 🔒 Noon Dashboard")
    with st.form("login"):
        u = st.text_input("اسم المستخدم", value="")
        p = st.text_input("الباسورد", type="password")
        if st.form_submit_button("دخول"):
            if login(u, p):
                st.rerun()
            st.error("اسم المستخدم أو الباسورد غلط، أو المستخدم موقوف.")
    st.caption("أول دخول: اسم المستخدم `admin` والباسورد هو APP_PASSWORD.")
    st.stop()


# ---------------------------------------------------------------- permissions
def role():
    return (current_user() or {}).get("role", "viewer")


def can(action):
    return action in ROLES.get(role(), ROLES["viewer"])["actions"]


def allowed_pages():
    u = current_user() or {}
    pages = ROLES.get(role(), ROLES["viewer"])["pages"]
    if pages is None:
        pages = [p for p in (u.get("pages") or "").split(",") if p in PAGES]
    return pages


def allowed_accounts():
    acc = (current_user() or {}).get("accounts") or "*"
    if acc.strip() == "*":
        return list(accounts.ACCOUNTS)
    return [a for a in acc.split(",") if a in accounts.ACCOUNTS]


def username():
    return (current_user() or {}).get("username", "")
