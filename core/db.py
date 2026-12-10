"""Storage layer.

Uses the Postgres database in DATABASE_URL (Supabase) when configured, otherwise a
local SQLite file (handy for running on your own computer).
"""
import hashlib
import os
import re
from urllib.parse import unquote
from datetime import datetime, timezone

import pandas as pd
import streamlit as st
from sqlalchemy import URL, create_engine, inspect, text


def _secret(key, default=None):
    try:
        return st.secrets.get(key, os.environ.get(key, default))
    except Exception:
        return os.environ.get(key, default)


@st.cache_resource
def _engine():
    url = _secret("DATABASE_URL")
    if url:
        return create_engine(parse_db_url(url.strip()), pool_pre_ping=True, pool_size=3, max_overflow=2)
    return create_engine("sqlite:///noon_local.db")


_schema_ready = False  # reset whenever this module is (re)loaded, so new tables/columns get created


def get_engine():
    global _schema_ready
    engine = _engine()
    if not _schema_ready:
        _init(engine)
        _schema_ready = True
    return engine


get_engine.clear = _engine.clear  # used by ui.check_database after a failed connection


def parse_db_url(raw):
    """Build a SQLAlchemy URL from a Postgres URI even when the password contains @ # / : % etc.
    The host is taken after the LAST '@', so special characters in the password need no escaping."""
    _, _, rest = raw.partition("://")
    cred, _, hostpart = rest.rpartition("@")
    user, _, password = cred.partition(":")
    hostport, _, dbname = hostpart.partition("/")
    dbname, _, query = dbname.partition("?")
    host, _, port = hostport.rpartition(":") if ":" in hostport else (hostport, "", "")
    if re.search(r"%[0-9A-Fa-f]{2}", password):  # already URL-encoded
        password = unquote(password)
    return URL.create("postgresql+psycopg2", username=unquote(user), password=password,
                      host=host, port=int(port) if port.isdigit() else None,
                      database=dbname or "postgres",
                      query=dict(p.split("=", 1) for p in query.split("&") if "=" in p))


def is_postgres():
    return get_engine().dialect.name == "postgresql"


BLOB = "BYTEA"


