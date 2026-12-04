"""Shipments to noon (ASN product lists, e.g. A06743305PN_products.csv) and their receipt tracking.

A shipment is received when the SKU's saleable stock at noon grows. For each SKU:
    gain = saleable now - saleable on the last stock file before the ship date + units sold since then
and the gain is given to that SKU's open shipments oldest first.
"""
import re

import numpy as np
import pandas as pd
import streamlit as st

from core import db
from core.ingest import read_file

SHIP_COLS = {"sku", "qty", "pbarcode_code"}
DEFAULT_LATE_DAYS = 7


def late_days():
    return int(db.get_setting("shipment_late_days", DEFAULT_LATE_DAYS))


def is_shipment(df):
    return SHIP_COLS <= set(df.columns)


def asn_from_name(name):
    m = re.search(r"(A\d{6,}PN)", name, re.I)
    return m.group(1).upper() if m else re.sub(r"(_products)?\.(csv|xlsx)$", "", name, flags=re.I)


def save_shipment(name, content, account, ship_date, user):
    df = read_file(name, content)
    df.columns = [str(c).strip() for c in df.columns]
    if not is_shipment(df):
        raise ValueError("الملف ده مش ملف شحنة من نون (لازم يكون فيه sku و qty و pbarcode_code).")
    asn = asn_from_name(name)
    key = f"{account}:{asn}"
    lines = pd.DataFrame({
        "noon_sku": df["sku"].str.strip(),
        "partner_sku": df["pbarcode_code"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True),
        "qty": pd.to_numeric(df["qty"], errors="coerce").fillna(0),
        "brand": df.get("brand_code"),
        "family": df.get("cluster_code"),
    })
    lines = lines.groupby(["noon_sku", "partner_sku"], as_index=False).agg(
        qty=("qty", "sum"), brand=("brand", "first"), family=("family", "first"))
    lines["shipment_key"] = key
    lines["line_key"] = key + ":" + lines["noon_sku"]
    db.execute("DELETE FROM shipment_lines WHERE shipment_key = :k", k=key)  # re-upload replaces the shipment
    db.upsert(lines, "shipment_lines", "line_key")
    head = pd.DataFrame([{"shipment_key": key, "asn": asn, "account": account, "ship_date": str(ship_date),
                          "filename": name, "created_by": user, "created_at": db.now(), "closed": 0}])
    db.upsert(head, "shipments", "shipment_key")
    return asn, len(lines), int(lines["qty"].sum())


def set_closed(key, closed):
    db.execute("UPDATE shipments SET closed = :c WHERE shipment_key = :k", c=1 if closed else 0, k=key)


def delete_shipment(key):
    db.execute("DELETE FROM shipment_lines WHERE shipment_key = :k", k=key)
    db.execute("DELETE FROM shipments WHERE shipment_key = :k", k=key)


def _saleable_by_day(account):
    """Saleable qty per noon SKU for every stock day (last upload of each day)."""
    s = db.read("SELECT substr(snapshot_at, 1, 10) AS day, upload_id, noon_sku, inventory_type, qty "
                "FROM noon_stock WHERE account = :a", a=account)
    if s.empty:
        return s
    last = s.groupby("day")["upload_id"].transform("max")
    s = s[s["upload_id"] == last]
    s["saleable"] = np.where(s["inventory_type"] == "saleable", s["qty"], 0.0)
    s["inbound"] = np.where(s["inventory_type"].isin(["inbound_ps", "inbound", "in_transit"]), s["qty"], 0.0)
    return s.groupby(["day", "noon_sku"], as_index=False)[["saleable", "inbound"]].sum()


def tracking_cached(account, channels=("Express", "Supermall")):
    """tracking() for an account, cached until data changes (any write clears the cache)."""
    from core import calc
    return _tracking(calc.data_version(), account, tuple(channels), late_days())


@st.cache_data(ttl=3600, show_spinner=False, max_entries=12)
def _tracking(version, account, channels, late):
    from core import calc
    items, _, _ = calc.get_items(account)
    heads, lines = tracking(account, items, channels)
    return heads, lines, dict(heads.attrs)


