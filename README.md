# 🟡 Noon Dashboard — Ra7eek

داشبورد أونلاين لمبيعات نون: الأرباح والخسائر (P&L)، وحصة Express و Market و Supermall، وأفضل وأضعف البراندات، والمخزون والتوقعات من Odoo، ومراجعة أسعار البيع.

## الصفحات

| الصفحة | محتواها |
|---|---|
| **Noon Dashboard** | المؤشرات الرئيسية، وقائمة P&L لكل قناة، وحصة القنوات، والمبيعات اليومية، وأفضل وأضعف البراندات، وأداء كل SKU، وتصدير Excel |
| **Inventory** | المخزون من Odoo، ومعدل البيع اليومي، والأيام اللي المخزون يكفيها، وتوقع الكمية، والكمية المقترح طلبها، والمخزون الراكد |
| **Pricing** | سعر التعادل والسعر المطلوب لهامش ربح مستهدف لكل SKU، محسوبين من رسوم نون الفعلية وتكلفة Odoo، ومعاهم حاسبة سريعة |
| **Upload & Odoo** | رفع ملفات نون وحفظها، والمزامنة مع Odoo، وربط الـ SKUs اللي ماتطابقتش، والملفات المحفوظة |

## المستخدمين والصلاحيات
- الدخول باسم مستخدم وباسورد. أول دخول: `admin` + قيمة `APP_PASSWORD`.
- الأدمن يضيف المستخدمين من صفحة **👥 المستخدمين** (زرار في صفحة الحسابات): Admin، Manager، Pricing، Warehouse، Viewer، ولكل مستخدم الحسابات المسموحة.

## الشحنات
- من **Inventory → 📥 رفع ملف مخزون نون / ملفات الشحنات**: ارفع ملفات `A…PN_products.csv` (كل ملف شحنة) واختار تاريخ الشحن.
- ارفع **GRN** من نون (`GRN_A…PN.xlsx`) لكل شحنة: المستلم بيبقى رقم نون الفعلي (كاملة / عجز / زيادة) والشحنة بتتقفل.
  من غير GRN الاستلام بيتحسب من ملفات المخزون اللي بعد الشحن.

## المتابعة اليومية للمخزون
- كل يوم: ارفع **ملف المخزون** و**المبيعات اليومية** (sales_export) من **Inventory → 📥 رفع الملفات اليومية**.
  المبيعات اليومية بيتحفظ منها ملخص صغير بس (الصنف · اليوم · القناة · الحالة · السعر) لمدة 200 يوم.
- سرعة البيع = وزن آخر 7 أيام (افتراضي 60%) + الباقي من فترة التاريخ، والأيام اللي الصنف كان خلصان فيها مش بتتحسب.
- **💸 مبيعات ضايعة**: أيام النفاد × سرعة البيع × متوسط السعر.
- **⚖️ فروقات المخزون**: المتوقع (المخزون الكلي أول الفترة + GRN − المباع) مقابل الفعلي في ملف المخزون اللي بعده.

## طريقة الحساب

- **المبيعات** = الـ Net Proceeds من Transaction View. لو الأوردر اتسلّم ولسه نون ماسوّاهوش، بنستخدم offer_price وبنقدّر الرسوم (وبيتعلّم عليه "estimated").
- **الرسوم** = Referral + Fulfilment & Logistics + Shipping + Other + Subsidies. الرسوم اللي على مستوى الأوردر (شحن FBP) بتتوزع على المنتجات حسب سعر كل منتج.
- **الربح** = المبيعات − ضريبة المبيعات (حسب الضريبة المسجلة للمنتج في Odoo) + الرسوم بدون ضريبة (لأن ضريبة الرسوم بتترجع) − (تكلفة Odoo × عدد القطع في الباكدج).
- **الهامش** = الربح ÷ المبيعات بدون ضريبة.
- **مطابقة الـ SKU**: الـ partner_sku بيتطابق مع الباركود أو الـ Internal Reference أو حقل نون المخصص في Odoo. الـ SKUs اللي آخرها X2 أو X3 بتتحسب باكدج. والـ SKUs اللي باظت في Excel (زي 6.28108E+12) بنصلّحها تلقائي من Transaction View.

---

## خطوات النشر (مرة واحدة بس)

### 1) قاعدة البيانات — Supabase (مجاني)
1. ادخل [supabase.com](https://supabase.com) واعمل **New project** (اختار منطقة قريبة، زي Frankfurt).
2. احفظ الـ **Database password**.
3. ادخل **Project Settings → Database → Connection string**، واختار **Session pooler** وانسخ الـ URI.
4. حط الباسورد مكان `[YOUR-PASSWORD]`. ده هيبقى `DATABASE_URL`.

> الجداول بتتعمل تلقائي أول ما التطبيق يشتغل.

### 2) مفتاح Odoo API (Odoo.sh 18)
1. في Odoo: صورتك → **My Profile / Preferences → Account Security → New API Key**، وانسخ المفتاح.
2. اسم الـ **Database**: من Odoo.sh → فرع **Production** (أو افتح `https://YOUR-DOMAIN/web/database/selector`).
3. المستخدم لازم يكون عنده صلاحية قراءة على المخزون والمنتجات والمحاسبة.
4. **اختياري:**
   - لو عندك حقل مخصص فيه SKU نون (زي `x_studio_noon_internal_reference`)، حط اسمه في `ODOO_NOON_REF_FIELD`.
   - لو عايز مخزن واحد بس، حط الـ ID بتاعه في `ODOO_WAREHOUSE_ID`.

### 3) النشر — Streamlit Community Cloud (مجاني)
1. ادخل [share.streamlit.io](https://share.streamlit.io) بحساب GitHub.
2. اختار **Create app**، وبعدين الـ repo `noon-dashboard`، والفرع `main`، والملف `app.py`.
3. افتح **Advanced settings → Secrets**، والصق ده بعد ما تحط قيمك:

```toml
APP_PASSWORD = "باسورد-الدخول-للداشبورد"
DATABASE_URL = "postgresql://postgres.xxxx:PASSWORD@aws-0-eu-central-1.pooler.supabase.com:5432/postgres"
ODOO_URL = "https://your-company.odoo.com"
ODOO_DB = "your-company-main-1234567"
ODOO_USER = "you@company.com"
ODOO_API_KEY = "المفتاح"
```

4. دوس **Deploy**، وهتاخد رابط زي `https://ra7eek-noon.streamlit.app`.

### 4) أول استخدام
1. افتح **Upload & Odoo → Odoo sync**، ودوس **Test connection** وبعدين **Sync**.
2. افتح **Upload noon files** وارفع Sales و Transaction View لكل شهر.
3. افتح **SKU mapping** واربط أي SKU لسه مالقاش تكلفة.

> ⚠️ نزّل ملفات نون وارفعها **من غير ما تفتحها وتعمل Save في Excel**، لأن Excel بيبوّظ الباركودات الطويلة.

> ℹ️ التطبيق المجاني بينام لو محدش فتحه كام يوم. أول فتحة بعدها بتاخد حوالي 30 ثانية، والداتا بتفضل محفوظة في Supabase.

## تشغيله على جهازك
```bash
pip install -r requirements.txt
streamlit run app.py      # من غير DATABASE_URL هيستخدم ملف SQLite محلي
```
