from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django_q.models import OrmQ

from audit.models import AuditLog
from comparisons import tasks
from comparisons.models import Comparison, ComparisonChange, ComparisonItem
from tests.core.builders import (
    attribute,
    document,
    instance,
    port,
    table,
    tag,
    transformation,
)
from tests.web.test_inspector import SCRIPT, book_of, rows_of
from tests.web.test_uploads import analyzed, create
from uploads import tasks as upload_tasks


def version(expression="A", *extra, folder=(), name="m_a"):
    exp = transformation("EXP", "Expression", port("O", "OUTPUT", expression), *extra)
    return document(*folder, tag("MAPPING", exp, instance("EXP"), NAME=name))


def compare(world, left, right):
    comparison = Comparison.objects.create(project=world.one, left=left, right=right)
    tasks.run_comparison(comparison.pk)
    comparison.refresh_from_db()
    return comparison


def items(comparison):
    return {(i.kind, i.name): i.action for i in comparison.items.all()}


def url(name, world, *args, **query):
    return reverse(f"comparisons:{name}", args=[world.one.pk, *args], query=query)


@pytest.fixture
def pair(world):
    left = analyzed(world, version("UPPER(A)", folder=(table("TARGET", "OLD", "A"),)))
    right = analyzed(world, version("LOWER(A)", folder=(table("TARGET", "NEW", "A"),)))
    return compare(world, left, right)


def test_file_against_itself_is_all_the_same(world):
    upload = analyzed(world)
    comparison = compare(world, upload, upload)
    assert comparison.status == "done"
    assert not comparison.items.exists() and not comparison.changes.exists()
    # كل عنصر في الملف عُدّ مرة: 3 Mappings وMapplets، ومجلدان، وبقية العناصر
    assert comparison.summary == {
        "folder": {"same": 2},
        "source": {"same": 1},
        "target": {"same": 1},
        "transformation": {"same": 1},
        "shortcut": {"same": 1},
        "workflow": {"same": 1},
        "session": {"same": 1},
        "mapplet": {"same": 2},
        "mapping": {"same": 1},
    }


def test_result_of_two_versions(world, pair):
    assert items(pair) == {
        ("target", "OLD"): "removed",
        ("target", "NEW"): "added",
        ("mapping", "m_a"): "changed",
    }
    change = ComparisonChange.objects.get()
    assert (change.part, change.element, change.aspect) == ("port", "EXP.O", "expression")
    assert (change.before, change.after) == ("UPPER(A)", "LOWER(A)")
    assert pair.items.get(kind="mapping").change_count == 1


def test_every_stored_property_takes_part(world):
    """كل ما يحفظه الاستيراد ويُقارن يعود من القاعدة في مكانه الصحيح."""

    def build(mark):
        field = {
            "DATATYPE": "DATATYPE" + mark,
            "PRECISION": "PRECISION" + mark,
            "SCALE": "SCALE" + mark,
            "DESCRIPTION": "DESCRIPTION" + mark,
        }
        exp = transformation(
            "EXP",
            "Expression",
            tag(
                "TRANSFORMFIELD",
                NAME="O",
                PORTTYPE="OUTPUT" if mark == "1" else "INPUT/OUTPUT",
                EXPRESSION="EXPRESSION" + mark,
                EXPRESSIONTYPE="EXPRESSIONTYPE" + mark,
                DEFAULTVALUE="DEFAULTVALUE" + mark,
                GROUP="GROUP" + mark,
                REF_FIELD="REF_FIELD" + mark,
                **field,
            ),
        )
        column = tag(
            "SOURCEFIELD", NAME="C", KEYTYPE="KEYTYPE" + mark, NULLABLE="NULLABLE" + mark, **field
        )
        source = tag(
            "SOURCE", column, NAME="S", DBDNAME="DBDNAME" + mark, OWNERNAME="OWNERNAME" + mark
        )
        variable = tag(
            "MAPPINGVARIABLE",
            NAME="$$V",
            DATATYPE="DATATYPE" + mark,
            DEFAULTVALUE="DEFAULTVALUE" + mark,
        )
        body = tag("MAPPING", exp, variable, instance("EXP"), NAME="m", ISVALID="ISVALID" + mark)
        return document(source, body)

    result = compare(world, analyzed(world, build("1")), analyzed(world, build("2")))
    found = {(c.element, c.aspect) for c in result.changes.all()}
    column = {"datatype", "precision", "scale", "description"}
    assert found == (
        {("C", a) for a in column | {"key_type", "nullable"}}
        | {("EXP.O", a) for a in column | {"port_type", "expression", "expression_type"}}
        | {("EXP.O", a) for a in ("default_value", "group", "ref_field")}
        | {("", a) for a in ("database_name", "owner", "is_valid")}
        | {("$$V", a) for a in ("datatype", "default_value")}
    )
    xml_names = {
        "key_type": "KEYTYPE",
        "expression_type": "EXPRESSIONTYPE",
        "default_value": "DEFAULTVALUE",
        "database_name": "DBDNAME",
        "owner": "OWNERNAME",
        "is_valid": "ISVALID",
    }
    for change in result.changes.exclude(aspect="port_type"):
        name = xml_names.get(change.aspect, change.aspect.upper())
        assert (change.before, change.after) == (name + "1", name + "2")


