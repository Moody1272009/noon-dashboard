"""Business logic: match SKUs to Odoo, build the per-item profit table, pricing and stock forecast."""
import re

import numpy as np
import pandas as pd
import streamlit as st

from core import db

FEE_COLS = ["referral", "fulfillment_fee", "shipping_credit", "other_fees", "subsidies", "others"]
FEE_VAT = 0.15  # noon fees and subsidies are reported including 15% VAT
DEFAULT_TAX = 0.15


# ---------------------------------------------------------------- SKU matching
def _norm(code):
    if code is None or (isinstance(code, float) and np.isnan(code)):
        return None
    s = str(code).strip().upper()
    if s.endswith(".0"):
        s = s[:-2]
    return s.lstrip("0") or s


def split_pack(partner_sku):
    """'6285147001514X2' -> ('6285147001514', 2);  '3575410727351D' -> ('3575410727351', 1)."""
    s = _norm(partner_sku)
    if not s:
        return None, 1
    m = re.match(r"^(.*?)[-_ ]?X(\d{1,2})$", s)
    qty = 1
    if m and m.group(1):
        s, qty = m.group(1), int(m.group(2))
    if re.match(r"^\d{8,}[A-Z]{1,3}$", s):
        s = re.sub(r"[A-Z]+$", "", s)
    return s, qty


MATCH_LABELS = {"manual": "يدوي (SKU mapping)", "noon_sale": "Noon Sales (Odoo)", "exact": "كود مطابق",
                "pack": "باكدج Xn", "suffix": "كود مطابق", "unmatched": "مش مربوط"}


def match_products(skus, products, sku_map, packs=None):
    """partner_sku -> odoo_id, pack_qty, match_type.
    Priority: manual mapping > Noon Sales table in Odoo > noon ref / barcode / internal ref > ...Xn packs."""
    if packs is None:
        packs = db.read("SELECT * FROM odoo_packs")
    lookup = {}
    for col in ["noon_ref", "barcode", "default_code"]:  # later columns win ties
        if col in products:
            for oid, v in zip(products["odoo_id"], products[col]):
                k = _norm(v)
                if k:
                    lookup[k] = oid
    manual = {str(r.partner_sku): (r.odoo_ref, r.pack_qty) for r in sku_map.itertuples()}
    pack_map = {_norm(r.sku): (int(r.odoo_id), float(r.qty or 1)) for r in packs.itertuples()} if len(packs) else {}
    out = []
    for sku in pd.Series(skus).dropna().unique():
        if sku in manual:
            ref, qty = manual[sku]
            out.append((sku, lookup.get(_norm(ref)), float(qty or 1), "manual"))
            continue
        k = _norm(sku)
        if k in pack_map:
            out.append((sku, pack_map[k][0], pack_map[k][1], "noon_sale"))
            continue
        if k in lookup:
            out.append((sku, lookup[k], 1.0, "exact"))
            continue
        base, qty = split_pack(sku)
        if base in lookup:
            out.append((sku, lookup[base], float(qty), "pack" if qty > 1 else "suffix"))
        else:
            out.append((sku, None, 1.0, "unmatched"))
    return pd.DataFrame(out, columns=["partner_sku", "odoo_id", "pack_qty", "match_type"])


# ---------------------------------------------------------------- cost source
COST_SOURCES = {"last_purchase": "آخر سعر شراء (تقرير Last Purchase Price)", "odoo_cost": "Cost المسجلة في Odoo"}


def cost_source():
    return db.get_setting("cost_source", "last_purchase")


def apply_cost(products, source=None):
    """Adds eff_cost (ex VAT) and cost_basis. Last purchase price first; Odoo cost as fallback."""
    p = products.copy()
    if p.empty:
        p["eff_cost"], p["cost_basis"] = [], []
        return p
    source = source or cost_source()
    odoo_cost = pd.to_numeric(p["cost"], errors="coerce")
    if source == "last_purchase" and "last_purchase_price" in p:
        last = pd.to_numeric(p["last_purchase_price"], errors="coerce")
        use_last = last > 0
        p["eff_cost"] = np.where(use_last, last, odoo_cost)
        p["cost_basis"] = np.where(use_last, "Last purchase", np.where(odoo_cost > 0, "Odoo cost (no purchase)", "Missing"))
    else:
        p["eff_cost"] = odoo_cost
        p["cost_basis"] = np.where(odoo_cost > 0, "Odoo cost", "Missing")
    return p


