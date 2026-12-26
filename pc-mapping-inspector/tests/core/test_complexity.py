"""العدّ والدرجة مقابل قيم محسوبة يدوياً."""

import dataclasses
from pathlib import Path

import pytest

from core.complexity import FACTORS, FactorCounter, Level, default_weights, score, signature
from core.lineage import LineageAnalyzer
from core.parser import parse_file
from tests.core.builders import attribute, instance, parse, port, table, tag, transformation

FIXTURE = Path(__file__).parents[1] / "fixtures" / "customers.xml"


def factors(parsed):
    """عوامل كل Mapping باسمه، دون الأصفار."""
    lineages = {}
    for item in LineageAnalyzer(parsed):
        lineages[item.mapping] = item.definitions
    counter, result = FactorCounter(), {}
    everything = [m for f in parsed.folders for m in (*f.mapplets, *f.mappings)]
    by_name = {m.name: m for m in everything}
    for item in everything:
        if item.is_mapplet:
            local = {t.name: t for t in item.transformations}
            definitions = {
                i.name: by_name.get(i.transformation_name) or local.get(i.transformation_name)
                for i in item.instances
            }
            found = {k: v for k, v in definitions.items() if v is not None}
            counter.add_mapplet(id(item), item, found)
    for item in everything:
        if not item.is_mapplet:
            counts = counter.count(item, lineages[item.name])
            result[item.name] = {k: v for k, v in counts.items() if v}
    return result


def one(*children, folder=()):
    return factors(parse(*folder, tag("MAPPING", *children, NAME="m")))["m"]


def test_customers_file():
    # تحويلات: 5 في الـ Mapping، و2 في mplt_CLEAN، و3 في mplt_ROUND الذي بداخله.
    # تعبيرات: v_FIRST وv_FULL وo_COUNTRY، ثم o_VAL داخل mplt_ROUND.
    assert factors(parse_file(FIXTURE)) == {
        "m_DIM_CUSTOMER": {
            "transformations": 10,
            "expressions": 4,
            "lookups": 1,
            "called_lookups": 1,
            "mapplets": 2,
        }
    }


@pytest.mark.parametrize(
    ("type_", "factor"),
    [
        ("Joiner", "joins"),
        ("Lookup Procedure", "lookups"),
        ("Aggregator", "grouping"),
        ("Rank", "grouping"),
        ("Router", "routing"),
        ("Update Strategy", "routing"),
        ("Normalizer", "normalizers"),
        ("Stored Procedure", "procedures"),
        ("Custom Transformation", "custom"),
        ("Java", "custom"),
        ("Something New", "unknown"),
        ("Expression", None),
        ("Source Qualifier", None),
        ("XML Source Qualifier", None),
    ],
)
def test_every_type_has_one_factor(type_, factor):
    expected = {"transformations": 1} | ({factor: 1} if factor else {})
    assert one(transformation("X", type_), instance("X")) == expected


@pytest.mark.parametrize(
    ("text", "computed"),
    [
        ("O", 0),
        ("A", 0),
        ("'a - b'", 0),
        ("$$P", 0),
        ("A || B", 1),
        ("UPPER(A)", 1),
        ("A and B", 1),
        ("BRAND", 0),
    ],
)
def test_only_computed_expressions_count(text, computed):
    item = transformation("X", "Expression", port("O", "OUTPUT", text))
    assert one(item, instance("X")).get("expressions", 0) == computed


def test_uses_are_counted_not_definitions():
    children = (transformation("X", "Joiner"), transformation("UNUSED", "Java"))
    assert one(*children, instance("X"), instance("Y", ref="X")) == {
        "transformations": 2,
        "joins": 2,
    }


def test_tables_variables_sql_and_missing():
    found = one(
        transformation(
            "SQ",
            "Source Qualifier",
            attribute("Sql Query", "select 1"),
            attribute("Pre SQL", "x"),
            attribute("Source Filter", "A = 1"),
            attribute("Post SQL", ""),
        ),
        instance("SQ"),
        *(instance(n, "SOURCE", ref="S") for n in ("S1", "S2", "S3")),
        *(instance(n, "TARGET", ref="T") for n in ("T1", "T2")),
        instance("GHOST"),
        tag("MAPPINGVARIABLE", NAME="$$P", ISPARAM="YES"),
        tag("MAPPINGVARIABLE", NAME="$$V", ISPARAM="NO"),
        folder=(table("SOURCE", "S", "A"), table("TARGET", "T", "A")),
    )
    assert found == {
        "transformations": 1,
        "sql": 2,
        "extra_sources": 2,
        "extra_targets": 1,
        "missing": 1,
        "variables": 1,
    }


def test_mapplet_that_contains_itself_does_not_loop():
    loop = tag("MAPPLET", instance("SELF", "MAPPLET", ref="mplt"), NAME="mplt")
    found = one(instance("U", "MAPPLET", ref="mplt"), folder=(loop,))
    assert found["mapplets"] >= 1


def test_score_reasons_and_levels():
    weights = default_weights()
    result = score({"lookups": 3, "expressions": 5, "joins": 0, "custom": 1}, weights)
    assert result.points == 18.5 and result.level is Level.MEDIUM
    assert result.reasons == [("custom", 1, 10), ("lookups", 3, 6), ("expressions", 5, 2.5)]
    for lookups, level in ((7, 1), (7.5, 2), (19.5, 2), (20, 3)):  # الحدان 15 و40 داخلان
        assert score({"lookups": lookups}, weights).level == level
    free = dataclasses.replace(weights, weights=dict.fromkeys(FACTORS, 0))
    assert score({"custom": 9}, free) == score({}, weights)
    assert signature(free) != signature(weights)
