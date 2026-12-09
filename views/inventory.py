import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

from core import accounts, auth, calc, ingest, shipments, ui

ui.setup("Inventory & Forecast", "📦", page="inventory")

# ---------------------------------------------------------------- uploads (stock, daily sales, shipments, GRN)
if auth.can("upload_stock") or auth.can("shipments") or auth.can("daily"):
    with st.expander("📥 رفع الملفات اليومية: مخزون نون · المبيعات اليومية · الشحنات · GRN", expanded=False):
        c1, c2 = st.columns(2)
        if auth.can("upload_stock"):
            with c1:
                st.markdown("**1) ملف المخزون** (fbn_inventoryv2_liveinventorydetailedview)")
                sf = st.file_uploader("stock", type=["csv", "xlsx"], key="stock_file", label_visibility="collapsed")
                if sf and st.button("حفظ المخزون", key="save_stock"):
                    try:
                        raw = ingest.read_file(sf.name, sf.getvalue())
                        raw.columns = [str(c).strip() for c in raw.columns]
                        if ingest.detect_kind(raw) != "noon_stock":
                            raise ValueError("الملف ده مش ملف مخزون نون.")
                        kind, n = ingest.ingest(sf.name, sf.getvalue(), accounts.current(), auth.username())
                        st.success(f"اتحفظ {n:,} سطر مخزون بتاريخ النهارده ✓")
                    except Exception as e:  # show why, do not crash
                        st.error(str(e))
        if auth.can("daily") or auth.can("upload_stock"):
            with c2:
                st.markdown("**2) المبيعات اليومية** (sales_export … csv) — بيتحفظ ملخص صغير بس، مش الملف")
                dfiles = st.file_uploader("daily", type=["csv", "xlsx"], accept_multiple_files=True,
                                          key="daily_files", label_visibility="collapsed")
                if dfiles and st.button("حفظ المبيعات اليومية", key="save_daily"):
                    for f in dfiles:
                        try:
                            raw = ingest.read_file(f.name, f.getvalue())
                            raw.columns = [str(c).strip() for c in raw.columns]
                            if ingest.detect_kind(raw) != "sales":
                                raise ValueError("الملف ده مش ملف مبيعات من نون.")
                            ingest.check_account(raw, "sales", accounts.current())
                            n, d0, d1 = ingest.save_daily(raw, f.name, accounts.current(), auth.username())
                            st.success(f"{f.name}: {n:,} قطعة من {d0} لـ {d1} ✓")
                        except Exception as e:
                            st.error(f"{f.name}: {e}")
        c3, c4 = st.columns(2)
        if auth.can("shipments"):
            with c3:
                st.markdown("**3) ملفات الشحنات** (A…PN_products.csv) — كل ملف = شحنة")
                ship_files = st.file_uploader("shipments", type=["csv", "xlsx"], accept_multiple_files=True,
                                              key="ship_files", label_visibility="collapsed")
                ship_day = st.date_input("تاريخ الشحن", pd.Timestamp.now(tz="Asia/Riyadh").date(), key="ship_day")
                if ship_files and st.button("حفظ الشحنات", key="save_ship"):
                    for f in ship_files:
                        try:
                            asn, n, q = shipments.save_shipment(f.name, f.getvalue(), accounts.current(),
                                                                ship_day, auth.username())
                            st.success(f"شحنة **{asn}**: {n} منتج · {q:,} قطعة ✓")
                        except Exception as e:
                            st.error(f"{f.name}: {e}")
            with c4:
                st.markdown("**4) GRN من نون** (GRN_A…PN.xlsx) — استلام نون الفعلي لكل شحنة")
                grn_files = st.file_uploader("grn", type=["xlsx"], accept_multiple_files=True,
                                             key="grn_files", label_visibility="collapsed")
                if grn_files and st.button("حفظ الـ GRN", key="save_grn"):
                    for f in grn_files:
                        try:
                            for asn, n, q, exp, got in shipments.save_grn(f.name, f.getvalue(), accounts.current(),
                                                                         auth.username()):
                                diff = got - exp
                                note = "كاملة ✓" if diff == 0 else (f"عجز {-diff:,}" if diff < 0 else f"زيادة {diff:,}")
                                st.success(f"GRN **{asn}**: {n} منتج · مستلم {got:,} من {exp:,} · {note}")
                        except Exception as e:
                            st.error(f"{f.name}: {e}")

