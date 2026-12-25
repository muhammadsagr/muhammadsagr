import pytest
from django.urls import reverse

from audit.models import AuditLog
from inspector import impact, search
from tests.core.builders import (
    attribute,
    connect,
    document,
    instance,
    port,
    table,
    tag,
    transformation,
)
from tests.web.test_inspector import SCRIPT, book_of, rows_of
from tests.web.test_uploads import analyzed


def mapping(name, *children):
    return tag("MAPPING", *children, NAME=name)


def warehouse():
    """SRC ← m_stg → STG ← m_dim → DIM، ثم m_fact يبحث في DWH.DIM ويكتب FACT."""
    lookup = transformation(
        "LKP",
        "Lookup Procedure",
        port("IN_ID", "INPUT"),
        port("ID", "LOOKUP/OUTPUT"),
        port("NAME", "LOOKUP/OUTPUT"),
        attribute("Lookup table name", "DWH.DIM"),
        attribute("Lookup condition", "ID = IN_ID"),
    )
    return document(
        table("SOURCE", "SRC", "ID", "FIRST", "ACTIVE", "UNUSED"),
        table("TARGET", "STG", "ID", "FULL"),
        table("SOURCE", "STG", "ID", "FULL"),
        table("TARGET", "DIM", "ID", "NAME", "SYSTEM"),
        table("SOURCE", "ORDERS", "CUST"),
        table("TARGET", "FACT", "CUSTOMER_NAME"),
        mapping(
            "m_stg",
            transformation(
                "EXP",
                "Expression",
                port("FIRST", "INPUT"),
                port("O", "OUTPUT", "IIF(FIRST = '100%_\\x', FIRST)"),
            ),
            transformation(
                "FIL",
                "Filter",
                port("ID", "INPUT/OUTPUT"),
                port("O", "INPUT/OUTPUT"),
                port("ACTIVE", "INPUT/OUTPUT"),
                attribute("Filter Condition", "ACTIVE = 1"),
            ),
            instance("SRC", "SOURCE"),
            instance("EXP"),
            instance("FIL"),
            instance("STG", "TARGET"),
            connect(
                "SRC.FIRST > EXP.FIRST",
                "SRC.ID > FIL.ID",
                "EXP.O > FIL.O",
                "SRC.ACTIVE > FIL.ACTIVE",
                "FIL.ID > STG.ID",
                "FIL.O > STG.FULL",
            ),
        ),
        mapping(
            "m_dim",
            transformation("EXP", "Expression", port("O", "OUTPUT", "'CRM'")),
            instance("STG_IN", "SOURCE", ref="STG"),
            instance("EXP"),
            instance("DIM", "TARGET"),
            connect("STG_IN.ID > DIM.ID", "STG_IN.FULL > DIM.NAME", "EXP.O > DIM.SYSTEM"),
        ),
        mapping(
            "m_fact",
            lookup,
            instance("ORDERS", "SOURCE"),
            instance("LKP"),
            instance("FACT", "TARGET"),
            connect("ORDERS.CUST > LKP.IN_ID", "LKP.NAME > FACT.CUSTOMER_NAME"),
        ),
        mapping(
            "m_sql",
            transformation(
                "SQ",
                "Source Qualifier",
                port("A", "INPUT/OUTPUT"),
                attribute("Sql Query", 'select "ID"\nfrom dwh.dim d where d.X = 1'),
            ),
            transformation(
                "SQ2",
                "Source Qualifier",
                port("A", "INPUT/OUTPUT"),
                attribute("Sql Query", "select 1 from DIM_OLD, MY_DIM"),
            ),
            instance("SQ"),
            instance("SQ2"),
        ),
    )


@pytest.fixture
def upload(world):
    return analyzed(world, warehouse())


def effect(upload, table_name, column="", *, downstream=True):
    names = impact.table_names(upload.pk)
    columns = [column] if column else impact.columns_of(upload.pk, names, table_name)
    result = impact.analyze(upload.pk, names, table_name, columns, downstream=downstream)
    return {str(r.field): (r.distance, r.in_value) for r in result.reached}


