import io
from datetime import date

import numpy as np
import pandas as pd
import pytest

import excel_io
import report
import sample_data
from engine import OK, ORDER, URGENT, Batch, Settings, analyze, ramadan_season, simulate

AS_OF = pd.Timestamp("2026-06-30")  # بعيد عن رمضان


def make(stock, rate=10, lead=10, orders=(), sales=None, **item):
    base = dict(code="A", name="صنف", category="ف", supplier="م", lead_time=lead, cost=2.0, price=3.0,
                moq=1, pack=1, shelf_life=np.nan, min_life=0)
    if sales is None:
        sales = pd.DataFrame({"date": pd.date_range(end=AS_OF, periods=60), "code": "A", "qty": float(rate)})
    return {
        "items": pd.DataFrame([base | item]),
        "stock": pd.DataFrame([("A", f"B{i}", float(q), AS_OF + pd.Timedelta(days=d) if d is not None else pd.NaT)
                               for i, (q, d) in enumerate(stock)], columns=["code", "batch", "qty", "expiry"]),
        "sales": sales,
        "orders": pd.DataFrame([("A", float(q), AS_OF + pd.Timedelta(days=d)) for q, d in orders],
                               columns=["code", "qty", "arrival"]),
    }


def run(data, **settings):
    res = analyze(data, AS_OF, Settings(**settings))
    return res, res.items.iloc[0]


def test_fefo_uses_earliest_expiry_first():
    sim = simulate([Batch(50, 100), Batch(50, 5)], np.full(10, 10.0))
    assert sim.sold == {0: 50, 1: 50} and not sim.waste and sim.cover_days is None


def test_urgent_item_quantities_by_hand():
    # 40 وحدة تكفي 4 أيام والتوريد 10: تضيع 6 أيام × 10، ونطلب 30 يومًا × 10
    _, row = run(make([(40, None)]))
    assert (row.status, row.cover, row.order_qty, row.lost_sales) == (URGENT, 4, 300, 180)


def test_enough_stock_needs_no_order():
    _, row = run(make([(1000, None)]))
    assert row.status == OK and row.order_qty == 0


def test_order_before_lead_time_window_closes():
    # يكفي 12 يومًا: بعد التوريد (10) وقبل المراجعة القادمة (17)؛ والتغير في البيع يعطي مخزون أمان
    sales = pd.DataFrame({"date": pd.date_range(end=AS_OF, periods=60), "code": "A", "qty": [5.0, 15.0] * 30})
    _, row = run(make([(120, None)], sales=sales))
    assert row.status == ORDER and row.lost_sales == 0 and row.order_qty > 280


def test_steady_sales_still_reorder_before_next_review():
    # بيع ثابت تمامًا (مخزون الأمان = صفر) لا يجب أن يخفي النفاد القريب
    _, row = run(make([(120, None)]))
    assert row.status == ORDER and row.order_qty == 280


def test_open_purchase_order_prevents_double_buying():
    _, row = run(make([(100, None)], orders=[(500, 8)]))
    assert row.status == OK and row.order_qty == 0


def test_gap_before_open_order_asks_to_expedite():
    _, row = run(make([(40, None)], orders=[(900, 8)]))
    assert row.status == URGENT and row.order_qty == 0 and "عجّل" in row.note


def test_waste_accounts_for_min_life():
    # 300 وحدة تنتهي بعد 30 يومًا، والمتاجر ترفض آخر 10 أيام: يباع 200
    res, _ = run(make([(300, 30)], min_life=10))
    c = res.clearance.iloc[0]
    assert (c.excess, c.value, c.sell_days, c.uplift) == (100, 200, 20, 1.5)


def test_expiring_stock_does_not_hide_shortage():
    _, row = run(make([(1000, 5)]))
    assert row.status == URGENT and row.cover == 5


def test_expired_batch_is_separate_and_unusable():
    res, row = run(make([(1000, 0)]))
    assert res.expired["value"].sum() == 2000 and row.on_hand == 0 and row.cover == 0


def test_moq_pack_and_shelf_life_limits():
    _, row = run(make([(40, None)], pack=48))
    assert row.order_qty == 336
    _, row = run(make([(40, None)], moq=5000))
    assert row.order_qty == 5000 and "الحد الأدنى" in row.note
    _, row = run(make([(40, None)], shelf_life=20, min_life=5))
    assert row.order_qty == 150