items, products, tx = calc.get_items()
stock, snapshot = calc.latest_noon_stock()
if stock.empty:
    st.info("مفيش ملف مخزون من نون لسه — ارفع ملف **FBN live inventory** (fbn_inventoryv2_liveinventorydetailedview) "
            "من **📥 رفع ملف مخزون نون / ملفات الشحنات** فوق.")
    st.stop()
dem_all = calc.demand()
if dem_all.empty:
    st.info("مفيش مبيعات لسه — ارفع المبيعات اليومية من فوق أو ملفات Sales الشهرية من صفحة **Upload and Odoo**.")
    st.stop()

with st.sidebar:
    st.markdown("### Forecast settings")
    models = sorted(dem_all["fulfillment"].dropna().unique())
    default = [m for m in ["Express", "Supermall"] if m in models] or models
    channels = st.multiselect("Sales channels shipped from noon stock", models, default=default,
                              help="Express و Supermall بيتشحنوا من مخازن نون. Market بيتشحن من مخزنك.")
    window = st.slider("Sales history to use (days)", 7, 90, 30)
    horizon = st.slider("Cover period to send for (days)", 7, 90, 30)
    # saved for everyone; only Admin / Manager can change them
    can_edit = auth.can("stock_settings")
    # one-time reset to the new defaults (3 days to noon, 4 days safety)
    if not calc.db.get_setting("stock_defaults_v2", ""):
        calc.db.set_setting("stock_lead_days", 3)
        calc.db.set_setting("stock_safety_days", 4)
        calc.db.set_setting("stock_defaults_v2", "1")
    saved_lead = int(calc.db.get_setting("stock_lead_days", 3))
    saved_safety = int(calc.db.get_setting("stock_safety_days", 4))
    lead = st.number_input("Days to get stock into noon", 0, 90, saved_lead, disabled=not can_edit,
                           help=None if can_edit else "بيعدّلها الأدمن أو المدير")
    if can_edit and lead != saved_lead:
        calc.db.set_setting("stock_lead_days", lead)
    safety = st.number_input("Safety stock (days)", 0, 60, saved_safety, disabled=not can_edit,
                             help=None if can_edit else "بيعدّلها الأدمن أو المدير")
    if can_edit and safety != saved_safety:
        calc.db.set_setting("stock_safety_days", safety)
    saved_w = int(calc.db.get_setting("rate_short_weight", 60))
    w = st.slider("وزن آخر 7 أيام في سرعة البيع %", 0, 100, saved_w, step=10, disabled=not can_edit,
                  help="سرعة البيع = الوزن ده × سرعة آخر 7 أيام + الباقي × سرعة فترة التاريخ. "
                       "الأيام اللي الصنف كان خلصان فيها مش بتتحسب.")
    if can_edit and w != saved_w:
        calc.db.set_setting("rate_short_weight", w)
    if auth.can("settings"):
        ld = st.number_input("الشحنة تعتبر متأخرة بعد (يوم)", 1, 60, shipments.late_days())
        if ld != shipments.late_days():
            calc.db.set_setting("shipment_late_days", ld)

days = calc.stock_days()
if len(days) > 1:
    snapshot = st.sidebar.selectbox("Stock day (upload date)", days, index=0)
    stock, snapshot = calc.latest_noon_stock(snapshot)
df, start, end, attrs = calc.forecast_cached(accounts.current(), snapshot, channels, window, horizon, lead, safety,
                                             w / 100)
df = df.copy()
df.attrs.update(attrs)