def page(name, world, project=None, **query):
    return reverse(f"inspector:{name}", args=[(project or world.one).pk], query=query)


# ------------------------------------------------------------------ الأثر: مكتوب يدوياً
def test_downstream_crosses_mappings_and_schema_qualified_lookups(upload):
    assert effect(upload, "SRC", "FIRST") == {
        "STG.FULL": (1, True),
        "DIM.NAME": (2, True),
        "FACT.CUSTOMER_NAME": (3, True),
    }


def test_filter_column_affects_rows_only(upload):
    assert effect(upload, "SRC", "ACTIVE") == {
        "STG.FULL": (1, False),
        "STG.ID": (1, False),
        "DIM.NAME": (2, False),
        "DIM.ID": (2, False),
        "FACT.CUSTOMER_NAME": (3, False),
    }


def test_upstream_reaches_first_sources_and_constants(upload):
    # شرط الـ Lookup يقرن DIM.ID بـ ORDERS.CUST؛ ما يظهر منه مفتاح الطلب.
    found = effect(upload, "FACT", "CUSTOMER_NAME", downstream=False)
    assert found == {
        "DIM.NAME": (1, True),
        "ORDERS.CUST": (1, False),
        "STG.FULL": (2, True),
        "SRC.FIRST": (3, True),
        "SRC.ACTIVE": (3, False),
    }
    assert effect(upload, "DIM", "SYSTEM", downstream=False) == {"'CRM'": (1, True)}


def test_whole_table_and_unused_column(upload):
    assert set(effect(upload, "stg")) == {"DIM.ID", "DIM.NAME", "FACT.CUSTOMER_NAME"}
    assert effect(upload, "SRC", "UNUSED") == {}


def test_both_directions_agree(upload):
    """إذا وصل الأثر من أ إلى ب، فالعكس يصل من ب إلى أ."""
    names = impact.table_names(upload.pk)
    fields = [(t, c) for t in names for c in impact.columns_of(upload.pk, names, t)]
    down = {(f"{t}.{c}", end) for t, c in fields for end in effect(upload, t, c)}
    up = {
        (start, f"{t}.{c}")
        for t, c in fields
        for start in effect(upload, t, c, downstream=False)
        if "." in start
    }
    assert down == up
    assert len(down) > 10


def test_impact_stays_inside_one_upload(world, upload):
    other = analyzed(
        world,
        document(
            table("SOURCE", "SRC", "FIRST"),
            table("TARGET", "ELSEWHERE", "X"),
            mapping(
                "m_other",
                instance("SRC", "SOURCE"),
                instance("ELSEWHERE", "TARGET"),
                connect("SRC.FIRST > ELSEWHERE.X"),
            ),
        ),
    )
    assert effect(other, "SRC", "FIRST") == {"ELSEWHERE.X": (1, True)}
    assert "ELSEWHERE.X" not in effect(upload, "SRC", "FIRST")


def test_sql_mentions_need_the_whole_word(upload):
    names = impact.table_names(upload.pk)
    found = impact.sql_mentions(upload.pk, names, "DIM", "ID", 10)
    assert [(o.name, attributes, has) for o, attributes, has in found] == [
        ("SQ", ["Sql Query"], True)
    ]
    assert not impact.sql_mentions(upload.pk, names, "DIM", "NAME", 10)[0][2]


# --------------------------------------------------------------------- صفحات الأثر
def test_impact_page(login, world, upload):
    client = login("viewer")
    response = client.get(page("impact", world, table="src", column="first"))
    content = response.content.decode()
    assert response.context["totals"] == {"fields": 3, "tables": 3, "mappings": 3, "in_value": 3}
    for name in ("m_stg", "m_dim", "m_fact", "FACT.CUSTOMER_NAME"):
        assert name in content
    data = client.get(page("impact_data", world, table="SRC", column="FIRST")).json()
    labels = {n["id"]: n["label"] for n in data["nodes"]}
    assert [(labels[e["source"]], labels[e["target"]]) for e in data["edges"]] == [
        ("SRC.FIRST", "STG.FULL"),
        ("STG.FULL", "DIM.NAME"),
        ("DIM.NAME", "FACT.CUSTOMER_NAME"),
    ]


