import pytest

from core.expressions import extract_references


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("A", ["A"]),
        ("A || ' B ' || C", ["A", "C"]),
        ("IIF(ISNULL(A), 0, TO_DECIMAL(B, 2))", ["A", "B"]),
        ("A -- B تعليق\n + C // D", ["A", "C"]),
        ("'--' || A", ["A"]),
        ("'//' || A", ["A"]),
        ("A + 1.5e3 - .5", ["A"]),
        ("SUM (A)", ["A"]),
        ("A + A", ["A"]),
        ("COL#1 + COL$2 + المبلغ", ["COL#1", "COL$2", "المبلغ"]),
        ("", []),
    ],
)
def test_names(expression, expected):
    refs = extract_references(expression)
    assert refs.names == expected
    assert not refs.malformed


def test_parameters():
    refs = extract_references("SETVARIABLE($$LAST, A) || $PMMappingName")
    assert refs.params == ["$$LAST", "$PMMappingName"]
    assert refs.names == ["A"]


def test_call_arguments_are_separated_from_outer_names():
    refs = extract_references("IIF(A, :LKP.L1(B, NVL(C, D)), E)")
    assert refs.names == ["A", "E"]
    (call,) = refs.calls
    assert (call.prefix, call.name) == ("LKP", "L1")
    assert [a.names for a in call.args] == [["B"], ["C", "D"]]


def test_nested_calls():
    (outer,) = extract_references(":LKP.L1(:LKP.L2(A), B)").calls
    assert outer.args[0].calls[0].name == "L2"
    assert outer.args[0].calls[0].args[0].names == ["A"]
    assert outer.args[1].names == ["B"]


@pytest.mark.parametrize(
    ("expression", "count"),
    [(":LKP.L()", 0), (":LKP.L( )", 0), (":LKP.L", 0), (":LKP.L('X')", 1), (":LKP.L('X', A)", 2)],
)
def test_argument_count(expression, count):
    assert len(extract_references(expression).calls[0].args) == count


@pytest.mark.parametrize("expression", ["IIF(A", "A)", "'open", ":LKP.L(A"])
def test_malformed(expression):
    assert extract_references(expression).malformed


def test_extreme_nesting_does_not_crash():
    refs = extract_references(":LKP.L(" * 5000 + "A" + ")" * 5000)
    assert refs.malformed
