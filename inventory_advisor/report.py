"""عرض الجداول والتقرير المطبوع (HTML من اليمين إلى اليسار)."""
from __future__ import annotations

import math
from html import escape

import pandas as pd

from engine import OK, URGENT, Result

STATUS_CLASS = {"عاجل": "urgent", "اطلب الآن": "order", "كافٍ": "ok"}

TABLE_CSS = """
.adv { direction: rtl; width: 100%; border-collapse: collapse; font-size: 14px; }
.adv th, .adv td { text-align: right; padding: 8px 10px; border: 0; border-bottom: 1px solid rgba(128,128,128,.25); }
.adv th { font-weight: 600; opacity: .75; white-space: nowrap; }
.adv td.num { font-variant-numeric: tabular-nums; white-space: nowrap; }
.adv .tag { padding: 2px 10px; border-radius: 10px; font-size: 12.5px; font-weight: 600; white-space: nowrap; }
.adv .urgent { background: #fbe0e0; color: #8f1d1d; }
.adv .order { background: #fdeccb; color: #6e4700; }
.adv .ok { background: #d8f3e7; color: #0d5a3d; }
"""


def money(v: float) -> str:
    return f"{v:,.0f} ريال"


def day(v) -> str:
    return "—" if pd.isna(v) else f"{pd.Timestamp(v):%Y/%m/%d}"


def cover_text(v) -> str:
    return "أكثر من 6 أشهر" if pd.isna(v) else f"{int(v)} يوم"


def uplift_text(v: float) -> str:
    return "لا توجد مبيعات" if math.isinf(v) else f"×{v:.1f}"


def table(headers: list[str], rows: list[list], numeric: set[int] = frozenset()) -> str:
    """جدول HTML. كل القيم تُهرَّب لأنها قد تأتي من ملف العميل."""
    head = "".join(f"<th>{escape(h)}</th>" for h in headers)
    body = ""
    for row in rows:
        cells = ""
        for i, v in enumerate(row):
            text = escape(str(v))
            if v in STATUS_CLASS:
                text = f'<span class="tag {STATUS_CLASS[v]}">{text}</span>'
            cells += f'<td class="num">{text}</td>' if i in numeric else f"<td>{text}</td>"
        body += f"<tr>{cells}</tr>"
    return f'<table class="adv"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def orders_table(orders: pd.DataFrame) -> str:
    return table(
        ["القرار", "الصنف", "المورد", "المخزون يكفي", "التوريد", "اطلب (وحدة)", "قيمة الطلب", "مبيعات مهددة", "ملاحظة"],
        [[r.status, r.name, r.supplier, cover_text(r.cover), f"{r.lead_time} يوم",
          f"{r.order_qty:,}" if r.order_qty else "—", money(r.order_value) if r.order_qty else "—",
          money(r.lost_sales) if r.lost_sales >= 1 else "—", r.note] for r in orders.itertuples(index=False)],
        {3, 4, 5, 6, 7},
    )


def clearance_table(clear: pd.DataFrame) -> str:
    return table(
        ["الصنف", "التشغيلة", "تنتهي في", "باقٍ للبيع", "فائض متوقع", "قيمته بالتكلفة", "سرعة البيع المطلوبة",
         "أقصى خصم دون خسارة", "الإجراء المقترح"],
        [[r.name, r.batch, day(r.expiry), f"{r.sell_days} يوم", f"{r.excess:,.0f}", money(r.value),
          uplift_text(r.uplift), f"{math.floor(r.max_discount * 100)}%", r.action] for r in clear.itertuples(index=False)],
        {2, 3, 4, 5, 6, 7},
    )


def totals(res: Result) -> dict[str, float]:
    return {
        "lost": res.items["lost_sales"].sum(),
        "waste": res.clearance["value"].sum(),
        "expired": res.expired["value"].sum(),
        "buy": res.items["order_value"].sum(),
        "urgent": int((res.items["status"] == URGENT).sum()),
        "orders": int((res.items["status"] != OK).sum()),
    }


