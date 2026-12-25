from pathlib import Path

import pytest

from core.lineage import LineageAnalyzer, Status
from core.parser import parse_file

from .builders import (
    attribute,
    codes,
    connect,
    field,
    instance,
    lineage,
    names,
    parse,
    port,
    table,
    tag,
    transformation,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "customers.xml"

# نتائج مكتوبة يدوياً من قراءة customers.xml: (الحالة، القيمة، التحكم)
AMOUNT = "source:CUSTOMERS.AMOUNT"
EXPECTED = {
    "CUST_KEY": ("complete", {"sequence:SEQ_KEY.NEXTVAL"}, set()),
    "CUST_ID": ("complete", {"source:CUSTOMERS.CUST_ID"}, {AMOUNT}),
    "FULL_NAME": (
        "complete",
        {"source:CUSTOMERS.FIRST_NAME", "source:CUSTOMERS.LAST_NAME"},
        {AMOUNT},
    ),
    "COUNTRY_NAME": (
        "complete",
        {"lookup:REF_COUNTRY.COUNTRY_NAME"},
        {"source:CUSTOMERS.COUNTRY_CODE"},
    ),
    "AMOUNT": ("complete", {AMOUNT}, {AMOUNT}),
    "SOURCE_SYSTEM": ("complete", {"constant:EXP_CUSTOMER.o_SYSTEM"}, set()),
    "BATCH_ID": ("complete", {"parameter:$$BATCH_ID"}, set()),
    "LOAD_DATE": ("complete", {"system:SYSDATE"}, set()),
    "NOTES": ("unconnected", set(), set()),
}


@pytest.fixture(scope="module")
def customers():
    (result,) = LineageAnalyzer(parse_file(FIXTURE))
    return result


def test_every_target_field_of_the_fixture(customers):
    actual = {
        f.target.port: (str(f.status), names(f.origins), names(f.controls))
        for f in customers.fields
    }
    assert actual == EXPECTED


def test_fixture_diagnostics(customers):
    assert [(str(d.code), d.field) for d in customers.diagnostics] == [
        ("target_field_unconnected", "NOTES")
    ]


def test_nested_mapplet_path_is_visible_in_the_graph(customers):
    nodes = {str(n) for n in customers.graph}
    assert "mplt_CLEAN.mplt_ROUND1.EXP_ROUND.o_VAL" in nodes


def test_constant_and_parameter_details(customers):
    assert field(customers, "SOURCE_SYSTEM").origins[0].detail == "'CRM'"
    assert field(customers, "BATCH_ID").origins[0].detail == "0"


def expression(*ports: str) -> str:
    """تحويل E موصول بالمصدر: دخله A وB، ومعه المنافذ المعطاة."""
    return (
        transformation("E", "Expression", port("A", "INPUT"), port("B", "INPUT"), *ports)
        + instance("E")
        + connect("S.A > E.A", "S.B > E.B")
    )


# -------------------------------------------------------------- المصادر والمتغيرات
def test_target_field_with_several_direct_sources():
    result = lineage(
        transformation(
            "U",
            "Custom Transformation",
            port("I1", "INPUT"),
            port("I2", "INPUT"),
            port("O", "OUTPUT"),
            tag("FIELDDEPENDENCY", INPUTFIELD="I1", OUTPUTFIELD="O"),
            tag("FIELDDEPENDENCY", INPUTFIELD="I2", OUTPUTFIELD="O"),
        ),
        instance("U"),
        connect("S.A > U.I1", "S.B > U.I2", "U.O > T.X"),
    )
    assert names(field(result, "X").origins) == {"source:S.A", "source:S.B"}
    assert field(result, "X").status is Status.COMPLETE


def test_chained_variables_and_mixed_origins():
    result = lineage(
        expression(
            port("v1", "LOCAL VARIABLE", "A + 1"),
            port("v2", "LOCAL VARIABLE", "V1 * $$RATE"),  # حالة أحرف مختلفة
            port("O", "OUTPUT", "v2 || B"),
        ),
        tag("MAPPINGVARIABLE", NAME="$$RATE", DEFAULTVALUE="3"),
        connect("E.O > T.X"),
    )
    assert names(field(result, "X").origins) == {"source:S.A", "source:S.B", "parameter:$$RATE"}
    assert field(result, "X").status is Status.COMPLETE


def test_self_referencing_variable_terminates():
    result = lineage(
        expression(
            port("v_n", "LOCAL VARIABLE", "v_n + 1"),
            port("v_last", "LOCAL VARIABLE", "IIF(A = 1, B, v_last)"),
            port("O1", "OUTPUT", "v_n"),
            port("O2", "OUTPUT", "v_last"),
        ),
        connect("E.O1 > T.X", "E.O2 > T.Y"),
    )
    assert names(field(result, "X").origins) == {"state:E.v_n"}
    assert names(field(result, "Y").origins) == {"source:S.A", "source:S.B"}
    assert field(result, "X").status is Status.COMPLETE


# ----------------------------------------------------------------- كل نوع تحويل
def test_router_uses_ref_field_and_group_conditions():
    result = lineage(
        transformation(
            "R",
            "Router",
            tag("GROUP", NAME="IN", TYPE="INPUT"),
            tag("GROUP", NAME="BIG", TYPE="OUTPUT", EXPRESSION="B > 10"),
            tag("GROUP", NAME="REST", TYPE="OUTPUT/DEFAULT"),
            port("A", "INPUT", GROUP="IN"),
            port("B", "INPUT", GROUP="IN"),
            port("A1", "OUTPUT", GROUP="BIG", REF_FIELD="A"),
            port("A2", "OUTPUT", GROUP="REST", REF_FIELD="A"),
            port("A3", "OUTPUT", GROUP="REST", REF_FIELD="GONE"),
        ),
        instance("R"),
        connect("S.A > R.A", "S.B > R.B", "R.A1 > T.X", "R.A2 > T.Y", "R.A3 > T.Z"),
    )
    for name in ("X", "Y"):
        assert names(field(result, name).origins) == {"source:S.A"}
        assert names(field(result, name).controls) == {"source:S.B"}
    assert field(result, "Z").status is Status.PARTIAL
    assert "router_ref_field_missing" in codes(result)


def test_aggregator_group_by_is_control():
    result = lineage(
        transformation(
            "G",
            "Aggregator",
            port("A", "INPUT/OUTPUT", "A", EXPRESSIONTYPE="GROUPBY"),
            port("B", "INPUT"),
            port("TOTAL", "OUTPUT", "SUM(B)", EXPRESSIONTYPE="GENERAL"),
        ),
        instance("G"),
        connect("S.A > G.A", "S.B > G.B", "G.A > T.X", "G.TOTAL > T.Y"),
    )
    assert names(field(result, "X").origins) == {"source:S.A"}
    assert field(result, "X").controls == ()
    assert names(field(result, "Y").origins) == {"source:S.B"}
    assert names(field(result, "Y").controls) == {"source:S.A"}


def test_joiner_condition_is_control():
    result = lineage(
        transformation(
            "J",
            "Joiner",
            port("A", "INPUT/OUTPUT"),
            port("B", "INPUT/OUTPUT/MASTER"),
            port("C", "INPUT/OUTPUT/MASTER"),
            attribute("Join Condition", "A = B"),
        ),
        instance("J"),
        connect("S.A > J.A", "S.B > J.B", "S.C > J.C", "J.C > T.X"),
    )
    assert names(field(result, "X").origins) == {"source:S.C"}
    assert names(field(result, "X").controls) == {"source:S.A", "source:S.B"}


LOOKUP_PORTS = (
    port("KEY", "LOOKUP/OUTPUT"),
    port("NAME", "LOOKUP/RETURN/OUTPUT"),
    port("IN_KEY", "INPUT"),
)


def lookup(*extra: str) -> str:
    return transformation(
        "L",
        "Lookup Procedure",
        *LOOKUP_PORTS,
        attribute("Lookup table name", "REF"),
        attribute("Lookup condition", "KEY = IN_KEY"),
        *extra,
    ) + instance("L")


def test_connected_lookup():
    result = lineage(lookup(), connect("S.A > L.IN_KEY", "L.NAME > T.X"))
    x = field(result, "X")
    assert (names(x.origins), names(x.controls)) == ({"lookup:REF.NAME"}, {"source:S.A"})
    assert x.status is Status.COMPLETE


def test_two_unconnected_lookup_calls_do_not_mix_their_keys():
    result = lineage(
        lookup(),
        expression(
            port("O1", "OUTPUT", ":LKP.L(A)"), port("O2", "OUTPUT", "IIF(A = 1, :LKP.L(B))")
        ),
        connect("E.O1 > T.X", "E.O2 > T.Y"),
    )
    assert names(field(result, "X").controls) == {"source:S.A"}
    assert names(field(result, "Y").origins) == {"lookup:REF.NAME", "source:S.A"}
    assert names(field(result, "Y").controls) == {"source:S.B"}


@pytest.mark.parametrize(
    ("extra", "reason"),
    [
        (attribute("Lookup Sql Override", "select 1"), "sql_not_analyzed"),
        (attribute("Dynamic Lookup Cache", "YES"), "dynamic_lookup"),
    ],
)
def test_lookup_that_cannot_be_exact_is_approximate(extra, reason):
    result = lineage(lookup(extra), connect("S.A > L.IN_KEY", "L.NAME > T.X"))
    assert field(result, "X").status is Status.APPROXIMATE
    assert field(result, "X").reasons == (reason,)


def test_missing_lookup_and_wrong_argument_count():
    result = lineage(
        lookup(),
        expression(port("O1", "OUTPUT", ":LKP.GONE(A)"), port("O2", "OUTPUT", ":LKP.L(A, B)")),
        connect("E.O1 > T.X", "E.O2 > T.Y"),
    )
    assert field(result, "X").status is Status.PARTIAL
    assert {"lookup_not_found", "lookup_argument_count"} <= codes(result)


def source_qualifier(sql: str, *links: str) -> str:
    return (
        transformation(
            "Q",
            "Source Qualifier",
            port("A", "INPUT/OUTPUT"),
            port("N", "INPUT/OUTPUT"),
            attribute("Sql Query", sql),
        )
        + instance("Q")
        + connect("S.A > Q.A", *links)
    )


def test_sql_override_makes_lineage_approximate_and_hides_the_text():
    result = lineage(
        source_qualifier("select a, hidden_name from s", "Q.A > T.X", "Q.N > T.Y"),
    )
    assert field(result, "X").status is Status.APPROXIMATE
    assert names(field(result, "X").origins) == {"source:S.A"}
    assert field(result, "Y").status is Status.PARTIAL
    assert names(field(result, "Y").origins) == {"sql:Q.N"}
    assert "hidden_name" not in repr(result.diagnostics)


def test_instance_attribute_overrides_the_definition():
    result = lineage(
        transformation("Q", "Source Qualifier", port("A", "INPUT/OUTPUT")),
        tag(
            "INSTANCE",
            attribute("Sql Query", "select 1"),
            NAME="Q",
            TYPE="TRANSFORMATION",
            TRANSFORMATION_NAME="Q",
        ),
        connect("S.A > Q.A", "Q.A > T.X"),
    )
    assert field(result, "X").status is Status.APPROXIMATE


def test_session_override_makes_lineage_approximate():
    session = tag(
        "SESSION",
        tag(
            "SESSTRANSFORMATIONINST",
            tag("ATTRIBUTE", NAME="Sql Query", VALUE="select 1"),
            SINSTANCENAME="Q",
        ),
        NAME="s",
        MAPPINGNAME="m",
    )
    result = lineage(source_qualifier("", "Q.A > T.X"), folder=session)
    assert field(result, "X").status is Status.APPROXIMATE


@pytest.mark.parametrize(
    ("type_", "code"),
    [("Java", "opaque_transformation"), ("Brand New", "unknown_transformation_type")],
)
def test_hidden_logic_links_all_inputs_and_warns(type_, code):
    result = lineage(
        transformation("H", type_, port("I1", "INPUT"), port("I2", "INPUT"), port("O", "OUTPUT")),
        instance("H"),
        connect("S.A > H.I1", "S.B > H.I2", "H.O > T.X"),
    )
    assert names(field(result, "X").origins) == {"source:S.A", "source:S.B"}
    assert field(result, "X").status is Status.APPROXIMATE
    assert code in codes(result)


def test_stored_procedure_call_is_approximate():
    result = lineage(
        expression(port("O", "OUTPUT", ":SP.CALC(A, PROC_RESULT)")), connect("E.O > T.X")
    )
    assert names(field(result, "X").origins) == {"source:S.A", "procedure:E.:SP.CALC"}
    assert field(result, "X").status is Status.APPROXIMATE


# ------------------------------------------------------------- عناصر ناقصة وتالفة
def test_unconnected_input_makes_the_field_partial():
    result = lineage(
        transformation("E", "Expression", port("A", "INPUT"), port("O", "OUTPUT", "A")),
        instance("E"),
        connect("E.O > T.X"),
    )
    assert names(field(result, "X").origins) == {"unconnected:E.A"}
    assert field(result, "X").status is Status.PARTIAL


def test_bad_expressions_never_pass_silently():
    result = lineage(
        expression(
            port("O1", "OUTPUT", "A + GHOST"),
            port("O2", "OUTPUT", "IIF(A"),
            port("O3", "OUTPUT", ""),
        ),
        connect("E.O1 > T.X", "E.O2 > T.Y", "E.O3 > T.Z"),
    )
    statuses = [str(field(result, n).status) for n in "XYZ"]
    assert statuses == ["partial", "approximate", "partial"]
    assert {"unknown_reference", "expression_malformed", "expression_empty"} <= codes(result)


def test_connectors_to_missing_things():
    result = lineage(
        instance("NODEF", TRANSFORMATION_TYPE="Expression"),
        connect("GHOST.P > T.X", "S.NOFIELD > T.Y", "NODEF.O > T.Z"),
    )
    assert {str(field(result, n).status) for n in "XYZ"} == {"partial"}
    assert {
        "connector_instance_missing",
        "connector_port_missing",
        "definition_missing",
    } <= codes(result)


def test_missing_shortcut_keeps_the_known_name_and_warns():
    shortcut = tag(
        "SHORTCUT", NAME="sc_X", OBJECTTYPE="SOURCE", REFOBJECTNAME="REAL", FOLDERNAME="ELSEWHERE"
    )
    result = lineage(instance("SC", "SOURCE", "sc_X"), connect("SC.COL > T.X"), folder=shortcut)
    assert names(field(result, "X").origins) == {"source:sc_X.COL"}
    assert "shortcut_unresolved" in codes(result)


def test_same_table_name_in_two_databases_is_not_guessed():
    twins = table("SOURCE", "D", "P", DBDNAME="ONE") + table("SOURCE", "D", "Q", DBDNAME="TWO")
    exact = lineage(instance("D", "SOURCE", DBDNAME="TWO"), connect("D.Q > T.X"), folder=twins)
    assert field(exact, "X").status is Status.COMPLETE
    assert "definition_missing" not in codes(exact)
    vague = lineage(instance("D", "SOURCE"), connect("D.Q > T.X"), folder=twins)
    assert "definition_missing" in codes(vague)


def test_recursive_mapplet_stops():
    mapplet = tag("MAPPLET", instance("again", "MAPPLET", "loop"), NAME="loop")
    result = lineage(instance("again", "MAPPLET", "loop"), connect("again.O > T.X"), folder=mapplet)
    assert {"mapplet_recursion", "mapplet_port_not_found"} <= codes(result)
    stopped = [d.instance for d in result.diagnostics if d.code == "mapplet_recursion"]
    assert stopped == ["again.again"]  # عند أول تكرار، لا بعد توسيع عميق
    assert field(result, "X").status is Status.PARTIAL


def test_every_incomplete_field_has_a_diagnostic():
    result = lineage(expression(port("O", "OUTPUT", "GHOST")), connect("E.O > T.X", "S.A > T.Y"))
    warned = {d.field for d in result.diagnostics if d.code.startswith("target_field_")}
    assert warned == {f.target.port for f in result.fields if f.status is not Status.COMPLETE}
    assert warned == {"X", "Z"}


def test_analysis_is_deterministic():
    first, second = (next(iter(LineageAnalyzer(parse_file(FIXTURE)))) for _ in range(2))
    assert first.fields == second.fields
    assert first.diagnostics == second.diagnostics


def test_empty_folder():
    assert list(LineageAnalyzer(parse())) == []
