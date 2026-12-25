import io

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from openpyxl import load_workbook

from audit.models import AuditLog
from inspector import queries
from inspector.models import FieldLineage, Mapping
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
from tests.web.test_uploads import analyzed

SCRIPT = "<script>alert(1)</script>"


@pytest.fixture
def customers(world):
    upload = analyzed(world)
    return upload.mappings.get(name="m_DIM_CUSTOMER")


def page(name, mapping, *args):
    return reverse(f"inspector:{name}", args=[mapping.upload.project_id, mapping.pk, *args])


def field_of(mapping, name):
    return mapping.field_lineages.get(node__port=name)


def names(response):
    return [m.name for m in response.context["object_list"]]


def book_of(response):
    return load_workbook(io.BytesIO(b"".join(response.streaming_content)))


def rows_of(book, title):
    return [list(row) for row in book[title].iter_rows(min_row=2, values_only=True)]


# ---------------------------------------------------------------------- القائمة
def test_list_filters(login, world, customers):
    client, url = login("viewer"), reverse("inspector:list", args=[world.one.pk])
    folder = customers.folder_id
    cases = {
        "": ["m_DIM_CUSTOMER"],
        "kind=mapplet": ["mplt_CLEAN", "mplt_ROUND"],
        "kind=all": ["m_DIM_CUSTOMER", "mplt_CLEAN", "mplt_ROUND"],
        "kind=all&q=round": ["mplt_ROUND"],
        "q=العملاء": ["m_DIM_CUSTOMER"],
        "q=%25": [],
        "status=unconnected": ["m_DIM_CUSTOMER"],
        "status=partial": [],
        "status=complete": [],
        f"folder={folder}": ["m_DIM_CUSTOMER"],
        # قيم غير صالحة تُهمل
        "folder=999999": ["m_DIM_CUSTOMER"],
        "kind=x&status=y&upload=z": ["m_DIM_CUSTOMER"],
        "upload=99999999999999999999999": ["m_DIM_CUSTOMER"],
    }
    assert {query: names(client.get(f"{url}?{query}")) for query in cases} == cases


def test_list_never_reads_another_projects_upload(login, world, customers):
    url = reverse("inspector:list", args=[world.two.pk])
    response = login("outsider").get(f"{url}?upload={customers.upload_id}&kind=all")
    assert response.status_code == 200
    assert names(response) == []


def test_empty_list_explains_itself(login, world):
    response = login("viewer").get(reverse("inspector:list", args=[world.one.pk]))
    assert "لا توجد نتائج تحليل" in response.content.decode()


def test_list_fragment_and_history_restore(login, world, customers):
    client, url = login("viewer"), reverse("inspector:list", args=[world.one.pk])
    fragment = client.get(url, headers={"HX-Request": "true"}).content.decode()
    assert fragment.lstrip().startswith('<div id="results">')
    restored = {"HX-Request": "true", "HX-History-Restore-Request": "true"}
    assert "<html" in client.get(url, headers=restored).content.decode()


def test_list_is_paged_and_queries_do_not_grow(login, world, customers):
    client, url = login("viewer"), reverse("inspector:list", args=[world.one.pk])
    with CaptureQueriesContext(connection) as few:
        client.get(f"{url}?q=m_")
    numbers = {f.name: 1 for f in Mapping._meta.fields if f.get_internal_type() == "IntegerField"}
    Mapping.objects.bulk_create(
        Mapping(
            upload=customers.upload,
            folder=customers.folder,
            name=f"m_{n:04}",
            is_mapplet=False,
            **numbers,
        )
        for n in range(120)
    )
    with CaptureQueriesContext(connection) as many:
        response = client.get(f"{url}?q=m_&page=2")
    assert len(many) == len(few)
    assert len(names(response)) == 50
    assert response.context["paginator"].count == 121
    assert "q=m_&amp;page=3" in response.content.decode()


# --------------------------------------------------------------------- التفاصيل
def test_object_ids_from_another_project_are_rejected(login, world, customers):
    """رقم Mapping من المشروع الأول تحت مسار المشروع الثاني."""
    client = login("outsider")
    item = customers.field_lineages.first()
    extra = {"instance": [customers.instances.first().pk], "field": [item.pk]}
    extra["field_data"] = extra["field"]
    pages = ["lineage", "instances", "sql", "graph", "graph_data", "diagnostics", "export"]
    for name in [*pages, *extra]:
        args = [world.two.pk, customers.pk, *extra.get(name, [])]
        assert client.get(reverse(f"inspector:{name}", args=args)).status_code == 404, name


def test_child_ids_must_belong_to_the_mapping(login, world, customers):
    mapplet = customers.upload.mappings.get(name="mplt_ROUND")
    client = login("viewer")
    item, inner = customers.field_lineages.first(), mapplet.instances.first()
    assert client.get(page("field", mapplet, item.pk)).status_code == 404
    assert client.get(page("field_data", mapplet, item.pk)).status_code == 404
    assert client.get(page("instance", customers, inner.pk)).status_code == 404


