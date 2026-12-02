import pandas as pd
import streamlit as st

from core import calc, ui

ui.setup("Price Review", "💰")

items, products, tx = calc.get_items()
ui.need_data(items)
f = ui.filters(items, "price")

target = st.sidebar.slider("Target profit margin %", 0, 40, 15) / 100
tbl = calc.pricing_table(f, target)
if tbl.empty:
    st.info("No sold units in this selection.")
    st.stop()

st.markdown(
    "Uses each SKU's **actual** noon referral % and fulfilment/shipping fee per unit from your Transaction "
    "View, the **Odoo cost**, and VAT (15% on taxable items; fees always carry 15% VAT, which you reclaim). "
    "Margin = profit ÷ sales ex-VAT.")

c = st.columns(4)
c[0].metric("SKUs reviewed", len(tbl))
c[1].metric("Selling below break-even", int((tbl["avg_price"] < tbl["break_even_price"]).sum()))
c[2].metric(f"Below {target:.0%} target", int((tbl["gap"] < 0).sum()))
c[3].metric("No Odoo cost", int(tbl["cost"].isna().sum() + (tbl["cost"] <= 0).sum()))

view = st.radio("Show", ["Below target", "Below break-even", "All"], horizontal=True)
t = tbl
if view == "Below target":
    t = t[t["gap"] < 0]
elif view == "Below break-even":
    t = t[t["avg_price"] < t["break_even_price"]]
t = t.sort_values("units", ascending=False)

cols = ["partner_sku", "product", "brand", "fulfillment", "units", "cost", "cost_basis", "avg_price", "referral_rate",
        "fixed_fee", "margin_now", "break_even_price", "target_price", "gap"]
st.dataframe(t[cols], hide_index=True, width="stretch", height=560, column_config={
    "cost": st.column_config.NumberColumn("cost (ex VAT)", format="%.2f"),
    "cost_basis": st.column_config.TextColumn("cost from"),
    "avg_price": st.column_config.NumberColumn("current price", format="%.2f"),
    "referral_rate": st.column_config.NumberColumn("referral %", format="percent"),
    "fixed_fee": st.column_config.NumberColumn("fulfil+ship /unit", format="%.2f"),
    "margin_now": st.column_config.NumberColumn("margin now", format="percent"),
    "break_even_price": st.column_config.NumberColumn("break-even price", format="%.2f"),
    "target_price": st.column_config.NumberColumn(f"price for {target:.0%}", format="%.2f"),
    "gap": st.column_config.NumberColumn("current − target", format="%.2f")})
st.download_button("⬇️ Download price review (CSV)", t[cols].to_csv(index=False).encode("utf-8-sig"),
                   "price_review.csv")

st.divider()
st.subheader("🧮 Quick price calculator")
a, b, c2, d, e = st.columns(5)
cost = a.number_input("Cost (ex VAT)", 0.0, value=20.0)
ref = b.number_input("Referral fee %", 0.0, 50.0, 11.0) / 100
fee = c2.number_input("Fulfil + shipping fee (incl VAT)", 0.0, value=10.35)
taxable = d.toggle("Taxable item", True)
m = e.number_input("Target margin %", 0.0, 60.0, target * 100) / 100
tr = 0.15 if taxable else 0.0
den = 1 / (1 + tr) - ref / 1.15
base = cost + fee / 1.15
st.success(f"Break-even price: **{base / den:,.2f} SAR** · price for {m:.0%} margin: "
           f"**{base / (den - m / (1 + tr)):,.2f} SAR**" if den - m / (1 + tr) > 0
           else "Margin too high for these fees.")