def test_item_without_sales():
    data = make([(100, 60)])
    data["items"] = pd.concat([data["items"], data["items"].assign(code="Z", name="راكد")], ignore_index=True)
    data["stock"].loc[1] = ["Z", "Z1", 50.0, AS_OF + pd.Timedelta(days=60)]
    res, _ = run(data)
    z = res.items.set_index("code").loc["Z"]
    assert z.status == OK and z.order_qty == 0
    assert np.isinf(res.clearance.set_index("code").loc["Z", "uplift"])
    report.html_report(res, "x", False)


def test_ramadan_dates_and_effect():
    assert ramadan_season(1448) == (date(2027, 1, 25), date(2027, 3, 8))
    as_of = date(2026, 12, 26)
    data = sample_data.generate(as_of)
    on = analyze(data, as_of).items.set_index("code")
    off = analyze(data, as_of, Settings(use_ramadan=False)).items.set_index("code")
    assert on.loc["F110", "ramadan_factor"] == pytest.approx(3.4, rel=.2)
    assert on.loc["F127", "ramadan_factor"] < 0.7
    assert on.loc["F110", "order_qty"] > off.loc["F110", "order_qty"]


# ---------------------------------------------------------------- قراءة الملفات
def test_template_round_trip():
    data = sample_data.generate(date(2026, 12, 26))
    back, notes = excel_io.load_workbook(io.BytesIO(excel_io.data_to_excel(data)))
    assert notes == [] and {k: len(v) for k, v in back.items()} == {k: len(v) for k, v in data.items()}
    pd.testing.assert_frame_equal(analyze(back, date(2026, 12, 26)).items, analyze(data, date(2026, 12, 26)).items,
                                  check_dtype=False)


def book(**over):
    sheets = {
        "الاصناف": pd.DataFrame({"كود الصنف": [101, 101], "اسم الصنف": ["<b>س</b>", "مكرر"],
                                 "مدة التوريد (يوم)": ["٧", 7], "تكلفة الوحدة": ["1,000.5", 1], "سعر البيع": [1200, 2]}),
        "المخزون": pd.DataFrame({"كود الصنف": ["١٠١", "101", "999"], "الكمية": [5, -1, 3],
                                 "تاريخ الصلاحية": ["31/12/2026", "2026-12-31", None]}),
        "المبيعات": pd.DataFrame({"التاريخ": ["2026-03-04", "04/03/2026", "1448-01-01", 46085],
                                  "كود الصنف": ["101"] * 4, "الكمية": [1, 2, 3, -1]}),
    } | over
    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as w:
        for name, df in sheets.items():
            if df is not None:
                df.to_excel(w, sheet_name=name, index=False)
    buf.seek(0)
    return buf


def test_messy_file_is_cleaned_and_reported():
    data, notes = excel_io.load_workbook(book())
    assert data["items"].loc[0, ["code", "lead_time", "cost"]].tolist() == ["101", 7, 1000.5]
    assert len(data["items"]) == 1 and len(data["stock"]) == 1
    assert data["stock"].loc[0, "expiry"] == pd.Timestamp("2026-12-31")
    # الصيغ الثلاث لليوم نفسه، والتاريخ الهجري مرفوض، والمرتجع مقبول
    assert set(data["sales"]["date"]) == {pd.Timestamp("2026-03-04")} and data["sales"]["qty"].sum() == 2
    assert len(notes) == 4
    html = report.html_report(analyze(data, pd.Timestamp("2026-03-04")), "<script>", False)
    assert "<script>" not in html and "<b>س</b>" not in html


@pytest.mark.parametrize("over, text", [
    ({"المبيعات": None}, "المبيعات"),
    ({"المخزون": pd.DataFrame({"كود الصنف": [1]})}, "الكمية"),
])
def test_missing_parts_give_clear_errors(over, text):
    with pytest.raises(excel_io.DataError, match=text):
        excel_io.load_workbook(book(**over))


def test_not_an_excel_file():
    with pytest.raises(excel_io.DataError):
        excel_io.load_workbook(io.BytesIO(b"hello"))