def test_single_renamed_folder_is_compared_and_missing_one_is_listed(world):
    dev = version("A").replace(b'FOLDER NAME="F"', b'FOLDER NAME="DEV"')
    left, right = analyzed(world, dev), analyzed(world, version("B"))
    result = compare(world, left, right)
    if ("folder", "F") not in items(result):  # ترتيب السمات في الملف المولّد
        pytest.fail(str(items(result)))
    assert items(result) == {("folder", "F"): "changed", ("mapping", "m_a"): "changed"}


def test_secret_is_masked_in_the_differences(world):
    left = analyzed(world, version("A", attribute("Connection Password", "hunter1")))
    right = analyzed(world, version("B", attribute("Connection Password", "hunter2")))
    result = compare(world, left, right)
    assert {c.element for c in result.changes.all()} == {"EXP.O"}  # القيمتان مخفيتان، فلا فرق


# --------------------------------------------------------------- الطلب والحالة
def test_editor_starts_a_comparison_once(login, world):
    left, right = analyzed(world, version("A")), analyzed(world, version("B"))
    client = login("editor")
    form = client.get(url("list", world)).context["form"]
    assert form.initial == {"left": left.pk, "right": right.pk}  # الأقدم قبل الأحدث
    OrmQ.objects.all().delete()
    data = {"left": left.pk, "right": right.pk}
    response = client.post(url("list", world), data)
    comparison = Comparison.objects.get()
    assert response.url == url("detail", world, comparison.pk)
    assert client.post(url("list", world), data).url == response.url
    assert OrmQ.objects.count() == 1 and AuditLog.objects.filter(action="compared").count() == 1
    assert comparison.requested_by == world.editor

    headers = {"HX-Request": "true"}
    state = client.get(url("state", world, comparison.pk), headers=headers).content.decode()
    assert "hx-get" in state and "data-reload" not in state
    export = client.get(url("export", world, comparison.pk))
    assert export.url == response.url
    tasks.run_comparison(comparison.pk)
    state = client.get(url("state", world, comparison.pk), headers=headers).content.decode()
    assert "hx-get" not in state and "data-reload" in state
    assert "data-reload" not in client.get(response.url).content.decode()


def test_only_analyzed_uploads_of_the_project_are_accepted(login, world):
    ours = analyzed(world, version("A"))
    theirs = create(world, version("B"), project=world.two)
    upload_tasks.process_upload(theirs.pk)
    client = login("editor")
    for other in (theirs.pk, world.upload.pk, "x", ""):
        client.post(url("list", world), {"left": ours.pk, "right": other})
    data = {"left": ours.pk, "right": ours.pk}
    assert login("viewer").post(url("list", world), data).status_code == 403
    assert not Comparison.objects.exists()


def test_comparison_of_another_project_is_404(login, world, pair):
    item = pair.items.first()
    client = login("outsider")
    for name, args in (("detail", ()), ("state", ()), ("export", ()), ("item", (item.pk,))):
        target = reverse(f"comparisons:{name}", args=[world.two.pk, pair.pk, *args])
        assert client.get(target).status_code == 404


def test_item_of_another_comparison_is_404(login, world, pair):
    other = compare(world, pair.right, pair.left)
    target = url("item", world, other.pk, pair.items.first().pk)
    assert login("viewer").get(target).status_code == 404


def test_reanalysis_marks_the_result_stale_until_repeated(login, world, pair):
    upload = pair.right
    type(upload).objects.filter(pk=upload.pk).update(status="queued")
    upload_tasks.process_upload(upload.pk)
    client, page = login("editor"), url("detail", world, pair.pk)
    assert "أُعيد تحليل أحد الملفين" in client.get(page).content.decode()
    client.post(url("list", world), {"left": pair.left_id, "right": pair.right_id})
    pair.refresh_from_db()
    assert pair.status == "queued"
    assert len(client.get(page).context["object_list"]) == 3  # السابقة تبقى حتى تكتمل
    tasks.run_comparison(pair.pk)
    assert "أُعيد تحليل" not in client.get(page).content.decode()
    assert pair.items.count() == 3


def test_failure_keeps_the_previous_result_and_hides_details(
    login, world, pair, monkeypatch, caplog
):
    def explode(*args):
        raise RuntimeError("SELECT secret")

    monkeypatch.setattr(tasks.diff, "compare_mappings", explode)
    Comparison.objects.update(status="queued")
    tasks.run_comparison(pair.pk)
    pair.refresh_from_db()
    assert pair.status == "failed" and pair.items.count() == 3
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text + pair.error
    body = login("editor").get(url("detail", world, pair.pk)).content.decode()
    assert "إعادة المقارنة" in body
    assert (
        "إعادة المقارنة" not in login("viewer").get(url("detail", world, pair.pk)).content.decode()
    )