# ---------------------------------------------------------------- data loading
@st.cache_data(ttl=300, show_spinner=False)
def load_all(_version):
    sales = db.read("SELECT * FROM sales")
    tx = db.read("SELECT * FROM transactions")
    products = db.read("SELECT * FROM products")
    sku_map = db.read("SELECT * FROM sku_map")
    return sales, tx, products, sku_map


def data_version():
    """Changes whenever data changes, so the cache refreshes after uploads / syncs."""
    v = db.read("SELECT (SELECT COUNT(*) FROM uploads) AS u, (SELECT MAX(id) FROM uploads) AS m, "
                "(SELECT COUNT(*) FROM sku_map) AS s")
    return f"{v.iloc[0].tolist()}|{db.get_setting('odoo_last_sync', '')}|{cost_source()}"  # packs sync with Odoo


def _damaged(x):
    return x.isna() | x.astype(str).str.contains(r"E\+", regex=True)


def repair_skus(s, tx):
    """Excel turns long barcodes into '6.28108E+12'. Recover them from the Transaction View
    (same item) or from other rows with the same noon SKU."""
    bad = _damaged(s["partner_sku"])
    if not bad.any():
        return s
    good_tx = tx[~_damaged(tx["partner_sku"])]
    by_item = good_tx.dropna(subset=["item_nr"]).drop_duplicates("item_nr").set_index("item_nr")["partner_sku"]
    by_sku = pd.concat([
        good_tx.dropna(subset=["noon_sku"]).drop_duplicates("noon_sku").set_index("noon_sku")["partner_sku"],
        s[~bad].dropna(subset=["noon_sku"]).drop_duplicates("noon_sku").set_index("noon_sku")["partner_sku"],
    ])
    by_sku = by_sku[~by_sku.index.duplicated(keep="last")]
    fixed = s.loc[bad, "item_nr"].map(by_item).fillna(s.loc[bad, "noon_sku"].map(by_sku))
    s.loc[bad, "partner_sku"] = fixed.fillna(s.loc[bad, "partner_sku"])
    return s


