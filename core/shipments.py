"""Shipments to noon (ASN product lists, e.g. A06743305PN_products.csv) and their receipt tracking.

When noon's GRN for the shipment is uploaded, the received qty is noon's count and the shipment is closed.
Otherwise a shipment is received when the SKU's saleable stock at noon grows. For each SKU:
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


# ---------------------------------------------------------------- noon GRN (goods received note)
GRN_SHEETS = {"Summary", "GRN_Details"}


def _clean(v):
    return pd.Series(v).astype(str).str.strip().str.replace(r"\.0$", "", regex=True)


def read_grn(name, content):
    """(summary, details) from a noon GRN workbook, or None if the file is not a GRN."""
    import io
    if not name.lower().endswith((".xlsx", ".xls")):
        return None
    sheets = pd.read_excel(io.BytesIO(content), sheet_name=None, dtype=str)
    if not GRN_SHEETS <= set(sheets):
        return None
    summ, det = sheets["Summary"], sheets["GRN_Details"]
    summ.columns = [str(c).strip() for c in summ.columns]
    det.columns = [str(c).strip() for c in det.columns]
    return summ, det


def save_grn(name, content, account, user):
    """Store a GRN: received qty per SKU, and the receipt summary on the shipment (created if missing)."""
    got = read_grn(name, content)
    if got is None:
        raise ValueError("الملف ده مش GRN من نون (لازم يكون فيه شيت Summary و GRN_Details).")
    summ, det = got
    partners = set(_clean(summ.get("ID Partner", pd.Series(dtype=str))).dropna()) | \
        set(_clean(det.get("ID Partner", pd.Series(dtype=str))).dropna())
    partners.discard("nan")
    if partners and partners != {str(account)}:
        from core import accounts
        other = sorted(partners - {str(account)})[0] if partners - {str(account)} else sorted(partners)[0]
        raise ValueError(f"الملف ده تبع حساب **{accounts.label(other)}** مش {accounts.label(account)}.")
    num = lambda x: pd.to_numeric(x, errors="coerce").fillna(0)  # noqa: E731
    out = []
    for asn, srow in summ.dropna(subset=["ASN Number"]).groupby("ASN Number"):
        asn = str(asn).strip().upper()
        key = f"{account}:{asn}"
        d = det[det["ASN Number"].astype(str).str.strip().str.upper() == asn]
        lines = pd.DataFrame({
            "noon_sku": d["SKU"].astype(str).str.strip(),
            "partner_sku": _clean(d["PARTNER SKU"]).values,
            "qty": num(d["GRN Quantity"]).values,
            "grn_date": pd.to_datetime(d["GRN Date"], errors="coerce").dt.strftime("%Y-%m-%d").values,
            "warehouse": d["Warehouse"].astype(str).str.strip().values})
        lines = lines.groupby(["noon_sku", "partner_sku"], as_index=False).agg(
            qty=("qty", "sum"), grn_date=("grn_date", "max"), warehouse=("warehouse", "first"))
        upload_id = db.save_upload("grn", name, content, len(lines), account, user)
        lines["account"], lines["asn"], lines["upload_id"] = account, asn, upload_id
        lines["line_key"] = key + ":" + lines["noon_sku"]
        db.execute("DELETE FROM grn_lines WHERE account = :a AND asn = :n", a=account, n=asn)
        db.upsert(lines, "grn_lines", "line_key")

        r = srow.iloc[0]
        delivery = pd.to_datetime(r.get("Date of Delivery"), errors="coerce")
        delivery = delivery.strftime("%Y-%m-%d") if pd.notna(delivery) else None
        grn_date = lines["grn_date"].dropna().max() if lines["grn_date"].notna().any() else delivery
        expected = float(num(pd.Series([r.get("Quantity Expected")])).iloc[0])
        delivered = float(num(pd.Series([r.get("Quantity Delivered (Global Count)")])).iloc[0])
        head = db.read("SELECT * FROM shipments WHERE shipment_key = :k", k=key)
        if head.empty:  # GRN for a shipment whose ASN file was never uploaded: build it from the GRN
            sl = lines[["noon_sku", "partner_sku", "qty"]].assign(brand=None, family=None, shipment_key=key)
            sl["line_key"] = key + ":" + sl["noon_sku"]
            db.upsert(sl, "shipment_lines", "line_key")
            head = pd.DataFrame([{"shipment_key": key, "asn": asn, "account": account,
                                  "ship_date": delivery or grn_date, "filename": name, "created_by": user,
                                  "created_at": db.now(), "closed": 0, "source": "grn"}])
        head = head.assign(warehouse=str(r.get("Warehouse", "")).strip(), delivery_date=delivery,
                           qty_expected=expected, qty_delivered=delivered, grn_date=grn_date)
        db.upsert(head, "shipments", "shipment_key")
        out.append((asn, len(lines), int(lines["qty"].sum()), int(expected), int(delivered)))
    return out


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
    grn = db.read("SELECT asn, noon_sku, partner_sku, qty AS grn_qty, grn_date FROM grn_lines WHERE account = :a",
                  a=account)
    grn["grn_qty"] = pd.to_numeric(grn["grn_qty"], errors="coerce").astype(float)
    grn["shipment_key"] = account + ":" + grn["asn"].astype(str)
    has_grn = set(grn["shipment_key"])
    # SKUs noon received that were not in the ASN file
    extra = grn[~grn.set_index(["shipment_key", "noon_sku"]).index.isin(
        lines.set_index(["shipment_key", "noon_sku"]).index)]
    if len(extra):
        extra = extra.merge(heads[["shipment_key", "asn", "ship_date", "closed"]], on=["shipment_key", "asn"])
        lines = pd.concat([lines, extra[["shipment_key", "noon_sku", "partner_sku", "asn", "ship_date", "closed"]]
                           .assign(qty=0.0, line_key=extra["shipment_key"] + ":" + extra["noon_sku"])],
                          ignore_index=True)
    lines = lines.merge(grn[["shipment_key", "noon_sku", "grn_qty", "grn_date"]], on=["shipment_key", "noon_sku"],
                        how="left")
    lines["by_grn"] = lines["shipment_key"].isin(has_grn)
    days = _saleable_by_day(account)
    today = pd.Timestamp.now(tz="Asia/Riyadh").tz_localize(None).normalize()
    latest_day = days["day"].max() if len(days) else None
    sold = items[(items["units"] > 0) & items["fulfillment"].isin(channels)] if len(items) else items

    lines["received"] = 0.0
    lines["baseline_day"] = None
    lines["inbound_now"] = 0.0
    # shipments with a GRN: received = what noon counted
    g = lines["by_grn"]
    lines["received"] = np.where(g, pd.to_numeric(lines["grn_qty"], errors="coerce").fillna(0), 0.0)
    for sku, grp in lines[~g].sort_values("ship_date").groupby("noon_sku", sort=False):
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
        # units already explained by GRNs received after the baseline are not this shipment's
        g_sku = grn[(grn["noon_sku"] == sku) & (grn["grn_date"] > str(base_day or first_ship))]["grn_qty"].sum()
        gain = max(now - base + n_sold - float(g_sku), 0.0)
        for idx in grp.index:  # oldest shipment first
            got = min(float(lines.at[idx, "qty"]), gain)
            lines.at[idx, "received"] = got
            gain -= got
            lines.at[idx, "baseline_day"] = base_day
        lines.loc[grp.index, "inbound_now"] = float(d.loc[latest_day, "inbound"]) if latest_day in d.index else 0.0

    lines["remaining"] = (lines["qty"] - lines["received"]).clip(lower=0)
    lines.loc[g, "remaining"] = 0.0  # noon closed the receipt: a shortage will not arrive later
    lines["diff"] = np.where(g, lines["received"] - lines["qty"], np.nan)
    lines["line_status"] = np.select(
        [g & (lines["received"] == lines["qty"]), g & (lines["received"] > lines["qty"]),
         g & (lines["received"] < lines["qty"]),
         lines["received"] >= lines["qty"], lines["received"] > 0],
        ["🟢 استلم (GRN)", "🔵 زيادة (GRN)", "🔴 عجز (GRN)", "🟢 وصل", "🟠 جزئي"], "🟡 لسه")

    agg = lines.groupby("shipment_key").agg(skus=("noon_sku", "nunique"), sent=("qty", "sum"),
                                            received=("received", "sum"), remaining=("remaining", "sum"),
                                            done_skus=("line_status", lambda x: x.str.startswith("🟢").sum()))
    out = heads.merge(agg, on="shipment_key", how="left")
    out["days"] = (today - pd.to_datetime(out["ship_date"])).dt.days
    out["pct"] = out["received"] / out["sent"].replace(0, np.nan)
    late = late_days()
    waiting = out["ship_date"] >= (latest_day or "")
    grn_done = out["shipment_key"].isin(has_grn)
    short = out["received"] < out["sent"]
    out["status"] = np.select(
        [grn_done & short, grn_done & (out["received"] > out["sent"]), grn_done,
         out["closed"].fillna(0).astype(int) == 1, out["remaining"] <= 0, waiting, out["days"] > late,
         out["received"] > 0],
        ["🔴 استلمت بعجز (GRN)", "🔵 استلمت بزيادة (GRN)", "✅ استلمت كاملة (GRN)",
         "⚪ مقفولة يدوي", "🟢 مكتملة", "⏳ مستني ملف مخزون جديد", "🔴 متأخرة", "🟠 استلام جزئي"],
        "🟡 في الطريق")
    out["open"] = ~(grn_done | out["status"].isin(["⚪ مقفولة يدوي", "🟢 مكتملة"]))
    out.attrs["latest_stock_day"] = latest_day
    return out.sort_values("ship_date", ascending=False), lines


def open_remaining(lines, heads):
    """Units still expected at noon per noon SKU (open shipments only)."""
    if heads.empty or lines.empty:
        return pd.Series(dtype=float)
    keys = heads.loc[heads["open"], "shipment_key"]
    return lines[lines["shipment_key"].isin(keys)].groupby("noon_sku")["remaining"].sum()
