import pandas as pd
import streamlit as st

from core import accounts, auth, calc, ingest, ui

ui.setup("Price Review", "💰", page="pricing")

items, products, tx = calc.get_items()

PRICE_COMP = "🏷️ Price Comp"
modes = (["📅 ملف المبيعات اليومي"] if auth.can("daily") else []) + ["📊 الشهور المحفوظة"]
if accounts.current() == "122300" and auth.can("price_comp"):
    modes.append(PRICE_COMP)
DEAL = "🔥 ديل نون"
if auth.can("deal"):
    modes.append(DEAL)
mode = st.radio("مصدر البيانات", modes, horizontal=True, label_visibility="collapsed")
daily_mode = mode.startswith("📅")
fname = "daily" if daily_mode else "monthly"

# ---------------------------------------------------------------- noon deal: profit at a proposed price
if mode == DEAL:
    target = st.sidebar.slider("Target profit margin %", 0, 40, 10, key="deal_target") / 100
    sku_map = calc._sku_map(calc.data_version())
    cat = calc.deal_catalog()
    is_flat = accounts.current() == "122300"
    OUR, NOON = "💚 سعرنا (اللي عايزين نبيع بيه)", "🟠 سعر نون (اللي نون عايزنا نبيع بيه)"
    st.markdown(f"**{OUR}** و **{NOON}** — الاتنين **شامل الضريبة**.")
    st.caption("الربح = السعر من غير ضريبة − رسوم نون (من غير ضريبة) − التكلفة (آخر سعر شراء من Odoo). "
               "الهامش = الربح ÷ السعر من غير ضريبة. الرسوم: "
               + ("**Health & Nutrition 20%** ثابتة، وباقي الفئات من جدول نون." if is_flat
                  else "**جدول نون FBN** (عمولة حسب الفئة والسعر + الشحن حسب المقاس والوزن من ملف المخزون)."))
    m2 = lambda label: st.column_config.NumberColumn(label, format="%.2f")  # noqa: E731
    pct = lambda label: st.column_config.NumberColumn(label, format="percent")  # noqa: E731
    deal_cfg = {
        "partner_sku": st.column_config.TextColumn("SKU"), "title": st.column_config.TextColumn("المنتج", width="large"),
        "brand": "brand", "category": "الفئة", "original_price": m2("السعر الأصلي"),
        "current_price": m2("متوسط سعر البيع آخر 30 يوم"), "noon_price_now": m2("سعرنا الحالي على نون"),
        "offer_price": m2("💚 سعرنا"), "disc_offer": pct("تخفيض سعرنا"), "profit_offer": m2("ربح سعرنا"),
        "margin_offer": pct("هامش سعرنا"),
        "reco_price": m2("🟠 سعر نون"), "disc_reco": pct("تخفيض سعر نون"), "profit_reco": m2("ربح سعر نون"),
        "margin_reco": pct("هامش سعر نون"),
        "decision": "القرار", "suggested_price": m2("✍️ السعر اللي نرد بيه على نون"),
        "margin_suggested": pct("هامش اللي نرد بيه"),
        "cost": m2("التكلفة"), "break_even_price": m2("سعر التعادل"),
        "target_price": m2(f"أقل سعر لهامش {target:.0%}"),
        "units_30": st.column_config.NumberColumn("مبيعات 30 يوم", format="%d"), "fee_source": "الرسوم من",
        "pack_qty": st.column_config.NumberColumn("قطع/باكدج", format="%g")}
    COLS = ["partner_sku", "title", "category", "original_price", "noon_price_now", "current_price", "offer_price",
            "profit_offer", "margin_offer", "reco_price", "profit_reco", "margin_reco", "decision",
            "suggested_price", "margin_suggested", "cost", "break_even_price", "target_price", "units_30",
            "fee_source"]
    RULES = (f"**القرار:** ✅ سعر نون بيحقق هامش {target:.0%} أو أكتر · ✏️ نرد بأقل سعر بيحقق {target:.0%} "
             f"(بين سعر نون وسعرنا) · ⚠️ سعرنا كسبان بس تحت {target:.0%} · ❌ حتى سعرنا خسران · "
             "⚪ مش مربوط بآخر سعر شراء في Odoo. ولو مفيش سعر نون: 🟢 / 🟡 / 🔴 على سعرنا بس.")

    def show_results(res, key):
        dec = res["decision"]
        present = [d for d in calc.DEAL_DECISIONS if (dec == d).any()]
        keys = {f"d{i}": d for i, d in enumerate(present)}
        colors = {"✅": "#1e9e5a", "✏": "#2a6fdb", "⚠": "#f2a900", "❌": "#d64545", "🟢": "#1e9e5a",
                  "🟡": "#f2a900", "🔴": "#d64545", "⚪": "#8e44ad"}
        pick = ui.card_buttons([("all", "كل الأصناف", f"{len(res):,}", "#555")] +
                               [(k, d, f"{int((dec == d).sum()):,}", colors.get(d[:1], "#888"))
                                for k, d in keys.items()], key=key, default="all", per_row=5)
        st.caption(RULES)
        show = res if pick == "all" else res[dec == keys[pick]]
        cols = [c for c in COLS if c in show and show[c].notna().any()] or COLS[:2]
        ui.report_table(show.sort_values("margin_offer"), cols, deal_cfg, f"noon_deal_{key}_{pick}",
                        "🔥 نتيجة الديل", ("partner_sku", "title", "noon_sku"))

    # --- one SKU
    st.subheader("صنف واحد")
    if cat.empty:
        st.info("مفيش أصناف لسه — ارفع ملف المخزون أو المبيعات للحساب ده. تقدر برضه تستخدم القائمة تحت بالكود.")
    else:
        k = st.selectbox("الصنف (دوّر بالاسم أو الـ SKU)", cat["partner_sku"], index=None, key="deal_sku",
                         placeholder="اكتب اسم المنتج أو الكود…",
                         format_func=lambda x: f"{cat.set_index('partner_sku').at[x, 'title'] or ''} · {x}")
        ci = cat.set_index("partner_sku")
        cur = ci["current_price"].get(k) if k else None
        if (cur is None or pd.isna(cur)) and k:  # no recent sales: start from today's price on noon
            cur = ci["noon_price_now"].get(k)
        a, b = st.columns(2)
        ours = a.number_input(OUR, 0.0, value=float(round(cur, 2)) if cur and pd.notna(cur) else 0.0, step=1.0,
                              key=f"deal_our_{k}")
        noons = b.number_input(NOON + " — اختياري", 0.0, value=0.0, step=1.0, key=f"deal_noon_{k}")
        if k and ours > 0:
            r = calc.deal_compare(pd.DataFrame({"sku": [k], "our_price": [ours],
                                                "noon_price": [noons if noons > 0 else None]}),
                                  products, sku_map, target).iloc[0]
            if pd.isna(r["cost"]) or r["cost"] <= 0:
                st.warning("الصنف ده مالوش آخر سعر شراء في Odoo — اربطه من **Upload and Odoo → SKU mapping**.")
            else:
                color = {"✅": "#1e9e5a", "✏": "#2a6fdb", "⚠": "#f2a900", "❌": "#d64545", "🟢": "#1e9e5a",
                         "🟡": "#f2a900", "🔴": "#d64545"}.get(r["decision"][:1], "#888")
                answer = (f" · نرد على نون بـ <b>{r['suggested_price']:,.2f}</b> (هامش {r['margin_suggested']:.1%})"
                          if pd.notna(r["suggested_price"]) else "")
                st.markdown(f"<div style='border-right:6px solid {color};background:#fafafa;padding:10px 14px;"
                            f"border-radius:8px;font-size:1.1rem'><b>{r['decision']}</b>{answer}</div>",
                            unsafe_allow_html=True)
                c1, c2 = st.columns(2)
                with c1.container(border=True):
                    st.markdown(f"**{OUR}: {ours:,.2f}**")
                    x, y = st.columns(2)
                    x.metric("الربح في القطعة", f"{r['profit_offer']:,.2f} SAR")
                    y.metric("الهامش", f"{r['margin_offer']:.1%}")
                with c2.container(border=True):
                    if noons > 0:
                        st.markdown(f"**{NOON}: {noons:,.2f}**")
                        x, y = st.columns(2)
                        x.metric("الربح في القطعة", f"{r['profit_reco']:,.2f} SAR",
                                 f"{r['profit_reco'] - r['profit_offer']:+,.2f} عن سعرنا")
                        y.metric("الهامش", f"{r['margin_reco']:.1%}")
                    else:
                        st.caption("اكتب سعر نون عشان يتقارن بسعرنا ويطلعلك السعر اللي ترد بيه.")
                c3, c4, c5, c6 = st.columns(4)
                c3.metric("سعر التعادل", f"{r['break_even_price']:,.2f}")
                c4.metric(f"أقل سعر لهامش {target:.0%}", f"{r['target_price']:,.2f}")
                c5.metric("متوسط سعر البيع آخر 30 يوم", "—" if pd.isna(r["current_price"])
                          else f"{r['current_price']:,.2f}")
                c6.metric("سعرنا الحالي على نون", "—" if pd.isna(r["noon_price_now"])
                          else f"{float(r['noon_price_now']):,.2f}")
                with st.expander("تفصيل الحساب"):
                    st.markdown(
                        f"- {OUR}: **{ours:,.2f}** · من غير ضريبة ({r['tax_rate']:.0%}): **{r['price_ex_vat']:,.2f}**\n"
                        f"- رسوم نون على سعرنا ({r['fee_source']}): عمولة **{r['referral_fee']:,.2f}** + شحن "
                        f"**{r['outbound_fee']:,.2f}** = **{r['fee_offer']:,.2f}**\n"
                        f"- التكلفة: **{r['cost']:,.2f}**" + (f" ({r['pack_qty']:g} قطع)" if r["pack_qty"] > 1 else "")
                        + f"\n- ربح سعرنا: {r['price_ex_vat']:,.2f} − {r['fee_offer']:,.2f} − {r['cost']:,.2f} = "
                        f"**{r['profit_offer']:,.2f}** · الهامش = **{r['margin_offer']:.1%}**"
                        + (f"\n- {NOON}: **{noons:,.2f}** · رسوم نون **{r['fee_reco']:,.2f}** · ربح "
                           f"**{r['profit_reco']:,.2f}** · هامش **{r['margin_reco']:.1%}**" if noons > 0 else ""))

    # --- list of SKUs
    st.divider()
    st.subheader("قائمة أصناف")
    t1, t2, t3 = st.tabs(["✍️ اكتب أو الصق", "📄 ارفع Excel", "🔥 ملف ديل نون"])
    with t1:
        st.caption("الصق من Excel 3 أعمدة: الـ SKU (أو كود نون أو الباركود) · سعرنا · سعر نون (اختياري).")
        ed = st.data_editor(pd.DataFrame({"sku": pd.Series(dtype=str), "our_price": pd.Series(dtype=float),
                                          "noon_price": pd.Series(dtype=float)}),
                            num_rows="dynamic", key="deal_editor", width="stretch",
                            column_config={"sku": st.column_config.TextColumn("SKU", required=True),
                                           "our_price": st.column_config.NumberColumn("💚 سعرنا", min_value=0.0,
                                                                                      format="%.2f"),
                                           "noon_price": st.column_config.NumberColumn("🟠 سعر نون (اختياري)",
                                                                                       min_value=0.0, format="%.2f")})
        rows = ed.dropna(subset=["sku"])
        if len(rows):
            show_results(calc.deal_compare(rows, products, sku_map, target), "list")
    with t2:
        st.download_button("⬇️ نموذج Excel فاضي",
                           ui.to_excel(pd.DataFrame({"SKU": ["6223002641604"], "Our Price": [99.0],
                                                     "Noon Price": [95.0]})), "deal_template.xlsx")
        df_up = st.file_uploader("ملف فيه عمود SKU وعمود سعرنا (وعمود سعر نون اختياري)", type=["xlsx", "csv"],
                                 key="deal_file")
        if df_up is not None:
            try:
                raw = ingest.read_file(df_up.name, df_up.getvalue())
                low = {str(c).strip().lower(): c for c in raw.columns}
                sk = next((low[c] for c in low if c in ("sku", "psku", "partner sku", "partner_sku", "noon sku",
                                                         "barcode", "الصنف", "الكود")), raw.columns[0])
                noon_c = next((low[c] for c in low if "noon" in c or "نون" in c or "reco" in c), None)
                our_c = next((low[c] for c in low if low[c] != noon_c and ("price" in c or "سعر" in c)),
                             raw.columns[1] if raw.shape[1] > 1 else None)
                if our_c is None:
                    raise ValueError("مش لاقي عمود سعرنا.")
                frows = pd.DataFrame({"sku": raw[sk], "our_price": raw[our_c],
                                      "noon_price": raw[noon_c] if noon_c is not None else None})
                show_results(calc.deal_compare(frows, products, sku_map, target), "xls")
            except Exception as e:
                st.error(f"مش قادر أقرا الملف: {e}")
    with t3:
        st.caption(f"ارفع ملف الديل زي ما نون بيبعته: **offer_price = سعرنا** و **Reco price = سعر نون**. "
                   f"بيتحسب على حساب **{accounts.label(accounts.current())}** ومش بيتحفظ. "
                   "السعر الأصلي للعرض والتخفيض بس.")
        nf = st.file_uploader("ملف ديل نون", type=["csv", "xlsx"], key="deal_noon_file", label_visibility="collapsed")
        if nf is not None:
            dg = None
            try:
                nraw = ingest.read_file(nf.name, nf.getvalue())
                nraw.columns = [str(c).strip() for c in nraw.columns]
                if not calc.DEAL_FILE_COLS <= set(nraw.columns):
                    raise ValueError("الملف لازم يكون فيه الأعمدة: partner_sku و offer_price و Reco price.")
                dg = calc.deal_file(nraw, products, sku_map, target)
            except Exception as e:
                st.error(f"مش قادر أقرا الملف: {e}")
            if dg is not None:
                show_results(dg, "noonfile")

                def _back():  # noon's own columns + the price we answer with, then the details sheet
                    import io
                    out = nraw.copy()
                    by_row = dg.set_index("row_no")
                    for c, label, r in [("suggested_price", "السعر اللي نرد بيه على نون", 2), ("decision", "القرار", None),
                                        ("margin_offer", "هامش سعرنا", 4), ("margin_reco", "هامش سعر نون", 4)]:
                        v = by_row[c].reindex(range(len(out)))
                        out[label] = (v.round(r) if r else v).values
                    det = dg[COLS].rename(columns={c: (v if isinstance(v, str) else v["label"])
                                                   for c, v in deal_cfg.items() if c in COLS})
                    buf = io.BytesIO()
                    with pd.ExcelWriter(buf, engine="openpyxl") as w:
                        out.to_excel(w, index=False, sheet_name="noon deal")
                        det.to_excel(w, index=False, sheet_name="details")
                    return buf.getvalue()

                st.download_button("⬇️ ملف الديل بالسعر اللي نرد بيه على نون (Excel)", _back,
                                   f"deal_{accounts.current()}_answer.xlsx", key="dl_deal_back")
    st.stop()