def test_table_graph_has_one_node_per_table(login, world, upload):
    data = login("viewer").get(page("impact_data", world, table="SRC")).json()
    assert [n["label"] for n in data["nodes"]] == ["SRC", "STG", "DIM", "FACT"]
    assert [n["kind"] for n in data["nodes"]] == ["seed", "field", "field", "field"]


def test_unknown_table_gets_suggestions(login, world, upload):
    client = login("viewer")
    response = client.get(page("impact", world, table="ST"))
    assert response.context["suggestions"] == ["STG"]
    assert "لا يوجد جدول باسم" in response.content.decode()
    assert client.get(page("impact_data", world, table="ST")).json()["nodes"] == []


def test_unknown_column_falls_back_to_the_table(login, world, upload):
    response = login("viewer").get(page("impact", world, table="SRC", column="NOPE"))
    assert response.context["subject"] == "SRC"


def test_impact_export(login, world, upload):
    response = login("viewer").get(
        page("impact_export", world, table="FACT", column="CUSTOMER_NAME", direction="up")
    )
    rows = rows_of(book_of(response), "الأثر")
    assert {(r[0], r[1], r[4], r[6]) for r in rows} == {
        ("DIM", "NAME", "القيمة", "m_fact"),
        ("ORDERS", "CUST", "الصفوف", "m_fact"),
        ("STG", "FULL", "القيمة", "m_dim"),
        ("SRC", "FIRST", "القيمة", "m_stg"),
        ("SRC", "ACTIVE", "الصفوف", "m_stg"),
    }
    assert [r[7] for r in rows if r[1] == "FIRST"] == ["STG.FULL"]
    entry = AuditLog.objects.get(action="exported")
    assert (entry.target, entry.user_id) == ("impact FACT.CUSTOMER_NAME", world.viewer.pk)


# ------------------------------------------------------------------------- البحث
def found(client, world, section, text):
    response = client.get(page("search", world, q=text, **{"in": section}))
    assert response.status_code == 200
    return response.context["rows"]


def test_search_tables_counts_usage(login, world, upload):
    rows = found(login("viewer"), world, "tables", "dim")
    assert rows == [{"name": "DIM", "source": 0, "target": 1, "lookup": 1}]


def test_search_columns_and_ports(login, world, upload):
    client = login("viewer")
    rows = found(client, world, "columns", "full")
    assert {(p.transformation.name, p.transformation.type) for p in rows} == {
        ("STG", "SOURCE"),
        ("STG", "TARGET"),
    }
    assert [p.transformation.name for p in found(client, world, "ports", "in_id")] == ["LKP"]


@pytest.mark.parametrize("text", ["100%_", "_\\x", "first = '100", "%_"])
def test_search_expressions_treats_wildcards_as_text(login, world, upload, text):
    rows = found(login("viewer"), world, "expressions", text)
    assert [p.name for p in rows] == ["O"]
    assert rows[0].excerpt.match.lower() == text.lower()
    assert rows[0].transformation.usage["instance"].mapping.name == "m_stg"


@pytest.mark.parametrize(
    ("text", "owners"),
    [
        ('"ID"\nfrom', ["SQ"]),  # علامات تُخزَّن مهرّبة في JSON
        ("active = 1", ["FIL"]),
        ("ACTIVE_=_1", []),
        ("Sql Query", []),  # أسماء الخصائص ليست نتائج
        ("dim_old", ["SQ2"]),
    ],
)
def test_search_attribute_values(login, world, upload, text, owners):
    rows = found(login("viewer"), world, "attributes", text)
    assert [o.name for o in rows] == owners
    assert all(o.matches for o in rows)


