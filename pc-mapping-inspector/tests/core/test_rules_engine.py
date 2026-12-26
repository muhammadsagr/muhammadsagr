"""كل قاعدة على ملف صغير، والنتيجة المتوقعة مكتوبة يدوياً."""

import dataclasses

import pytest

from core.expressions import string_literals
from core.lineage import LineageAnalyzer
from core.redact import MASK
from core.rules_engine import Checker, Severity, default_rules, signature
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


def check(*children, only=None, **params):
    """``{(الرمز، العنصر، الحقل): التفصيل}`` لكل مخالفات الملف."""
    rules = default_rules()
    if only:
        rule = rules[only]
        rules = {only: dataclasses.replace(rule, params={**rule.params, **params})}
    checker, parsed, found = Checker(rules), parse(*children), []
    for folder in parsed.folders:
        found += checker.check_folder(folder)
        lineages = {x.mapping: x for x in LineageAnalyzer(parsed)}
        for item in folder.mappings:
            found += checker.check_mapping(folder.name, item, lineages[item.name].definitions)
    return {(f.message, f.object_name, f.field): f.detail for f in found}


def mapping(*children, name="m_x", **extra):
    return tag("MAPPING", *children, NAME=name, **{"DESCRIPTION": "d", **extra})


def expression(*texts, name="EXP_A"):
    ports = [port(f"P{n}", "OUTPUT", text) for n, text in enumerate(texts)]
    return mapping(transformation(name, "Expression", *ports), instance(name))


# --------------------------------------------------------------------- التسمية
def test_naming_covers_every_named_kind_and_ignores_unknown_types():
    found = check(
        transformation("X_LOOKUP", "Lookup Procedure"),
        transformation("anything", "Java"),
        tag("WORKFLOW", tag("SESSION", NAME="load", MAPPINGNAME="map1"), NAME="nightly"),
        mapping(transformation("sq_low", "Source Qualifier"), name="map1"),
        only="naming",
    )
    assert found == {
        ("naming", "X_LOOKUP", ""): "LKP_",
        ("naming", "nightly", ""): "wf_",
        ("naming", "load", ""): "s_",
        ("naming", "map1", ""): "m_",
    }


def test_naming_case_and_alternatives():
    item = mapping(transformation("sq_low", "Source Qualifier"))
    options = {"Source Qualifier": ["SQ_", "SQL_"]}
    strict = check(item, only="naming", case_sensitive=True, prefixes=options)
    assert strict == {("naming", "sq_low", ""): "SQ_, SQL_"}
    assert check(item, only="naming", prefixes=options) == {}


# --------------------------------------------------------------- القيم الثابتة
@pytest.mark.parametrize(
    ("value", "kind"),
    [
        (r"C:\data\in.csv", "path"),
        (r"\\server\share", "path"),
        ("/opt/infa/files/in.csv", "path"),
        ("https://host/x", "url"),
        ("jdbc:oracle:thin", "url"),
        ("10.20.30.40", "ip"),
        ("ops@example.com", "email"),
        ("2020-01-31", "date"),
        ("31/01/2020", "date"),
        ("31-JAN-2020", "date"),
        ("20200131", "date"),
        # ليست مشبوهة
        ("CRM", None),
        ("YYYY-MM-DD", None),
        ("N/A", None),
        ("a/b/c", None),
        ("/", None),
        ("1.2.3", None),
        ("300.1.1.1", None),
        ("20209931", None),
        ("202001311", None),
        ("9999-12-31", None),
        (" ", None),
    ],
)
def test_suspicious_literals(value, kind):
    found = check(expression(f"IIF(A = '{value}', 1)"), only="literals")
    assert found == ({(f"literal_{kind}", "EXP_A", "P0"): value} if kind else {})


def test_literals_ignore_comments_and_follow_the_settings():
    text = "'10.1.1.1' -- 'https://old'\n|| 'prod_db01'"
    assert set(check(expression(text), only="literals")) == {("literal_ip", "EXP_A", "P0")}
    found = check(expression(text), only="literals", categories=[], words=["PROD_DB"])
    assert found == {("literal_word", "EXP_A", "P0"): "prod_db01"}
    assert check(expression(text), only="literals", allowed=["10.1.1.1"]) == {}
    assert string_literals("a || 'x' // 'y'") == ["x"]


def test_literals_are_read_from_attributes_and_groups_too():
    item = transformation(
        "RTR_A",
        "Router",
        tag("GROUP", NAME="G", TYPE="OUTPUT", EXPRESSION="D > '2020-01-01'"),
        attribute("Some Condition", "IP = '10.1.1.1'"),
    )
    assert set(check(mapping(item), only="literals")) == {
        ("literal_date", "RTR_A", "Group G"),
        ("literal_ip", "RTR_A", "Some Condition"),
    }


# -------------------------------------------------------------------------- SQL
def test_sql_override_kinds():
    item = mapping(
        transformation(
            "SQ_A",
            "Source Qualifier",
            attribute("Sql Query", "select 1\n  from t"),
            attribute("Pre SQL", "truncate t"),
            attribute("Source Filter", "A = 1"),
            attribute("Post SQL", "  "),
            attribute("Tracing Level", "Normal"),
        )
    )
    expected = {
        ("sql_query", "SQ_A", "Sql Query"): "select 1 from t",
        ("sql_command", "SQ_A", "Pre SQL"): "truncate t",
    }
    assert check(item, only="sql_override") == expected
    assert check(item, only="sql_override", fragments=True) == {
        **expected,
        ("sql_fragment", "SQ_A", "Source Filter"): "A = 1",
    }