# ---------------------------------------------------------------- per-item table
def build_items(sales, tx, products, sku_map):
    if sales.empty:
        return pd.DataFrame()
    s = repair_skus(sales.copy(), tx)
    s["order_ts"] = pd.to_datetime(s["order_ts"], errors="coerce")
    s["order_date"] = s["order_ts"].dt.normalize()
    s["month"] = s["order_ts"].dt.strftime("%Y-%m")

    # 1) fees reported per item
    tx = tx.copy()
    order_tx = tx[tx["tx_type"].isin(["order", "order_update"])]
    item_tx = order_tx[order_tx["item_nr"].notna() & (order_tx["item_nr"] != "")]
    agg_cols = ["net_proceeds"] + FEE_COLS
    per_item = item_tx.groupby("item_nr")[agg_cols].sum()
    per_item["has_tx"] = True
    s = s.merge(per_item, left_on="item_nr", right_index=True, how="left")

    # 2) fees reported per order (mostly FBP shipping) -> split across the order's items by price
    ord_tx = order_tx[order_tx["item_nr"].isna() | (order_tx["item_nr"] == "")]
    per_order = ord_tx.groupby("order_nr")[FEE_COLS].sum()
    share = s["offer_price"] / s.groupby("order_nr")["offer_price"].transform("sum").replace(0, np.nan)
    share = share.fillna(1 / s.groupby("order_nr")["item_nr"].transform("count"))
    for c in FEE_COLS:
        s[c] = s[c].fillna(0) + s["order_nr"].map(per_order[c]).fillna(0) * share
    s["has_tx"] = s["has_tx"].fillna(False) | s["order_nr"].isin(per_order.index)
    s["net_proceeds"] = s["net_proceeds"].fillna(0)

    # 3) estimate revenue / fees for delivered items that noon has not settled yet
    settled = s[s["has_tx"] & (s["net_proceeds"] > 0)]
    ref_rate = (-settled["referral"].sum() / settled["net_proceeds"].sum()) if len(settled) else 0.11
    fee_by_model = settled.groupby("fulfillment")[["fulfillment_fee", "shipping_credit", "other_fees",
                                                     "subsidies"]].mean().sum(axis=1)
    pending = (~s["has_tx"] | (s["net_proceeds"] == 0)) & s["status"].eq("Delivered")
    s["estimated"] = pending
    s.loc[pending, "net_proceeds"] = s.loc[pending, "offer_price"]
    s.loc[pending, "referral"] = -s.loc[pending, "offer_price"] * ref_rate
    s.loc[pending, "fulfillment_fee"] = s.loc[pending, "fulfillment"].map(fee_by_model).fillna(0)

    # 4) cost & tax from Odoo
    m = match_products(s["partner_sku"], products, sku_map)
    s = s.merge(m, on="partner_sku", how="left")
    p = apply_cost(products).set_index("odoo_id")
    s["product_name"] = s["odoo_id"].map(p["name"]) if len(p) else None
    tx_titles = tx.dropna(subset=["partner_sku", "title"]).drop_duplicates("partner_sku") \
        .set_index("partner_sku")["title"]
    s["product_name"] = s["product_name"].fillna(s["partner_sku"].map(tx_titles)).fillna(s["partner_sku"])
    s["unit_cost"] = s["odoo_id"].map(p["eff_cost"]) if len(p) else np.nan
    s["cost_basis"] = s["odoo_id"].map(p["cost_basis"]).fillna("Missing") if len(p) else "Missing"
    s["tax_rate"] = (s["odoo_id"].map(p["tax_rate"]) if len(p) else np.nan)
    s["tax_rate"] = s["tax_rate"].fillna(DEFAULT_TAX)
    s["pack_qty"] = s["pack_qty"].fillna(1).astype(float)
    s["cost_missing"] = s["unit_cost"].isna() | (s["unit_cost"] <= 0)

    # 5) profit (everything ex-VAT: VAT collected is owed to ZATCA, VAT on fees is reclaimable)
    s["units"] = (s["net_proceeds"] > 0).astype(int)
    s["sales"] = s["net_proceeds"]
    s["vat"] = s["sales"] * s["tax_rate"] / (1 + s["tax_rate"])
    s["fees"] = s[FEE_COLS].sum(axis=1)
    s["fees_ex_vat"] = s["fees"] / (1 + FEE_VAT)
    s["cost"] = s["unit_cost"].fillna(0) * s["pack_qty"] * s["units"]
    s["profit"] = s["sales"] - s["vat"] + s["fees_ex_vat"] - s["cost"]
    s["net_sales"] = s["sales"] - s["vat"]
    s["profit_status"] = np.select([s["profit"] > 0.005, s["profit"] < -0.005], ["Profit", "Loss"], "Break-even")
    return s


def data_start():
    """Optional start date (settings key data_start). None = use all uploaded sales."""
    v = db.get_setting("data_start", "")
    return pd.Timestamp(v) if v else None


def get_items():
    sales, tx, products, sku_map = load_all(data_version())
    items = build_items(sales, tx, products, sku_map)
    start = data_start()
    if start is not None and not items.empty:
        items = items[items["order_date"] >= start]
    return items, products, tx


