"""كتابة Excel. كل قيمة نصية تُكتب نصاً، فلا يُنفَّذ تعبير قادم من XML كصيغة."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import BinaryIO

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

MAX_CELL = 32_767
MAX_ROWS = 1_048_576
CUT = "… [قُطع النص: تجاوز حد Excel]"
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r", "\n")
_SHEET_NAME = re.compile(r"[\[\]:*?/\\]")


@dataclass(frozen=True)
class Sheet:
    title: str
    # (العنوان، العرض، هل القيمة تقنية تُعرض من اليسار)
    columns: Sequence[tuple[str, int, bool]]
    rows: Iterable[Sequence[object]]


def write_workbook(target: BinaryIO, sheets: Iterable[Sheet]) -> None:
    book = Workbook(write_only=True)
    for sheet in sheets:
        _write_sheet(book, sheet)
    book.save(target)


def _write_sheet(book: Workbook, sheet: Sheet) -> None:
    page = book.create_sheet(_SHEET_NAME.sub(" ", sheet.title)[:31])
    page.sheet_view.rightToLeft = True
    page.freeze_panes = "A2"
    technical = Alignment(horizontal="left", vertical="top", wrap_text=True, readingOrder=1)
    arabic = Alignment(horizontal="right", vertical="top", wrap_text=True, readingOrder=2)
    bold = Font(bold=True)
    header = []
    for number, (title, width, _) in enumerate(sheet.columns, start=1):
        page.column_dimensions[get_column_letter(number)].width = width
        cell = _cell(page, title)
        cell.font = bold
        header.append(cell)
    page.append(header)
    styles = [technical if is_technical else arabic for _, _, is_technical in sheet.columns]
    for number, row in enumerate(sheet.rows, start=2):
        if number == MAX_ROWS:
            page.append([_cell(page, "قُطعت الورقة: تجاوزت حد صفوف Excel")])
            break
        cells = []
        for value, style in zip(row, styles, strict=True):
            cell = _cell(page, value)
            cell.alignment = style
            cells.append(cell)
        page.append(cells)


def _cell(page, value: object) -> WriteOnlyCell:
    if value is None or isinstance(value, int | float):
        return WriteOnlyCell(page, value)
    text = ILLEGAL_CHARACTERS_RE.sub("", str(value))
    if len(text) > MAX_CELL:
        text = text[: MAX_CELL - len(CUT)] + CUT
    cell = WriteOnlyCell(page, text)
    cell.data_type = "s"  # openpyxl يعد ما يبدأ بـ = صيغة
    if text.startswith(_FORMULA_START):
        cell.quotePrefix = True  # يبقى نصاً حتى بعد تحرير الخلية في Excel
    return cell
