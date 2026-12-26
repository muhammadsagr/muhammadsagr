"""مساعد المخزون والمشتريات لموزعي الأغذية (نموذج أولي).

التشغيل: اضغط زر Run ▶ في VS Code، أو من الطرفية:
    python inventory_advisor/app.py
"""
import importlib.util
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REQUIRED = ["streamlit", "pandas", "numpy", "plotly", "openpyxl", "hijridate"]
if any(importlib.util.find_spec(m) is None for m in REQUIRED):
    print("جاري تثبيت المكتبات المطلوبة...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", str(HERE.parent / "requirements.txt")])

import streamlit as st

# عند التشغيل بـ python مباشرة: أعد التشغيل عبر Streamlit ليفتح في المتصفح
if not st.runtime.exists():
    credentials = Path.home() / ".streamlit" / "credentials.toml"
    if not credentials.exists():
        credentials.parent.mkdir(exist_ok=True)
        credentials.write_text('[general]\nemail = ""\n', encoding="utf-8")
    sys.exit(subprocess.call([sys.executable, "-m", "streamlit", "run", __file__,
                              "--browser.gatherUsageStats", "false"]))

import io

import plotly.graph_objects as go

import excel_io
import report
import sample_data
from engine import SAFETY_Z, Settings, analyze

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

st.set_page_config(page_title="مساعد المخزون والمشتريات", page_icon="📦", layout="wide")
st.markdown(
    f"""<style>
    .stApp, .stMarkdown, .stSidebar, [data-testid="stMetric"] {{ direction: rtl; text-align: right; }}
    [data-testid="stMetric"] {{ background: rgba(42,120,214,0.07); border-radius: 10px; padding: 12px 16px; }}
    [data-testid="stHeading"], [data-testid="stHeading"] > div {{ width: 100%; }}
    .scroll {{ overflow-x: auto; }}
    {report.TABLE_CSS}
    </style>""",
    unsafe_allow_html=True,
)


@st.cache_data
def sample_file() -> bytes:
    return excel_io.data_to_excel(sample_data.generate())


@st.cache_data(show_spinner="جاري قراءة الملف...", max_entries=5)
def load(content: bytes):
    return excel_io.load_workbook(io.BytesIO(content))


def show(html: str):
    st.markdown(f'<div class="scroll">{html}</div>', unsafe_allow_html=True)


# ---------------------------------------------------------------- المدخلات
st.sidebar.header("📁 بياناتك")
upload = st.sidebar.file_uploader("ارفع ملف Excel", type=["xlsx"])
st.sidebar.download_button("⬇️ تحميل القالب (ببيانات تجريبية)", sample_file(), "قالب_المخزون.xlsx", XLSX,
                           on_click="ignore")
is_sample = upload is None

st.title("📦 ماذا أشتري اليوم، وماذا أصرّف؟")
try:
    data, notes = load(sample_file() if is_sample else upload.getvalue())
except excel_io.DataError as err:
    st.error(str(err))
    st.info("حمّل القالب من القائمة الجانبية وانسخ بياناتك إليه بنفس العناوين.")
    st.stop()

company = st.sidebar.text_input("اسم الشركة (يظهر في التقرير)", "شركة تجريبية" if is_sample else "")
last_sale = data["sales"]["date"].max()
as_of = st.sidebar.date_input("تاريخ جرد المخزون", last_sale.date(), min_value=data["sales"]["date"].min().date(),
                              help="التاريخ الذي تمثله كميات ورقة «المخزون».")

st.sidebar.header("⚙️ سياسة الشراء")
settings = Settings(
    coverage_days=st.sidebar.slider("كم يومًا يغطي كل طلب؟", 7, 90, 30),
    service_level=st.sidebar.select_slider("مستوى الأمان ضد النفاد", list(SAFETY_Z), "95%"),
    baseline_days=st.sidebar.slider("أيام حساب متوسط البيع", 14, 120, 56),
    use_ramadan=st.sidebar.toggle("مراعاة موسم رمضان", True),
)
res = analyze(data, as_of, settings)
t = report.totals(res)

# ---------------------------------------------------------------- الملخص
if is_sample:
    st.caption("🧪 بيانات تجريبية لموزع أغذية افتراضي. ارفع ملفك من القائمة الجانبية.")
gap_days = (res.as_of - last_sale).days
if gap_days > 3:
    st.warning(f"آخر عملية بيع في الملف قبل تاريخ الجرد بـ {gap_days} يومًا. الأيام الناقصة تُحسب مبيعاتها صفرًا "
               "فيقل الطلب المتوقع عن الحقيقة.")
if notes:
    with st.expander(f"⚠️ تنبيهات على جودة البيانات ({len(notes)})", expanded=not is_sample):
        for n in notes:
            st.text("• " + n)

