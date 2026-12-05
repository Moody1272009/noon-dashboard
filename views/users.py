import streamlit as st

from core import accounts, auth, ui

ui.setup("المستخدمين", "👥", home=True, page="users")
if not auth.can("users"):
    st.error("الصفحة دي للأدمن بس.")
    st.stop()

if st.button("⬅ الحسابات"):
    st.switch_page("views/accounts.py")
st.caption("كل مستخدم بيدخل باسم مستخدم وباسورد خاص بيه. الباسورد بيتحفظ مشفّر — ماحدش يقدر يشوفه. "
           "المستخدم `admin` بباسورد APP_PASSWORD بيفضل شغال دايمًا كدخول احتياطي.")

with st.expander("ℹ️ الأدوار والصلاحيات"):
    st.markdown("""
| الدور | الصفحات | يقدر يعمل |
|---|---|---|
| **Admin** | كل الصفحات + المستخدمين | كل حاجة: المستخدمين، Sync مع Odoo، مسح الملفات، الإعدادات |
| **Manager** | Inventory + Pricing + Upload (من غير Noon Dashboard) | رفع المبيعات/المخزون/Transaction View/الشحنات، الملف اليومي، SKU mapping، أيام الوصول لنون والمخزون الاحتياطي |
| **Pricing** | Noon Dashboard + Pricing | الملف اليومي في Pricing |
| **Warehouse / شحنات** | Inventory | رفع ملف المخزون والشحنات |
| **Viewer** | الصفحات اللي تختارها | مشاهدة بس |
""")

users = auth.list_users()
if len(users):
    view = users.copy()
    view["role"] = view["role"].map(lambda r: auth.ROLES.get(r, {}).get("label", r))
    view["accounts"] = view["accounts"].map(
        lambda a: "كل الحسابات" if a == "*" else ", ".join(accounts.name(x) for x in str(a).split(",") if x))
    view["active"] = view["active"].map(lambda x: "✅" if int(x or 0) else "⛔ موقوف")
    st.dataframe(view.rename(columns={"username": "اسم المستخدم", "name": "الاسم", "role": "الدور",
                                      "accounts": "الحسابات", "pages": "صفحات (Viewer)", "active": "الحالة",
                                      "created_at": "اتعمل", "last_login": "آخر دخول"}),
                 hide_index=True, width="stretch")
else:
    st.info("لسه مفيش مستخدمين — ضيف أول مستخدم تحت.")

st.divider()
names = ["➕ مستخدم جديد"] + users["username"].tolist()
pick = st.selectbox("اختار مستخدم تعدّله أو ضيف جديد", names)
is_new = pick == names[0]
u = {} if is_new else auth.get_user(pick)

with st.form("user_form", clear_on_submit=is_new):
    c1, c2 = st.columns(2)
    uname = c1.text_input("اسم المستخدم (بالإنجليزي، من غير مسافات)", value=u.get("username", ""),
                          disabled=not is_new)
    name = c2.text_input("الاسم", value=u.get("name", "") or "")
    roles = list(auth.ROLES)
    role = c1.selectbox("الدور", roles, index=roles.index(u.get("role", "viewer")) if u.get("role") in roles else 4,
                        format_func=lambda r: auth.ROLES[r]["label"])
    acc_now = (u.get("accounts") or "*")
    acc_sel = c2.multiselect("الحسابات المسموحة (فاضي = كل الحسابات)", list(accounts.ACCOUNTS),
                             default=[] if acc_now == "*" else [a for a in acc_now.split(",") if a],
                             format_func=accounts.label)
    pages_sel = st.multiselect("الصفحات (للـ Viewer بس)", list(auth.PAGES), format_func=auth.PAGES.get,
                               default=[p for p in (u.get("pages") or "").split(",") if p in auth.PAGES])
    c3, c4 = st.columns(2)
    pw = c3.text_input("الباسورد" + (" (سيبه فاضي لو مش هتغيّره)" if not is_new else ""), type="password")
    active = c4.toggle("المستخدم شغال", value=bool(int(u.get("active", 1) or 0)) if not is_new else True)
    if st.form_submit_button("💾 حفظ", type="primary"):
        try:
            if is_new and (not uname.strip() or " " in uname.strip()):
                raise ValueError("اكتب اسم مستخدم من غير مسافات.")
            if is_new and auth.get_user(uname):
                raise ValueError("اسم المستخدم ده موجود.")
            if pw and len(pw) < 8:
                raise ValueError("الباسورد لازم يكون 8 حروف على الأقل.")
            if role == "viewer" and not pages_sel:
                raise ValueError("اختار صفحة واحدة على الأقل للـ Viewer.")
            auth.save_user(uname if is_new else pick, name, role, acc_sel, pages_sel, active, pw or None)
            st.success("اتحفظ ✓")
            st.rerun()
        except ValueError as e:
            st.error(str(e))