# how fresh is each data feed
fr = calc.freshness()
today = pd.Timestamp.now(tz="Asia/Riyadh").tz_localize(None).normalize()


def _age(v):
    return (today - pd.Timestamp(v)).days if v else None


sales_last = max([v for v in (fr["daily"], fr["monthly"]) if v], default=None)
f1, f2, f3 = st.columns(3)
for col, label, v, limit in [(f1, "📦 آخر ملف مخزون", fr["stock"], 1),
                             (f2, "🧾 آخر يوم مبيعات مرفوع", sales_last, 1),
                             (f3, "🚚 آخر GRN", fr["grn"], None)]:
    a = _age(v)
    flag = "🔴" if limit is not None and (a is None or a > limit) else "🟢"
    col.markdown(f"{flag} {label}: **{v or '—'}**" + (f" · من {a} يوم" if a else (" · النهارده" if a == 0 else "")))
if _age(fr["stock"]) is None or _age(fr["stock"]) > 1 or _age(sales_last) is None or _age(sales_last) > 1:
    st.warning("فيه بيانات أقدم من يوم — ارفع ملف المخزون والمبيعات اليومية بتوع النهارده عشان الأرقام تبقى دقيقة.")

st.caption(f"مخزون نون (FBN) بتاريخ رفع الملف: **{snapshot}** · سرعة البيع من {', '.join(channels)} "
           f"من {start:%d %b} لـ {end:%d %b %Y} ({df.attrs.get('days_used', 0)} يوم) · "
           f"الأيام اللي الصنف كان خلصان فيها مش بتتحسب · وزن آخر 7 أيام {w}%")
gap = (pd.Timestamp(snapshot) - end).days
if gap > 1:
    st.warning(f"المبيعات المرفوعة لحد **{end:%d %b %Y}** والمخزون بتاريخ **{snapshot}** (فرق {gap} يوم). "
               "سرعة البيع محسوبة من آخر أيام فيها مبيعات — ارفع مبيعات الفترة الناقصة عشان الحساب يبقى أدق.")

# shipments to noon: what is still on the way is deducted from the suggested quantity
ship_heads, ship_lines, ship_attrs = shipments.tracking_cached(accounts.current(), channels)
ship_heads = ship_heads.copy()
ship_heads.attrs.update(ship_attrs)
in_ship = shipments.open_remaining(ship_lines, ship_heads)
df["in_shipments"] = df["noon_sku"].map(in_ship).fillna(0)
df["send_qty"] = (df["send_qty"] - df["in_shipments"]).clip(lower=0)
df["days_of_cover"] = df["days_of_cover"].replace(np.inf, np.nan)
active = df[(df["saleable"] > 0) | (df["units_sold"] > 0) | (df["inbound"] > 0)]
send = df[df["status"] == "Send now"]
oos = df[df["status"] == "Out of stock"]
dead = df[df["status"] == "No sales"]
bad = df[df["unsellable"] > 0]
lost = df[df["lost_units"] >= 0.5]
rec_det, rec_sum, rec_info = calc.reconcile_cached(accounts.current(), channels)
REC_MIN = 2  # units
rec_flag = rec_sum[rec_sum["diff"].abs() >= REC_MIN] if len(rec_sum) else rec_sum

open_ = ui.card_buttons([
    ("active", "Active SKUs", f"{len(active):,}", "#2a6fdb"),
    ("value", "Stock value at noon", ui.money(df["stock_value"].sum()), "#1e9e5a"),
    ("send", "Send to noon now", f"{len(send):,}", "#f2a900"),
    ("oos", "Out of stock & selling", f"{len(oos):,}", "#d64545"),
    ("dead", "No sales (dead stock)", f"{len(dead):,}", "#9aa0a6"),
    ("bad", "Unsellable at noon", f"{int(bad['unsellable'].sum()):,}", "#8e44ad"),
    ("ship", "🚚 شحنات مفتوحة" + (f" · 🔴 {int((ship_heads['status'] == '🔴 متأخرة').sum())} متأخرة"
                                   if len(ship_heads) and (ship_heads["status"] == "🔴 متأخرة").any() else ""),
     f"{int(ship_heads['open'].sum()) if len(ship_heads) else 0:,}", "#2a6fdb"),
    ("lost", "💸 مبيعات ضايعة (نفاد)", ui.money(lost["lost_value"].sum()), "#c0392b"),
    ("recon", "⚖️ فروقات المخزون", f"{len(rec_flag):,}", "#6c5ce7"),
], key="inv", per_row=5)