def _init(engine):
    blob = "BYTEA" if engine.dialect.name == "postgresql" else "BLOB"
    stmts = [
        f"""CREATE TABLE IF NOT EXISTS uploads (
            id SERIAL PRIMARY KEY, kind TEXT, filename TEXT, rows INTEGER,
            uploaded_at TEXT, content {blob})""",
        """CREATE TABLE IF NOT EXISTS sales (
            item_nr TEXT PRIMARY KEY, order_nr TEXT, partner_sku TEXT, noon_sku TEXT,
            status TEXT, offer_price DOUBLE PRECISION, brand TEXT, family TEXT,
            fulfillment TEXT, order_ts TEXT, delivered_ts TEXT, upload_id INTEGER)""",
        """CREATE TABLE IF NOT EXISTS transactions (
            row_hash TEXT PRIMARY KEY, order_nr TEXT, item_nr TEXT, partner_sku TEXT, noon_sku TEXT, title TEXT,
            tx_type TEXT, tx_date TEXT, order_date TEXT,
            net_proceeds DOUBLE PRECISION, referral DOUBLE PRECISION, fulfillment_fee DOUBLE PRECISION,
            shipping_credit DOUBLE PRECISION, other_fees DOUBLE PRECISION, subsidies DOUBLE PRECISION,
            others DOUBLE PRECISION, non_order DOUBLE PRECISION, total DOUBLE PRECISION, upload_id INTEGER)""",
        """CREATE TABLE IF NOT EXISTS products (
            odoo_id INTEGER PRIMARY KEY, default_code TEXT, barcode TEXT, noon_ref TEXT, name TEXT,
            cost DOUBLE PRECISION, qty_on_hand DOUBLE PRECISION, list_price DOUBLE PRECISION,
            tax_rate DOUBLE PRECISION, category TEXT, synced_at TEXT)""",
        """CREATE TABLE IF NOT EXISTS noon_stock (
            row_hash TEXT PRIMARY KEY, snapshot_at TEXT, partner_sku TEXT, noon_sku TEXT, title TEXT,
            brand TEXT, family TEXT, warehouse_code TEXT, inventory_type TEXT, reason_code TEXT,
            qty DOUBLE PRECISION, upload_id INTEGER)""",
        """CREATE TABLE IF NOT EXISTS odoo_packs (
            sku TEXT PRIMARY KEY, odoo_id INTEGER, qty DOUBLE PRECISION, synced_at TEXT)""",
        """CREATE TABLE IF NOT EXISTS sku_map (
            partner_sku TEXT PRIMARY KEY, odoo_ref TEXT, pack_qty INTEGER)""",
        "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)",
        """CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY, name TEXT, role TEXT, accounts TEXT, pages TEXT, active INTEGER,
            pw_hash TEXT, created_at TEXT, last_login TEXT)""",
        """CREATE TABLE IF NOT EXISTS shipments (
            shipment_key TEXT PRIMARY KEY, asn TEXT, account TEXT, ship_date TEXT, filename TEXT,
            created_by TEXT, created_at TEXT, closed INTEGER)""",
        """CREATE TABLE IF NOT EXISTS shipment_lines (
            line_key TEXT PRIMARY KEY, shipment_key TEXT, noon_sku TEXT, partner_sku TEXT, qty DOUBLE PRECISION,
            brand TEXT, family TEXT)""",
        # small summary of the daily sales export (one row per item, no file kept); feeds the stock forecast
        """CREATE TABLE IF NOT EXISTS daily_sales (
            row_key TEXT PRIMARY KEY, account TEXT, item_nr TEXT, order_day TEXT, partner_sku TEXT, noon_sku TEXT,
            fulfillment TEXT, status TEXT, offer_price DOUBLE PRECISION, brand TEXT, family TEXT,
            upload_id INTEGER)""",
        # noon catalog export per account: names, family, brand, barcodes, current price (no file kept)
        """CREATE TABLE IF NOT EXISTS noon_catalog (
            row_key TEXT PRIMARY KEY, account TEXT, noon_sku TEXT, partner_sku TEXT, title TEXT, brand TEXT,
            family TEXT, barcodes TEXT, active_price DOUBLE PRECISION, noon_status TEXT, is_active TEXT,
            upload_id INTEGER)""",
        # noon GRN (goods received) per ASN and SKU
        """CREATE TABLE IF NOT EXISTS grn_lines (
            line_key TEXT PRIMARY KEY, account TEXT, asn TEXT, warehouse TEXT, grn_date TEXT, noon_sku TEXT,
            partner_sku TEXT, qty DOUBLE PRECISION, upload_id INTEGER)""",
    ]
    if engine.dialect.name != "postgresql":
        stmts[0] = stmts[0].replace("SERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
    with engine.begin() as con:
        for s in stmts:
            con.execute(text(s))
    # columns added after the first release (databases created earlier get them here)
    new_cols = {"products": {"last_purchase_price": "DOUBLE PRECISION", "last_purchase_date": "TEXT",
                             "last_vendor": "TEXT", "last_po": "TEXT"},
                "noon_stock": {"weight": "DOUBLE PRECISION", "volumetric_weight": "DOUBLE PRECISION",
                               "size_tier": "TEXT", "account": "TEXT"},
                "sales": {"account": "TEXT"}, "transactions": {"account": "TEXT"},
                "shipments": {"warehouse": "TEXT", "delivery_date": "TEXT", "qty_expected": "DOUBLE PRECISION",
                              "qty_delivered": "DOUBLE PRECISION", "grn_date": "TEXT", "source": "TEXT"},
                "uploads": {"account": "TEXT", "uploaded_by": "TEXT"}}
    insp = inspect(engine)
    with engine.begin() as con:
        for table, cols in new_cols.items():
            have = {c["name"] for c in insp.get_columns(table)}
            for col, typ in cols.items():
                if col not in have:
                    con.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {typ}"))
        # rows from before multi-account support belong to the first account
        for table in ("sales", "transactions", "noon_stock", "uploads"):
            con.execute(text(f"UPDATE {table} SET account = '122300' WHERE account IS NULL"))


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def read(sql, **params):
    with get_engine().connect() as con:
        return pd.read_sql(text(sql), con, params=params)


def execute(sql, **params):
    with get_engine().begin() as con:
        con.execute(text(sql), params)
    changed()


STOCK_TABLES = ["noon_stock", "shipment_lines", "shipments", "grn_lines", "daily_sales"]


def reset_stock():
    """Delete all noon stock snapshots, shipments, GRNs and the daily sales summary (all accounts),
    with their upload records. Monthly sales, transactions, Odoo data, users and settings are kept."""
    with get_engine().begin() as con:
        for t in STOCK_TABLES:
            con.execute(text(f"DELETE FROM {t}"))
        con.execute(text("DELETE FROM uploads WHERE kind IN ('noon_stock', 'grn', 'daily_sales')"))
    changed()


def save_upload(kind, filename, content, rows, account, uploaded_by=None):
    with get_engine().begin() as con:
        r = con.execute(
            text("INSERT INTO uploads (kind, filename, rows, uploaded_at, content, account, uploaded_by) "
                 "VALUES (:k, :f, :r, :t, :c, :a, :b) RETURNING id"),
            dict(k=kind, f=filename, r=rows, t=now(), c=content, a=account, b=uploaded_by),
        )
        return r.scalar()


def upsert(df, table, key):
    """Replace rows with the same key, then insert. Works on Postgres and SQLite."""
    if df.empty:
        return 0
    df = df.drop_duplicates(subset=[key], keep="last")
    keys = df[key].astype(str).tolist()
    with get_engine().begin() as con:
        for i in range(0, len(keys), 500):
            chunk = keys[i:i + 500]
            ph = ",".join(f":k{j}" for j in range(len(chunk)))
            con.execute(text(f"DELETE FROM {table} WHERE {key} IN ({ph})"),
                        {f"k{j}": v for j, v in enumerate(chunk)})
        df.to_sql(table, con, if_exists="append", index=False, method="multi", chunksize=500)
    changed()
    return len(df)


def replace_table(df, table):
    with get_engine().begin() as con:
        con.execute(text(f"DELETE FROM {table}"))
        if not df.empty:
            df.to_sql(table, con, if_exists="append", index=False, method="multi", chunksize=500)
    changed()


def delete_upload(upload_id):
    with get_engine().begin() as con:
        for t in ("sales", "transactions", "noon_stock", "daily_sales", "grn_lines", "noon_catalog"):
            con.execute(text(f"DELETE FROM {t} WHERE upload_id = :i"), dict(i=upload_id))
        con.execute(text("DELETE FROM uploads WHERE id = :i"), dict(i=upload_id))
    changed()


@st.cache_data(ttl=3600, show_spinner=False)
def _all_settings():
    df = read("SELECT key, value FROM settings")
    return dict(zip(df["key"], df["value"]))


def get_setting(key, default=None):
    return _all_settings().get(key, default)  # one query for all settings, cached until something is saved


def set_setting(key, value):
    with get_engine().begin() as con:
        con.execute(text("DELETE FROM settings WHERE key = :k"), dict(k=key))
        con.execute(text("INSERT INTO settings (key, value) VALUES (:k, :v)"), dict(k=key, v=str(value)))
    changed()


def changed():
    """Data was written: drop every cached result so all pages show fresh numbers."""
    st.cache_data.clear()


def row_hash(values):
    return hashlib.sha1("|".join(map(str, values)).encode()).hexdigest()
