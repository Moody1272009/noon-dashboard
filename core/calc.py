"""Business logic: match SKUs to Odoo, build the per-item profit table, pricing and stock forecast."""
import re

import numpy as np
import pandas as pd
import streamlit as st

from core import accounts, db, noon_fees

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


@st.cache_data(ttl=3600, show_spinner=False)
def _sku_map(version):
    return db.read("SELECT * FROM sku_map")


@st.cache_data(ttl=3600, show_spinner=False)
def _packs(version):
    return db.read("SELECT * FROM odoo_packs")


def match_products(skus, products, sku_map, packs=None):
    """partner_sku -> odoo_id, pack_qty, match_type.
    Priority: manual mapping > Noon Sales table in Odoo > noon ref / barcode / internal ref > ...Xn packs."""
    if packs is None:
        packs = _packs(data_version())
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
@st.cache_data(ttl=3600, show_spinner=False, max_entries=6)
def load_all(version, account):
    sales = db.read("SELECT * FROM sales WHERE account = :a", a=account)
    tx = db.read("SELECT * FROM transactions WHERE account = :a", a=account)
    products = db.read("SELECT * FROM products")
    sku_map = db.read("SELECT * FROM sku_map")
    return sales, tx, products, sku_map


@st.cache_data(ttl=3600, show_spinner=False)
def data_version():
    """Cache key for computed results. Every database write clears the caches (db.changed), so this is
    re-read only after an upload / sync / setting change."""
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


def get_items(account=None):
    """Items of one noon account (the one opened from the accounts page by default). Cached until data changes."""
    account = account or accounts.current() or accounts.DEFAULT_ACCOUNT
    start = data_start()
    return _items(data_version(), account, start.isoformat() if start is not None else "")


@st.cache_data(ttl=3600, show_spinner="بيحسب المبيعات…", max_entries=12)
def _items(version, account, start):
    sales, tx, products, sku_map = load_all(version, account)
    items = build_items(sales, tx, products, sku_map)
    if start and not items.empty:
        items = items[items["order_date"] >= pd.Timestamp(start)]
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


def sku_dimensions():
    return _sku_dimensions(data_version(), _acc(None))


@st.cache_data(ttl=3600, show_spinner=False)
def _sku_dimensions(version, account):
    """Size tier and chargeable weight (max of actual and volumetric kg) per SKU from the latest stock file."""
    # sizes are product facts: use the open account's stock first, then the other accounts' stock files
    order = [account] + [a for a in accounts.ACCOUNTS if a != account]
    frames = [latest_noon_stock(account=a)[0] for a in order]
    stock = pd.concat([f for f in frames if not f.empty], ignore_index=True) if any(not f.empty for f in frames) \
        else pd.DataFrame()
    if stock.empty or "size_tier" not in stock:
        return pd.DataFrame(columns=["noon_sku", "partner_sku", "size_tier", "chg_weight"])
    stock = stock.copy()
    stock["chg_weight"] = stock[["weight", "volumetric_weight"]].apply(pd.to_numeric, errors="coerce").max(axis=1)
    return stock.dropna(subset=["size_tier"]).groupby("noon_sku", sort=False).agg(
        partner_sku=("partner_sku", "first"), size_tier=("size_tier", "first"),
        chg_weight=("chg_weight", "max")).reset_index()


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

    # size tier + chargeable weight per SKU from the latest noon stock file
    dims = sku_dimensions()
    by_noon = dims.set_index("noon_sku") if len(dims) else None
    by_partner = dims.drop_duplicates("partner_sku").set_index("partner_sku") if len(dims) else None
    tiers, weights, from_file = [], [], []
    for r in g.itertuples():
        row = None
        if by_noon is not None and r.noon_sku in by_noon.index:
            row = by_noon.loc[r.noon_sku]
        elif by_partner is not None and r.partner_sku in by_partner.index:
            row = by_partner.loc[r.partner_sku]
        if row is not None and pd.notna(row["size_tier"]):
            tiers.append(row["size_tier"]); weights.append(row["chg_weight"]); from_file.append(True)
        else:
            tiers.append(noon_fees.DEFAULT_TIER); weights.append(noon_fees.DEFAULT_WEIGHT); from_file.append(False)
    g["size_tier"], g["chg_weight"], g["dims_from_file"] = tiers, weights, from_file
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

    # noon fee schedule (ex VAT) at the average selling price; the flat 20% applies to Wadi Enaya only
    acc = _acc(None)
    f = [noon_fees.fees(r.family, r.avg_price, r.size_tier, r.chg_weight, acc) for r in g.itertuples()]
    g["referral_fee"] = [x[0] for x in f]
    g["outbound_fee"] = [x[1] for x in f]
    g["fee_total"] = [x[2] for x in f]
    g["fee_source"] = [("Health & Nutrition 20%" if "flat" in x[3] else "جدول نون FBN")
                       + ("" if ok or "flat" in x[3] else " · مقاس افتراضي") for x, ok in zip(f, g["dims_from_file"])]
    g["referral_rate"] = g["fee_total"] / g["avg_price"]          # effective fee % of price
    g["fixed_fee"] = g["outbound_fee"]

    t, C = g["tax_rate"], g["cost"]
    g["profit_per_unit"] = g["avg_price"] / (1 + t) - g["fee_total"] - C
    g["profit"] = g["profit_per_unit"] * g["units"]
    g["break_even_price"] = [noon_fees.price_for_margin(r.cost, r.family, r.size_tier, r.chg_weight, r.tax_rate, 0, acc)
                             for r in g.itertuples()]
    g["target_price"] = [noon_fees.price_for_margin(r.cost, r.family, r.size_tier, r.chg_weight, r.tax_rate,
                                                    target_margin, acc) for r in g.itertuples()]
    g["margin_now"] = g["profit_per_unit"] / (g["avg_price"] / (1 + t))
    g["gap"] = g["avg_price"] - g["target_price"]
    g.loc[C.isna() | (C <= 0), ["break_even_price", "target_price", "gap", "margin_now", "profit_per_unit",
                                "profit"]] = np.nan
    return g


