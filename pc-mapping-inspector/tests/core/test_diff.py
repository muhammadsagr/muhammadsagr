"""الفروق المتوقعة مكتوبة يدوياً."""

from pathlib import Path

import pytest

from core.diff import compare_folders, compare_mappings, highlight, pair_folders
from core.parser import parse_file
from tests.core.builders import (
    attribute,
    connect,
    instance,
    parse,
    port,
    table,
    tag,
    transformation,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "customers.xml"


def folder(*children):
    return parse(*children).folders[0]


def items(left, right):
    """العناصر المختلفة فقط: ``{(النوع، الاسم): الفعل}``."""
    found = compare_folders(folder(*left), folder(*right))
    return {(i.kind, i.name): i.action for i in found if i.action != "same"}


def changes(left, right):
    """``{(الجزء، الموضع، الخاصية): (قبل، بعد)}`` بين Mapping وآخر."""
    (a,), (b,) = (folder(tag("MAPPING", *c, NAME="m")).mappings for c in (left, right))
    return as_dict(compare_mappings(a, b))


def as_dict(found):
    result = {(c.part, c.element, c.aspect): (c.before, c.after) for c in found}
    assert len(result) == len(found)
    return result


def test_file_against_itself_has_no_differences():
    one, two = parse_file(FIXTURE), parse_file(FIXTURE)
    compared = 0
    for a, b in zip(one.folders, two.folders, strict=True):
        found = list(compare_folders(a, b))
        assert {i.action for i in found} == {"same"}
        pairs = zip((*a.mapplets, *a.mappings), (*b.mapplets, *b.mappings), strict=True)
        for x, y in pairs:
            assert compare_mappings(x, y) == []
            compared += 1
    assert compared == 3


def test_folder_level_items():
    left = (
        table("SOURCE", "S", "A", "B", DBDNAME="ORA"),
        table("TARGET", "S", "A"),
        table("TARGET", "OLD", "A"),
        tag("WORKFLOW", tag("SESSION", NAME="s_a", MAPPINGNAME="m_a"), NAME="wf"),
        tag("SHORTCUT", NAME="sc", OBJECTTYPE="SOURCE", REFOBJECTNAME="X", FOLDERNAME="F1"),
    )
    right = (
        table("SOURCE", "S", "A", "B", DBDNAME="SQL"),
        table("TARGET", "S", "A"),
        transformation("EXP_NEW", "Expression", REUSABLE="YES"),
        tag("WORKFLOW", tag("SESSION", NAME="s_a", MAPPINGNAME="m_b"), NAME="wf"),
        tag("SHORTCUT", NAME="sc", OBJECTTYPE="SOURCE", REFOBJECTNAME="X", FOLDERNAME="F2"),
    )
    assert items(left, right) == {
        ("source", "S"): "changed",
        ("target", "OLD"): "removed",
        ("transformation", "EXP_NEW"): "added",
        ("session", "s_a"): "changed",
        ("shortcut", "sc"): "changed",
    }


def test_table_fields():
    def one(*fields):
        return (tag("TARGET", *(tag("TARGETFIELD", **f) for f in fields), NAME="T"),)

    left = one({"NAME": "A", "PRECISION": "10"}, {"NAME": "B"}, {"NAME": "C", "DATATYPE": "date"})
    right = one({"NAME": "B"}, {"NAME": "A", "PRECISION": "12"}, {"NAME": "D", "DATATYPE": "int"})
    (item,) = compare_folders(folder(*left), folder(*right))
    assert as_dict(item.changes) == {
        ("field", "A", "precision"): ("10", "12"),
        ("field", "C", ""): ("date", None),
        ("field", "D", ""): (None, "int"),
        ("self", "", "order"): ("A, B", "B, A"),
    }


def test_mapping_changes():
    left = (
        transformation(
            "EXP",
            "Expression",
            port("A", "INPUT"),
            port("O", "OUTPUT", "UPPER(A)"),
            port("GONE", "OUTPUT", "1"),
        ),
        transformation("FIL", "Filter", attribute("Filter Condition", "A > 0")),
        transformation("SQ", "Source Qualifier", attribute("Sql Query", "")),
        instance("EXP"),
        instance("FIL"),
        instance("SQ"),
        instance("T", "TARGET", ref="T1"),
        tag("MAPPINGVARIABLE", NAME="$$V", DEFAULTVALUE="1"),
        connect("SQ.A > EXP.A", "EXP.O > T.X"),
    )
    right = (
        transformation("EXP", "Expression", port("A", "INPUT"), port("O", "OUTPUT", "LOWER(A)")),
        transformation("SQ", "Source Qualifier", attribute("Sql Query", "select 1")),
        transformation("AGG", "Aggregator"),
        instance("EXP"),
        instance("SQ"),
        instance("AGG"),
        instance("T", "TARGET", ref="T2"),
        instance("X", "MAPPLET", ref="mplt"),
        tag("MAPPINGVARIABLE", NAME="$$V", DEFAULTVALUE="2"),
        connect("SQ.A > EXP.A", "EXP.O > T.Y"),
    )
    assert changes(left, right) == {
        ("variable", "$$V", "default_value"): ("1", "2"),
        ("port", "EXP.O", "expression"): ("UPPER(A)", "LOWER(A)"),
        ("port", "EXP.GONE", ""): ("1", None),
        ("transformation", "FIL", ""): ("Filter", None),
        ("attribute", "SQ.Sql Query", ""): (None, "select 1"),
        ("transformation", "AGG", ""): (None, "Aggregator"),
        ("instance", "T", "transformation_name"): ("T1", "T2"),
        ("instance", "X", ""): (None, "mplt"),
        ("connector", "EXP.O → T.X", ""): ("EXP.O → T.X", None),
        ("connector", "EXP.O → T.Y", ""): (None, "EXP.O → T.Y"),
    }


def test_reordered_variables_are_a_change_and_reordered_elements_are_not():
    a, b = port("v1", "LOCAL VARIABLE", "v2"), port("v2", "LOCAL VARIABLE", "v1")
    one, two = transformation("X", "Expression", a, b), transformation("Y", "Filter")
    assert changes((one, two), (two, one)) == {}
    swapped = transformation("X", "Expression", b, a)
    assert changes((one,), (swapped,)) == {("transformation", "X", "order"): ("v1, v2", "v2, v1")}


def test_group_and_instance_attributes():
    def router(condition, value):
        group = tag("GROUP", NAME="G", TYPE="OUTPUT", EXPRESSION=condition)
        nested = tag("INSTANCE", attribute("K", value), NAME="R", TYPE="TRANSFORMATION")
        return transformation("R", "Router", group), nested

    assert changes(router("A=1", "x"), router("A=2", "y")) == {
        ("group", "R.G", "expression"): ("A=1", "A=2"),
        ("attribute", "R.K", ""): ("x", "y"),
    }


def test_repeated_names_are_kept_apart():
    left = (tag("WORKFLOW", NAME="w", DESCRIPTION="1"), tag("WORKFLOW", NAME="w", DESCRIPTION="2"))
    assert items(left, left) == {}
    assert items(left, left[:1]) == {("workflow", "w #2"): "removed"}


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        (["A", "B"], ["B", "A"], {("A", "A"), ("B", "B")}),
        (["DWH_DEV"], ["DWH_PROD"], {("DWH_DEV", "DWH_PROD")}),
        (["S", "DEV"], ["PROD", "S"], {("S", "S"), ("DEV", "PROD")}),
        (["A"], ["B", "C"], {("A", None), (None, "B"), (None, "C")}),
        (["A", "B"], ["A"], {("A", "A"), ("B", None)}),
    ],
)
def test_folder_pairs(left, right, expected):
    pairs = pair_folders(left, right)
    assert set(pairs) == expected and len(pairs) == len(expected)


@pytest.mark.parametrize(
    ("before", "after", "marked"),
    [
        ("select A from T", "select B from T", ("A", "B")),
        ("AMOUNT_OLD > 0", "AMOUNT_NEW > 0", ("AMOUNT_OLD", "AMOUNT_NEW")),
        ("a", "a b", ("", " b")),
        ("aa", "aaa", ("aa", "aaa")),
        ("", "x", ("", "x")),
        ("x x", "x", (" x", "")),
        ("same", "same", ("", "")),
    ],
)
def test_highlight(before, after, marked):
    old, new = highlight(before, after)
    assert ("".join(old), "".join(new)) == (before, after)
    assert (old[1], new[1]) == marked