k1, k2, k3, k4 = st.columns(4)
k1.metric("أصناف عاجلة", t["urgent"], help="ستنفد قبل أن يصل أي توريد جديد.")
k2.metric("مبيعات مهددة", report.money(t["lost"]), help="بسعر البيع، خلال مدة التوريد فقط.")
k3.metric("بضاعة معرضة للتلف", report.money(t["waste"]), help="بالتكلفة: كميات لن تُباع قبل انتهاء صلاحيتها.")
k4.metric("مشتريات مقترحة", report.money(t["buy"]))
if res.season:
    st.info(f"🌙 المتاجر تبدأ التخزين لرمضان نحو {report.day(res.season[0])}. الكميات المقترحة تراعي ذلك.")

tab_buy, tab_clear, tab_item, tab_report = st.tabs(["🛒 ماذا أشتري", "🏷️ ماذا أصرّف", "🔍 تفاصيل صنف", "📄 التقرير"])

with tab_buy:
    if res.orders.empty:
        st.success("لا توجد أصناف تحتاج إلى طلب اليوم.")
    else:
        show(report.orders_table(res.orders))

with tab_clear:
    if res.clearance.empty:
        st.success("لا توجد دفعات معرضة للتلف.")
    else:
        show(report.clearance_table(res.clearance))
        st.caption("«سرعة البيع المطلوبة»: كم ضعفًا يجب أن تبيع من الدفعة مقارنةً بالمتوقع حتى تنفد في وقتها.")
    if not res.expired.empty:
        st.error(f"بضاعة منتهية فعلًا يجب عزلها، بقيمة {report.money(t['expired'])}")
        show(report.table(["الصنف", "التشغيلة", "انتهت في", "الكمية", "القيمة"],
                          [[r.name, r.batch, report.day(r.expiry), f"{r.qty:,.0f}", report.money(r.value)]
                           for r in res.expired.itertuples(index=False)], {2, 3, 4}))

with tab_item:
    names = dict(zip(res.items["code"], res.items["name"]))
    code = st.selectbox("اختر الصنف", list(names), format_func=lambda c: f"{names[c]} ({c})")
    row = res.items.set_index("code").loc[code]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("المخزون الحالي", f"{row['on_hand']:,.0f}")
    c2.metric("متوسط البيع اليومي", f"{row['daily']:,.1f}")
    c3.metric("المخزون يكفي", report.cover_text(row["cover"]))
    c4.metric("أثر رمضان على البيع", f"×{row['ramadan_factor']:.1f}")

    curve = res.curves[code].head(120)
    fig = go.Figure(go.Scatter(x=curve["date"], y=curve["stock"], fill="tozeroy", line=dict(color="#2a78d6"),
                               hovertemplate="%{x|%Y/%m/%d}<br>%{y:,.0f} وحدة<extra></extra>"))
    arrival = res.as_of + (row["lead_time"] + 1) * (curve["date"][1] - curve["date"][0])
    fig.add_vline(x=arrival, line_dash="dash", line_color="#d95757")
    fig.add_annotation(x=arrival, y=1.08, yref="paper", showarrow=False, text="وصول طلب يُرسل اليوم")
    fig.update_layout(title="المخزون المتوقع إن لم تطلب شيئًا", margin=dict(l=10, r=10, t=70, b=10),
                      yaxis_title="وحدة", showlegend=False)
    st.plotly_chart(fig, width="stretch")

with tab_report:
    st.write("صفحة واحدة تتركها مع صاحب القرار. افتح الملف ثم اطبعه أو احفظه PDF من المتصفح.")
    html = report.html_report(res, company or "تقرير المخزون", is_sample)
    export = excel_io.to_excel({
        "أمر الشراء المقترح": res.orders[["supplier", "code", "name", "status", "order_qty", "order_value", "note"]]
        .sort_values("supplier").rename(columns={
            "supplier": "المورد", "code": "كود الصنف", "name": "اسم الصنف", "status": "القرار",
            "order_qty": "الكمية", "order_value": "القيمة (ريال)", "note": "ملاحظة"}),
        "التصريف": res.clearance[["code", "name", "batch", "expiry", "sell_days", "excess", "value", "action"]]
        .round({"excess": 0, "value": 2}).rename(columns={
            "code": "كود الصنف", "name": "اسم الصنف", "batch": "رقم التشغيلة", "expiry": "تاريخ الصلاحية",
            "sell_days": "أيام متبقية للبيع", "excess": "الفائض المتوقع", "value": "القيمة (ريال)",
            "action": "الإجراء المقترح"}),
    })
    b1, b2 = st.columns(2)
    b1.download_button("⬇️ التقرير (صفحة للطباعة)", html, "تقرير_المخزون.html", "text/html", on_click="ignore")
    b2.download_button("⬇️ أمر الشراء والتصريف (Excel)", export, "قرارات_المخزون.xlsx", XLSX, on_click="ignore")
    if hasattr(st, "iframe"):
        st.iframe(html, height=900)
    else:  # إصدارات Streamlit الأقدم
        st.components.v1.html(html, height=900, scrolling=True)