num = lambda label, fmt="%.0f": st.column_config.NumberColumn(label, format=fmt)  # noqa: E731
cfg = {
    "partner_sku": st.column_config.TextColumn("SKU"),
    "title": st.column_config.TextColumn("المنتج", width="large"),
    "saleable": num("متاح للبيع في نون"),
    "inbound": num("في الطريق لنون"),
    "last_month_sales": num(f"مبيعات آخر شهر ({df.attrs.get('last_month', '')})"),
    "unsellable": num("غير قابل للبيع"),
    "unsellable_reasons": st.column_config.TextColumn("السبب"),
    "warehouses": num("عدد المخازن"),
    "units_sold": num(f"مباع ({(end - start).days + 1} يوم)"),
    "daily_rate": num("بيع/يوم", "%.2f"),
    "rate_7": num("بيع/يوم آخر 7", "%.2f"),
    "rate_long": num(f"بيع/يوم آخر {window}", "%.2f"),
    "oos_days": num("أيام نفاد"),
    "avg_price": num("متوسط السعر", "%.2f"),
    "lost_units": num("قطع ضايعة", "%.1f"),
    "lost_value": num("مبيعات ضايعة SAR"),
    "days_of_cover": num("أيام متبقية"),
    "forecast_qty": num(f"توقع {horizon} يوم"),
    "send_qty": num("الكمية المقترح تتبعت"),
    "in_shipments": num("في شحنات مفتوحة"),
    "cost": num("آخر سعر شراء", "%.2f"),
    "cost_basis": st.column_config.TextColumn("cost from"),
    "stock_value": num("قيمة المخزون"),
    "unsellable_value": num("قيمة غير القابل للبيع"),
    "send_value": num("قيمة الإرسالية"),
    "share": st.column_config.NumberColumn("% من القيمة", format="percent"),
    "last_purchase_date": st.column_config.TextColumn("آخر شراء"),
    "last_vendor": st.column_config.TextColumn("المورد"),
    "status": st.column_config.TextColumn("الحالة"),
}
month_cols = list(reversed(df.attrs.get("month_cols", [])))  # newest month first
for c in month_cols:
    mth = c.replace("sales_", "")
    # the month still running shows up to which day its sales are uploaded
    cfg[c] = num(f"مبيعات {mth} (لحد {end:%d %b})" if mth == f"{end:%Y-%m}" else f"مبيعات {mth}")
search = ("title", "partner_sku", "noon_sku", "brand", "last_vendor")

if open_ == "active":
    ui.report_table(active.sort_values("units_sold", ascending=False),
                    ["partner_sku", "title", "brand", "saleable", "inbound"] + month_cols + ["units_sold",
                     "oos_days", "rate_7", "rate_long", "daily_rate", "days_of_cover", "cost", "stock_value", "status"],
                    cfg, "noon_stock_active", "كل المنتجات النشطة في نون", search)
elif open_ == "value":
    t = active[active["stock_value"] > 0].sort_values("stock_value", ascending=False)
    t = t.assign(share=t["stock_value"] / t["stock_value"].sum())
    ui.report_table(t, ["partner_sku", "title", "saleable", "cost", "cost_basis", "stock_value", "share"]
                    + month_cols + ["daily_rate", "days_of_cover"],
                    cfg, "noon_stock_value", "💰 قيمة المخزون في نون (المتاح × آخر سعر شراء)", search)
