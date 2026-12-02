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
    "View, the **last purchase price from Odoo**, and VAT (15% on taxable items; fees always carry 15% VAT, which you reclaim). "
    "Margin = profit ÷ sales ex-VAT.")

below_be = tbl["avg_price"] < tbl["break_even_price"]
below_t = tbl["gap"] < 0
no_cost = tbl["cost"].isna() | (tbl["cost"] <= 0)
open_ = ui.card_buttons([
    ("all", "SKUs reviewed", f"{len(tbl):,}", "#2a6fdb"),
    ("be", "Selling below break-even", f"{int(below_be.sum()):,}", "#d64545"),
    ("target", f"Below {target:.0%} target", f"{int(below_t.sum()):,}", "#f2a900"),
    ("nocost", "No Odoo cost", f"{int(no_cost.sum()):,}", "#8e44ad"),
], key="price")

money2 = lambda label: st.column_config.NumberColumn(label, format="%.2f")  # noqa: E731
cfg = {
    "partner_sku": st.column_config.TextColumn("SKU"),
    "cost": money2("آخر سعر شراء / التكلفة"),
    "cost_basis": st.column_config.TextColumn("cost from"),
    "avg_price": money2("السعر الحالي"),
    "referral_rate": st.column_config.NumberColumn("referral %", format="percent"),
    "fixed_fee": money2("شحن+تخزين /قطعة"),
    "margin_now": st.column_config.NumberColumn("الهامش الحالي", format="percent"),
    "break_even_price": money2("سعر التعادل"),
    "target_price": money2(f"السعر لهامش {target:.0%}"),
    "gap": money2("الحالي − المطلوب"),
    "increase": money2("الزيادة المطلوبة"),
    "profit_per_unit": money2("الربح/الخسارة للقطعة"),
    "profit": st.column_config.NumberColumn("الربح/الخسارة الإجمالي", format="%.0f"),
    "sales": st.column_config.NumberColumn("المبيعات", format="%.0f"),
}
search = ("partner_sku", "product", "brand")
if open_ == "all":
    ui.report_table(tbl.sort_values("units", ascending=False),
                    ["partner_sku", "product", "brand", "fulfillment", "units", "avg_price", "cost", "cost_basis",
                     "break_even_price", "target_price", "margin_now"],
                    cfg, "price_all_skus", "كل المنتجات المباعة", search)
elif open_ == "be":
    ui.report_table(tbl[below_be].sort_values("profit"),
                    ["partner_sku", "product", "brand", "fulfillment", "units", "avg_price", "break_even_price",
                     "cost", "referral_rate", "fixed_fee", "profit_per_unit", "profit"],
                    cfg, "price_below_break_even", "🔴 منتجات بتتباع تحت سعر التعادل (بتخسر)", search)
elif open_ == "target":
    t = tbl[below_t].assign(increase=lambda d: d["target_price"] - d["avg_price"]).sort_values("units", ascending=False)
    ui.report_table(t, ["partner_sku", "product", "brand", "fulfillment", "units", "avg_price", "margin_now",
                        "target_price", "increase", "cost", "referral_rate", "fixed_fee"],
                    cfg, "price_below_target", f"🟠 منتجات هامشها أقل من {target:.0%}", search)
elif open_ == "nocost":
    ui.report_table(tbl[no_cost].sort_values("sales", ascending=False),
                    ["partner_sku", "product", "brand", "fulfillment", "units", "sales", "avg_price"],
                    cfg, "price_no_cost", "🟣 منتجات مالهاش تكلفة في Odoo", search)
    st.caption("اربطها بالـ Internal Reference أو الباركود من صفحة **Upload and Odoo → SKU mapping**.")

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
