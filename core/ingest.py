"""Read noon export files (Sales report, Transaction View) into the database."""
import io

import pandas as pd

from core import accounts, db

SALES_COLS = {"item_nr", "partner_sku", "status", "offer_price", "fulfillment_model", "order_timestamp"}
TX_COLS = {"Item Nr", "Order Nr", "Transaction Type", "Net Proceeds", "Total"}
STOCK_COLS = {"partner_sku", "sku", "qty", "inventory_type", "warehouse_code"}
CATALOG_COLS = {"partner_sku", "sku_child", "noon_title", "family_code"}

FULFILLMENT_NAMES = {
    "fulfilled by noon (fbn)": "Express",
    "fbn": "Express",
    "fulfilled by partner (fbp)": "Market",
    "fbp": "Market",
    "supermall": "Supermall",
}


def _clean_sku(v):
    if pd.isna(v):
        return None
    s = str(v).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


def detect_kind(df):
    cols = set(df.columns)
    if SALES_COLS <= cols:
        return "sales"
    if TX_COLS <= cols:
        return "transactions"
    if STOCK_COLS <= cols:
        return "noon_stock"
    if CATALOG_COLS <= cols:
        return "catalog"
    return None


def read_file(name, content):
    if name.lower().endswith(".csv"):
        return pd.read_csv(io.BytesIO(content), dtype=str)
    return pd.read_excel(io.BytesIO(content), dtype=str)


def _num(s):
    return pd.to_numeric(s, errors="coerce").fillna(0.0)


def sales_frame(df, upload_id=None):
    """noon Sales report / daily sales export -> clean frame (no database)."""
    out = pd.DataFrame({
        "item_nr": df["item_nr"].str.strip(),
        "order_nr": df["item_nr"].str.strip().str.rsplit("-", n=1).str[0],
        "partner_sku": df["partner_sku"].map(_clean_sku),
        "noon_sku": df.get("sku"),
        "status": df["status"].str.strip(),
        "offer_price": _num(df["offer_price"]),
        "brand": df.get("brand_code"),
        "family": df.get("family"),
        "fulfillment": df["fulfillment_model"].str.strip().str.lower().map(FULFILLMENT_NAMES)
        .fillna(df["fulfillment_model"]),
        "order_ts": pd.to_datetime(df["order_timestamp"], errors="coerce").dt.strftime("%Y-%m-%d %H:%M"),
        "delivered_ts": pd.to_datetime(df.get("delivered_timestamp"), errors="coerce").dt.strftime("%Y-%m-%d %H:%M")
        if "delivered_timestamp" in df else None,
        "upload_id": upload_id,
    })
    return out[out["item_nr"].notna()]


def load_sales(df, upload_id, account):
    return db.upsert(sales_frame(df, upload_id).assign(account=account), "sales", "item_nr")


def load_transactions(df, upload_id, account):
    df = df.copy()
    c = lambda name: _num(df[name]) if name in df else 0.0  # noqa: E731
    out = pd.DataFrame({
        "order_nr": df["Order Nr"],
        "item_nr": df["Item Nr"],
        "partner_sku": df.get("Partner SKUs", pd.Series(dtype=str)).map(_clean_sku),
        "noon_sku": df.get("SKUs"),
        "title": df.get("Title"),
        "tx_type": df["Transaction Type"],
        "tx_date": pd.to_datetime(df.get("Transaction Date"), errors="coerce").dt.strftime("%Y-%m-%d"),
        "order_date": pd.to_datetime(df.get("Order Date"), errors="coerce").dt.strftime("%Y-%m-%d"),
        "net_proceeds": c("Net Proceeds"),
        "referral": c("Referral Fee including VAT"),
        "fulfillment_fee": c("Fullfilment & Logistics Fees including VAT"),
        "shipping_credit": c("Shipping Credits including VAT"),
        "other_fees": c("Other Order Fees including VAT"),
        "subsidies": c("Order Subsidies including VAT"),
        "others": c("Others including VAT"),
        "non_order": c("Non-Order Fees including VAT") + c("Non-Order Subsidies including VAT"),
        "total": c("Total"),
        "upload_id": upload_id,
    })
    # A stable key so uploading the same file twice does not double count.
    raw = df.fillna("").astype(str).agg("|".join, axis=1)
    occurrence = raw.groupby(raw).cumcount()
    out["row_hash"] = [db.row_hash([r, o]) for r, o in zip(raw, occurrence)]
    out["account"] = account
    return db.upsert(out, "transactions", "row_hash")


