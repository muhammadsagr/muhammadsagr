import io
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook

from core import export
from core.export import CUT, MAX_CELL, Sheet, write_workbook


def workbook(*rows, title="S"):
    target = io.BytesIO()
    write_workbook(target, [Sheet(title, [("A", 10, True)], [(r,) for r in rows])])
    return target


def values(*rows):
    page = load_workbook(workbook(*rows)).active
    return [cell for (cell,) in page.iter_rows(min_row=2)]


@pytest.mark.parametrize(
    "text", ["=1+1", "+1", "-1", "@SUM(A1)", "=cmd|' /C calc'!A0", "\t=1", "\n=1"]
)
def test_formula_like_text_stays_text(text):
    (cell,) = values(text)
    assert cell.data_type == "s"
    assert cell.value == text
    assert cell.quotePrefix


def test_no_formula_element_is_written():
    with ZipFile(workbook("=1+1", "IIF(A = 1, 2)")) as archive:
        assert b"<f>" not in archive.read("xl/worksheets/sheet1.xml")


def test_ordinary_values():
    text, number, empty = values("UPPER(A)", 5, None)
    assert (text.value, number.value, empty.value) == ("UPPER(A)", 5, None)
    assert number.data_type == "n"
    assert not text.quotePrefix


def test_control_characters_are_dropped_and_long_text_is_marked():
    cleaned, cut = values("a\x00\x0bb", "x" * (MAX_CELL + 1))
    assert cleaned.value == "ab"
    assert len(cut.value) == MAX_CELL
    assert cut.value.endswith(CUT)


def test_sheet_title_is_made_valid_and_page_is_rtl():
    page = load_workbook(workbook("a", title="a/b:c" + "x" * 40)).active
    assert page.title == ("a b c" + "x" * 40)[:31]
    assert page.sheet_view.rightToLeft


def test_row_limit_is_reported(monkeypatch):
    monkeypatch.setattr(export, "MAX_ROWS", 3)
    first, last = values("a", "b", "c", "d")
    assert first.value == "a"
    assert "قُطعت" in last.value