# ---------------------------------------------------------------- Price Comp (noon price recommendations)
PRICE_COMP_FEE = 0.20  # Health & Nutrition flat rate: 20% of the price incl VAT, the fee itself ex VAT
PRICE_COMP_COLS = {"Psku", "Offer Price", "Reco Price"}


def price_comp(raw, products, sku_map, target_margin):
    """noon price-recommendation file (in memory only): profit at current and recommended price, break-even."""
    d = raw.copy()
    d.columns = [str(c).strip() for c in d.columns]
    g = pd.DataFrame({
        "partner_sku": d["Psku"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True),
        "noon_sku": d.get("SKU"), "title": d.get("Title En"), "brand": d.get("Brand Code"),
        "product_type": d.get("Product Type"), "priority": d.get("Action"),
        "comp_seller": d.get("Comp Bb Seller Name"), "comp_link": d.get("Comp Link"),
        "comp_price": pd.to_numeric(d.get("Comp Price"), errors="coerce"),
        "offer_price": pd.to_numeric(d["Offer Price"], errors="coerce"),
        "reco_price": pd.to_numeric(d["Reco Price"], errors="coerce"),
    })
    g["comp_link"] = g["comp_link"].map(lambda u: None if pd.isna(u) else (u if str(u).startswith("http")
                                                                            else "https://" + str(u)))
    m = match_products(g["partner_sku"], products, sku_map)
    g = g.merge(m, on="partner_sku", how="left")
    p = apply_cost(products).set_index("odoo_id") if len(products) else None
    g["pack_qty"] = g["pack_qty"].fillna(1)
    g["cost"] = (g["odoo_id"].map(p["eff_cost"]) if p is not None else np.nan) * g["pack_qty"]
    g["cost_basis"] = g["odoo_id"].map(p["cost_basis"]).fillna("Missing") if p is not None else "Missing"
    g["tax_rate"] = (g["odoo_id"].map(p["tax_rate"]) if p is not None else np.nan)
    g["tax_rate"] = pd.to_numeric(g["tax_rate"], errors="coerce").fillna(DEFAULT_TAX)
    g["odoo_name"] = g["odoo_id"].map(p["name"]) if p is not None else None
    g.loc[g["cost"] <= 0, "cost"] = np.nan

    t, C, f = g["tax_rate"], g["cost"], PRICE_COMP_FEE
    for col, price in [("now", g["offer_price"]), ("reco", g["reco_price"])]:
        g[f"fee_{col}"] = f * price
        g[f"profit_{col}"] = price / (1 + t) - f * price - C
        g[f"margin_{col}"] = g[f"profit_{col}"] / (price / (1 + t))
    denom = 1 / (1 + t) - f
    g["break_even_price"] = C / denom
    g["target_price"] = C / (denom - target_margin / (1 + t))
    g["reco_minus_be"] = g["reco_price"] - g["break_even_price"]
    g["reco_ok"] = np.select([C.isna(), g["profit_reco"] >= 0], ["⚪ مفيش تكلفة", "✅ ينفع"], "❌ هتخسر")
    g["drop_pct"] = g["reco_price"] / g["offer_price"] - 1
    return g


# ---------------------------------------------------------------- stock forecast
SELLABLE = {"saleable"}
INBOUND = {"in_transit", "inbound_ps", "inbound"}


def _acc(account):
    return account or accounts.current() or accounts.DEFAULT_ACCOUNT


def stock_days(account=None):
    return _stock_days(data_version(), _acc(account))


@st.cache_data(ttl=3600, show_spinner=False)
def _stock_days(version, account):
    return db.read("SELECT DISTINCT substr(snapshot_at, 1, 10) AS d FROM noon_stock WHERE account = :a "
                   "ORDER BY d DESC", a=account)["d"].tolist()


def latest_noon_stock(day=None, account=None):
    """Stock of one upload day (latest by default); if that day has several uploads, the last one."""
    account = _acc(account)
    day = day or (stock_days(account) or [None])[0]
    if not day:
        return pd.DataFrame(), None
    return _stock(data_version(), account, day), day


@st.cache_data(ttl=3600, show_spinner=False, max_entries=20)
def _stock(version, account, day):
    df = db.read("SELECT * FROM noon_stock WHERE substr(snapshot_at, 1, 10) = :d AND account = :a",
                 d=day, a=account)
    return df[df["upload_id"] == df["upload_id"].max()]


def forecast_cached(account, day, channels, window_days, horizon_days, lead_days, safety_days, short_weight=0.6):
    """noon_stock_forecast for the open account, cached until data or settings change."""
    return _forecast(data_version(), account, day, tuple(channels), window_days, horizon_days, lead_days,
                     safety_days, short_weight)


@st.cache_data(ttl=3600, show_spinner="بيحسب المخزون…", max_entries=30)
def _forecast(version, account, day, channels, window_days, horizon_days, lead_days, safety_days, short_weight):
    items, products, _ = get_items(account)
    stock, _ = latest_noon_stock(day, account)
    dem = demand(account)
    snaps = saleable_by_day(account)
    df, start, end = noon_stock_forecast(items, products, stock, list(channels), window_days, horizon_days,
                                         lead_days, safety_days, dem, snaps, short_weight)
    return df, start, end, dict(df.attrs)