elif open_ in ("send", "oos"):
    t = (send if open_ == "send" else oos).copy()
    t["send_value"] = t["send_qty"] * t["cost"]
    t = t.sort_values("send_qty", ascending=False)
    st.caption(f"إجمالي الكمية المقترحة: **{t['send_qty'].sum():,.0f} قطعة** · "
               f"قيمتها بآخر سعر شراء: **{t['send_value'].sum():,.0f} SAR**")
    title = "🟠 منتجات محتاجة تتبعت لنون دلوقتي" if open_ == "send" else "🔴 منتجات خلصانة في نون وعليها طلب"
    ui.report_table(t, ["partner_sku", "title", "brand", "saleable", "inbound"] + month_cols + ["oos_days",
                        "rate_7", "rate_long", "daily_rate", "days_of_cover", "in_shipments", "send_qty", "cost",
                        "send_value", "last_vendor"],
                    cfg, f"noon_stock_{open_}", title, search)
elif open_ == "dead":
    ui.report_table(dead.sort_values("stock_value", ascending=False),
                    ["partner_sku", "title", "brand", "saleable"] + month_cols + ["warehouses", "cost", "stock_value",
                     "last_purchase_date"],
                    cfg, "noon_dead_stock", f"⚪ مخزون راكد في نون — مالوش مبيعات من {start:%d %b} لـ {end:%d %b}", search)
elif open_ == "bad":
    ui.report_table(bad.sort_values("unsellable", ascending=False),
                    ["partner_sku", "title", "brand", "unsellable", "unsellable_reasons", "saleable"] + month_cols
                    + ["cost", "unsellable_value"],
                    cfg, "noon_unsellable", "🟣 مخزون غير قابل للبيع في نون (تالف / منتهي / تحت المراجعة / مرتجع)",
                    search)

elif open_ == "lost":
    t = lost.sort_values("lost_value", ascending=False)
    st.caption(f"الأيام اللي ملف المخزون بتاعها قال إن المتاح للبيع صفر ومفيش بيع في نفس اليوم، من {start:%d %b} "
               f"لـ {end:%d %b}. القطع الضايعة = أيام النفاد × سرعة البيع، والقيمة بمتوسط سعر البيع. "
               "الأيام اللي مفيهاش ملف مخزون مش بتتحسب نفاد. "
               f"الإجمالي: **{t['lost_units'].sum():,.0f} قطعة · {t['lost_value'].sum():,.0f} SAR**")
    ui.report_table(t, ["partner_sku", "title", "brand", "saleable", "inbound"] + month_cols
                    + ["oos_days", "daily_rate", "lost_units", "avg_price", "lost_value", "in_shipments", "send_qty", "status"],
                    cfg, "noon_lost_sales", "💸 مبيعات ضايعة بسبب نفاد المخزون", search)