def test_search_router_groups_and_instance_overrides(login, world):
    override = tag(
        "INSTANCE",
        attribute("Sql Query", "select needle"),
        NAME="SQ1",
        TYPE="TRANSFORMATION",
        TRANSFORMATION_NAME="SQ",
    )
    router = transformation(
        "RTR", "Router", tag("GROUP", NAME="G", TYPE="OUTPUT", EXPRESSION="NEEDLE > 1")
    )
    content = document(
        mapping("m", transformation("SQ", "Source Qualifier"), router, override, instance("RTR"))
    )
    analyzed(world, content)
    rows = found(login("viewer"), world, "attributes", "needle")
    assert [(o.name, o.matches[0][0]) for o in rows] == [("RTR", "Group G"), ("SQ1", "Sql Query")]


def test_search_input_is_checked(login, world, upload):
    client = login("viewer")
    assert "حرفين على الأقل" in client.get(page("search", world, q="a")).content.decode()
    long = client.get(page("search", world, q="a" * 201)).content.decode()
    assert "الحد 200" in long
    assert client.get(page("search", world, q="a\x00b")).status_code == 200
    assert client.get(page("impact", world, table="a\x00b")).status_code == 200
    odd = page("search", world, q="STG", page="x", upload="-1", **{"in": "secrets"})
    assert client.get(odd).context["section"] == "tables"


def test_results_are_capped_and_say_so(login, world, upload, monkeypatch):
    monkeypatch.setattr(search, "MAX_RESULTS", 2)
    response = login("viewer").get(page("search", world, q="ID", **{"in": "columns"}))
    assert len(response.context["rows"]) == 2
    assert "عُرضت أول 2" in response.content.decode()


def test_another_projects_upload_is_never_searched(login, world, upload):
    client = login("outsider")
    for name in ("search", "impact", "impact_data"):
        query = {"q": "STG", "table": "SRC", "upload": upload.pk}
        response = client.get(page(name, world, world.two, **query))
        assert response.status_code == 200
        assert "STG.FULL" not in response.content.decode()
        assert "m_stg" not in response.content.decode()
    exported = client.get(page("impact_export", world, world.two, table="SRC", upload=upload.pk))
    assert exported.status_code == 302


def test_instance_link_opens_the_instance(login, world, upload):
    item = upload.mappings.get(name="m_stg").instances.get(name="EXP")
    url = reverse("inspector:instances", args=[world.one.pk, item.mapping_id])
    content = login("viewer").get(f"{url}?open={item.pk}").content.decode()
    assert f'id="instance-{item.pk}" open' in content
    assert content.count('hx-trigger="load"') == 1


def test_text_is_escaped(login, world):
    analyzed(
        world,
        document(
            table("SOURCE", f"S{SCRIPT}", f"C{SCRIPT}"),
            table("TARGET", "T", f"X{SCRIPT}"),
            mapping(
                f"m{SCRIPT}",
                transformation(
                    f"E{SCRIPT}",
                    "Expression",
                    port("O", "OUTPUT", f"'{SCRIPT}'"),
                    attribute("Sql Query", f"select {SCRIPT} from T"),
                ),
                instance("S", "SOURCE", ref=f"S{SCRIPT}"),
                instance("E", ref=f"E{SCRIPT}"),
                instance("T", "TARGET"),
                tag(
                    "CONNECTOR",
                    FROMINSTANCE="S",
                    FROMFIELD=f"C{SCRIPT}",
                    TOINSTANCE="T",
                    TOFIELD=f"X{SCRIPT}",
                ),
            ),
        ),
    )
    client = login("viewer")
    urls = [
        page("search", world, q="script", **{"in": section})
        for section in ("tables", "columns", "expressions", "attributes")
    ]
    urls.append(page("search", world, q=SCRIPT, **{"in": "expressions"}))
    urls += [
        page("impact", world, table=f"S{SCRIPT}"),
        page("impact", world, table="T", direction="up"),
        page("impact", world, table=SCRIPT),
    ]
    for url in urls:
        content = client.get(url).content.decode()
        assert "<script>alert" not in content.lower(), url
        assert "&lt;script&gt;" in content.lower(), url
