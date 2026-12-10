import io

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from core import calc, ui

ui.setup("Noon Dashboard", page="dashboard")

items, products, tx = calc.get_items()
ui.need_data(items)
f = ui.filters(items, "dash")
if f.empty:
    st.info("مفيش مبيعات بالفلاتر دي — جرّب شهر تاني أو امسح البحث.")
    st.stop()

sold = f[f["units"] > 0]
gross = f["sales"].sum()
vat = f["vat"].sum()
net = gross - vat
fees = f["fees_ex_vat"].sum()
cogs = f["cost"].sum()
profit = f["profit"].sum()
units = int(f["units"].sum())
margin = profit / net * 100 if net else 0
lost = f["status"].isin(["Cancelled", "Could Not Be Delivered", "CIR"]).mean() * 100 if len(f) else 0

c = st.columns(6)
c[0].metric("Units sold", f"{units:,}")
c[1].metric("Sales (incl. VAT)", ui.money(gross))
c[2].metric("Net sales (ex VAT)", ui.money(net))
c[3].metric("Noon fees", ui.money(-fees))
c[4].metric("Profit", ui.money(profit))
c[5].metric("Margin", f"{margin:.1f}%", help="Profit ÷ net sales ex-VAT")

warn = []
est = f["estimated"].mean() * 100 if len(f) else 0
miss = sold["cost_missing"].mean() * 100 if len(sold) else 0
if est > 1:
    warn.append(f"{est:.0f}% of items are not in the Transaction View yet — their fees are estimated.")
if miss > 0:
    warn.append(f"{miss:.0f}% of sold units have no cost in Odoo (profit overstated) — fix in **Upload & Odoo → SKU mapping**.")
if lost:
    warn.append(f"{lost:.1f}% of orders were cancelled / not delivered / returned.")
for w in warn:
    st.caption("⚠️ " + w)

# ---------------- P&L statement
st.subheader("📑 Profit & Loss")
pl_cols = {"referral": "Referral fees", "fulfillment_fee": "Fulfilment & logistics fees",
           "shipping_credit": "Shipping credits", "other_fees": "Other order fees",
           "subsidies": "Order subsidies", "others": "Other"}


def pl(df):
    rows = [("Sales (incl. VAT)", df["sales"].sum()), ("VAT on sales", -df["vat"].sum()),
            ("Net sales", df["net_sales"].sum())]
    for k, label in pl_cols.items():
        rows.append((label + " (ex VAT)", df[k].sum() / (1 + calc.FEE_VAT)))
    rows += [("Cost of goods (Odoo)", -df["cost"].sum()), ("Profit", df["profit"].sum())]
    return pd.Series(dict(rows))


pl_table = pd.DataFrame({m: pl(g) for m, g in f.groupby("fulfillment")})
pl_table["Total"] = pl(f)
# hide empty fee lines, but always keep the main lines (a small filter can make them all zero)
keep = (pl_table.abs() > 0.5).any(axis=1) | pl_table.index.isin(["Sales (incl. VAT)", "Net sales", "Profit"])
pl_table = pl_table.loc[keep]
pct = pl_table.loc["Profit"] / pl_table.loc["Net sales"].replace(0, np.nan) * 100
pl_table.loc["Margin %"] = pct
st.dataframe(pl_table.style.format("{:,.0f}").format("{:.1f}%", subset=pd.IndexSlice[["Margin %"], :]),
             width="stretch")

# ---------------- channel share
st.subheader("🛒 Express vs Market vs Supermall")
ch = f.groupby("fulfillment").agg(units=("units", "sum"), sales=("sales", "sum"),
                                  profit=("profit", "sum"), net=("net_sales", "sum")).reset_index()
ch[["units", "sales", "profit", "net"]] = ch[["units", "sales", "profit", "net"]].astype(float)
ch["margin"] = ch["profit"] / ch["net"].replace(0, np.nan) * 100
a, b, cc = st.columns([1, 1, 1.2])
a.plotly_chart(px.pie(ch, names="fulfillment", values="sales", title="Share of sales", hole=.45,
                      color="fulfillment", color_discrete_map=ui.COLORS).update_layout(height=340),
               width="stretch")
