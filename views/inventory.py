import numpy as np
import plotly.express as px
import streamlit as st

from core import calc, db, ui

ui.setup("Inventory & Forecast", "📦")

items, products, tx = calc.get_items()
if products.empty:
    st.info("مفيش منتجات من Odoo لسه — اعمل Sync من صفحة **Upload and Odoo**.")
    st.stop()
ui.need_data(items)

st.caption(f"Stock from Odoo · last sync: {db.get_setting('odoo_last_sync', 'never')}")
with st.sidebar:
    st.markdown("### Forecast settings")
    window = st.slider("Sales history to use (days)", 7, 90, 30)
    horizon = st.slider("Forecast period (days)", 7, 90, 30)
    lead = st.number_input("Supplier lead time (days)", 0, 90, 7)
    safety = st.number_input("Safety stock (days)", 0, 60, 7)

df, start, end = calc.stock_forecast(items, products, window, horizon, lead, safety)
st.caption(f"Sales rate based on {start:%d %b %Y} → {end:%d %b %Y} (latest uploaded sales).")

active = df[(df["units_sold"] > 0) | (df["qty_on_hand"] > 0)].copy()
active["days_of_cover"] = active["days_of_cover"].replace(np.inf, np.nan)
reorder = active[active["status"] == "Reorder now"]
oos = active[(active["status"] == "Out of stock") & (active["units_sold"] > 0)]
dead = active[active["status"] == "No sales"]

open_ = ui.card_buttons([
    ("active", "Active SKUs", f"{len(active):,}", "#2a6fdb"),
    ("value", "Stock value (cost)", ui.money(active["stock_value"].sum()), "#1e9e5a"),
    ("reorder", "Reorder now", f"{len(reorder):,}", "#f2a900"),
    ("oos", "Out of stock & selling", f"{len(oos):,}", "#d64545"),
    ("dead", "No sales (dead stock)", f"{len(dead):,}", "#9aa0a6"),
], key="inv")

num = lambda label, fmt="%.0f": st.column_config.NumberColumn(label, format=fmt)  # noqa: E731
cfg = {
    "name": st.column_config.TextColumn("المنتج", width="large"),
    "default_code": st.column_config.TextColumn("Internal Ref"),
    "qty_on_hand": num("المتاح"),
    "units_sold": num(f"مباع آخر {window} يوم"),
    "daily_rate": num("بيع/يوم", "%.2f"),
    "days_of_cover": num("أيام متبقية"),
    "forecast_qty": num(f"توقع {horizon} يوم"),
    "reorder_qty": num("الكمية المقترحة"),
    "cost": num("آخر سعر شراء", "%.2f"),
    "cost_basis": st.column_config.TextColumn("cost from"),
    "stock_value": num("قيمة المخزون"),
    "order_value": num("قيمة الطلب"),
    "share": st.column_config.NumberColumn("% من القيمة", format="percent"),
    "last_purchase_date": st.column_config.TextColumn("آخر شراء"),
    "last_vendor": st.column_config.TextColumn("المورد"),
    "status": st.column_config.TextColumn("الحالة"),
    "partner_skus": st.column_config.TextColumn("noon SKUs"),
}
search = ("name", "default_code", "barcode", "partner_skus", "last_vendor", "brand")

if open_ == "active":
    ui.report_table(active.sort_values("units_sold", ascending=False),
                    ["name", "default_code", "brand", "qty_on_hand", "units_sold", "daily_rate", "days_of_cover",
                     "cost", "stock_value", "status"], cfg, "inventory_active", "كل المنتجات النشطة", search)
elif open_ == "value":
    t = active[active["stock_value"] > 0].sort_values("stock_value", ascending=False)
    t = t.assign(share=t["stock_value"] / t["stock_value"].sum())
    ui.report_table(t, ["name", "default_code", "qty_on_hand", "cost", "cost_basis", "stock_value", "share",
                        "daily_rate", "days_of_cover", "last_purchase_date"],
                    cfg, "inventory_stock_value", "💰 قيمة المخزون لكل منتج (الكمية × آخر سعر شراء)", search)
elif open_ in ("reorder", "oos"):
    t = (reorder if open_ == "reorder" else oos).copy()
    t["order_value"] = t["reorder_qty"] * t["cost"]
    by_vendor = st.toggle("ترتيب حسب المورد", value=True, key=f"vendor_{open_}")
    t = t.sort_values(["last_vendor", "reorder_qty"], ascending=[True, False], na_position="last") if by_vendor \
        else t.sort_values("reorder_qty", ascending=False)
    st.caption(f"إجمالي قيمة الطلب المقترح: **{t['order_value'].sum():,.0f} SAR** · "
               f"عدد الموردين: {t['last_vendor'].nunique()}")
    title = "🟠 قايمة الطلب — منتجات محتاجة تتطلب دلوقتي" if open_ == "reorder" \
        else "🔴 منتجات خلصانة وعليها طلب"
    ui.report_table(t, ["last_vendor", "name", "default_code", "qty_on_hand", "daily_rate", "days_of_cover",
                        "reorder_qty", "cost", "order_value", "last_purchase_date", "partner_skus"],
                    cfg, f"inventory_{open_}", title, search)
elif open_ == "dead":
    ui.report_table(dead.sort_values("stock_value", ascending=False),
                    ["name", "default_code", "qty_on_hand", "cost", "stock_value", "last_purchase_date",
                     "last_vendor"], cfg, "inventory_dead_stock",
                    f"⚪ مخزون راكد — مالوش مبيعات آخر {window} يوم", search)

st.divider()
st.plotly_chart(px.bar(active["status"].value_counts().reset_index(), x="status", y="count",
                       color="status", text_auto=True, title="SKUs by stock status",
                       color_discrete_map={"OK": "#1e9e5a", "Reorder now": "#f2a900", "Out of stock": "#d64545",
                                           "Overstock": "#8e44ad", "No sales": "#9aa0a6"})
                .update_layout(height=280, showlegend=False), width="stretch")
st.caption("Units of bundles (e.g. SKU…X2) are converted to single pieces before forecasting. "
           "Noon FBN stock is not in Odoo, so Express items show your own warehouse stock only.")