def test_maintenance_fails_what_never_finished(world, pair):
    old = timezone.now() - timedelta(days=1)
    Comparison.objects.update(status="queued", queued_at=old)
    upload_tasks.maintenance()
    pair.refresh_from_db()
    assert pair.status == "failed" and "خدمة المعالجة" in pair.error


def test_deleting_an_upload_removes_its_comparisons(login, world, pair):
    upload = pair.left
    type(upload).objects.filter(pk=upload.pk).update(status="deleting")
    assert login("viewer").get(url("detail", world, pair.pk)).status_code == 404
    upload_tasks.delete_upload(upload.pk)
    for model in (Comparison, ComparisonItem, ComparisonChange):
        assert not model.objects.exists()
    tasks.run_comparison(pair.pk)  # مهمة متأخرة


# ---------------------------------------------------------------- العرض والتصدير
def test_filters(login, world, pair):
    client = login("viewer")
    cases = {
        "": {"OLD", "NEW", "m_a"},
        "action=added": {"NEW"},
        "kind=mapping": {"m_a"},
        "q=lower": {"m_a"},  # داخل الفروق
        "q=ol": {"OLD"},
        "action=x&kind=y": {"OLD", "NEW", "m_a"},
    }
    for query, expected in cases.items():
        rows = client.get(f"{url('detail', world, pair.pk)}?{query}").context["object_list"]
        assert {i.name for i in rows} == expected, query


def test_item_page_marks_the_difference_and_links_both_sides(login, world, pair):
    item = pair.items.get(kind="mapping")
    response = login("viewer").get(url("item", world, pair.pk, item.pk))
    body = response.content.decode()
    assert "<mark>UPPER</mark>(A)" in body and "<mark>LOWER</mark>(A)" in body
    assert [(label, m.upload_id) for label, m in response.context["links"]] == [
        ("قبل", pair.left_id),
        ("بعد", pair.right_id),
    ]
    added = pair.items.get(action="added")
    body = login("viewer").get(url("item", world, pair.pk, added.pk)).content.decode()
    assert "موجود في الملف الثاني فقط" in body


def test_changed_shared_item_lists_who_uses_it(login, world):
    def build(expression):
        shared = transformation("EXP_S", "Expression", port("O", "OUTPUT", expression))
        user = tag("MAPPING", instance("EXP_S"), NAME="m_user")
        return document(shared, user, tag("MAPPING", NAME="m_other"))

    result = compare(world, analyzed(world, build("1")), analyzed(world, build("2")))
    assert items(result) == {("transformation", "EXP_S"): "changed"}
    page = url("item", world, result.pk, result.items.get().pk)
    assert [m.name for m in login("viewer").get(page).context["used_by"]] == ["m_user"]


def test_text_from_xml_is_escaped(login, world):
    left = analyzed(world, version("A", name=SCRIPT))
    right = analyzed(world, version(f"'{SCRIPT}' || {SCRIPT}", name=SCRIPT))
    result = compare(world, left, right)
    client = login("viewer")
    for page in (
        url("detail", world, result.pk),
        url("item", world, result.pk, result.items.get().pk),
    ):
        body = client.get(page).content.decode()
        assert SCRIPT not in body and "&lt;script&gt;" in body


def test_export(login, world):
    left, right = analyzed(world, version("A")), analyzed(world, version("=1+1"))
    result = compare(world, left, right)
    book = book_of(login("viewer").get(url("export", world, result.pk)))
    assert rows_of(book, "العناصر") == [["معدّل", "Mapping", "F", "m_a", 1]]
    (row,) = rows_of(book, "الفروق")
    assert row[3:] == ["معدّل", "منفذ", "EXP.O", "التعبير", "A", "=1+1"]
    assert book["الفروق"]["I2"].data_type == "s"
    assert AuditLog.objects.filter(action="exported").count() == 1
    empty = book_of(login("viewer").get(url("export", world, result.pk, action="added")))
    assert rows_of(empty, "العناصر") == rows_of(empty, "الفروق") == []


def test_queries_do_not_grow(login, world, pair):
    client = login("viewer")
    with CaptureQueriesContext(connection) as few:
        client.get(url("detail", world, pair.pk))
    many_tables = [table("TARGET", f"T{n}", "A") for n in range(40)]
    big = compare(world, pair.left, analyzed(world, version("Z", folder=many_tables)))
    with CaptureQueriesContext(connection) as many:
        assert len(client.get(url("detail", world, big.pk)).context["object_list"]) > 40
    assert len(many) == len(few)