def test_session_sql_is_reported_without_its_text():
    session = tag(
        "SESSION",
        tag(
            "SESSTRANSFORMATIONINST",
            tag("ATTRIBUTE", NAME="Sql Query", VALUE="select secret from t"),
            SINSTANCENAME="SQ_A",
        ),
        NAME="s_x",
        MAPPINGNAME="m_x",
    )
    assert check(session, mapping(), only="sql_override") == {
        ("sql_session", "s_x", "SQ_A"): "Sql Query"
    }


# ------------------------------------------------------------------ غير الموصول
def loose():
    return (
        table("SOURCE", "S", "A", "B"),
        table("TARGET", "T", "X", "Y"),
        mapping(
            transformation(
                "EXP_A",
                "Expression",
                port("A", "INPUT"),
                port("LOST", "INPUT/OUTPUT"),
                port("v", "LOCAL VARIABLE", "USED || A"),
                port("USED", "OUTPUT", "A"),
                port("O", "OUTPUT", "v"),
                port("DEAD", "OUTPUT", "A"),
            ),
            transformation("LKP_CALLED", "Lookup Procedure", port("I", "INPUT")),
            transformation(
                "EXP_CALLER",
                "Expression",
                port("A", "INPUT"),
                port("O", "OUTPUT", "IIF(A > 1, :LKP.LKP_CALLED(A))"),
            ),
            transformation("EXP_ALONE", "Expression", port("A", "INPUT")),
            *(instance(n) for n in ("EXP_A", "LKP_CALLED", "EXP_CALLER", "EXP_ALONE")),
            instance("GHOST", ref="MISSING"),
            instance("S", "SOURCE"),
            instance("T", "TARGET"),
            connect("S.A > EXP_A.A", "S.A > EXP_CALLER.A", "EXP_A.O > T.X"),
            connect("EXP_CALLER.O > T.X"),
        ),
    )


def test_unconnected_defaults():
    assert check(*loose(), only="unconnected") == {
        ("targets", "T", ""): "Y",
        ("inputs", "EXP_A", ""): "LOST",
        ("isolated", "EXP_ALONE", ""): "",
    }


def test_unused_outputs_are_optional_and_skip_ports_used_inside():
    assert check(*loose(), only="unconnected", kinds=["outputs"]) == {
        ("outputs", "EXP_A", ""): "DEAD"
    }


def test_router_groups_that_nothing_uses_are_not_reported():
    router = transformation(
        "RTR_A",
        "Router",
        port("A", "INPUT", GROUP="INPUT"),
        port("A1", "OUTPUT", GROUP="G1", REF_FIELD="A"),
        port("B1", "OUTPUT", GROUP="G1", REF_FIELD="A"),
        port("A2", "OUTPUT", GROUP="DEFAULT", REF_FIELD="A"),
    )
    found = check(
        table("SOURCE", "S", "A"),
        table("TARGET", "T", "X"),
        mapping(
            router,
            instance("RTR_A"),
            instance("S", "SOURCE"),
            instance("T", "TARGET"),
            connect("S.A > RTR_A.A", "RTR_A.A1 > T.X"),
        ),
        only="unconnected",
        kinds=["outputs"],
    )
    assert found == {("outputs", "RTR_A", ""): "B1"}


# ------------------------------------------------------------- الوصف والاعتماد
def test_description_kinds():
    children = (
        table("SOURCE", "S", "A"),
        transformation("EXP_R", "Expression"),
        tag("MAPPLET", NAME="mplt_A"),
        tag("WORKFLOW", NAME="wf_A", DESCRIPTION="  "),
        mapping(transformation("EXP_L", "Expression"), DESCRIPTION=""),
    )
    # الـ Mapplet يُفحص عبر check_mapping، ولا يمرره check هنا
    assert set(check(*children, only="description")) == {
        ("description", "wf_A", ""),
        ("description", "m_x", ""),
    }
    every = check(*children, only="description", kinds=["table", "reusable", "transformation"])
    assert {name for _, name, _ in every} == {"S", "EXP_R", "EXP_L"}


def test_credentials_are_found_by_their_mask_in_every_text():
    item = transformation(
        "EXP_A",
        "Expression",
        port("A", "OUTPUT", f"'pwd={MASK};'"),
        port("B", "INPUT", DESCRIPTION=f"password={MASK}"),
        attribute("Connection Password", MASK),
        DESCRIPTION=MASK,
    )
    variable = tag("MAPPINGVARIABLE", NAME="$$P", DEFAULTVALUE=MASK)
    found = check(mapping(item, variable, instance("EXP_A")), only="credentials")
    fields = {field for _, _, field in found}
    assert fields == {"A", "B", "Connection Password", "DESCRIPTION", "$$P"}
    assert set(found.values()) == {""}


# ---------------------------------------------------------------------- الإعداد
def test_disabled_rule_reports_nothing():
    rules = {c: dataclasses.replace(r, enabled=False) for c, r in default_rules().items()}
    (item,) = parse(mapping(name="bad", DESCRIPTION="")).folders[0].mappings
    assert list(Checker(rules).check_mapping("F", item, {})) == []


def test_fingerprint_follows_the_evidence_not_the_severity():
    def one(text, severity=Severity.HIGH):
        (item,) = parse(expression(text)).folders[0].mappings
        rule = dataclasses.replace(default_rules()["literals"], severity=severity)
        definitions = {t.name: t for t in item.transformations}
        (found,) = Checker({"literals": rule}).check_mapping("F", item, definitions)
        assert found.instance == "EXP_A"
        return found.fingerprint

    assert one("'10.1.1.1'") == one("A || '10.1.1.1'", Severity.LOW)
    assert one("'10.1.1.1'") != one("'10.1.1.2'")


def test_signature_changes_with_any_setting():
    rules = default_rules()
    changed = {**rules, "naming": dataclasses.replace(rules["naming"], enabled=False)}
    assert signature(rules) == signature(default_rules()) != signature(changed)
