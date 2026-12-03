import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

from core import calc, ui

ui.setup("Inventory & Forecast", "📦")

items, products, tx = calc.get_items()
stock, snapshot = calc.latest_noon_stock()
if stock.empty:
    st.info("مفيش ملف مخزون من نون لسه — ارفع ملف **FBN live inventory** (fbn_inventoryv2_liveinventorydetailedview) "
            "من صفحة **Upload and Odoo**.")
    st.stop()
ui.need_data(items)

with st.sidebar:
    st.markdown("### Forecast settings")
    models = sorted(items["fulfillment"].dropna().unique())
    default = [m for m in ["Express", "Supermall"] if m in models] or models
    channels = st.multiselect("Sales channels shipped from noon stock", models, default=default,
                              help="Express و Supermall بيتشحنوا من مخازن نون. Market بيتشحن من مخزنك.")
    window = st.slider("Sales history to use (days)", 7, 90, 30)
    horizon = st.slider("Cover period to send for (days)", 7, 90, 30)
    lead = st.number_input("Days to get stock into noon", 0, 90, 7)
    safety = st.number_input("Safety stock (days)", 0, 60, 7)

days = calc.stock_days()
if len(days) > 1:
    snapshot = st.sidebar.selectbox("Stock day (upload date)", days, index=0)
    stock, snapshot = calc.latest_noon_stock(snapshot)
df, start, end = calc.noon_stock_forecast(items, products, stock, channels, window, horizon, lead, safety)
st.caption(f"مخزون نون (FBN) بتاريخ رفع الملف: **{snapshot}** · سرعة البيع من {', '.join(channels)} "
           f"من {start:%d %b} لـ {end:%d %b %Y} ({(end - start).days + 1} يوم فيهم مبيعات مرفوعة)")
gap = (pd.Timestamp(snapshot) - end).days
if gap > 1:
    st.warning(f"المبيعات المرفوعة لحد **{end:%d %b %Y}** والمخزون بتاريخ **{snapshot}** (فرق {gap} يوم). "
               "سرعة البيع محسوبة من آخر أيام فيها مبيعات — ارفع مبيعات الفترة الناقصة عشان الحساب يبقى أدق.")

df["days_of_cover"] = df["days_of_cover"].replace(np.inf, np.nan)
active = df[(df["saleable"] > 0) | (df["units_sold"] > 0) | (df["inbound"] > 0)]
send = df[df["status"] == "Send now"]
oos = df[df["status"] == "Out of stock"]
dead = df[df["status"] == "No sales"]
bad = df[df["unsellable"] > 0]

open_ = ui.card_buttons([
    ("active", "Active SKUs", f"{len(active):,}", "#2a6fdb"),
    ("value", "Stock value at noon", ui.money(df["stock_value"].sum()), "#1e9e5a"),
    ("send", "Send to noon now", f"{len(send):,}", "#f2a900"),
    ("oos", "Out of stock & selling", f"{len(oos):,}", "#d64545"),
    ("dead", "No sales (dead stock)", f"{len(dead):,}", "#9aa0a6"),
    ("bad", "Unsellable at noon", f"{int(bad['unsellable'].sum()):,}", "#8e44ad"),
], key="inv")

num = lambda label, fmt="%.0f": st.column_config.NumberColumn(label, format=fmt)  # noqa: E731
cfg = {
    "partner_sku": st.column_config.TextColumn("SKU"),
    "title": st.column_config.TextColumn("المنتج", width="large"),
    "saleable": num("متاح للبيع في نون"),
    "inbound": num("في الطريق لنون"),
    "last_month_sales": num(f"مبيعات آخر شهر ({df.attrs.get('last_month', '')})"),
    "unsellable": num("غير قابل للبيع"),
    "unsellable_reasons": st.column_config.TextColumn("السبب"),
    "warehouses": num("عدد المخازن"),
    "units_sold": num(f"مباع ({(end - start).days + 1} يوم)"),
    "daily_rate": num("بيع/يوم", "%.2f"),
    "days_of_cover": num("أيام متبقية"),
    "forecast_qty": num(f"توقع {horizon} يوم"),
    "send_qty": num("الكمية المقترح تتبعت"),
    "cost": num("آخر سعر شراء", "%.2f"),
    "cost_basis": st.column_config.TextColumn("cost from"),
    "stock_value": num("قيمة المخزون"),
    "unsellable_value": num("قيمة غير القابل للبيع"),
    "send_value": num("قيمة الإرسالية"),
    "share": st.column_config.NumberColumn("% من القيمة", format="percent"),
    "last_purchase_date": st.column_config.TextColumn("آخر شراء"),
    "last_vendor": st.column_config.TextColumn("المورد"),
    "status": st.column_config.TextColumn("الحالة"),
}
month_cols = df.attrs.get("month_cols", [])
for c in month_cols:
    cfg[c] = num(f"مبيعات {c.replace('sales_', '')}")