# ---------------------------------------------------------------- demand (monthly sales + daily summary)
def demand(account=None):
    """Ordered units per item (not cancelled / returned), from the monthly sales files plus the daily
    sales summary for items the monthly files do not have yet. Columns: order_day, noon_sku, partner_sku,
    fulfillment, offer_price, brand, family, title, source."""
    return _demand(data_version(), _acc(account))


@st.cache_data(ttl=3600, show_spinner=False, max_entries=12)
def _demand(version, account):
    items, _, _ = get_items(account)
    cols = ["item_nr", "order_day", "noon_sku", "partner_sku", "fulfillment", "offer_price", "brand", "family",
            "title", "source"]
    parts = []
    if len(items):
        m = items[~items["status"].isin(LOST_STATUSES)]
        parts.append(pd.DataFrame({"item_nr": m["item_nr"], "order_day": m["order_date"],
                                   "noon_sku": m["noon_sku"], "partner_sku": m["partner_sku"],
                                   "fulfillment": m["fulfillment"], "offer_price": m["offer_price"],
                                   "brand": m["brand"], "family": m["family"], "title": m["product_name"],
                                   "source": "monthly"}))
    d = db.read("SELECT * FROM daily_sales WHERE account = :a", a=account)
    if len(d):
        d = d[~d["status"].isin(LOST_STATUSES)]
        if parts:
            d = d[~d["item_nr"].isin(parts[0]["item_nr"])]
        start = data_start()
        d["order_day"] = pd.to_datetime(d["order_day"], errors="coerce")
        if start is not None:
            d = d[d["order_day"] >= pd.Timestamp(start)]
        parts.append(d.assign(title=None, source="daily")[cols])
    if not parts:
        return pd.DataFrame(columns=cols)
    out = pd.concat(parts, ignore_index=True)
    out["order_day"] = pd.to_datetime(out["order_day"]).dt.normalize()
    return out


def saleable_by_day(account=None):
    return _saleable_by_day(data_version(), _acc(account))


@st.cache_data(ttl=3600, show_spinner=False, max_entries=12)
def _saleable_by_day(version, account):
    """Per stock day (last upload of the day) and noon SKU: saleable, inbound, unsellable and total qty."""
    s = db.read("SELECT substr(snapshot_at, 1, 10) AS day, upload_id, noon_sku, partner_sku, inventory_type, qty "
                "FROM noon_stock WHERE account = :a", a=account)
    if s.empty:
        return pd.DataFrame(columns=["day", "noon_sku", "partner_sku", "saleable", "inbound", "unsellable",
                                     "total"])
    s = s[s["upload_id"] == s.groupby("day")["upload_id"].transform("max")]
    b = np.select([s["inventory_type"].isin(SELLABLE), s["inventory_type"].isin(INBOUND)],
                  ["saleable", "inbound"], "unsellable")
    for c in ["saleable", "inbound", "unsellable"]:
        s[c] = np.where(b == c, s["qty"], 0.0)
    g = s.groupby(["day", "noon_sku"], as_index=False).agg(
        partner_sku=("partner_sku", "first"), saleable=("saleable", "sum"), inbound=("inbound", "sum"),
        unsellable=("unsellable", "sum"))
    g["total"] = g["saleable"] + g["inbound"] + g["unsellable"]
    g["day"] = pd.to_datetime(g["day"])
    return g


def _rates(sold_by_day, oos, days):
    """units, in-stock days and rate per SKU over the given days."""
    cols = [d for d in days if d in sold_by_day.columns]
    units = sold_by_day[cols].sum(axis=1) if cols else pd.Series(0.0, index=sold_by_day.index)
    ocols = [d for d in days if d in oos.columns]
    n_oos = oos[ocols].sum(axis=1) if ocols else pd.Series(0, index=oos.index)
    return units, n_oos


def sales_rates(dem, snaps, channels, end, window_days, short_weight, keys):
    """Daily sales rate per noon SKU, counting only days the SKU was in stock at noon.
    A day is out of stock when that day's stock file shows 0 saleable and nothing sold that day.
    rate = short_weight x rate(last 7 days) + (1 - short_weight) x rate(window); falls back to 90 days
    when the SKU was in stock less than 3 days of the window."""
    first = dem["order_day"].min() if len(dem) else end
    sold = dem[dem["fulfillment"].isin(channels)]
    sold = sold[sold["order_day"] <= end]
    piv = sold.groupby(["noon_sku", "order_day"]).size().unstack(fill_value=0)
    piv = piv.reindex(index=pd.Index(keys).union(piv.index), fill_value=0)
    snap_days = sorted(d for d in snaps["day"].unique() if d <= end) if len(snaps) else []
    if snap_days:
        sal = snaps[snaps["day"].isin(snap_days)].pivot_table(index="noon_sku", columns="day", values="saleable",
                                                               aggfunc="sum").reindex(piv.index).fillna(0)
        sold_on = piv.reindex(columns=snap_days, fill_value=0)
        oos = ((sal.reindex(columns=snap_days, fill_value=0) <= 0) & (sold_on <= 0)).astype(int)
    else:
        oos = pd.DataFrame(index=piv.index)

    def span(n):
        start = max(end - pd.Timedelta(days=n - 1), first)
        return list(pd.date_range(start, end)), start

    out = pd.DataFrame(index=piv.index)
    res = {}
    for name, n in [("short", 7), ("long", window_days), ("fallback", 90)]:
        days, start = span(n)
        units, n_oos = _rates(piv, oos, days)
        in_stock = (len(days) - n_oos).clip(lower=0)
        res[name] = (units, in_stock, len(days), start)
    u_l, in_l, n_l, start_l = res["long"]
    u_s, in_s, n_s, _ = res["short"]
    u_f, in_f, n_f, _ = res["fallback"]
    rate_l = np.where(in_l >= 3, u_l / in_l.replace(0, np.nan), np.where(in_f >= 3, u_f / in_f.replace(0, np.nan),
                                                                         u_l / max(n_l, 1)))
    rate_l = pd.Series(rate_l, index=piv.index).fillna(0)
    rate_s = (u_s / in_s.replace(0, np.nan)).where(in_s >= 3)
    out["units_sold"] = u_l
    out["oos_days"] = n_l - in_l
    out["rate_long"] = rate_l
    out["rate_7"] = rate_s
    out["daily_rate"] = np.where(rate_s.notna(), short_weight * rate_s.fillna(0) + (1 - short_weight) * rate_l,
                                 rate_l)
    return out, start_l, n_l


