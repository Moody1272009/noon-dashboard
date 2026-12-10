import pandas as pd
import streamlit as st

from core import accounts, auth, calc, db, ingest, odoo, ui

ui.setup("Upload & Odoo", "🔗", page="upload")

tab_up, tab_odoo, tab_map, tab_files = st.tabs(
    ["📤 Upload noon files", "🔗 Odoo sync", "🧩 SKU mapping", "🗂️ Stored files"])

# ---------------------------------------------------------------- upload
with tab_up:
    st.markdown("ارفع **Sales report** و **Transaction View** و **FBN live inventory** و **Catalog export** "
                "من نون (xlsx أو csv). الكتالوج بيحل محل القديم ومنه بتتاخد أسماء الأصناف وفئاتها. "
                "التطبيق بيعرف كل ملف لوحده. ملف المخزون بيتحفظ بتاريخه، وصفحة Inventory بتستخدم آخر ملف. "
                "الملفات بتتحفظ، ولو رفعت نفس الملف تاني مش هيتكرر. حالة الأوردر بتتحدث من آخر ملف.")
    cur_start = calc.data_start()
    use_start = st.toggle("📅 تجاهل المبيعات قبل تاريخ معيّن", value=cur_start is not None,
                          help="مقفول = كل ملفات المبيعات المرفوعة بتتحسب، مهما كان تاريخها.",
                          disabled=not auth.can("settings"))
    if use_start:
        picked = st.date_input("تاريخ البداية", cur_start.date() if cur_start is not None else None,
                               disabled=not auth.can("settings"))
        if picked and (cur_start is None or picked != cur_start.date()):
            db.set_setting("data_start", picked.isoformat())
            st.cache_data.clear()
            st.rerun()
    elif cur_start is not None:
        db.set_setting("data_start", "")
        st.cache_data.clear()
        st.rerun()
    if not auth.can("upload"):
        st.info("مالكش صلاحية ترفع ملفات.")
        files = None
    else:
        files = st.file_uploader("noon files", type=["xlsx", "csv"], accept_multiple_files=True)
    if files and st.button("Save to database", type="primary"):
        for up in files:
            try:
                kind, n = ingest.ingest(up.name, up.getvalue(), accounts.current(), auth.username())
                st.success(f"{up.name}: saved {n:,} rows as **{kind}**")
            except Exception as e:  # show the reason, keep going with the other files
                st.error(f"{up.name}: {e}")
        st.cache_data.clear()

