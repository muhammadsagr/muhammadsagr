# PC Mapping Inspector

توثيق وتحليل ملفات XML المصدّرة من Informatica PowerCenter، داخل الشبكة الداخلية ودون إنترنت.

**الحالة:** اكتملت المرحلتان 1 و2 من 8: نواة التحليل، ثم الحسابات والصلاحيات والمشاريع.
رفع الملفات من الواجهة يأتي في المرحلة 3.

## التشغيل للتطوير

يتطلب Python 3.12 وPostgreSQL 16، أو Docker لتشغيل قاعدة البيانات.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp .env.example .env
```

املأ في `.env` قيمتي `SECRET_KEY` و`POSTGRES_PASSWORD`، واجعل `HTTPS_ONLY=false` و`DEBUG=true`
للتطوير المحلي فقط. ثم:

```bash
docker compose up -d db
set -a; . ./.env; set +a
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py runserver
```

الاختبارات تنشئ قاعدة مؤقتة على الخادم نفسه، فيحتاج مستخدم قاعدة البيانات صلاحية CREATEDB:

```bash
.venv/bin/python -m pytest
```

## الصلاحيات

| الدور | النطاق | ما يستطيعه |
|---|---|---|
| Admin | عام (`is_superuser`) | المستخدمون والمشاريع والأعضاء، وكل المشاريع |
| Editor | لكل مشروع | الرفع والتحليل والقواعد |
| Viewer | لكل مشروع | العرض والتصدير |

- كل صفحة تتطلب الدخول افتراضياً عبر `LoginRequiredMiddleware`.
- كل View يخص مشروعاً يرث `ProjectAccessMixin` من `projects/access.py`، ومساره يحمل `project_id`.
- غير العضو يحصل على 404، والعضو ذو الدور الأدنى على 403.
- `tests/web/test_access.py` يمر على كل المسارات المسجلة، فيشمل أي صفحة تُضاف لاحقاً.

لاستبدال المصادقة غيّر `AUTHENTICATION_BACKENDS`. تبقى الأدوار في التطبيق كما هي.

## فحص ملف من سطر الأوامر

```bash
.venv/bin/python -m core tests/fixtures/customers.xml
```

لمشاركة شكل ملف حقيقي دون أسماء الجداول أو التعبيرات أو SQL:

```bash
.venv/bin/python -m core export.xml --structure
```

يطبع هذا الأمر أسماء العناصر والسمات وأعدادها، وقيم أنواع التحويلات والمنافذ فقط. راجع الناتج قبل مشاركته.

## النواة

| الملف | المسؤولية |
|---|---|
| `core/parser.py` | قراءة آمنة ومتدفقة، ومطابقة الأعداد مع XML |
| `core/model.py` | محتوى الملف كما هو |
| `core/expressions.py` | مراجع المنافذ والمعاملات والاستدعاءات داخل التعبير |
| `core/lineage.py` | توسيع الـ Mapplets وحل الـ Shortcuts وبناء الرسم والتتبع |
| `core/diagnostics.py` | رموز التحذيرات ورسائلها |

## حالات حقل الهدف

| الحالة | المعنى |
|---|---|
| `complete` | كل مصادر القيمة معروفة |
| `approximate` | المصادر معروفة، لكن الطريق يمر بـ SQL مخصص أو منطق غير ظاهر |
| `partial` | مصدر واحد على الأقل مفقود أو غير موصول |
| `unconnected` | لا موصل إلى الحقل |

كل حالة غير `complete` يصحبها تحذير. و`origins` هي ما يدخل في القيمة، و`controls` ما يحدد
الصفوف أو السجل المختار، مثل شروط Filter ومفاتيح Lookup.

## حدود معروفة

- لا يُحلَّل نص SQL، فالحقول التي تمر به `approximate`.
- شرط IIF يُعد من مصادر القيمة، لا من `controls`.
- الثابت الظاهر مع منافذ أخرى في التعبير نفسه لا يُسجل مصدراً مستقلاً.
- المنفذ الثابت لا يرث شرط Filter يسبقه، لأنه لا يتصل به بحافة.
- Normalizer وJava وCustom وما شابهها تربط كل المدخلات بكل المخرجات.