def noon_stock_forecast(items, products, stock, channels, window_days, horizon_days, lead_days, safety_days,
                        dem=None, snaps=None, short_weight=0.6):
    """One row per noon SKU from the selected noon (FBN) inventory file. Odoo quantities are not used;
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

    # sales: monthly files + daily summary, channels that ship from noon's warehouses
    if dem is None:
        dem = demand()
    if snaps is None:
        snaps = saleable_by_day()
    dem = dem[dem["noon_sku"].notna()]
    today = pd.Timestamp.now(tz="Asia/Riyadh").tz_localize(None).normalize()
    end = dem["order_day"].max() if len(dem) else today - pd.Timedelta(days=1)
    if end >= today:  # today is not over yet
        end = today - pd.Timedelta(days=1)
    ch = dem[dem["fulfillment"].isin(channels) & (dem["order_day"] <= end)]
    # SKUs that sold but have no row in the stock file are out of stock at noon
    recent_skus = set(ch.loc[ch["order_day"] >= end - pd.Timedelta(days=window_days - 1), "noon_sku"])
    missing = sorted(recent_skus - set(df.index))
    if missing:
        names = ch.sort_values("source", ascending=False).drop_duplicates("noon_sku").set_index("noon_sku")
        extra = pd.DataFrame({
            "partner_sku": names.loc[missing, "partner_sku"], "title": names.loc[missing, "title"],
            "brand": names.loc[missing, "brand"], "family": names.loc[missing, "family"], "warehouses": 0,
            "unsellable_reasons": "", "saleable": 0.0, "inbound": 0.0, "unsellable": 0.0}, index=missing)
        df = pd.concat([df, extra])
    if df["title"].isna().any():
        df = fill_titles(df.rename_axis("noon_sku").reset_index()).set_index("noon_sku")
    nc = noon_catalog()
    if len(nc):
        n = nc.drop_duplicates("noon_sku").set_index("noon_sku")
        for c in ["family", "brand"]:
            df[c] = df[c].fillna(df.index.to_series().map(n[c]))
    rates, start, days_used = sales_rates(ch, snaps, channels, end, window_days, short_weight, df.index)
    df = df.join(rates[["units_sold", "oos_days", "rate_7", "rate_long", "daily_rate"]])
    for c in ["units_sold", "oos_days", "rate_long", "daily_rate"]:
        df[c] = df[c].fillna(0)
    df["avg_price"] = df.index.map(ch.groupby("noon_sku")["offer_price"].mean())
    df.attrs["days_used"] = days_used

    # cost: last purchase price from Odoo (x pieces per noon unit)
    m = match_products(df["partner_sku"], products, _sku_map(data_version())) if len(products) else \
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

    # units ordered per month (monthly files + daily summary), same channels
    ch = ch.assign(month=ch["order_day"].dt.strftime("%Y-%m"))
    last_month = ch["month"].max() if len(ch) else None
    df["last_month_sales"] = df["noon_sku"].map(ch[ch["month"] == last_month].groupby("noon_sku").size()).fillna(0)
    df.attrs["last_month"] = last_month
    months = sorted(ch["month"].dropna().unique())[-3:]
    for mth in months:
        df[f"sales_{mth}"] = df["noon_sku"].map(ch[ch["month"] == mth].groupby("noon_sku").size()).fillna(0)
    df.attrs["month_cols"] = [f"sales_{m}" for m in months]

    df["lost_units"] = df["oos_days"] * df["daily_rate"]
    df["lost_value"] = df["lost_units"] * df["avg_price"]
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


# ---------------------------------------------------------------- stock reconciliation between stock files
def reconcile_cached(account, channels, days_back=30, max_gap=7):
    return _reconcile(data_version(), _acc(account), tuple(channels), days_back, max_gap)


@st.cache_data(ttl=3600, show_spinner="بيطابق المخزون…", max_entries=12)
def _reconcile(version, account, channels, days_back, max_gap):
    """For each pair of consecutive stock days (d0, d1) and noon SKU:
        expected = total at noon on d0 + GRN received on d0..d1-1 - units ordered on d0..d1-1
        diff     = total at noon on d1 - expected
    total = saleable + inbound + unsellable. Only periods whose sales days are all uploaded are used.
    Returns (detail per period and SKU, summary per SKU over the last `days_back` days, info dict)."""
    snaps = saleable_by_day(account)
    info = {"periods": 0, "skipped": 0, "from": None, "to": None}
    if snaps.empty:
        return pd.DataFrame(), pd.DataFrame(), info
    dem = demand(account)
    dem = dem[dem["noon_sku"].notna() & dem["fulfillment"].isin(channels)]
    covered = set(demand_days(account))
    grn = db.read("SELECT noon_sku, qty, grn_date FROM grn_lines WHERE account = :a", a=account)
    grn["grn_date"] = pd.to_datetime(grn["grn_date"], errors="coerce")
    days = sorted(snaps["day"].unique())
    last = days[-1]
    days = [d for d in days if d >= last - pd.Timedelta(days=days_back)]
    rows = []
    for d0, d1 in zip(days[:-1], days[1:]):
        span = pd.date_range(d0, d1 - pd.Timedelta(days=1))
        if (d1 - d0).days > max_gap or any(d not in covered for d in span):
            info["skipped"] += 1
            continue
        a = snaps[snaps["day"] == d0].set_index("noon_sku")
        b = snaps[snaps["day"] == d1].set_index("noon_sku")
        sold = dem[(dem["order_day"] >= d0) & (dem["order_day"] < d1)].groupby("noon_sku").size()
        got = grn[(grn["grn_date"] >= d0) & (grn["grn_date"] < d1)].groupby("noon_sku")["qty"].sum()
        keys = a.index.union(b.index).union(sold.index).union(got.index)
        t = pd.DataFrame(index=keys)
        t["partner_sku"] = b["partner_sku"].reindex(keys).fillna(a["partner_sku"].reindex(keys))
        for c in ["total", "saleable", "unsellable"]:
            t[f"{c}_0"] = a[c].reindex(keys).fillna(0)
            t[f"{c}_1"] = b[c].reindex(keys).fillna(0)
        t["received"] = got.reindex(keys).fillna(0)
        t["sold"] = sold.reindex(keys).fillna(0)
        t["expected"] = t["total_0"] + t["received"] - t["sold"]
        t["diff"] = t["total_1"] - t["expected"]
        t["d0"], t["d1"] = d0, d1
        rows.append(t.reset_index(names="noon_sku"))
        info["periods"] += 1
    if not rows:
        return pd.DataFrame(), pd.DataFrame(), info
    det = pd.concat(rows, ignore_index=True)
    info["from"], info["to"] = det["d0"].min(), det["d1"].max()
    summ = det.groupby("noon_sku").agg(
        partner_sku=("partner_sku", "last"), total_start=("total_0", "first"), received=("received", "sum"),
        sold=("sold", "sum"), expected_end=("expected", "last"), total_end=("total_1", "last"),
        diff=("diff", "sum"), plus=("diff", lambda x: x[x > 0].sum()), minus=("diff", lambda x: x[x < 0].sum()),
        unsellable_start=("unsellable_0", "first"), unsellable_end=("unsellable_1", "last"),
        periods=("d1", "nunique")).reset_index()
    summ["expected_end"] = summ["total_start"] + summ["received"] - summ["sold"]
    return det, summ, info


def demand_days(account=None):
    """Days whose sales are uploaded: every day up to the last monthly sales day + days in the daily summary."""
    return _demand_days(data_version(), _acc(account))


@st.cache_data(ttl=3600, show_spinner=False, max_entries=12)
def _demand_days(version, account):
    items, _, _ = get_items(account)
    out = set()
    if len(items):
        out |= set(pd.date_range(items["order_date"].min(), items["order_date"].max()))
    d = db.read("SELECT DISTINCT order_day FROM daily_sales WHERE account = :a", a=account)
    out |= set(pd.to_datetime(d["order_day"], errors="coerce").dropna())
    return sorted(out)


def freshness(account=None):
    """Last day of each data feed for the open account."""
    return _freshness(data_version(), _acc(account))


@st.cache_data(ttl=3600, show_spinner=False, max_entries=12)
def _freshness(version, account):
    q = lambda sql: db.read(sql, a=account).iloc[0, 0]  # noqa: E731
    return {"stock": q("SELECT MAX(substr(snapshot_at, 1, 10)) FROM noon_stock WHERE account = :a"),
            "daily": q("SELECT MAX(order_day) FROM daily_sales WHERE account = :a"),
            "monthly": q("SELECT MAX(substr(order_ts, 1, 10)) FROM sales WHERE account = :a"),
            "grn": q("SELECT MAX(grn_date) FROM grn_lines WHERE account = :a")}


# ---------------------------------------------------------------- noon deal: profit at a proposed deal price
def deal_catalog(account=None):
    """SKUs of the open account for the deal picker: from the latest stock file and the sales, with the
    average selling price of the last 30 days of sales."""
    return _deal_catalog(data_version(), _acc(account))


@st.cache_data(ttl=3600, show_spinner=False, max_entries=12)
def _deal_catalog(version, account):
    """One row per noon SKU: noon catalog, latest stock file and sales. Names / family / brand come from the
    catalog first. current_price = average selling price of the last 30 days; noon_price_now = catalog price."""
    cols = ["noon_sku", "partner_sku", "title", "brand", "family"]
    parts = []
    stock, _ = latest_noon_stock(account=account)
    if len(stock):
        parts.append(stock[cols])
    dem = demand(account)
    if len(dem):
        parts.append(dem.sort_values("order_day", ascending=False)[cols])
    nc = noon_catalog(account)
    if len(nc):
        parts.append(nc[cols])
    if not parts:
        return pd.DataFrame(columns=cols + ["current_price", "units_30", "noon_price_now"])
    cat = pd.concat(parts, ignore_index=True)
    cat = cat[cat["partner_sku"].notna() | cat["noon_sku"].notna()]
    cat["partner_sku"] = cat["partner_sku"].fillna(cat["noon_sku"]).astype(str)
    cat["key"] = cat["noon_sku"].fillna("P:" + cat["partner_sku"])
    cat = cat.groupby("key", as_index=False, sort=False).agg(
        noon_sku=("noon_sku", "first"), partner_sku=("partner_sku", "first"), title=("title", "first"),
        brand=("brand", "first"), family=("family", "first")).drop(columns="key")
    cat = cat.drop_duplicates("partner_sku")
    if len(nc):  # the catalog wins for names, family and brand
        n = nc.set_index("noon_sku")
        for c in ["title", "family", "brand"]:
            cat[c] = cat["noon_sku"].map(n[c]).fillna(cat[c])
        cat["noon_price_now"] = cat["noon_sku"].map(n["active_price"])
    else:
        cat["noon_price_now"] = np.nan
    if len(dem):
        recent = dem[dem["order_day"] >= dem["order_day"].max() - pd.Timedelta(days=29)]
        cat["current_price"] = cat["noon_sku"].map(recent.groupby("noon_sku")["offer_price"].mean())
        cat["units_30"] = cat["noon_sku"].map(recent.groupby("noon_sku").size()).fillna(0)
    else:
        cat["current_price"], cat["units_30"] = np.nan, 0
    return fill_titles(cat.sort_values("units_30", ascending=False).reset_index(drop=True), account)


def noon_catalog(account=None):
    return _noon_catalog(data_version(), _acc(account))


@st.cache_data(ttl=3600, show_spinner=False, max_entries=12)
def _noon_catalog(version, account):
    return db.read("SELECT noon_sku, partner_sku, title, brand, family, barcodes, active_price, noon_status "
                   "FROM noon_catalog WHERE account = :a", a=account)


def _with_dims(g):
    """size_tier, chg_weight, dims_from_file per row from the latest stock files (noon sku, then partner sku)."""
    dims = sku_dimensions()
    by_noon = dims.set_index("noon_sku") if len(dims) else None
    by_partner = dims.drop_duplicates("partner_sku").set_index("partner_sku") if len(dims) else None
    tiers, weights, ok = [], [], []
    for r in g.itertuples():
        row = None
        if by_noon is not None and r.noon_sku in by_noon.index:
            row = by_noon.loc[r.noon_sku]
        elif by_partner is not None and r.partner_sku in by_partner.index:
            row = by_partner.loc[r.partner_sku]
        if row is not None and pd.notna(row["size_tier"]):
            tiers.append(row["size_tier"]); weights.append(row["chg_weight"]); ok.append(True)
        else:
            tiers.append(noon_fees.DEFAULT_TIER); weights.append(noon_fees.DEFAULT_WEIGHT); ok.append(False)
    return g.assign(size_tier=tiers, chg_weight=weights, dims_from_file=ok)


def deal_eval(rows, products, sku_map, target_margin, account=None):
    """rows: sku (partner sku, noon sku or barcode) + deal_price (incl VAT).
    Profit per unit at the deal price = price / (1 + VAT) - noon fees (ex VAT) - cost; margin on price ex VAT.
    Fees: Wadi Enaya Health & Nutrition flat 20%, otherwise the noon FBN fee table."""
    acc = _acc(account)
    cat = deal_catalog(acc)
    by_partner = cat.set_index("partner_sku")
    by_noon = cat.dropna(subset=["noon_sku"]).drop_duplicates("noon_sku").set_index("noon_sku")
    g = rows.copy()
    g["sku"] = g["sku"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    g["deal_price"] = pd.to_numeric(g["deal_price"], errors="coerce")
    g = g[(g["sku"] != "") & (g["sku"] != "nan")].reset_index(drop=True)
    if g.empty:
        return g
    # Excel often drops leading zeros (08817600 -> 8817600): also match without them
    no_zero = {str(k).lstrip("0"): k for k in by_partner.index}

    def resolve(k):
        if k in by_partner.index:
            return k
        if k in by_noon.index:
            return by_noon.at[k, "partner_sku"]
        return no_zero.get(k.lstrip("0"), k)

    g["partner_sku"] = [resolve(k) for k in g["sku"]]
    for c in ["noon_sku", "title", "brand", "family", "current_price", "units_30", "noon_price_now"]:
        known = [by_partner.at[k, c] if k in by_partner.index else None for k in g["partner_sku"]]
        if f"{c}_hint" in g:  # values from the uploaded file fill what the catalog does not have
            known = pd.Series(known, index=g.index).where(lambda x: x.notna(), g[f"{c}_hint"])
        g[c] = known
    g["current_price"] = pd.to_numeric(g["current_price"], errors="coerce")
    g["noon_price_now"] = pd.to_numeric(g["noon_price_now"], errors="coerce")
    g = _with_dims(g)
    m = match_products(g["partner_sku"], products, sku_map).drop_duplicates("partner_sku")
    # not linked to Odoo by its code: try the barcodes from the noon catalog
    nc = noon_catalog(acc)
    miss = m[m["odoo_id"].isna()]["partner_sku"]
    if len(miss) and len(nc) and len(products):
        bc = nc.dropna(subset=["barcodes"]).drop_duplicates("partner_sku")
        bc = bc.assign(key=bc["partner_sku"].astype(str).str.lstrip("0")).set_index("key")["barcodes"]
        for psku in miss:
            for code in str(bc.get(str(psku).lstrip("0"), "") or "").replace(";", ",").split(","):
                code = code.strip()
                if not code or code.lstrip("0") == str(psku).lstrip("0"):
                    continue
                hit = match_products(pd.Series([code]), products, sku_map).iloc[0]
                if pd.notna(hit["odoo_id"]):
                    m.loc[m["partner_sku"] == psku, ["odoo_id", "pack_qty", "match_type"]] = \
                        [hit["odoo_id"], hit["pack_qty"], "catalog_barcode"]
                    break
    g = g.merge(m, on="partner_sku", how="left")
    p = apply_cost(products).set_index("odoo_id") if len(products) else None
    g["pack_qty"] = g["pack_qty"].fillna(1)
    g["cost"] = (g["odoo_id"].map(p["eff_cost"]) * g["pack_qty"]) if p is not None else np.nan
    g["tax_rate"] = (g["odoo_id"].map(p["tax_rate"]) if p is not None else np.nan)
    g["tax_rate"] = pd.to_numeric(g["tax_rate"], errors="coerce").fillna(DEFAULT_TAX)
    if p is not None:
        g["title"] = g["title"].fillna(g["odoo_id"].map(p["name"]))
    g["title"] = g["title"].fillna(g["partner_sku"])

    def at_price(col):
        f = [noon_fees.fees(r.family, getattr(r, col), r.size_tier, r.chg_weight, acc)
             if pd.notna(getattr(r, col)) else (np.nan, np.nan, np.nan, "") for r in g.itertuples()]
        ref, out, tot = (pd.Series([x[i] for x in f], index=g.index, dtype=float) for i in range(3))
        ex = g[col] / (1 + g["tax_rate"])
        profit = ex - tot - g["cost"]
        return ref, out, tot, ex, profit, profit / ex, [x[3] for x in f]

    ref, out, tot, ex, profit, margin, labels = at_price("deal_price")
    g["price_ex_vat"], g["referral_fee"], g["outbound_fee"], g["fee_total"] = ex, ref, out, tot
    g["profit"], g["margin"] = profit, margin
    g["fee_source"] = [("Health & Nutrition 20% (وادي عناية)" if "flat" in lb else "جدول نون FBN")
                       + ("" if ok or "flat" in lb else " · مقاس افتراضي") for lb, ok in zip(labels, g["dims_from_file"])]
    _, _, _, _, p_now, m_now, _ = at_price("current_price")
    g["profit_now"], g["margin_now"] = p_now, m_now
    g["break_even_price"] = [noon_fees.price_for_margin(r.cost, r.family, r.size_tier, r.chg_weight, r.tax_rate, 0,
                                                        acc) if pd.notna(r.cost) and r.cost > 0 else np.nan
                             for r in g.itertuples()]
    g["target_price"] = [noon_fees.price_for_margin(r.cost, r.family, r.size_tier, r.chg_weight, r.tax_rate,
                                                    target_margin, acc) if pd.notna(r.cost) and r.cost > 0 else np.nan
                         for r in g.itertuples()]
    g["discount"] = 1 - g["deal_price"] / g["current_price"]
    no_cost = g["cost"].isna() | (g["cost"] <= 0)
    g.loc[no_cost, ["profit", "margin", "profit_now", "margin_now"]] = np.nan
    g["verdict"] = np.select(
        [no_cost, g["deal_price"].isna(), g["profit"] < 0, g["margin"] < target_margin],
        ["⚪ مفيش تكلفة", "—", "🔴 خسران", "🟡 كسبان تحت الهامش"], "🟢 كسبان")
    return g


# ---------------------------------------------------------------- noon deal file (offer price vs noon reco price)
DEAL_FILE_COLS = {"partner_sku", "offer_price", "Reco price"}


def category_family(cat):
    """noon category display name -> fee table family code ("Food & Beverages" -> food_beverage)."""
    if not isinstance(cat, str) or not cat.strip():
        return None
    code = "_".join(cat.lower().replace("&", " ").split())
    return {"food_beverages": "food_beverage"}.get(code, code)


def deal_file(raw, products, sku_map, target_margin, account=None):
    """noon deal file: offer_price = our price, Reco price = noon's price."""
    d = raw.copy()
    d.columns = [str(c).strip() for c in d.columns]
    rows = pd.DataFrame({
        "sku": d["partner_sku"], "our_price": pd.to_numeric(d["offer_price"], errors="coerce"),
        "noon_price": pd.to_numeric(d["Reco price"], errors="coerce"),
        "noon_sku_hint": d.get("sku_code"), "title_hint": d.get("title"),
        "family_hint": d["category"].map(category_family) if "category" in d else None,
        "category": d.get("category"),
        "original_price": pd.to_numeric(d["original_price"], errors="coerce") if "original_price" in d else np.nan,
        "row_no": range(len(d))})
    return deal_compare(rows, products, sku_map, target_margin, account)


