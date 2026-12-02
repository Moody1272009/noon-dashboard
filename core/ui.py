import hmac

import pandas as pd
import streamlit as st

from core import db

COLORS = {"Express": "#2a6fdb", "Market": "#f2a900", "Supermall": "#8e44ad",
          "Profit": "#1e9e5a", "Loss": "#d64545", "Break-even": "#9aa0a6"}


def setup(title, icon="🟡"):
    st.set_page_config(page_title=f"Noon Dashboard · {title}", page_icon=icon, layout="wide")
    st.markdown("""<style>
      div[data-testid="stMetric"]{background:#fff;border:1px solid #eee;border-radius:10px;padding:12px 16px;
        box-shadow:0 1px 4px rgba(0,0,0,.05)}
      .block-container{padding-top:1.5rem}
    </style>""", unsafe_allow_html=True)
    require_login()
    check_database()
    st.title(f"{icon} {title}")


def check_database():
    """Stop with a clear Arabic message (never showing the password) if the database is unreachable."""
    try:
        db.get_engine()
        return
    except Exception as e:  # sqlalchemy OperationalError and friends
        msg = str(getattr(e, "orig", e)).lower()
    st.error("❌ التطبيق مش قادر يتصل بقاعدة البيانات (Supabase).")
    if "password authentication failed" in msg:
        st.markdown(
            "**اسم المستخدم أو الباسورد في `DATABASE_URL` غلط.** راجع الآتي:\n"
            "- اسم المستخدم لازم يكون `postgres.<project-ref>` مش `postgres` بس "
            "(لما تستخدم Session pooler).\n"
            "- شيل `[YOUR-DATABASE-PASSWORD]` بالأقواس وحط الباسورد مكانها.\n"
            "- لو الباسورد فيه رموز زي `@ # / : % ?` اعمل Reset لباسورد حروف وأرقام بس.")
    elif "tenant or user not found" in msg:
        st.markdown("**اسم المستخدم أو الـ region في الرابط مش مطابق لمشروع Supabase.** "
                    "انسخ الرابط تاني من Supabase → Connect → Session pooler.")
    elif "could not translate host name" in msg or "name or service not known" in msg:
        st.markdown("**عنوان السيرفر في `DATABASE_URL` غلط.** انسخ الرابط تاني من Supabase.")
    elif "timeout" in msg or "refused" in msg or "could not connect" in msg or "network is unreachable" in msg:
        st.markdown("**السيرفر مش بيرد.** لو مشروع Supabase واقف (Paused) شغّله من الـ Dashboard، "
                    "واستخدم رابط **Session pooler** مش Direct connection.")
    elif "invalid dsn" in msg or "invalid connection option" in msg or "invalid literal" in msg:
        st.markdown("**شكل `DATABASE_URL` مش صحيح.** المفروض يبقى:\n\n"
                    "`postgresql://postgres.<project-ref>:PASSWORD@aws-...pooler.supabase.com:5432/postgres`")
    else:
        st.markdown("راجع قيمة `DATABASE_URL` في Secrets، والتفاصيل الكاملة في **Manage app → Logs**.")
    st.caption("عدّل القيمة من Manage app → ⋮ → Settings → Secrets، وبعد الحفظ اعمل Refresh للصفحة.")
    get_engine_clear = getattr(db.get_engine, "clear", None)
    if get_engine_clear:
        get_engine_clear()
    st.stop()


def require_login():
    password = db._secret("APP_PASSWORD")
    if not password or st.session_state.get("auth_ok"):
        return
    st.markdown("## 🔒 Noon Dashboard")
    with st.form("login"):
        entered = st.text_input("Password", type="password")
        if st.form_submit_button("Login"):
            if hmac.compare_digest(entered, password):
                st.session_state["auth_ok"] = True
                st.rerun()
            st.error("Wrong password")
    st.stop()


def money(x):
    return "—" if pd.isna(x) else f"{x:,.0f}"


def filters(items, key="f"):
    """Sidebar filters shared by pages. Returns the filtered frame."""
    with st.sidebar:
        st.markdown("### Filters")
        months = sorted(items["month"].dropna().unique(), reverse=True)
        sel_months = st.multiselect("Month", months, default=months[:1], key=f"{key}_m")
        models = sorted(items["fulfillment"].dropna().unique())
        sel_models = st.multiselect("Fulfillment", models, default=models, key=f"{key}_fm")
        brands = sorted(items["brand"].dropna().unique())
        sel_brands = st.multiselect("Brand", brands, key=f"{key}_b")
        fams = sorted(items["family"].dropna().unique())
        sel_fams = st.multiselect("Category", fams, key=f"{key}_c")
        sku = st.text_input("🔍 SKU / product name", key=f"{key}_s").strip()
    f = items
    if sel_months:
        f = f[f["month"].isin(sel_months)]
    if sel_models:
        f = f[f["fulfillment"].isin(sel_models)]
    if sel_brands:
        f = f[f["brand"].isin(sel_brands)]
    if sel_fams:
        f = f[f["family"].isin(sel_fams)]
    if sku:
        f = f[f["partner_sku"].astype(str).str.contains(sku, case=False, regex=False)
              | f["product_name"].astype(str).str.contains(sku, case=False, regex=False)]
    return f


def need_data(items):
    if items is None or items.empty:
        st.info("مفيش داتا لسه — ارفع ملف Sales و Transaction View من صفحة **Upload and Odoo**.")
        st.stop()