# ---------------------------------------------------------------- Price Comp (noon recommended prices)
if mode == PRICE_COMP:
    target = st.sidebar.slider("Target profit margin %", 0, 40, 10) / 100
    up = st.file_uploader("ارفع ملف أسعار نون المقترحة (122300.xlsx …)", type=["xlsx", "csv"], key="pc_file")
    st.caption("🔒 الملف بيتحلل في الذاكرة بس — **مش بيتحفظ**. الرسوم: **20% من السعر شامل الضريبة** "
               "(Health & Nutrition، الرسوم نفسها بدون ضريبة). التكلفة: آخر سعر شراء من Odoo (وادي عناية).")
    if up is None:
        st.info("ارفع الملف عشان تظهر المقارنة.")
        st.stop()
    try:
        raw = ingest.read_file(up.name, up.getvalue())
        raw.columns = [str(c).strip() for c in raw.columns]
        if not calc.PRICE_COMP_COLS <= set(raw.columns):
            st.error("الملف لازم يكون فيه الأعمدة: Psku و Offer Price و Reco Price.")
            st.stop()
        if "ID Partner" in raw and raw["ID Partner"].dropna().astype(str).str.replace(r"\.0$", "", regex=True) \
                .ne(accounts.current()).any():
            st.warning("فيه صفوف في الملف تبع حساب تاني غير Wadi Enaya.")
    except Exception as e:  # show why
        st.error(f"مش قادر أقرا الملف: {e}")
        st.stop()
    pc = calc.price_comp(raw, products, calc._sku_map(calc.data_version()), target)
    if "priority" in pc and pc["priority"].notna().any():
        pr = sorted(pc["priority"].dropna().unique())
        sel = st.sidebar.multiselect("Priority", pr, default=pr, key="pc_prio")
        pc = pc[pc["priority"].isin(sel)]
    ok = pc["reco_ok"] == "✅ ينفع"
    loss = pc["reco_ok"] == "❌ هتخسر"
    nocost = pc["reco_ok"] == "⚪ مفيش تكلفة"
    open_pc = ui.card_buttons([
        ("all", "كل المنتجات", f"{len(pc):,}", "#2a6fdb"),
        ("ok", "✅ ينفع ننزل لسعر نون", f"{int(ok.sum()):,}", "#1e9e5a"),
        ("loss", "❌ هنخسر بسعر نون", f"{int(loss.sum()):,}", "#d64545"),
        ("nocost", "مالهاش تكلفة", f"{int(nocost.sum()):,}", "#8e44ad"),
    ], key="pc", default="all")
    m2 = lambda label: st.column_config.NumberColumn(label, format="%.2f")  # noqa: E731
    pct = lambda label: st.column_config.NumberColumn(label, format="percent")  # noqa: E731
    pc_cfg = {
        "partner_sku": st.column_config.TextColumn("Psku"), "title": st.column_config.TextColumn("المنتج", width="large"),
        "brand": "brand", "priority": "Priority",
        "cost": m2("التكلفة (آخر سعر شراء)"), "tax_rate": pct("الضريبة"),
        "offer_price": m2("سعرك الحالي"), "profit_now": m2("الربح بالحالي"), "margin_now": pct("الهامش بالحالي"),
        "reco_price": m2("سعر نون المقترح"), "drop_pct": pct("التخفيض"),
        "fee_reco": m2("رسوم 20% بالمقترح"), "profit_reco": m2("الربح بالمقترح"), "margin_reco": pct("الهامش بالمقترح"),
        "reco_ok": "ينفع؟", "break_even_price": m2("سعر التعادل"), "reco_minus_be": m2("المقترح − التعادل"),
        "target_price": m2(f"السعر لهامش {target:.0%}"),
        "comp_seller": "المنافس", "comp_link": st.column_config.LinkColumn("لينك المنافس", display_text="فتح"),
        "match_type": "ربط من", "pack_qty": st.column_config.NumberColumn("قطع/باكدج", format="%g"),
    }
    cols_main = ["partner_sku", "title", "brand", "priority", "cost", "offer_price", "profit_now", "margin_now",
                 "reco_price", "drop_pct", "profit_reco", "margin_reco", "reco_ok", "break_even_price",
                 "reco_minus_be", "target_price", "comp_seller", "comp_link"]
    srch = ("partner_sku", "title", "brand", "noon_sku", "comp_seller")
    if open_pc == "all":
        ui.report_table(pc.sort_values("reco_minus_be"), cols_main, pc_cfg, "price_comp_all",
                        "كل المنتجات — السعر الحالي مقابل سعر نون المقترح", srch)
    elif open_pc == "ok":
        ui.report_table(pc[ok].sort_values("margin_reco", ascending=False), cols_main, pc_cfg, "price_comp_ok",
                        "✅ منتجات ينفع تنزل لسعر نون المقترح وتفضل كسبان", srch)
    elif open_pc == "loss":
        st.caption("لو عايز تنزل لأقل سعر من غير خسارة، استخدم **سعر التعادل**. "
                   "‘المقترح − التعادل’ بالسالب = سعر نون أقل من التعادل بالمبلغ ده.")
        ui.report_table(pc[loss].sort_values("reco_minus_be"), cols_main, pc_cfg, "price_comp_loss",
                        "❌ منتجات هتخسر لو نزلت لسعر نون المقترح", srch)
    elif open_pc == "nocost":
        ui.report_table(pc[nocost], ["partner_sku", "title", "brand", "priority", "offer_price", "reco_price",
                                     "match_type"], pc_cfg, "price_comp_no_cost",
                        "منتجات مالهاش آخر سعر شراء في Odoo", srch)
        st.caption("اربطها من **Upload and Odoo → SKU mapping** أو ضيفها في جدول Noon Sales في Odoo.")
    st.stop()