# ---------------------------------------------------------------- pricing
def pricing_table(items, target_margin):
    sold = items[items["units"] > 0]
    if sold.empty:
        return pd.DataFrame()
    g = sold.groupby(["partner_sku", "fulfillment"]).agg(
        product=("product_name", "first"), brand=("brand", "first"),
        units=("units", "sum"), avg_price=("sales", "mean"),
        referral=("referral", "sum"), sales=("sales", "sum"),
        other_fees=("fees", "sum"), unit_cost=("unit_cost", "first"),
        pack_qty=("pack_qty", "first"), tax_rate=("tax_rate", "first"),
        cost_basis=("cost_basis", "first"), match_type=("match_type", "first"),
        profit=("profit", "sum"),
    ).reset_index()
    g["referral_rate"] = (-g["referral"] / g["sales"]).clip(0, 0.5)
    g["fixed_fee"] = -(g["other_fees"] - g["referral"]) / g["units"]  # fulfilment + shipping per unit, incl VAT
    g["cost"] = g["unit_cost"] * g["pack_qty"]
    t = g["tax_rate"]
    # price P (incl VAT):  P/(1+t) - r*P/1.15 - F/1.15 - C = m * P/(1+t)
    denom_bep = 1 / (1 + t) - g["referral_rate"] / (1 + FEE_VAT)
    base = g["cost"] + g["fixed_fee"] / (1 + FEE_VAT)
    g["break_even_price"] = base / denom_bep
    g["target_price"] = base / (denom_bep - target_margin / (1 + t))
    g["margin_now"] = g["profit"] / (g["sales"] / (1 + t))
    g["gap"] = g["avg_price"] - g["target_price"]
    g["profit_per_unit"] = g["profit"] / g["units"]
    g.loc[g["cost"].isna() | (g["cost"] <= 0), ["break_even_price", "target_price", "gap", "margin_now"]] = np.nan
    return g


# ---------------------------------------------------------------- daily file (not stored)
LOST_STATUSES = {"Cancelled", "Could Not Be Delivered", "CIR"}


def fee_history(items):
    """Actual noon fee profile per SKU+channel from settled monthly transactions:
    referral rate (share of price) and fixed fee per unit (fulfilment/shipping/other - subsidies), incl VAT."""
    h = items[items["has_tx"] & ~items["estimated"] & (items["net_proceeds"] > 0)].copy()
    if h.empty:
        return {}
    h["fixed"] = -(h["fulfillment_fee"] + h["shipping_credit"] + h["other_fees"] + h["subsidies"] + h["others"])
    out = {}
    for keys, name in [(["partner_sku", "fulfillment"], "sku"), (["family", "fulfillment"], "category"),
                       (["fulfillment"], "channel")]:
        g = h.groupby(keys).agg(ref=("referral", "sum"), sales=("net_proceeds", "sum"),
                                fixed=("fixed", "sum"), n=("units", "sum"))
        g["rate"] = (-g["ref"] / g["sales"]).clip(0, 0.5)
        g["fixed_unit"] = g["fixed"] / g["n"].replace(0, np.nan)
        out[name] = g[["rate", "fixed_unit"]]
    tot = h[["referral", "net_proceeds", "fixed", "units"]].sum()
    out["all"] = (float(np.clip(-tot["referral"] / tot["net_proceeds"], 0, 0.5)), float(tot["fixed"] / tot["units"]))
    return out


