"""قراءة ملف Excel من العميل والتحقق منه، وتصدير النتائج."""
from __future__ import annotations

import io
import re

import pandas as pd

# (الاسم الداخلي، عنوان العمود، إلزامي، القيمة الافتراضية)
SHEETS = {
    "items": ("الأصناف", True, [
        ("code", "كود الصنف", True, None),
        ("name", "اسم الصنف", True, None),
        ("category", "الفئة", False, "غير مصنف"),
        ("supplier", "المورد", False, "غير محدد"),
        ("lead_time", "مدة التوريد (يوم)", True, None),
        ("cost", "تكلفة الوحدة", True, None),
        ("price", "سعر البيع", True, None),
        ("moq", "الحد الأدنى للطلب", False, 1),
        ("pack", "عدد الوحدات في الكرتون", False, 1),
        ("shelf_life", "مدة الصلاحية (يوم)", False, None),
        ("min_life", "أقل صلاحية تقبلها المتاجر (يوم)", False, 0),
    ]),
    "stock": ("المخزون", True, [
        ("code", "كود الصنف", True, None),
        ("batch", "رقم التشغيلة", False, "—"),
        ("qty", "الكمية", True, None),
        ("expiry", "تاريخ الصلاحية", False, None),
    ]),
    "sales": ("المبيعات", True, [
        ("date", "التاريخ", True, None),
        ("code", "كود الصنف", True, None),
        ("qty", "الكمية", True, None),
    ]),
    "orders": ("أوامر الشراء المفتوحة", False, [
        ("code", "كود الصنف", True, None),
        ("qty", "الكمية", True, None),
        ("arrival", "تاريخ الوصول المتوقع", True, None),
    ]),
}
NUMERIC = {"lead_time", "cost", "price", "moq", "pack", "shelf_life", "min_life", "qty"}
DATES = {"date", "expiry", "arrival"}
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.", "٬")


class DataError(ValueError):
    """خطأ في الملف يمنع التحليل، ونصه موجّه للمستخدم."""


def _key(text) -> str:
    """توحيد العناوين: تجاهل المسافات والهمزات والتاء المربوطة."""
    text = re.sub(r"[\s_\-]+", "", str(text)).replace("ة", "ه").replace("ى", "ي")
    return re.sub("[أإآ]", "ا", text)


def _code(value) -> str:
    if pd.isna(value):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip().translate(DIGITS)


def _number(value):
    if isinstance(value, str):
        value = value.strip().translate(DIGITS).replace(",", "")
    return pd.to_numeric(value, errors="coerce")