# ---------------------------------------------------------------- odoo
with tab_odoo:
    cfg = odoo.config()
    st.markdown("بيسحب من Odoo: المنتجات (الباركود، Internal Reference، Noon Internal Reference، الضريبة)، "
                "**آخر سعر شراء** من تقرير Last Purchase Price، وجدول **Noon Sales** (أكواد الباكدجات وعدد القطع).")
    st.caption(f"Last sync: {db.get_setting('odoo_last_sync', 'never')} · products stored: "
               f"{int(db.read('SELECT COUNT(*) AS n FROM products').iloc[0, 0]):,}")
    if not odoo.is_configured():
        st.warning("Odoo مش متوصل لسه. ضيف ODOO_URL و ODOO_DB و ODOO_USER و ODOO_API_KEY في "
                   "Streamlit → App settings → Secrets (الخطوات في README).")
    else:
        st.write(f"**Server:** {cfg['ODOO_URL']} · **DB:** {cfg['ODOO_DB']} · **User:** {cfg['ODOO_USER']}")
        x, y = st.columns(2)
        if x.button("Test connection", disabled=not auth.can("odoo_sync")):
            try:
                ver, uid = odoo.test_connection()
                st.success(f"Connected ✓ Odoo {ver} (user id {uid})")
            except Exception as e:
                st.error(f"Connection failed: {e}")
        if y.button("🔄 Sync products, cost & stock now", type="primary", disabled=not auth.can("odoo_sync")):
            bar = st.progress(0.0, "Reading products from Odoo…")
            try:
                n, ver, n_last, n_packs = odoo.sync_products(lambda p: bar.progress(p, "Reading products from Odoo…"))
                st.cache_data.clear()
                st.success(f"Synced {n:,} products from Odoo {ver} — {n_last:,} have a last purchase price · "
                           f"{n_packs:,} packs from Noon Sales.")
            except Exception as e:
                st.error(f"Sync failed: {e}")

    st.divider()
    st.markdown("#### 💲 مصدر التكلفة في حساب الربح")
    cur = calc.cost_source()
    opts = list(calc.COST_SOURCES)
    choice = st.radio("Cost source", opts, index=opts.index(cur) if cur in opts else 0, disabled=not auth.can("settings"),
                      format_func=calc.COST_SOURCES.get, label_visibility="collapsed")
    st.caption("آخر سعر شراء بيتاخد من تقرير Last Purchase Price (بدون ضريبة). "
               "لو المنتج مالوش شراء، بيتاخد الـ Cost المسجلة في Odoo.")
    if choice != cur:
        db.set_setting("cost_source", choice)
        st.cache_data.clear()
        st.success("اتحفظ ✓")
    prod = db.read("SELECT * FROM products")
    if len(prod):
        basis = calc.apply_cost(prod)["cost_basis"].value_counts()
        st.caption(" · ".join(f"{k}: {v:,}" for k, v in basis.items()))

    with st.expander("No Odoo access yet? Import an Odoo product export instead"):
        st.caption("Excel exported from Odoo with columns: Internal Reference, Noon Internal Reference (optional), "
                   "Barcode (optional), Name, Cost, Quantity On Hand, Sales Price, Sales Taxes.")
        cat = st.file_uploader("Odoo product export", type=["xlsx"], key="cat")
        if cat and st.button("Import products", disabled=not auth.can("odoo_sync")):
            d = pd.read_excel(cat, dtype=str)
            g = lambda c: d[c] if c in d else None  # noqa: E731
            tax = pd.to_numeric(g("Sales Taxes"), errors="coerce") if "Sales Taxes" in d else 0.15
            out = pd.DataFrame({
                "odoo_id": range(1, len(d) + 1), "default_code": g("Internal Reference"),
                "barcode": g("Barcode"), "noon_ref": g("Noon Internal Reference"), "name": g("Name"),
                "cost": pd.to_numeric(g("Cost"), errors="coerce"),
                "qty_on_hand": pd.to_numeric(g("Quantity On Hand"), errors="coerce"),
                "list_price": pd.to_numeric(g("Sales Price"), errors="coerce"),
                "tax_rate": tax, "category": g("Product Category"), "synced_at": db.now()})
            db.replace_table(out, "products")
            db.set_setting("odoo_last_sync", db.now() + " (file import)")
            st.cache_data.clear()
            st.success(f"Imported {len(out):,} products.")