def load_noon_stock(df, upload_id, account):
    # The stock snapshot belongs to the day the file is uploaded (Riyadh time).
    day = pd.Timestamp.now(tz="Asia/Riyadh").strftime("%Y-%m-%d")
    out = pd.DataFrame({
        "snapshot_at": day,
        "partner_sku": df["partner_sku"].map(_clean_sku),
        "noon_sku": df["sku"].str.strip(),
        "title": df.get("title"),
        "brand": df.get("brand"),
        "family": df.get("family"),
        "warehouse_code": df["warehouse_code"],
        "inventory_type": df["inventory_type"].str.strip().str.lower(),
        "reason_code": df.get("reason_code"),
        "qty": _num(df["qty"]),
        "weight": pd.to_numeric(df.get("weight"), errors="coerce"),
        "volumetric_weight": pd.to_numeric(df.get("volumetric_weight"), errors="coerce"),
        "size_tier": df.get("classification_code"),
        "upload_id": upload_id,
        "account": account,
    })
    raw = df.fillna("").astype(str).agg("|".join, axis=1)
    out["row_hash"] = [db.row_hash([account, day, r, o]) for r, o in zip(raw, raw.groupby(raw).cumcount())]
    # one snapshot per day and account: a later upload on the same day replaces the earlier one
    db.execute("DELETE FROM noon_stock WHERE substr(snapshot_at, 1, 10) = :d AND account = :a", d=day, a=account)
    # keep the original stock file 30 days only (the stock rows stay)
    cutoff = (pd.Timestamp.now(tz="Asia/Riyadh") - pd.Timedelta(days=STOCK_FILE_DAYS)).strftime("%Y-%m-%d")
    db.execute("UPDATE uploads SET content = NULL WHERE kind = 'noon_stock' AND account = :a "
               "AND uploaded_at < :c AND content IS NOT NULL", a=account, c=cutoff)
    return db.upsert(out, "noon_stock", "row_hash")


def file_account(df):
    """noon partner id written inside sales and stock files (id_partner)."""
    if "id_partner" not in df:
        return None
    ids = df["id_partner"].dropna().astype(str).str.replace(r"\.0$", "", regex=True).str.strip().unique()
    return ids[0] if len(ids) == 1 else None


def tx_account(df):
    """Transaction View has no partner id: find the account whose stored sales contain its ITEM numbers.
    Order numbers are not used: one noon customer order can hold items from several sellers, so the
    same Order Nr appears in more than one account. Item Nr is unique to the seller's item."""
    items = df["Item Nr"].dropna().astype(str).str.strip().unique().tolist()[:3000]
    if not items:
        return None
    hits = {}
    for i in range(0, len(items), 500):
        chunk = items[i:i + 500]
        ph = ",".join(f":o{j}" for j in range(len(chunk)))
        r = db.read(f"SELECT account, COUNT(*) AS n FROM sales WHERE item_nr IN ({ph}) GROUP BY account",
                    **{f"o{j}": v for j, v in enumerate(chunk)})
        for a, n in zip(r["account"], r["n"]):
            hits[a] = hits.get(a, 0) + int(n)
    return max(hits, key=hits.get) if hits else None


def check_account(df, kind, account):
    """Raise if the file clearly belongs to another account."""
    found = file_account(df) if kind in ("sales", "noon_stock") else tx_account(df)
    if found and str(found) != str(account):
        raise ValueError(f"الملف ده تبع حساب **{accounts.label(found)}** مش {accounts.label(account)} — "
                         "ارجع لصفحة الحسابات وادخل على الحساب الصح وارفعه من هناك.")


