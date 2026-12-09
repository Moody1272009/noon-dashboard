import hmac

import pandas as pd
import streamlit as st

from core import accounts, auth, db

COLORS = {"Express": "#2a6fdb", "Market": "#f2a900", "Supermall": "#8e44ad",
          "Profit": "#1e9e5a", "Loss": "#d64545", "Break-even": "#9aa0a6"}


def setup(title, icon="🟡", home=False, page=None):
    st.set_page_config(page_title=f"Noon Dashboard · {title}", page_icon=icon, layout="wide")
    st.markdown("""<style>
      div[data-testid="stMetric"]{background:#fff;border:1px solid #eee;border-radius:10px;padding:12px 16px;
        box-shadow:0 1px 4px rgba(0,0,0,.05)}
      .block-container{padding-top:1.5rem}
    </style>""", unsafe_allow_html=True)
    check_database()
    auth.require_login()
    user = auth.current_user()
    with st.sidebar:
        st.markdown(f"👤 **{user.get('name') or user['username']}** · {auth.ROLES[auth.role()]['label']}")
        if st.button("تسجيل خروج", key="logout", width="stretch"):
            auth.logout()
            st.rerun()
    if page and page not in auth.allowed_pages():
        st.error("مالكش صلاحية على الصفحة دي.")
        st.stop()
    if not home:
        acc = accounts.current()
        if acc is None or acc not in auth.allowed_accounts():  # pick an allowed account first
            accounts.clear()
            st.switch_page("views/accounts.py")
        with st.sidebar:
            st.markdown(f"**الحساب:** {accounts.name(acc)}  \n`{acc}`")
            if st.button("⬅ الحسابات", width="stretch", key="back_accounts"):
                st.switch_page("views/accounts.py")
            st.divider()
        st.markdown(f"<div style='display:inline-block;background:#fff8e1;border:1px solid #f2a900;border-radius:20px;"
                    f"padding:2px 14px;font-size:14px;margin-bottom:4px'>🏪 {accounts.label(acc)}</div>",
                    unsafe_allow_html=True)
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


def card_buttons(cards, key, default=None, per_row=None):
    """A row of KPI boxes that work as buttons. cards = [(id, label, value, color)].
    Clicking a box opens its report below the row; clicking it again closes it. Returns the open id."""
    state = f"{key}_open"
    if state not in st.session_state:
        st.session_state[state] = default
    css = []
    for cid, _, _, color in cards:
        active = st.session_state[state] == cid
        css.append(f"""
        .st-key-{key}_{cid} button {{
            width:100%; min-height:92px; border-radius:10px; text-align:left; justify-content:flex-start;
            background:{'#fff8e1' if active else '#fff'}; border:{'2px solid ' + color if active else '1px solid #e6e6e6'};
            box-shadow:0 1px 4px rgba(0,0,0,.05); padding:10px 16px; }}
        .st-key-{key}_{cid} button:hover {{ border-color:{color}; background:#fffdf5; }}
        .st-key-{key}_{cid} button p {{ font-size:14px; color:#555; margin:0; line-height:1.35; text-align:left; }}
        .st-key-{key}_{cid} button p strong {{ font-size:26px; color:{color}; font-weight:700; }}""")
    st.markdown(f"<style>{''.join(css)}</style>", unsafe_allow_html=True)
    per_row = per_row or len(cards)
    cols = []
    for i in range(0, len(cards), per_row):
        cols += st.columns(per_row)[:len(cards[i:i + per_row])]
    for col, (cid, label, value, _) in zip(cols, cards):
        arrow = "▾" if st.session_state[state] == cid else "▸"
        if col.button(f"{label} {arrow}  \n**{value}**", key=f"{key}_{cid}", width="stretch"):
            st.session_state[state] = None if st.session_state[state] == cid else cid
            st.rerun()
    st.caption("اضغط على أي مربع عشان تفتح التقرير بتاعه تحت، واضغط عليه تاني عشان تقفله.")
    return st.session_state[state]


def report_table(df, columns, column_config, filename, title, search_cols=("name",), height=480):
    """Report shown under the boxes: title, search, table and Excel download."""
    import io
    st.markdown(f"#### {title}  ·  {len(df):,}")
    q = st.text_input("🔍 بحث بالاسم أو الكود", key=f"q_{filename}").strip()
    if q:
        mask = pd.Series(False, index=df.index)
        for c in search_cols:
            if c in df:
                mask |= df[c].astype(str).str.contains(q, case=False, regex=False, na=False)
        df = df[mask]
    st.dataframe(df[columns], hide_index=True, width="stretch", height=min(height, 40 + 35 * max(len(df), 1)),
                 column_config=column_config)
    data = df[columns]

    def _xlsx():  # built only when the button is pressed
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as w:
            data.to_excel(w, index=False, sheet_name="Report")
        return buf.getvalue()

    st.download_button("⬇️ تحميل Excel", _xlsx, f"{filename}.xlsx", key=f"dl_{filename}")


def to_excel(df):
    import io
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        df.to_excel(w, index=False, sheet_name="Sheet1")
    return buf.getvalue()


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