elif open_ == "recon":
    if rec_sum.empty:
        st.info("المطابقة محتاجة ملفين مخزون على الأقل في أيام ورا بعض، ومبيعات الأيام اللي بينهم مرفوعة "
                "(يومي أو شهري). ارفع ملف المخزون والمبيعات اليومية كل يوم وهتظهر هنا."
                + (f" ({rec_info['skipped']} فترة اتشالت عشان مبيعاتها ناقصة أو الفرق بين الملفين أكتر من 7 أيام)"
                   if rec_info["skipped"] else ""))
    else:
        titles = df.set_index("noon_sku")["title"]
        r = rec_sum.assign(title=rec_sum["noon_sku"].map(titles)).sort_values("diff", key=lambda x: x.abs(),
                                                                              ascending=False)
        st.caption(f"من {rec_info['from']:%d %b} لـ {rec_info['to']:%d %b} · {rec_info['periods']} فترة"
                   + (f" · {rec_info['skipped']} فترة اتشالت (مبيعات ناقصة)" if rec_info["skipped"] else "")
                   + ". **المتوقع** = المخزون الكلي في نون أول الفترة + المستلم بالـ GRN − المباع. "
                   "**الفرق** = الفعلي − المتوقع. موجب = زيادة (غالبًا مرتجعات رجعت أو شحنة اتستلمت من غير GRN مرفوع). "
                   "سالب = نقص (تالف / مفقود / تسوية من نون). المخزون الكلي = متاح + في الطريق + غير قابل للبيع. "
                   f"الكارت بيعد المنتجات اللي فرقها {REC_MIN} قطعة أو أكتر.")
        only = st.toggle("اعرض المنتجات اللي فيها فرق بس", value=True, key="rec_only")
        if only:
            r = r[r["diff"].abs() >= REC_MIN]
        rcfg = {"partner_sku": st.column_config.TextColumn("SKU"),
                "title": st.column_config.TextColumn("المنتج", width="large"),
                "total_start": num("أول الفترة"), "received": num("مستلم GRN"), "sold": num("مباع"),
                "expected_end": num("المتوقع"), "total_end": num("الفعلي"), "diff": num("الفرق"),
                "plus": num("زيادات"), "minus": num("نقص"), "unsellable_start": num("غير قابل أول"),
                "unsellable_end": num("غير قابل آخر"), "periods": num("فترات")}
        ui.report_table(r, list(rcfg), rcfg, "noon_stock_reconciliation", "⚖️ مطابقة مخزون نون",
                        ("partner_sku", "title", "noon_sku"))
        if len(rec_det):
            with st.expander("تفاصيل يوم بيوم لمنتج"):
                pick = st.selectbox("المنتج", r["noon_sku"],
                                    format_func=lambda k: f"{titles.get(k) or ''} · {k}") if len(r) else None
                if pick:
                    dd = rec_det[rec_det["noon_sku"] == pick].sort_values("d0")
                    dd = dd.assign(d0=dd["d0"].dt.strftime("%d %b"), d1=dd["d1"].dt.strftime("%d %b"))
                    st.dataframe(dd[["d0", "d1", "total_0", "received", "sold", "expected", "total_1", "diff",
                                     "saleable_1", "unsellable_1"]], hide_index=True, width="stretch",
                                 column_config={"d0": "من", "d1": "لـ", "total_0": num("أول"),
                                                "received": num("GRN"), "sold": num("مباع"),
                                                "expected": num("متوقع"), "total_1": num("فعلي"),
                                                "diff": num("فرق"), "saleable_1": num("متاح"),
                                                "unsellable_1": num("غير قابل")})