def daily_pricing(daily, items, products, sku_map, target_margin):
    """Price review for a daily sales export kept in memory only. Fees come from each SKU's history."""
    d = daily.copy()
    d["units"] = (~d["status"].isin(LOST_STATUSES)).astype(int)
    sold = d[d["units"] > 0]
    if sold.empty:
        return pd.DataFrame()
    g = sold.groupby(["partner_sku", "fulfillment"]).agg(
        noon_sku=("noon_sku", "first"), brand=("brand", "first"), family=("family", "first"),
        units=("units", "sum"), avg_price=("offer_price", "mean"), sales=("offer_price", "sum"),
        min_price=("offer_price", "min"), max_price=("offer_price", "max")).reset_index()

    hist = fee_history(items) if len(items) else {}
    rate, fixed, src = [], [], []
    for r in g.itertuples():
        found = None
        for name, key in [("sku", (r.partner_sku, r.fulfillment)), ("category", (r.family, r.fulfillment)),
                          ("channel", r.fulfillment)]:
            t = hist.get(name)
            if t is not None and key in t.index and pd.notna(t.loc[key, "fixed_unit"]):
                found = (t.loc[key, "rate"], t.loc[key, "fixed_unit"],
                         {"sku": "فعلي (تاريخ المنتج)", "category": "تقديري (متوسط القسم)",
                          "channel": "تقديري (متوسط القناة)"}[name])
                break
        if found is None:
            a = hist.get("all", (0.11, 10.0))
            found = (a[0], a[1], "تقديري (متوسط عام)")
        rate.append(found[0]); fixed.append(found[1]); src.append(found[2])
    g["referral_rate"], g["fixed_fee"], g["fee_source"] = rate, fixed, src

    m = match_products(g["partner_sku"], products, sku_map)
    g = g.merge(m, on="partner_sku", how="left")
    p = apply_cost(products).set_index("odoo_id") if len(products) else None
    g["pack_qty"] = g["pack_qty"].fillna(1)
    g["unit_cost"] = g["odoo_id"].map(p["eff_cost"]) if p is not None else np.nan
    g["cost_basis"] = g["odoo_id"].map(p["cost_basis"]).fillna("Missing") if p is not None else "Missing"
    g["tax_rate"] = (g["odoo_id"].map(p["tax_rate"]) if p is not None else np.nan)
    g["tax_rate"] = g["tax_rate"].fillna(DEFAULT_TAX)
    names = p["name"] if p is not None else pd.Series(dtype=str)
    hist_names = items.drop_duplicates("partner_sku").set_index("partner_sku")["product_name"] if len(items) else {}
    g["product"] = g["odoo_id"].map(names).fillna(g["partner_sku"].map(hist_names)).fillna(g["partner_sku"])
    g["cost"] = g["unit_cost"] * g["pack_qty"]

    t, r, F, C = g["tax_rate"], g["referral_rate"], g["fixed_fee"], g["cost"]
    g["profit_per_unit"] = g["avg_price"] / (1 + t) - (r * g["avg_price"] + F) / (1 + FEE_VAT) - C
    g["profit"] = g["profit_per_unit"] * g["units"]
    denom_bep = 1 / (1 + t) - r / (1 + FEE_VAT)
    base = C + F / (1 + FEE_VAT)
    g["break_even_price"] = base / denom_bep
    g["target_price"] = base / (denom_bep - target_margin / (1 + t))
    g["margin_now"] = g["profit_per_unit"] / (g["avg_price"] / (1 + t))
    g["gap"] = g["avg_price"] - g["target_price"]
    g.loc[C.isna() | (C <= 0), ["break_even_price", "target_price", "gap", "margin_now", "profit_per_unit",
                                "profit"]] = np.nan
    return g


# ---------------------------------------------------------------- stock forecast
SELLABLE = {"saleable"}
INBOUND = {"in_transit", "inbound_ps", "inbound"}


def stock_days():
    return db.read("SELECT DISTINCT substr(snapshot_at, 1, 10) AS d FROM noon_stock ORDER BY d DESC")["d"].tolist()


def latest_noon_stock(day=None):
    """Stock of one upload day (latest by default); if that day has several uploads, the last one."""
    day = day or (stock_days() or [None])[0]
    if not day:
        return pd.DataFrame(), None
    df = db.read("SELECT * FROM noon_stock WHERE substr(snapshot_at, 1, 10) = :d", d=day)
    df = df[df["upload_id"] == df["upload_id"].max()]
    return df, day


