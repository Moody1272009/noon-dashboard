"""Odoo 18 (Odoo.sh) connection over the external XML-RPC API.

Required secrets:  ODOO_URL, ODOO_DB, ODOO_USER, ODOO_API_KEY
Optional secrets:  ODOO_NOON_REF_FIELD  (custom field on product holding the noon SKU,
                                         e.g. x_studio_noon_internal_reference)
                   ODOO_WAREHOUSE_ID    (stock of one warehouse only)
                   ODOO_COMPANY_ID      (multi-company databases)
"""
import xmlrpc.client

import pandas as pd

from core import db

FIELDS = ["default_code", "barcode", "name", "standard_price", "qty_available",
          "list_price", "taxes_id", "categ_id", "active"]


def config():
    keys = ["ODOO_URL", "ODOO_DB", "ODOO_USER", "ODOO_API_KEY",
            "ODOO_NOON_REF_FIELD", "ODOO_WAREHOUSE_ID", "ODOO_COMPANY_ID"]
    return {k: db._secret(k) for k in keys}


def is_configured():
    c = config()
    return all(c[k] for k in ["ODOO_URL", "ODOO_DB", "ODOO_USER", "ODOO_API_KEY"])


class Odoo:
    def __init__(self):
        c = config()
        self.url = c["ODOO_URL"].rstrip("/")
        self.db, self.user, self.key = c["ODOO_DB"], c["ODOO_USER"], c["ODOO_API_KEY"]
        self.noon_field = c["ODOO_NOON_REF_FIELD"]
        self.ctx = {}
        if c["ODOO_WAREHOUSE_ID"]:
            self.ctx["warehouse"] = int(c["ODOO_WAREHOUSE_ID"])
        if c["ODOO_COMPANY_ID"]:
            self.ctx["allowed_company_ids"] = [int(c["ODOO_COMPANY_ID"])]
        common = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/common", allow_none=True)
        self.version = common.version().get("server_version")
        self.uid = common.authenticate(self.db, self.user, self.key, {})
        if not self.uid:
            raise PermissionError("Odoo رفض الدخول — راجع ODOO_DB و ODOO_USER و ODOO_API_KEY.")
        self.models = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/object", allow_none=True)

    def call(self, model, method, *args, **kw):
        if self.ctx:
            kw.setdefault("context", self.ctx)
        return self.models.execute_kw(self.db, self.uid, self.key, model, method, list(args), kw)

    def fetch_products(self, progress=None):
        fields = list(FIELDS)
        # noon SKU field on the product: the configured one, else auto-detect (e.g. noon_internal_ref)
        available = self.call("product.product", "fields_get", attributes=["type"]) or {}
        if self.noon_field not in available:
            self.noon_field = next((f for f in ["noon_internal_ref", "x_studio_noon_internal_reference",
                                                "x_noon_internal_reference", "x_noon_sku"] if f in available), None)
        if self.noon_field:
            fields.append(self.noon_field)
        domain = []
        total = self.call("product.product", "search_count", domain)
        rows, offset, page = [], 0, 500
        while offset < total:
            rows += self.call("product.product", "search_read", domain,
                              fields=fields, offset=offset, limit=page, order="id")
            offset += page
            if progress:
                progress(min(offset, total) / max(total, 1))
        tax_ids = sorted({t for r in rows for t in (r.get("taxes_id") or [])})
        taxes = {}
        if tax_ids:
            # A product carries the sale taxes of every company in the database (e.g. 0% for Wadi Enaya and
            # 15% for another company). Keep only the taxes of the company that sells on noon.
            company = self.company_id()
            for t in self.call("account.tax", "read", tax_ids, fields=["amount", "amount_type", "company_id"]):
                if company and t.get("company_id") and t["company_id"][0] != company:
                    continue
                taxes[t["id"]] = t["amount"] / 100 if t["amount_type"] == "percent" else 0
        return rows, taxes

    def company_id(self):
        """ODOO_COMPANY_ID if set, else the API user's current company."""
        if self.ctx.get("allowed_company_ids"):
            return self.ctx["allowed_company_ids"][0]
        try:
            u = self.models.execute_kw(self.db, self.uid, self.key, "res.users", "read", [[self.uid]],
                                       {"fields": ["company_id"]})
            return u[0]["company_id"][0] if u and u[0].get("company_id") else None
        except Exception:
            return None

    def fetch_last_purchase(self):
        """Latest row per product from the custom 'Last Purchase Price' report (purchase.last.price.report)."""
        model = "purchase.last.price.report"
        try:
            total = self.call(model, "search_count", [])
        except xmlrpc.client.Fault:
            return {}  # report module not installed on this database
        fields = ["product_id", "purchase_price", "purchase_date", "vendor_id",
                  "purchase_order_id", "noon_internal_ref"]
        latest, offset, page = {}, 0, 1000
        while offset < total:
            for r in self.call(model, "search_read", [], fields=fields, offset=offset, limit=page,
                               order="purchase_date desc, id desc"):
                pid = r["product_id"][0] if r.get("product_id") else None
                if pid and pid not in latest:
                    latest[pid] = dict(r)
                elif pid and not latest[pid].get("noon_internal_ref") and r.get("noon_internal_ref"):
                    latest[pid]["noon_internal_ref"] = r["noon_internal_ref"]  # keep any known noon SKU
            offset += page
        return latest