DEAL_DECISIONS = ["✅ اقبل سعر نون", "✏️ نرد بسعر أقل من سعرنا", "⚠️ خليك على سعرنا", "❌ ماتدخلش الديل",
                  "🟢 سعرنا كسبان", "🟡 سعرنا تحت الهامش", "🔴 سعرنا خسران", "⚪ مالوش تكلفة"]


def deal_compare(rows, products, sku_map, target_margin, account=None):
    """rows: sku, our_price (what we want to sell at), noon_price (what noon wants, optional), both incl VAT.
    Profit / margin at both prices, and the price to answer noon with:
      noon's price reaches the target margin          -> accept noon's price
      the lowest price for the target margin lies between noon's price and ours -> answer with it
      our price makes a profit but under the target  -> keep our price
      our price loses money                          -> skip the deal
    Without noon's price only our price is judged."""
    r = rows.copy()
    if "noon_price" not in r:
        r["noon_price"] = np.nan
    r["noon_price"] = pd.to_numeric(r["noon_price"], errors="coerce")
    if "original_price" not in r:
        r["original_price"] = np.nan
    g = deal_eval(r.rename(columns={"our_price": "deal_price"}), products, sku_map, target_margin, account)
    if g.empty:
        return g
    acc = _acc(account)
    g = g.rename(columns={"deal_price": "offer_price", "profit": "profit_offer", "margin": "margin_offer",
                          "fee_total": "fee_offer"})
    g = g.rename(columns={"noon_price": "reco_price"})
    g["fee_reco"] = [noon_fees.fees(x.family, x.reco_price, x.size_tier, x.chg_weight, acc)[2]
                     if pd.notna(x.reco_price) else np.nan for x in g.itertuples()]
    g["profit_reco"] = g["reco_price"] / (1 + g["tax_rate"]) - g["fee_reco"] - g["cost"]
    g["margin_reco"] = g["profit_reco"] / (g["reco_price"] / (1 + g["tax_rate"]))
    base = g["original_price"].where(g["original_price"].notna(), g["current_price"])
    g["disc_offer"] = 1 - g["offer_price"] / base
    g["disc_reco"] = 1 - g["reco_price"] / base
    no_cost = g["cost"].isna() | (g["cost"] <= 0)
    g.loc[no_cost, ["profit_reco", "margin_reco"]] = np.nan
    has_noon = g["reco_price"].notna()
    tp = np.ceil(g["target_price"] * 100) / 100
    accept = has_noon & (g["margin_reco"] >= target_margin)
    lower = has_noon & ~accept & (tp > g["reco_price"]) & (tp <= g["offer_price"])
    keep = has_noon & ~accept & ~lower & (g["profit_offer"] >= 0)
    skip = has_noon & (g["profit_offer"] < 0)
    g["decision"] = np.select(
        [no_cost, accept, lower, keep, skip,
         ~has_noon & (g["profit_offer"] < 0), ~has_noon & (g["margin_offer"] < target_margin), ~has_noon],
        ["⚪ مالوش تكلفة", "✅ اقبل سعر نون", "✏️ نرد بسعر أقل من سعرنا", "⚠️ خليك على سعرنا",
         "❌ ماتدخلش الديل", "🔴 سعرنا خسران", "🟡 سعرنا تحت الهامش", "🟢 سعرنا كسبان"], "—")
    g["suggested_price"] = np.where(no_cost, np.nan,
                                    np.select([accept, lower, keep], [g["reco_price"], tp, g["offer_price"]], np.nan))
    g["profit_suggested"] = np.nan
    g["margin_suggested"] = np.nan
    has = g["suggested_price"].notna()
    if has.any():
        fs = [noon_fees.fees(x.family, x.suggested_price, x.size_tier, x.chg_weight, acc)[2]
              for x in g[has].itertuples()]
        ex = g.loc[has, "suggested_price"] / (1 + g.loc[has, "tax_rate"])
        g.loc[has, "profit_suggested"] = ex - fs - g.loc[has, "cost"]
        g.loc[has, "margin_suggested"] = g.loc[has, "profit_suggested"] / ex
    return g