def noon_stock_forecast(items, products, stock, channels, window_days, horizon_days, lead_days, safety_days):
    """One row per noon SKU from the latest noon (FBN) inventory file. Odoo quantities are not used;
    Odoo only supplies the last purchase price (stock value) and last vendor."""
    st_ = stock.copy()
    st_["bucket"] = np.select([st_["inventory_type"].isin(SELLABLE), st_["inventory_type"].isin(INBOUND)],
                              ["saleable", "inbound"], "unsellable")
    piv = st_.pivot_table(index="noon_sku", columns="bucket", values="qty", aggfunc="sum", fill_value=0)
    for c in ["saleable", "inbound", "unsellable"]:
        if c not in piv:
            piv[c] = 0.0
    info = st_.groupby("noon_sku").agg(
        partner_sku=("partner_sku", "first"), title=("title", "first"), brand=("brand", "first"),
        family=("family", "first"),
        warehouses=("warehouse_code", lambda x: x[st_.loc[x.index, "bucket"].eq("saleable")].nunique()),
        unsellable_reasons=("inventory_type", lambda x: ", ".join(sorted(set(x) - SELLABLE - INBOUND))))
    df = info.join(piv[["saleable", "inbound", "unsellable"]])

    # sales velocity from the channels that ship from noon's warehouses
    end = items["order_date"].max()
    start = max(end - pd.Timedelta(days=window_days - 1), items["order_date"].min())
    days_used = (end - start).days + 1  # never divide by days that have no uploaded sales
    recent = items[(items["units"] > 0) & (items["order_date"] >= start) & items["fulfillment"].isin(channels)]
    by_noon = recent.groupby("noon_sku")["units"].sum()
    by_partner = recent.groupby("partner_sku")["units"].sum()
    df["units_sold"] = df.index.map(by_noon)
    df["units_sold"] = df["units_sold"].fillna(df["partner_sku"].map(by_partner)).fillna(0)
    # SKUs that sold but have no row in the stock file are out of stock at noon
    missing = set(by_noon.index) - set(df.index)
    if missing:
        names = recent.drop_duplicates("noon_sku").set_index("noon_sku")
        extra = pd.DataFrame({
            "partner_sku": names.loc[list(missing), "partner_sku"],
            "title": names.loc[list(missing), "product_name"], "brand": names.loc[list(missing), "brand"],
            "family": names.loc[list(missing), "family"], "warehouses": 0, "unsellable_reasons": "",
            "saleable": 0.0, "inbound": 0.0, "unsellable": 0.0, "units_sold": by_noon.loc[list(missing)]})
        df = pd.concat([df, extra])

    # cost: last purchase price from Odoo (x pieces per noon unit)
    m = match_products(df["partner_sku"], products, db.read("SELECT * FROM sku_map")) if len(products) else \
        pd.DataFrame(columns=["partner_sku", "odoo_id", "pack_qty", "match_type"])
    pc = apply_cost(products)
    for c in ["last_purchase_date", "last_vendor"]:
        if c not in pc:
            pc[c] = None
    pc = pc.set_index("odoo_id") if len(pc) else pc
    df = df.reset_index().rename(columns={"index": "noon_sku"}).merge(m, on="partner_sku", how="left")
    df["pack_qty"] = df["pack_qty"].fillna(1)
    for src, dst in [("eff_cost", "cost"), ("cost_basis", "cost_basis"),
                     ("last_purchase_date", "last_purchase_date"), ("last_vendor", "last_vendor")]:
        df[dst] = df["odoo_id"].map(pc[src]) if len(pc) else None
    df["cost"] = pd.to_numeric(df["cost"], errors="coerce") * df["pack_qty"]
    df["cost_basis"] = df["cost_basis"].fillna("Missing")

    df["daily_rate"] = df["units_sold"] / days_used
    df["forecast_qty"] = np.ceil(df["daily_rate"] * horizon_days)
    df["days_of_cover"] = np.where(df["daily_rate"] > 0, df["saleable"] / df["daily_rate"], np.inf)
    need = df["daily_rate"] * (lead_days + horizon_days + safety_days)
    df["send_qty"] = np.ceil(np.maximum(need - df["saleable"] - df["inbound"], 0))
    df["stock_value"] = df["saleable"] * df["cost"]
    df["unsellable_value"] = df["unsellable"] * df["cost"]
    df["status"] = np.select(
        [(df["saleable"] <= 0) & (df["daily_rate"] > 0),
         (df["daily_rate"] > 0) & (df["days_of_cover"] <= lead_days + safety_days),
         (df["saleable"] > 0) & (df["daily_rate"] == 0),
         df["days_of_cover"] > 120],
        ["Out of stock", "Send now", "No sales", "Overstock"], "OK")
    return df, start, end
