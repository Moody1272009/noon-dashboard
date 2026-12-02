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

active = df[(df["units_sold"] > 0) | (df["qty_on_hand"] > 0)]
c = st.columns(5)
c[0].metric("Active SKUs", f"{len(active):,}")
c[1].metric("Stock value (cost)", ui.money(df["stock_value"].sum()))
c[2].metric("Reorder now", int((df["status"] == "Reorder now").sum()))
c[3].metric("Out of stock & selling", int(((df["status"] == "Out of stock") & (df["units_sold"] > 0)).sum()))
c[4].metric("No sales (dead stock)", int((df["status"] == "No sales").sum()))

st.plotly_chart(px.bar(active["status"].value_counts().reset_index(), x="status", y="count",
                       color="status", text_auto=True,
                       color_discrete_map={"OK": "#1e9e5a", "Reorder now": "#f2a900", "Out of stock": "#d64545",
                                           "Overstock": "#8e44ad", "No sales": "#9aa0a6"})
                .update_layout(height=280, showlegend=False), width="stretch")

status = st.multiselect("Status", ["Reorder now", "Out of stock", "OK", "Overstock", "No sales"],
                        default=["Reorder now", "Out of stock"])
q = st.text_input("🔍 Search name / code").strip()
view = active[active["status"].isin(status)] if status else active
if q:
    view = view[view["name"].str.contains(q, case=False, regex=False, na=False)
                | view["default_code"].astype(str).str.contains(q, regex=False)
                | view["barcode"].astype(str).str.contains(q, regex=False)]
view = view.assign(days_of_cover=view["days_of_cover"].replace(np.inf, np.nan)) \
    .sort_values(["reorder_qty", "daily_rate"], ascending=False)
cols = ["name", "default_code", "barcode", "brand", "qty_on_hand", "units_sold", "daily_rate",
        "days_of_cover", "forecast_qty", "reorder_qty", "cost", "cost_basis", "last_purchase_date", "last_vendor",
        "stock_value", "status", "partner_skus"]
st.dataframe(view[cols], hide_index=True, width="stretch", height=520, column_config={
    "daily_rate": st.column_config.NumberColumn("units/day", format="%.2f"),
    "days_of_cover": st.column_config.NumberColumn("days of cover", format="%.0f"),
    "forecast_qty": st.column_config.NumberColumn(f"forecast {horizon}d", format="%.0f"),
    "reorder_qty": st.column_config.NumberColumn("suggested order", format="%.0f"),
    "stock_value": st.column_config.NumberColumn(format="%.0f"),
    "cost": st.column_config.NumberColumn("cost (ex VAT)", format="%.2f"),
    "cost_basis": st.column_config.TextColumn("cost from"),
    "last_purchase_date": st.column_config.TextColumn("last purchase"),
    "last_vendor": st.column_config.TextColumn("vendor"),
    "units_sold": st.column_config.NumberColumn(f"sold last {window}d", format="%.0f")})
st.download_button("⬇️ Download reorder list (CSV)",
                   view[cols].to_csv(index=False).encode("utf-8-sig"), "reorder_list.csv")
st.caption("Units of bundles (e.g. SKU…X2) are converted to single pieces before forecasting. "
           "Noon FBN stock is not in Odoo, so Express items show your own warehouse stock only.")
