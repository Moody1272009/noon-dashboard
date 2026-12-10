import streamlit as st

from core import accounts, auth, calc, db, ui

ui.setup("Noon Dashboard", "🟡", home=True)
st.markdown("### اختار الحساب")

@st.cache_data(ttl=3600, show_spinner=False)
def account_info(version):
    """Light info only (one query each, cached) — sales are calculated when an account is opened."""
    up = db.read("SELECT account, kind, MAX(uploaded_at) AS last FROM uploads GROUP BY account, kind")
    stk = db.read("SELECT account, MAX(substr(snapshot_at, 1, 10)) AS d FROM noon_stock GROUP BY account")
    return up, stk


uploads, stock = account_info(calc.data_version())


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
    up = uploads[uploads["account"] == acc].set_index("kind")["last"]
    stock_day = stock.loc[stock["account"] == acc, "d"]
    with col.container(border=True):
        st.markdown(f"### {'✅ ' if acc == current else '🏪 '}{name}")
        st.caption(f"حساب نون {acc}")
        st.caption(f"آخر رفع مبيعات: {str(up.get('sales', '—'))[:10]}  \n"
                   f"آخر Transaction View: {str(up.get('transactions', '—'))[:10]}  \n"
                   f"آخر مبيعات يومية: {str(up.get('daily_sales', '—'))[:10]}  \n"
                   f"آخر كتالوج: {str(up.get('catalog', '—'))[:10]}  \n"
                   f"آخر مخزون: {stock_day.iloc[0] if len(stock_day) and stock_day.iloc[0] else '—'}")
        if st.button(f"ادخل على {name} ←", key=f"acc_{acc}", type="primary", width="stretch"):
            accounts.select(acc)
            st.switch_page(PAGE_FILES[first_page])

if auth.can("users") and st.button("👥 إدارة المستخدمين والصلاحيات"):
    st.switch_page("views/users.py")

st.caption("كل الحسابات بتاخد التكلفة (آخر سعر شراء) والضريبة وأكواد الباكدجات من شركة **وادي عناية** في Odoo. "
           "ملفات المبيعات والمخزون بتتحفظ على الحساب اللي فاتحه، والتطبيق بيرفض أي ملف تبع حساب تاني.")