if daily_mode:
    target = st.sidebar.slider("Target profit margin %", 0, 40, 10) / 100
    up = st.file_uploader("ارفع ملف المبيعات اليومي من نون (sales_export … csv / xlsx)", type=["csv", "xlsx"],
                          key="daily_file")
    st.caption("🔒 الملف نفسه **مش بيتحفظ** ومش بيأثر على الداشبورد والأرباح. بيتحفظ بس ملخص صغير "
               "(الصنف · اليوم · القناة · الحالة · السعر) عشان سرعة البيع في صفحة المخزون تبقى محدّثة.")
    if up is None:
        st.info("ارفع ملف اليوم عشان تظهر التقارير.")
        st.stop()
    try:
        raw = ingest.read_file(up.name, up.getvalue())
        raw.columns = [str(c).strip() for c in raw.columns]
        if ingest.detect_kind(raw) != "sales":
            st.error("الملف ده مش ملف مبيعات من نون (لازم يكون فيه item_nr و partner_sku و offer_price و status).")
            st.stop()
        found = ingest.file_account(raw)
        if found and found != accounts.current():
            st.error(f"الملف ده تبع حساب **{accounts.label(found)}** مش {accounts.label(accounts.current())}. "
                     "ارجع للحسابات وافتح الحساب الصح.")
            st.stop()
        daily = ingest.sales_frame(raw)
        import hashlib
        fkey = "daily_saved_" + hashlib.sha1(up.getvalue()).hexdigest()
        if fkey not in st.session_state:  # save the summary once per file
            n, d0, d1 = ingest.save_daily(raw, up.name, accounts.current(), auth.username())
            st.session_state[fkey] = True
            st.toast(f"اتحفظ ملخص {n:,} قطعة ({d0} → {d1}) لصفحة المخزون")
    except Exception as e:  # show the reason instead of a crash
        st.error(f"مش قادر أقرا الملف: {e}")
        st.stop()
    daily["order_ts"] = pd.to_datetime(daily["order_ts"], errors="coerce")
    models = sorted(daily["fulfillment"].dropna().unique())
    sel = st.sidebar.multiselect("Fulfillment", models, default=models, key="daily_fm")
    daily = daily[daily["fulfillment"].isin(sel)]
    lost = daily["status"].isin(calc.LOST_STATUSES)
    d0, d1 = daily["order_ts"].min(), daily["order_ts"].max()
    st.markdown(f"**{up.name}** · أوردرات من {d0:%d %b %Y %H:%M} لـ {d1:%d %b %Y %H:%M} · "
                f"{len(daily):,} قطعة · ملغي/مرتجع {int(lost.sum()):,} · "
                f"مبيعات {daily.loc[~lost, 'offer_price'].sum():,.0f} SAR")
    sku_map = calc.db.read("SELECT * FROM sku_map")
    tbl = calc.daily_pricing(daily, items, products, sku_map, target)
    if tbl.empty:
        st.info("مفيش قطع مباعة في الملف ده (كله ملغي).")
        st.stop()
    default_dims = tbl["fee_source"].str.contains("افتراضي").sum()
    st.caption("الرسوم من **جدول رسوم نون FBN** (من 10 سبتمبر 2026، بدون ضريبة): العمولة حسب الفئة والسعر "
               "(أقل عمولة 1 ريال) + رسوم الشحن حسب المقاس والوزن من **آخر ملف مخزون**. "
               + ("**Health & Nutrition: 20% ثابتة** شاملة العمولة والشحن (عقد وادي عناية)."
                  if calc.accounts.current() == "122300" else
                  "**Health & Nutrition:** عمولة 8.5% لحد 50 ريال و 11% فوق 50 + رسوم الشحن.")
               + (f" · {default_dims} منتج مش موجود في ملف المخزون، اتحسب بمقاس افتراضي (Standard parcel ≤0.25 كجم)."
                  if default_dims else ""))
    profit_est = tbl["profit"].sum()
    st.caption(f"الربح المتوقع لمبيعات الملف ده (بعد الرسوم والتكلفة، بدون ضريبة): **{profit_est:,.0f} SAR**")
