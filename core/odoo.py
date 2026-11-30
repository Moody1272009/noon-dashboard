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
        if self.noon_field:
            available = self.call("product.product", "fields_get", attributes=["type"])
            if self.noon_field in available:
                fields.append(self.noon_field)
            else:
                self.noon_field = None
        domain = [["sale_ok", "=", True]]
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
            for t in self.call("account.tax", "read", tax_ids, fields=["amount", "amount_type"]):
                taxes[t["id"]] = t["amount"] / 100 if t["amount_type"] == "percent" else 0
        return rows, taxes


def _str(v):
    return None if v in (False, None, "") else str(v).strip()


def sync_products(progress=None):
    o = Odoo()
    rows, taxes = o.fetch_products(progress)
    df = pd.DataFrame([{
        "odoo_id": r["id"],
        "default_code": _str(r.get("default_code")),
        "barcode": _str(r.get("barcode")),
        "noon_ref": _str(r.get(o.noon_field)) if o.noon_field else None,
        "name": r.get("name"),
        "cost": float(r.get("standard_price") or 0),
        "qty_on_hand": float(r.get("qty_available") or 0),
        "list_price": float(r.get("list_price") or 0),
        "tax_rate": max([taxes.get(t, 0) for t in (r.get("taxes_id") or [])] or [0.0]),
        "category": r["categ_id"][1] if r.get("categ_id") else None,
        "synced_at": db.now(),
    } for r in rows])
    db.replace_table(df, "products")
    db.set_setting("odoo_last_sync", db.now())
    return len(df), o.version


def test_connection():
    o = Odoo()
    return o.version, o.uid