b.plotly_chart(px.bar(ch, x="fulfillment", y="profit", title="Profit by channel", text_auto=",.0f",
                      color="fulfillment", color_discrete_map=ui.COLORS)
               .update_layout(height=340, showlegend=False), width="stretch")
cc.dataframe(ch.rename(columns={"fulfillment": "Channel", "units": "Units", "sales": "Sales",
                                "profit": "Profit", "net": "Net sales", "margin": "Margin %"})
             .style.format({"Sales": "{:,.0f}", "Profit": "{:,.0f}", "Net sales": "{:,.0f}",
                            "Margin %": "{:.1f}%"}), hide_index=True, width="stretch")

daily = f.groupby(["order_date", "fulfillment"])["sales"].sum().reset_index()
st.plotly_chart(px.area(daily, x="order_date", y="sales", color="fulfillment", title="Daily sales",
                        color_discrete_map=ui.COLORS).update_layout(height=320), width="stretch")

# ---------------- brands
st.subheader("🏷️ Brands")
top_n = st.slider("How many brands", 5, 30, 10)
br = f.groupby("brand").agg(units=("units", "sum"), sales=("sales", "sum"), profit=("profit", "sum"),
                            net=("net_sales", "sum")).reset_index()
br[["units", "sales", "profit", "net"]] = br[["units", "sales", "profit", "net"]].astype(float)
br["margin"] = br["profit"] / br["net"].replace(0, np.nan) * 100


def hbar(df, x, title, color):
    fig = go.Figure(go.Bar(y=df["brand"], x=df[x], orientation="h", marker_color=color,
                           text=[f"{v:,.0f}" for v in df[x]], textposition="outside"))
    return fig.update_layout(title=title, height=max(300, 32 * len(df)), yaxis=dict(autorange="reversed"),
                             margin=dict(l=10, r=40, t=40, b=10))


t1, t2 = st.tabs(["Top performers", "Weakest performers"])
with t1:
    x, y = st.columns(2)
    x.plotly_chart(hbar(br.nlargest(top_n, "sales"), "sales", "Top brands by sales", "#2a6fdb"),
                   width="stretch")
    y.plotly_chart(hbar(br.nlargest(top_n, "profit"), "profit", "Top brands by profit", "#1e9e5a"),
                   width="stretch")
with t2:
    x, y = st.columns(2)
    x.plotly_chart(hbar(br[br["sales"] > 0].nsmallest(top_n, "sales"), "sales", "Lowest sales", "#d64545"),
                   width="stretch")
    y.plotly_chart(hbar(br.nsmallest(top_n, "profit"), "profit", "Lowest profit / losses", "#d64545"),
                   width="stretch")

# ---------------- SKU table
st.subheader("📦 SKU performance")
sku = f.groupby(["partner_sku", "fulfillment"]).agg(
    product=("product_name", "first"), brand=("brand", "first"), units=("units", "sum"),
    sales=("sales", "sum"), fees=("fees_ex_vat", "sum"), cost=("cost", "sum"), profit=("profit", "sum"),
    net=("net_sales", "sum"), cost_missing=("cost_missing", "max"),
    cost_from=("cost_basis", "first")).reset_index()
sku["margin %"] = sku["profit"] / sku["net"].astype(float).replace(0, np.nan) * 100
sku = sku.sort_values("sales", ascending=False).drop(columns="net")
only_loss = st.toggle("Show loss-making SKUs only")
if only_loss:
    sku = sku[sku["profit"] < 0]
st.dataframe(sku, hide_index=True, width="stretch", height=420, column_config={
    "sales": st.column_config.NumberColumn(format="%.0f"), "fees": st.column_config.NumberColumn(format="%.0f"),
    "cost": st.column_config.NumberColumn(format="%.0f"), "profit": st.column_config.NumberColumn(format="%.0f"),
    "margin %": st.column_config.NumberColumn(format="%.1f"),
    "cost_missing": st.column_config.CheckboxColumn("no cost")})

def _report_xlsx():  # built only when the button is pressed
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        pl_table.to_excel(w, sheet_name="P&L")
        sku.to_excel(w, sheet_name="SKUs", index=False)
        f.drop(columns=["order_date"]).to_excel(w, sheet_name="Items", index=False)
    return buf.getvalue()


st.download_button("⬇️ Download report (Excel)", _report_xlsx, "noon_report.xlsx")