def _date(value):
    if pd.isna(value):
        return pd.NaT
    try:
        if isinstance(value, (int, float)):  # رقم تسلسلي من Excel
            out = pd.Timestamp("1899-12-30") + pd.Timedelta(days=int(value))
        elif isinstance(value, str):
            text = value.strip().translate(DIGITS)
            iso = re.match(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", text)
            out = pd.to_datetime(iso.group().replace("/", "-")) if iso else pd.to_datetime(text, dayfirst=True)
        else:
            out = pd.Timestamp(value)
    except (ValueError, OverflowError):
        return pd.NaT
    # سنة قبل 2000 تعني غالبًا تاريخًا هجريًا أو خلية تالفة
    return out.normalize() if 2000 <= out.year <= 2100 else pd.NaT


def load_workbook(source) -> tuple[dict[str, pd.DataFrame], list[str]]:
    """يعيد (الجداول، التنبيهات). يرفع DataError إن تعذر التحليل."""
    try:
        raw = pd.read_excel(source, sheet_name=None, dtype=object, engine="openpyxl")
    except Exception as exc:
        raise DataError("تعذر فتح الملف. تأكد أنه بصيغة ‎.xlsx وغير محمي بكلمة مرور.") from exc

    by_key = {_key(name): df for name, df in raw.items()}
    data, notes = {}, []
    for sheet, (title, required, columns) in SHEETS.items():
        df = by_key.get(_key(title))
        if df is None:
            if required:
                raise DataError(f"الورقة «{title}» غير موجودة في الملف.")
            df = pd.DataFrame(columns=[c[1] for c in columns])
        data[sheet] = _clean(sheet, title, df, columns, notes)

    items = data["items"]
    if items.empty:
        raise DataError("لا يوجد أي صنف صالح في ورقة «الأصناف».")
    dup = items["code"].duplicated()
    if dup.any():
        notes.append(f"الأصناف: {int(dup.sum())} كود مكرر، واعتُمد أول ظهور فقط.")
        data["items"] = items = items[~dup].reset_index(drop=True)
    for sheet in ("stock", "sales", "orders"):
        known = data[sheet]["code"].isin(items["code"])
        if (~known).any():
            sample = "، ".join(data[sheet].loc[~known, "code"].unique()[:3])
            notes.append(f"{SHEETS[sheet][0]}: تجاهلنا {int((~known).sum())} صفًا لأكواد غير معرّفة (مثل {sample}).")
            data[sheet] = data[sheet][known].reset_index(drop=True)
    if data["sales"].empty:
        raise DataError("لا توجد مبيعات صالحة مرتبطة بالأصناف، فلا يمكن حساب الطلب.")
    return data, notes


def _clean(sheet: str, title: str, df: pd.DataFrame, columns: list, notes: list[str]) -> pd.DataFrame:
    df = df.dropna(how="all")
    found = {_key(c): c for c in df.columns}
    missing = [head for _, head, req, _ in columns if req and _key(head) not in found]
    if missing:
        raise DataError(f"ورقة «{title}» ينقصها: {'، '.join(missing)}.")

    out, bad = pd.DataFrame(index=df.index), pd.Series(False, index=df.index)
    for name, head, req, default in columns:
        src = df[found[_key(head)]] if _key(head) in found else pd.Series(None, index=df.index, dtype=object)
        if name == "code":
            col = src.map(_code)
            bad |= col == ""
        elif name in NUMERIC:
            col = pd.to_numeric(src.map(_number), errors="coerce").astype(float)
            # المبيعات السالبة مرتجعات مقبولة، وما عداها خطأ
            invalid = col.isna() & src.notna()
            if sheet != "sales":
                invalid |= col < 0
            bad |= invalid | (col.isna() if req else False)
            if default is not None:
                col = col.fillna(default)
        elif name in DATES:
            col = pd.to_datetime(src.map(_date))
            bad |= (col.isna() & src.notna()) | (col.isna() if req else False)
        else:
            col = src.map(lambda v: "" if pd.isna(v) else str(v).strip())
            if req:
                bad |= col == ""
            else:
                col = col.replace("", default)
        out[name] = col
    if bad.any():
        lines = "، ".join(str(i + 2) for i in df.index[bad][:5])
        notes.append(f"{title}: تجاهلنا {int(bad.sum())} صفًا فيه قيمة ناقصة أو غير صالحة (الصفوف: {lines}).")
    return out[~bad].reset_index(drop=True)


def to_excel(tables: dict[str, pd.DataFrame]) -> bytes:
    """يكتب كل جدول في ورقة من اليمين إلى اليسار بأعمدة مناسبة العرض."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl", datetime_format="yyyy-mm-dd") as writer:
        for title, df in tables.items():
            df.to_excel(writer, sheet_name=title, index=False)
            ws = writer.sheets[title]
            ws.sheet_view.rightToLeft = True
            ws.freeze_panes = "A2"
            for cells in ws.iter_cols(max_row=min(ws.max_row, 50)):
                width = max(len(str(c.value or "")) for c in cells)
                ws.column_dimensions[cells[0].column_letter].width = min(max(width + 3, 12), 45)
            for row in ws.iter_rows(min_row=2):
                for c in row:
                    if c.data_type == "f":  # نص من العميل يبدأ بـ = لا يُنفَّذ كمعادلة
                        c.data_type = "s"
    return buf.getvalue()


def data_to_excel(data: dict[str, pd.DataFrame]) -> bytes:
    """يكتب البيانات بنفس القالب الذي يقرأه load_workbook."""
    return to_excel({
        title: data[sheet].rename(columns={n: h for n, h, *_ in cols})[[h for _, h, *_ in cols]]
        for sheet, (title, _, cols) in SHEETS.items()
    })