def test_lineage_page(login, customers):
    client = login("viewer")
    content = client.get(page("lineage", customers)).content.decode()
    for text in ("CUSTOMERS.FIRST_NAME", "REF_COUNTRY.COUNTRY_NAME", "&#x27;CRM&#x27;", "SYSDATE"):
        assert text in content
    response = client.get(page("lineage", customers) + "?status=unconnected")
    assert [f.target.port for f in response.context["fields"]] == ["NOTES"]


def test_mapplet_page_links_to_its_users(login, customers):
    mapplet = customers.upload.mappings.get(name="mplt_CLEAN")
    content = login("viewer").get(page("lineage", mapplet)).content.decode()
    assert page("lineage", customers) in content


def test_instance_ports_and_missing_definition(login, world):
    mapping = analyzed(
        world,
        document(tag("MAPPING", instance("GONE", ref="NOWHERE"), NAME="m")),
    ).mappings.get()
    client = login("viewer")
    assert "التعريف غير موجود" in client.get(page("instances", mapping)).content.decode()
    response = client.get(page("instance", mapping, mapping.instances.get().pk))
    assert "غير موجود في الملف" in response.content.decode()


def test_instance_attributes_override_the_definition(login, world):
    shared = transformation(
        "LKP", "Lookup Procedure", attribute("Lookup Sql Override", "select old"), REUSABLE="YES"
    )
    used = tag(
        "INSTANCE",
        attribute("Lookup Sql Override", "select new"),
        NAME="LKP1",
        TYPE="TRANSFORMATION",
        TRANSFORMATION_NAME="LKP",
        REUSABLE="YES",
    )
    mapping = analyzed(world, document(shared, tag("MAPPING", used, NAME="m"))).mappings.get()
    content = login("viewer").get(page("sql", mapping)).content.decode()
    assert "select new" in content
    assert "select old" not in content


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Sql Query", True),
        ("Lookup Sql Override", True),
        ("Source Filter", True),
        ("User Defined Join", True),
        ("Update Override", True),
        ("Pre SQL", True),
        ("Tracing Level", False),
        ("Lookup condition", False),
    ],
)
def test_sql_attributes(name, expected):
    assert queries.is_sql(name) is expected


# ------------------------------------------------------------------ المسار والرسم
def test_trace_of_a_field_with_expressions(customers):
    trace = queries.trace_field(field_of(customers, "FULL_NAME"))
    steps = {(s.node.path, s.node.port): s for s in trace.steps}
    assert steps["EXP_CUSTOMER", "v_FULL"].expression == "v_FIRST || ' ' || LAST_NAME"
    assert steps["EXP_CUSTOMER", "v_FIRST"].expression == "LTRIM(RTRIM(FIRST_NAME))"
    condition = next(s for s in trace.steps if s.node.kind == "condition")
    assert condition.expression == "AMOUNT > 0"
    assert not condition.in_value
    assert steps["EXP_CUSTOMER", "v_FULL"].in_value
    assert trace.steps[0].node.port == "FULL_NAME"
    assert not trace.truncated


def test_trace_reads_expressions_inside_nested_mapplets(customers):
    trace = queries.trace_field(field_of(customers, "AMOUNT"))
    assert "ROUND(VAL, 2)" in {s.expression for s in trace.steps}


def test_trace_agrees_with_the_saved_summary(customers):
    """المصادر المحفوظة كلها داخل المسار، وما في القيمة منها مصادر قيمة."""
    for item in customers.field_lineages.all():
        reached = {s.node.pk: s.in_value for s in queries.trace_field(item).steps}
        assert all(reached[pk] for pk in item.origins)
        assert set(item.controls) <= set(reached)


def test_trace_truncation_keeps_the_nearest_value_steps(customers, monkeypatch):
    monkeypatch.setattr(queries, "MAX_GRAPH_NODES", 3)
    trace = queries.trace_field(field_of(customers, "FULL_NAME"))
    kept = {s.node.pk for s in trace.steps}
    assert trace.truncated
    assert len(kept) == 3
    assert trace.steps[0].node.port == "FULL_NAME"
    assert all(s.in_value for s in trace.steps)
    assert all({a, b} <= kept for a, b, _ in trace.edges)


def test_router_group_condition(world):
    router = transformation(
        "RTR",
        "Router",
        tag("GROUP", NAME="INPUT", TYPE="INPUT"),
        tag("GROUP", NAME="BIG", TYPE="OUTPUT", EXPRESSION="A > 100"),
        port("A", "INPUT", GROUP="INPUT"),
        port("A1", "OUTPUT", GROUP="BIG", REF_FIELD="A"),
    )
    content = document(
        table("SOURCE", "S", "A"),
        table("TARGET", "T", "X"),
        tag(
            "MAPPING",
            router,
            instance("S", "SOURCE"),
            instance("RTR"),
            instance("T", "TARGET"),
            connect("S.A > RTR.A", "RTR.A1 > T.X"),
            NAME="m",
        ),
    )
    mapping = analyzed(world, content).mappings.get()
    trace = queries.trace_field(field_of(mapping, "X"))
    assert "A > 100" in {s.expression for s in trace.steps}