# ---------------------------------------------------------------- product names
def fill_titles(df, account=None, title_col="title"):
    """Fill missing names: any uploaded noon stock file, then the monthly sales files, then the matched
    Odoo product. (The daily sales export has no product name.)"""
    if df.empty or title_col not in df or df[title_col].notna().all():
        return df
    by_noon, by_partner, odoo = _titles(data_version(), _acc(account))
    out = df.copy()
    t = out[title_col].replace("", np.nan)
    if "noon_sku" in out:
        t = t.fillna(out["noon_sku"].map(by_noon))
    if "partner_sku" in out:
        t = t.fillna(out["partner_sku"].map(by_partner))
        t = t.fillna(out["partner_sku"].astype(str).str.lstrip("0").map(  # 08817600 vs 8817600
            by_partner.set_axis(by_partner.index.astype(str).str.lstrip("0")).loc[
                lambda x: ~x.index.duplicated()]))
        miss = out.loc[t.isna(), "partner_sku"].dropna().astype(str).unique()
        if len(miss) and len(odoo):
            m = match_products(pd.Series(miss), odoo, _sku_map(data_version()))
            m["odoo_id"] = pd.to_numeric(m["odoo_id"], errors="coerce")
            names = m.merge(odoo[["odoo_id", "name"]].astype({"odoo_id": float}), on="odoo_id", how="left") \
                .drop_duplicates("partner_sku").set_index("partner_sku")["name"]
            t = t.fillna(out["partner_sku"].astype(str).map(names))
    out[title_col] = t
    return out


@st.cache_data(ttl=3600, show_spinner=False, max_entries=12)
def _titles(version, account):
    c = db.read("SELECT noon_sku, partner_sku, title FROM noon_catalog WHERE account = :a AND title IS NOT NULL",
                a=account)
    s = db.read("SELECT noon_sku, partner_sku, title FROM noon_stock WHERE account = :a AND title IS NOT NULL "
                "ORDER BY snapshot_at DESC", a=account)
    s = pd.concat([c, s], ignore_index=True)
    items, products, _ = get_items(account)
    i = items[["noon_sku", "partner_sku", "product_name"]].rename(columns={"product_name": "title"}) \
        if len(items) else pd.DataFrame(columns=["noon_sku", "partner_sku", "title"])
    both = pd.concat([s, i], ignore_index=True).dropna(subset=["title"])
    by_noon = both.dropna(subset=["noon_sku"]).drop_duplicates("noon_sku").set_index("noon_sku")["title"]
    by_partner = both.dropna(subset=["partner_sku"]).drop_duplicates("partner_sku").set_index("partner_sku")["title"]
    return by_noon, by_partner, products