def html_report(res: Result, company: str, sample: bool, top: int = 6) -> str:
    """تقرير من صفحة A4 واحدة: يُفتح في المتصفح ويُطبع أو يُحفظ PDF."""
    t = totals(res)
    orders, clear = res.orders, res.clearance

    def more(df):
        rest = len(df) - top
        return f'<p class="more">وغيرها ({rest}) في ملف Excel المرفق.</p>' if rest > 0 else ""

    order_rows = [[r.status, r.name, cover_text(r.cover), f"{r.lead_time} يوم",
                   f"{r.order_qty:,}" if r.order_qty else "—", money(r.lost_sales) if r.lost_sales >= 1 else "—"]
                  for r in orders.head(top).itertuples(index=False)]
    clear_rows = [[r.name, day(r.expiry), f"{r.excess:,.0f}", money(r.value), r.action]
                  for r in clear.head(top).itertuples(index=False)]
    buy = table(["القرار", "الصنف", "المخزون يكفي", "التوريد", "الكمية", "مبيعات مهددة"], order_rows, {2, 3, 4, 5}) \
        + more(orders) if order_rows else "<p>لا توجد أصناف تحتاج إلى طلب اليوم.</p>"
    sell = table(["الصنف", "تنتهي في", "الفائض", "القيمة", "الإجراء المقترح"], clear_rows, {1, 2, 3}) \
        + more(clear) if clear_rows else "<p>لا توجد دفعات معرضة للتلف.</p>"
    expired = f"<p><b>بضاعة منتهية فعلًا في المستودع:</b> {money(t['expired'])}، ويجب عزلها.</p>" if t["expired"] else ""
    season = ""
    if res.season:
        season = f"<p><b>موسم رمضان:</b> يبدأ تخزين المتاجر نحو {day(res.season[0])}، والكميات تراعي ذلك.</p>"
    badge = '<div class="sample">بيانات تجريبية غير حقيقية</div>' if sample else ""

    return f"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"><title>تقرير المخزون - {escape(company)}</title>
<style>
@page {{ size: A4; margin: 12mm; }}
body {{ font-family: "Segoe UI", Tahoma, "Noto Sans Arabic", sans-serif; color: #1c2430; max-width: 186mm; margin: 0 auto; padding: 12px; }}
h1 {{ font-size: 21px; margin: 0; }} h2 {{ font-size: 15px; margin: 16px 0 4px; }}
p {{ font-size: 12.5px; margin: 6px 0; line-height: 1.6; }}
.sub, .more, footer {{ color: #5a6574; font-size: 11.5px; }}
.kpis {{ display: flex; gap: 10px; margin: 12px 0; }}
.kpis div {{ flex: 1; border: 1px solid #d5dbe3; border-radius: 8px; padding: 9px 12px; font-size: 12px; }}
.kpis b {{ display: block; font-size: 19px; }}
.sample {{ background: #fdeccb; color: #6e4700; padding: 4px 10px; border-radius: 6px; font-size: 12px; margin-bottom: 8px; }}
footer {{ border-top: 1px solid #d5dbe3; margin-top: 14px; padding-top: 6px; line-height: 1.6; }}
{TABLE_CSS}
.adv {{ font-size: 12px; }} .adv th, .adv td {{ padding: 4px 6px; }} .adv .tag {{ font-size: 11px; }}
@media print {{ * {{ print-color-adjust: exact; -webkit-print-color-adjust: exact; }} body {{ padding: 0; }} }}
</style></head><body>
{badge}
<h1>ماذا نشتري وماذا نصرّف؟</h1>
<div class="sub">{escape(company)} · حسب جرد {day(res.as_of)} · {len(res.items)} صنفًا</div>
<div class="kpis">
<div>مبيعات مهددة قبل وصول التوريد<b>{money(t['lost'])}</b></div>
<div>بضاعة معرضة للتلف (بالتكلفة)<b>{money(t['waste'])}</b></div>
<div>مشتريات مقترحة<b>{money(t['buy'])}</b></div>
</div>
<h2>اشترِ (عدد الأصناف: {t['orders']}، العاجل منها: {t['urgent']})</h2>{buy}
<h2>صرّف قبل انتهاء الصلاحية (عدد الدفعات: {len(clear)})</h2>{sell}
{expired}{season}
<footer>الأرقام تقديرات مبنية على متوسط مبيعات آخر {res.settings.baseline_days} يومًا، وليست ضمانًا.
المبيعات المهددة بسعر البيع، والبضاعة المعرضة للتلف بالتكلفة، ولا يُجمع الرقمان.</footer>
</body></html>"""