def ingest(name, content, account, uploaded_by=None):
    df = read_file(name, content)
    df.columns = [str(c).strip() for c in df.columns]
    kind = detect_kind(df)
    if kind is None:
        raise ValueError("الملف ده مش Sales report ولا Transaction View ولا Inventory ولا Catalog export من نون "
                         "— راجع الأعمدة.")
    if kind == "catalog":
        return kind, save_catalog(df, name, account, uploaded_by)
    check_account(df, kind, account)
    upload_id = db.save_upload(kind, name, content, len(df), account, uploaded_by)
    loader = {"sales": load_sales, "transactions": load_transactions, "noon_stock": load_noon_stock}[kind]
    n = loader(df, upload_id, account)
    return kind, n


STOCK_FILE_DAYS = 30

# ---------------------------------------------------------------- daily sales summary (no file kept)
DAILY_KEEP_DAYS = 200
LOST = {"Cancelled", "Could Not Be Delivered", "CIR"}


def save_daily(raw, filename, account, uploaded_by=None):
    """Keep a small per-item summary of the daily sales export for the stock forecast.
    The file itself is not stored. Re-uploading the same items updates their status."""
    f = sales_frame(raw)
    f = f[pd.to_datetime(f["order_ts"], errors="coerce").notna()]
    if f.empty:
        return 0, None, None
    upload_id = db.save_upload("daily_sales", filename, None, len(f), account, uploaded_by)
    out = pd.DataFrame({
        "row_key": account + ":" + f["item_nr"].astype(str),
        "account": account, "item_nr": f["item_nr"], "order_day": f["order_ts"].str[:10],
        "partner_sku": f["partner_sku"], "noon_sku": f["noon_sku"].astype(str).str.strip(),
        "fulfillment": f["fulfillment"], "status": f["status"], "offer_price": f["offer_price"],
        "brand": f["brand"], "family": f["family"], "upload_id": upload_id})
    n = db.upsert(out, "daily_sales", "row_key")
    cutoff = (pd.Timestamp.now(tz="Asia/Riyadh") - pd.Timedelta(days=DAILY_KEEP_DAYS)).strftime("%Y-%m-%d")
    db.execute("DELETE FROM daily_sales WHERE account = :a AND order_day < :c", a=account, c=cutoff)
    return n, out["order_day"].min(), out["order_day"].max()


# ---------------------------------------------------------------- noon catalog export (no file kept)
def save_catalog(df, filename, account, uploaded_by=None):
    """Replace the account's catalog: noon sku, partner sku, name, brand, family, barcodes, active price."""
    found = set(df["id_partner"].dropna().astype(str).str.strip().str.replace(r"\.0$", "", regex=True)) \
        if "id_partner" in df else set()
    found.discard("")
    if found and found != {str(account)}:
        other = sorted(found - {str(account)})[0]
        raise ValueError(f"الكتالوج ده تبع حساب **{accounts.label(other)}** مش {accounts.label(account)} — "
                         "ادخل على الحساب الصح وارفعه من هناك.")
    s = lambda c: df[c].astype(str).str.strip().replace({"nan": None, "": None}) if c in df else None  # noqa: E731
    out = pd.DataFrame({"noon_sku": s("sku_child"), "partner_sku": s("partner_sku"), "title": s("noon_title"),
                        "brand": s("noon_brand"), "family": s("family_code"), "barcodes": s("partner_barcodes"),
                        "active_price": pd.to_numeric(df.get("active_price"), errors="coerce"),
                        "noon_status": s("noon_status"), "is_active": s("is_active")})
    out = out.dropna(subset=["noon_sku"]).drop_duplicates("noon_sku", keep="last")
    upload_id = db.save_upload("catalog", filename, None, len(out), account, uploaded_by)
    out["account"], out["upload_id"] = account, upload_id
    out["row_key"] = account + ":" + out["noon_sku"]
    db.execute("DELETE FROM noon_catalog WHERE account = :a", a=account)
    db.execute("DELETE FROM uploads WHERE kind = 'catalog' AND account = :a AND id <> :u", a=account, u=upload_id)
    return db.upsert(out, "noon_catalog", "row_key")