def fetch_noon_packs(o):
    """noon.sale (Noon Sales in Odoo): noon SKU of a pack -> single-piece product + pieces per pack."""
    try:
        rows = o.call("noon.sale", "search_read", [], fields=["sku", "product_id", "quantity"])
    except xmlrpc.client.Fault:
        return pd.DataFrame(columns=["sku", "odoo_id", "qty", "synced_at"])  # module not installed
    df = pd.DataFrame([{"sku": _str(r.get("sku")), "odoo_id": r["product_id"][0] if r.get("product_id") else None,
                        "qty": float(r.get("quantity") or 1), "synced_at": db.now()} for r in rows])
    if df.empty:
        return pd.DataFrame(columns=["sku", "odoo_id", "qty", "synced_at"])
    return df.dropna(subset=["sku", "odoo_id"]).drop_duplicates("sku", keep="last")


def _str(v):
    return None if v in (False, None, "") else str(v).strip()


def sync_products(progress=None):
    o = Odoo()
    rows, taxes = o.fetch_products(progress)
    last = o.fetch_last_purchase()
    df = pd.DataFrame([{
        "odoo_id": r["id"],
        "default_code": _str(r.get("default_code")),
        "barcode": _str(r.get("barcode")),
        "noon_ref": (_str(r.get(o.noon_field)) if o.noon_field else None)
        or _str(last.get(r["id"], {}).get("noon_internal_ref")),
        "name": r.get("name"),
        "cost": float(r.get("standard_price") or 0),
        "qty_on_hand": float(r.get("qty_available") or 0),
        "list_price": float(r.get("list_price") or 0),
        "tax_rate": (max([taxes[t] for t in r["taxes_id"] if t in taxes] or [None]) if r.get("taxes_id") else 0.0),
        "category": r["categ_id"][1] if r.get("categ_id") else None,
        "last_purchase_price": float(last[r["id"]]["purchase_price"] or 0) if r["id"] in last else None,
        "last_purchase_date": _str(last[r["id"]]["purchase_date"])[:10] if r["id"] in last else None,
        "last_vendor": last[r["id"]]["vendor_id"][1] if r["id"] in last and last[r["id"]].get("vendor_id") else None,
        "last_po": last[r["id"]]["purchase_order_id"][1] if r["id"] in last and last[r["id"]].get("purchase_order_id") else None,
        "synced_at": db.now(),
    } for r in rows])
    db.replace_table(df, "products")
    db.set_setting("odoo_last_sync", db.now())
    packs = fetch_noon_packs(o)
    db.replace_table(packs, "odoo_packs")
    return len(df), o.version, int(df["last_purchase_price"].notna().sum()), len(packs)


def test_connection():
    o = Odoo()
    return o.version, o.uid