search = ("title", "partner_sku", "noon_sku", "brand", "last_vendor")

if open_ == "active":
    ui.report_table(active.sort_values("units_sold", ascending=False),
                    ["partner_sku", "title", "brand", "saleable", "inbound", "last_month_sales", "units_sold", "daily_rate",
                     "days_of_cover", "cost", "stock_value", "status"],
                    cfg, "noon_stock_active", "كل المنتجات النشطة في نون", search)
elif open_ == "value":
    t = active[active["stock_value"] > 0].sort_values("stock_value", ascending=False)
    t = t.assign(share=t["stock_value"] / t["stock_value"].sum())
    ui.report_table(t, ["partner_sku", "title", "saleable", "cost", "cost_basis", "stock_value", "share",
                        "daily_rate", "days_of_cover"],
                    cfg, "noon_stock_value", "💰 قيمة المخزون في نون (المتاح × آخر سعر شراء)", search)
elif open_ in ("send", "oos"):
    t = (send if open_ == "send" else oos).copy()
    t["send_value"] = t["send_qty"] * t["cost"]
    t = t.sort_values("send_qty", ascending=False)
    st.caption(f"إجمالي الكمية المقترحة: **{t['send_qty'].sum():,.0f} قطعة** · "
               f"قيمتها بآخر سعر شراء: **{t['send_value'].sum():,.0f} SAR**")
    title = "🟠 منتجات محتاجة تتبعت لنون دلوقتي" if open_ == "send" else "🔴 منتجات خلصانة في نون وعليها طلب"
    ui.report_table(t, ["partner_sku", "title", "brand", "saleable", "inbound", "last_month_sales", "daily_rate", "days_of_cover",
                        "send_qty", "cost", "send_value", "last_vendor"],
                    cfg, f"noon_stock_{open_}", title, search)
elif open_ == "dead":
    ui.report_table(dead.sort_values("stock_value", ascending=False),
                    ["partner_sku", "title", "brand", "saleable"] + month_cols + ["warehouses", "cost", "stock_value",
                     "last_purchase_date"],
                    cfg, "noon_dead_stock", f"⚪ مخزون راكد في نون — مالوش مبيعات من {start:%d %b} لـ {end:%d %b}", search)
elif open_ == "bad":
    ui.report_table(bad.sort_values("unsellable", ascending=False),
                    ["partner_sku", "title", "brand", "unsellable", "unsellable_reasons", "saleable", "cost",
                     "unsellable_value"],
                    cfg, "noon_unsellable", "🟣 مخزون غير قابل للبيع في نون (تالف / منتهي / تحت المراجعة / مرتجع)",
                    search)

st.divider()
st.plotly_chart(px.bar(active["status"].value_counts().reset_index(), x="status", y="count",
                       color="status", text_auto=True, title="SKUs by stock status",
                       color_discrete_map={"OK": "#1e9e5a", "Send now": "#f2a900", "Out of stock": "#d64545",
                                           "Overstock": "#8e44ad", "No sales": "#9aa0a6"})
                .update_layout(height=280, showlegend=False), width="stretch")
st.caption("الكميات من ملف مخزون نون بس — كميات Odoo مش مستخدمة. "
           "Odoo بيدّي آخر سعر شراء بس (لقيمة المخزون) وآخر مورد. "
           "‘في الطريق لنون’ = in_transit + inbound، وبيتخصم من الكمية المقترحة.")