def tracking(account, items, channels=("Express", "Supermall")):
    """Returns (shipments, lines) with sent / received / remaining and status."""
    heads = db.read("SELECT * FROM shipments WHERE account = :a", a=account)
    if heads.empty:
        return heads, pd.DataFrame()
    lines = db.read("SELECT l.* FROM shipment_lines l JOIN shipments s ON s.shipment_key = l.shipment_key "
                    "WHERE s.account = :a", a=account)
    lines = lines.merge(heads[["shipment_key", "asn", "ship_date", "closed"]], on="shipment_key")
    days = _saleable_by_day(account)
    today = pd.Timestamp.now(tz="Asia/Riyadh").tz_localize(None).normalize()
    latest_day = days["day"].max() if len(days) else None
    sold = items[(items["units"] > 0) & items["fulfillment"].isin(channels)] if len(items) else items

    lines["received"] = 0.0
    lines["baseline_day"] = None
    lines["inbound_now"] = 0.0
    for sku, grp in lines.sort_values("ship_date").groupby("noon_sku", sort=False):
        d = days[days["noon_sku"] == sku].set_index("day") if len(days) else pd.DataFrame()
        first_ship = grp["ship_date"].min()
        if d.empty or latest_day is None or latest_day <= first_ship:
            continue
        before = d[d.index <= first_ship]
        base_day = before.index.max() if len(before) else None
        base = float(before.loc[base_day, "saleable"]) if base_day else 0.0  # no file before: assume 0 then
        now = float(d.loc[latest_day, "saleable"]) if latest_day in d.index else 0.0
        since = pd.Timestamp(base_day or first_ship)
        n_sold = float(sold.loc[(sold["noon_sku"] == sku) & (sold["order_date"] > since), "units"].sum()) \
            if len(sold) else 0.0
        gain = max(now - base + n_sold, 0.0)
        for idx in grp.index:  # oldest shipment first
            got = min(float(lines.at[idx, "qty"]), gain)
            lines.at[idx, "received"] = got
            gain -= got
            lines.at[idx, "baseline_day"] = base_day
        lines.loc[grp.index, "inbound_now"] = float(d.loc[latest_day, "inbound"]) if latest_day in d.index else 0.0

    lines["remaining"] = (lines["qty"] - lines["received"]).clip(lower=0)
    lines["line_status"] = np.select(
        [lines["received"] >= lines["qty"], lines["received"] > 0], ["🟢 وصل", "🟠 جزئي"], "🟡 لسه")

    agg = lines.groupby("shipment_key").agg(skus=("noon_sku", "nunique"), sent=("qty", "sum"),
                                            received=("received", "sum"), remaining=("remaining", "sum"),
                                            done_skus=("line_status", lambda x: (x == "🟢 وصل").sum()))
    out = heads.merge(agg, on="shipment_key", how="left")
    out["days"] = (today - pd.to_datetime(out["ship_date"])).dt.days
    out["pct"] = out["received"] / out["sent"].replace(0, np.nan)
    late = late_days()
    waiting = out["ship_date"] >= (latest_day or "")
    out["status"] = np.select(
        [out["closed"].astype(int) == 1, out["remaining"] <= 0, waiting, out["days"] > late,
         out["received"] > 0],
        ["⚪ مقفولة يدوي", "🟢 مكتملة", "⏳ مستني ملف مخزون جديد", "🔴 متأخرة", "🟠 استلام جزئي"],
        "🟡 في الطريق")
    out["open"] = ~out["status"].isin(["⚪ مقفولة يدوي", "🟢 مكتملة"])
    out.attrs["latest_stock_day"] = latest_day
    return out.sort_values("ship_date", ascending=False), lines


def open_remaining(lines, heads):
    """Units still expected at noon per noon SKU (open shipments only)."""
    if heads.empty or lines.empty:
        return pd.Series(dtype=float)
    keys = heads.loc[heads["open"], "shipment_key"]
    return lines[lines["shipment_key"].isin(keys)].groupby("noon_sku")["remaining"].sum()
