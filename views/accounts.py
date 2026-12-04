import pandas as pd
import streamlit as st

from core import accounts, auth, calc, db, ui

ui.setup("Noon Dashboard", "🟡", home=True)
st.markdown("### اختار الحساب")

uploads = db.read("SELECT account, kind, MAX(uploaded_at) AS last FROM uploads GROUP BY account, kind")
stock = db.read("SELECT account, MAX(substr(snapshot_at, 1, 10)) AS d FROM noon_stock GROUP BY account")


def summary(acc):
    items, _, _ = calc.get_items(acc)
    if items.empty:
        return None
    month = items["month"].max()
    m = items[items["month"] == month]
    net = m["net_sales"].sum()
    return {"month": month, "sales": m["sales"].sum(), "profit": m["profit"].sum(),
            "margin": m["profit"].sum() / net * 100 if net else 0, "units": int(m["units"].sum())}


mine = {a: n for a, n in accounts.ACCOUNTS.items() if a in auth.allowed_accounts()}
if not mine:
    st.warning("مالكش صلاحية على أي حساب — كلّم الأدمن.")
    st.stop()
first_page = next((p for p in ["dashboard", "inventory", "pricing", "upload"] if p in auth.allowed_pages()), None)
if not first_page:
    st.warning("مالكش صلاحية على أي صفحة — كلّم الأدمن.")
    st.stop()
PAGE_FILES = {"dashboard": "views/dashboard.py", "inventory": "views/inventory.py", "pricing": "views/pricing.py",
              "upload": "views/upload_odoo.py"}
cols = st.columns(len(mine))
current = accounts.current()
for col, (acc, name) in zip(cols, mine.items()):
    s = summary(acc)
    up = uploads[uploads["account"] == acc].set_index("kind")["last"]
    stock_day = stock.loc[stock["account"] == acc, "d"]
    with col.container(border=True):
        st.markdown(f"### {'✅ ' if acc == current else '🏪 '}{name}")
        st.caption(f"حساب نون {acc}")
        if s:
            a, b = st.columns(2)
            a.metric(f"مبيعات {s['month']}", f"{s['sales']:,.0f}")
            b.metric("الربح", f"{s['profit']:,.0f}", f"{s['margin']:.1f}% هامش", delta_color="off")
            st.caption(f"قطع مباعة: {s['units']:,}")
        else:
            st.info("لسه مفيش مبيعات مرفوعة")
        st.caption(f"آخر رفع مبيعات: {str(up.get('sales', '—'))[:10]}  \n"
                   f"آخر مخزون: {stock_day.iloc[0] if len(stock_day) and stock_day.iloc[0] else '—'}")
        if st.button(f"ادخل على {name} ←", key=f"acc_{acc}", type="primary", width="stretch"):
            accounts.select(acc)
            st.switch_page(PAGE_FILES[first_page])

if auth.can("users") and st.button("👥 إدارة المستخدمين والصلاحيات"):
    st.switch_page("views/users.py")

st.caption("كل الحسابات بتاخد التكلفة (آخر سعر شراء) والضريبة وأكواد الباكدجات من شركة **وادي عناية** في Odoo. "
           "ملفات المبيعات والمخزون بتتحفظ على الحساب اللي فاتحه، والتطبيق بيرفض أي ملف تبع حساب تاني.")