else:
    ui.need_data(items)
    f = ui.filters(items, "price")
    target = st.sidebar.slider("Target profit margin %", 0, 40, 10) / 100
    tbl = calc.pricing_table(f, target)
    if tbl.empty:
        st.info("No sold units in this selection.")
        st.stop()
    st.markdown(
        "Uses each SKU's **actual** noon referral % and fulfilment/shipping fee per unit from your Transaction "
        "View, the **last purchase price from Odoo**, and VAT (15% on taxable items; fees always carry 15% VAT, "
        "which you reclaim). Margin = profit ÷ sales ex-VAT.")

tbl["match"] = tbl["match_type"].map(calc.MATCH_LABELS).fillna("مش مربوط")
if daily_mode:
    cfg_override = {"referral_rate": st.column_config.NumberColumn("الرسوم % من السعر", format="percent"),
                    "fixed_fee": st.column_config.NumberColumn("شحن /قطعة (بدون ضريبة)", format="%.2f")}
else:
    cfg_override = {}
below_be = tbl["avg_price"] < tbl["break_even_price"]
below_t = tbl["gap"] < 0
no_cost = tbl["cost"].isna() | (tbl["cost"] <= 0)
open_ = ui.card_buttons([
    ("all", "SKUs reviewed", f"{len(tbl):,}", "#2a6fdb"),
    ("be", "Selling below break-even", f"{int(below_be.sum()):,}", "#d64545"),
    ("target", f"Below {target:.0%} target", f"{int(below_t.sum()):,}", "#f2a900"),
    ("nocost", "No Odoo cost", f"{int(no_cost.sum()):,}", "#8e44ad"),
], key="price" if not daily_mode else "pricedaily")
extra = ["fee_total", "fee_source", "size_tier", "chg_weight"] if daily_mode else []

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
    "fee_source": st.column_config.TextColumn("مصدر الرسوم"),
    "match": st.column_config.TextColumn("ربط من"),
    "fee_total": money2("رسوم نون /قطعة (بدون ضريبة)"),
    "size_tier": st.column_config.TextColumn("المقاس"),
    "chg_weight": st.column_config.NumberColumn("الوزن كجم", format="%.3f"),
    "pack_qty": st.column_config.NumberColumn("قطع/باكدج", format="%g"),
    "min_price": money2("أقل سعر"),
    "max_price": money2("أعلى سعر"),
}
cfg.update(cfg_override)
search = ("partner_sku", "product", "brand")
if open_ == "all":
    ui.report_table(tbl.sort_values("units", ascending=False),
                    ["partner_sku", "product", "brand", "fulfillment", "units", "avg_price", "cost", "pack_qty", "match",
                     "cost_basis", "break_even_price", "target_price", "margin_now"] + extra,
                    cfg, f"price_{fname}_all_skus", "كل المنتجات المباعة", search)
elif open_ == "be":
    ui.report_table(tbl[below_be].sort_values("profit"),
                    ["partner_sku", "product", "brand", "fulfillment", "units", "avg_price", "break_even_price",
                     "cost", "referral_rate", "fixed_fee", "profit_per_unit", "profit"] + extra,
                    cfg, f"price_{fname}_below_break_even", "🔴 منتجات بتتباع تحت سعر التعادل (بتخسر)", search)
elif open_ == "target":
    t = tbl[below_t].assign(increase=lambda d: d["target_price"] - d["avg_price"]).sort_values("units", ascending=False)
    ui.report_table(t, ["partner_sku", "product", "brand", "fulfillment", "units", "avg_price", "margin_now",
                        "target_price", "increase", "cost", "referral_rate", "fixed_fee"] + extra,
                    cfg, f"price_{fname}_below_target", f"🟠 منتجات هامشها أقل من {target:.0%}", search)
elif open_ == "nocost":
    ui.report_table(tbl[no_cost].sort_values("sales", ascending=False),
                    ["partner_sku", "product", "brand", "fulfillment", "units", "sales", "avg_price"],
                    cfg, f"price_{fname}_no_cost", "🟣 منتجات مالهاش تكلفة في Odoo", search)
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