# ---------------------------------------------------------------- sku mapping
with tab_map:
    items, products, tx = calc.get_items()
    if items.empty or products.empty:
        st.info("ارفع ملفات نون واعمل Sync لـ Odoo الأول.")
    else:
        m = items[items["units"] > 0].groupby("partner_sku").agg(
            product=("product_name", "first"), units=("units", "sum"), sales=("sales", "sum"),
            match=("match_type", "first"), cost=("unit_cost", "first")).reset_index()
        bad = m[m["match"].eq("unmatched") | m["cost"].isna() | (m["cost"] <= 0)].sort_values("sales", ascending=False)
        st.markdown(f"**{len(bad)}** SKUs من نون مش لاقية تكلفة في Odoo "
                    f"(= {bad['sales'].sum():,.0f} SAR مبيعات). اكتب الـ Internal Reference أو الباركود "
                    "بتاع المنتج في Odoo وعدد القطع في الباكدج، واحفظ.")
        st.caption("SKUs like 4.06467E+12 were damaged when the noon file was opened and saved in Excel — "
                   "download the report from noon again and upload it without opening it.")
        current = db.read("SELECT * FROM sku_map")
        edit = bad[["partner_sku", "product", "units", "sales", "match", "cost"]].merge(
            current, on="partner_sku", how="left")
        edit["pack_qty"] = edit["pack_qty"].fillna(1)
        edited = st.data_editor(
            edit, hide_index=True, width="stretch", height=460,
            disabled=["partner_sku", "product", "units", "sales", "match", "cost"],
            column_config={"odoo_ref": st.column_config.TextColumn("Odoo reference / barcode"),
                           "pack_qty": st.column_config.NumberColumn("pieces per noon unit", min_value=1, step=1),
                           "sales": st.column_config.NumberColumn(format="%.0f")})
        if st.button("Save mapping", type="primary", disabled=not auth.can("sku_map")):
            new = edited[edited["odoo_ref"].notna() & (edited["odoo_ref"].astype(str).str.strip() != "")]
            new = new[["partner_sku", "odoo_ref", "pack_qty"]].assign(
                odoo_ref=lambda d: d["odoo_ref"].astype(str).str.strip(), pack_qty=lambda d: d["pack_qty"].astype(int))
            db.upsert(new, "sku_map", "partner_sku")
            st.cache_data.clear()
            st.success(f"Saved {len(new)} mappings.")
            st.rerun()
        with st.expander(f"All saved mappings ({len(current)})"):
            st.dataframe(current, hide_index=True, width="stretch")
            rm = st.text_input("Delete mapping for partner SKU")
            if rm and st.button("Delete", disabled=not auth.can("sku_map")):
                db.execute("DELETE FROM sku_map WHERE partner_sku = :s", s=rm.strip())
                st.cache_data.clear()
                st.rerun()

# ---------------------------------------------------------------- stored files
with tab_files:
    up = db.read("SELECT id, kind, filename, rows, uploaded_at, uploaded_by FROM uploads WHERE account = :a "
                 "ORDER BY id DESC",
                 a=accounts.current())
    st.dataframe(up, hide_index=True, width="stretch")
    if len(up):
        a, b = st.columns(2)
        pick = a.selectbox("File", up["id"], format_func=lambda i: f"#{i} · {up.set_index('id').loc[i, 'filename']}")
        content = db.read("SELECT filename, content FROM uploads WHERE id = :i", i=int(pick)).iloc[0]
        if content["content"] is None:
            a.caption("الملف الأصلي مش متحفظ (كتالوج، أو ملخص مبيعات يومية، أو ملف مخزون أقدم من 30 يوم).")
        else:
            a.download_button("⬇️ Download original file", bytes(content["content"]), content["filename"])
        if b.button("🗑️ Delete this file and its rows", disabled=not auth.can("delete")):
            st.session_state["confirm_del"] = int(pick)
        if st.session_state.get("confirm_del") == int(pick):
            b.warning("Rows from this file will be removed from the dashboard. Sure?")
            if b.button("Yes, delete"):
                db.delete_upload(int(pick))
                st.session_state.pop("confirm_del")
                st.cache_data.clear()
                st.rerun()

    # one-time reset of everything stock related (admin only)
    if auth.current_user() and auth.current_user().get("role") == "admin":
        st.divider()
        with st.expander("🗑️ إعادة ضبط المخزون (كل الحسابات)"):
            st.warning("هيمسح نهائيًا: كل ملفات ولقطات المخزون، والشحنات، وملفات الـ GRN، وملخص المبيعات اليومية "
                       "في التلات حسابات. المبيعات الشهرية والـ Transaction View و Odoo والمستخدمين والإعدادات هيفضلوا. "
                       "**مش هينفع ترجّع اللي اتمسح.**")
            word = st.text_input("اكتب كلمة **تأكيد** عشان تمسح", key="reset_word")
            if st.button("🗑️ امسح بيانات المخزون", disabled=word.strip() != "تأكيد", type="primary"):
                db.reset_stock()
                st.cache_data.clear()
                st.success("تم مسح بيانات المخزون ✓ — ارفع أول ملف مخزون والمبيعات اليومية من صفحة المخزون.")