elif open_ == "ship":
    if ship_heads.empty:
        st.info("لسه مفيش شحنات مسجلة — ارفع ملفات الشحنات من **📥 رفع ملف مخزون نون / ملفات الشحنات** فوق.")
    else:
        latest = ship_heads.attrs.get("latest_stock_day")
        st.markdown(f"#### 🚚 الشحنات لنون · آخر ملف مخزون: **{latest or '—'}** · "
                    f"متأخرة بعد **{shipments.late_days()} يوم**")
        st.caption("لو الشحنة ليها **GRN** مرفوع: المستلم هو رقم نون الفعلي والشحنة بتتقفل (العجز مش هيوصل بعدين). "
                   "من غير GRN: الاستلام بيتحسب من ملفات المخزون (الزيادة في المتاح للبيع + المباع) "
                   "وبيتوزع على شحنات المنتج من الأقدم للأحدث.")
        show_all = st.toggle("اعرض الشحنات المكتملة والمقفولة كمان", value=False, key="ship_all")
        h = ship_heads if show_all else ship_heads[ship_heads["open"]]
        ship_cfg = {"asn": st.column_config.TextColumn("رقم الشحنة"), "ship_date": "تاريخ الشحن",
                    "days": num("أيام"), "skus": num("منتجات"), "done_skus": num("منتجات وصلت"),
                    "sent": num("مبعوت"), "received": num("مستلم"), "remaining": num("باقي"),
                    "pct": st.column_config.ProgressColumn("نسبة الاستلام", format="percent", min_value=0,
                                                           max_value=1),
                    "status": "الحالة", "delivery_date": "تاريخ التسليم", "warehouse": "المخزن",
                    "created_by": "رفعها"}
        for c in ("delivery_date", "warehouse"):
            if c not in h:
                h = h.assign(**{c: None})
        st.dataframe(h[list(ship_cfg)], hide_index=True, width="stretch", column_config=ship_cfg,
                     height=min(420, 40 + 35 * max(len(h), 1)))
        if len(h):
            key = st.selectbox("افتح شحنة", h["shipment_key"],
                               format_func=lambda k: f"{h.set_index('shipment_key').loc[k, 'asn']} · "
                                                     f"{h.set_index('shipment_key').loc[k, 'status']}")
            ln = ship_lines[ship_lines["shipment_key"] == key].copy()
            # name: noon stock file first, then the matched Odoo product, then the sales files
            titles = stock.drop_duplicates("noon_sku").set_index("noon_sku")["title"]
            ln["title"] = ln["noon_sku"].map(titles)
            if len(products):
                mp = calc.match_products(ln["partner_sku"], products, calc._sku_map(calc.data_version()))
                odoo_names = mp.merge(products[["odoo_id", "name"]], on="odoo_id", how="left") \
                    .drop_duplicates("partner_sku").set_index("partner_sku")["name"]
                ln["title"] = ln["title"].fillna(ln["partner_sku"].map(odoo_names))
            if len(items):
                sale_names = items.drop_duplicates("partner_sku").set_index("partner_sku")["product_name"]
                ln["title"] = ln["title"].fillna(ln["partner_sku"].map(sale_names))
            ln = ln.sort_values(["line_status", "remaining"], ascending=[False, False])
            line_cfg = {"partner_sku": "SKU", "title": st.column_config.TextColumn("المنتج", width="large"),
                        "qty": num("مبعوت"), "received": num("مستلم"), "remaining": num("باقي"),
                        "diff": num("فرق GRN"), "grn_date": "تاريخ GRN",
                        "inbound_now": num("في الطريق حاليًا"), "line_status": "الحالة"}
            ui.report_table(ln, list(line_cfg), line_cfg, f"shipment_{key.split(':')[-1]}",
                            f"منتجات الشحنة {key.split(':')[-1]}", ("partner_sku", "title", "noon_sku"))
            if auth.can("shipments"):
                c1, c2 = st.columns(2)
                closed = int(ship_heads.set_index("shipment_key").loc[key, "closed"] or 0)
                if c1.button("✔️ اقفل الشحنة يدوي" if not closed else "↩️ افتح الشحنة تاني", key="ship_close"):
                    shipments.set_closed(key, not closed)
                    st.rerun()
                if auth.can("delete") and c2.button("🗑️ امسح الشحنة", key="ship_del"):
                    shipments.delete_shipment(key)
                    st.rerun()

st.divider()
st.plotly_chart(px.bar(active["status"].value_counts().reset_index(), x="status", y="count",
                       color="status", text_auto=True, title="SKUs by stock status",
                       color_discrete_map={"OK": "#1e9e5a", "Send now": "#f2a900", "Out of stock": "#d64545",
                                           "Overstock": "#8e44ad", "No sales": "#9aa0a6"})
                .update_layout(height=280, showlegend=False), width="stretch")
st.caption("سرعة البيع = المبيعات الشهرية + ملخص المبيعات اليومية (من غير الملغي والمرتجع)، "
           "مقسومة على الأيام اللي الصنف كان متاح فيها. "
           "الكميات من ملف مخزون نون بس — كميات Odoo مش مستخدمة. "
           "Odoo بيدّي آخر سعر شراء بس (لقيمة المخزون) وآخر مورد. "
           "‘في الطريق لنون’ = in_transit + inbound، وبيتخصم من الكمية المقترحة.")