def test_instance_graph_matches_the_connectors(login, customers):
    data = login("viewer").get(page("graph_data", customers)).json()
    assert {n["id"] for n in data["nodes"]} == {i.name for i in customers.instances.all()}
    assert sum(e["count"] for e in data["edges"]) == customers.connector_count
    calls = [(e["source"], e["target"]) for e in data["edges"] if e["kind"] == "call"]
    assert calls == [("LKP_COUNTRY", "EXP_CUSTOMER")]


# ----------------------------------------------------------------------- التصدير
def test_mapping_export_matches_the_database(login, customers):
    response = login("viewer").get(page("export", customers))
    assert 'filename="m_DIM_CUSTOMER.xlsx"' in response["Content-Disposition"]
    book = book_of(response)
    lineage = {row[1]: row for row in rows_of(book, "نسب الحقول")}
    assert len(lineage) == customers.field_lineages.count() == 9
    assert lineage["FULL_NAME"][3].splitlines() == [
        "CUSTOMERS.FIRST_NAME [source]",
        "CUSTOMERS.LAST_NAME [source]",
    ]
    assert lineage["NOTES"][2] == "غير موصول"
    assert len(rows_of(book, "الموصلات")) == customers.connector_count
    assert len(rows_of(book, "التحذيرات")) == customers.diagnostics.count()
    expressions = {row[7] for row in rows_of(book, "المنافذ والتعبيرات")}
    assert "v_FIRST || ' ' || LAST_NAME" in expressions


def test_list_export_applies_the_filters(login, world, customers):
    client, url = login("viewer"), reverse("inspector:list_export", args=[world.one.pk])
    exported = {
        row[1] for row in rows_of(book_of(client.get(f"{url}?kind=mapplet")), "الـ Mappings")
    }
    assert exported == {"mplt_CLEAN", "mplt_ROUND"}


def test_exports_are_audited(login, world, customers):
    client = login("viewer")
    client.get(page("export", customers))
    client.get(reverse("inspector:list_export", args=[world.one.pk]))
    logged = AuditLog.objects.filter(action="exported")
    assert {(e.target, e.user_id, e.project_id) for e in logged} == {
        ("m_DIM_CUSTOMER", world.viewer.pk, world.one.pk),
        ("mappings", world.viewer.pk, world.one.pk),
    }


# ------------------------------------------------------------------------ الأمان
@pytest.fixture
def hostile(world):
    content = document(
        table("SOURCE", "S", SCRIPT),
        table("TARGET", "T", "X"),
        tag(
            "MAPPING",
            transformation(
                "E",
                "Expression",
                port("A", "INPUT", DESCRIPTION=SCRIPT),
                port("O", "OUTPUT", f"=A || '{SCRIPT}'"),
                attribute("Sql Query", f"=select '{SCRIPT}'"),
                attribute("Connection Password", "S3cret"),
                DESCRIPTION=SCRIPT,
            ),
            instance("S", "SOURCE"),
            instance("E"),
            instance("T", "TARGET"),
            tag("CONNECTOR", FROMINSTANCE="S", FROMFIELD=SCRIPT, TOINSTANCE="E", TOFIELD="A"),
            connect("E.O > T.X"),
            tag("MAPPINGVARIABLE", NAME=f"$${SCRIPT}", DEFAULTVALUE=SCRIPT),
            NAME=f"=m{SCRIPT}",
            DESCRIPTION=SCRIPT,
        ),
    )
    return analyzed(world, content).mappings.get()


def test_text_from_xml_is_escaped_everywhere(login, world, hostile):
    client = login("viewer")
    item = hostile.field_lineages.get()
    expression = hostile.instances.get(name="E")
    urls = [
        reverse("inspector:list", args=[world.one.pk]),
        *(page(n, hostile) for n in ("lineage", "instances", "sql", "graph", "diagnostics")),
        page("instance", hostile, expression.pk),
        page("field", hostile, item.pk),
    ]
    for url in urls:
        content = client.get(url).content.decode()
        assert SCRIPT not in content, url
        assert "&lt;script&gt;" in content, url
    for url in (page("graph_data", hostile), page("field_data", hostile, item.pk)):
        response = client.get(url)
        assert response["Content-Type"] == "application/json"
        assert response["X-Content-Type-Options"] == "nosniff"


def test_export_has_no_formulas_and_no_credentials(login, hostile):
    book = book_of(login("viewer").get(page("export", hostile)))
    cells = [c for sheet in book for row in sheet.iter_rows() for c in row if c.value is not None]
    assert not [c.value for c in cells if c.data_type == "f"]
    assert any(str(c.value).startswith("=A ||") for c in cells)
    assert not [c.value for c in cells if "S3cret" in str(c.value)]


def test_results_disappear_with_the_upload(login, world, customers):
    from uploads import services

    services.request_deletion(customers.upload)
    client = login("viewer")
    assert client.get(page("lineage", customers)).status_code == 404
    assert client.get(page("export", customers)).status_code == 404
    listed = client.get(reverse("inspector:list", args=[world.one.pk]))
    assert names(listed) == []
    assert FieldLineage.objects.exists()  # يحذفها العامل لاحقاً
