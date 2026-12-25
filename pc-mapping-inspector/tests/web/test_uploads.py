import hashlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Barrier

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from django_q.models import OrmQ, Schedule

from audit.models import AuditLog
from core.lineage import LineageAnalyzer
from core.parser import COUNTED, parse_file
from inspector import models as results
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
from uploads import services, storage, tasks
from uploads.models import Status, Upload

FIXTURE = Path(__file__).parents[1] / "fixtures" / "customers.xml"
CONTENT = FIXTURE.read_bytes()
RESULT_MODELS = (
    results.Folder,
    results.Mapping,
    results.Transformation,
    results.Port,
    results.Instance,
    results.Connector,
    results.LineageNode,
    results.LineageEdge,
    results.FieldLineage,
    results.Diagnostic,
)


def xml(content=CONTENT, name="export.xml"):
    return SimpleUploadedFile(name, content)


def post(client, world, content=CONTENT, name="export.xml", project=None, **headers):
    page = reverse("uploads:create", args=[(project or world.one).pk])
    data = {"file": xml(content, name), "environment": "dev", "version": "1"}
    return client.post(page, data, headers=headers)


def create(world, content=CONTENT, project=None):
    return services.create_upload(
        project=project or world.one,
        user=world.editor,
        file=xml(content),
        environment="dev",
        version="",
    )


def analyzed(world, content=CONTENT):
    upload = create(world, content)
    tasks.process_upload(upload.pk)
    upload.refresh_from_db()
    return upload


def row_counts(upload):
    return {m.__name__: m.objects.filter(upload_id=upload.pk).count() for m in RESULT_MODELS}


def stored():
    root = storage.path("0" * 32).parent
    return {p.name for p in root.iterdir()} if root.exists() else set()


# ---------------------------------------------------------------------- الرفع
def test_upload_is_stored_privately_and_queued(login, world, settings):
    response = post(login("editor"), world, name="../../etc/تصدير.xml")
    upload = Upload.objects.get(status=Status.QUEUED)
    assert response.url == reverse("uploads:detail", args=[world.one.pk, upload.pk])
    assert upload.original_name == "تصدير.xml"
    assert upload.sha256 == hashlib.sha256(CONTENT).hexdigest()
    assert OrmQ.objects.count() == 1
    file = settings.UPLOAD_ROOT / upload.stored_name
    assert file.read_bytes() == CONTENT
    assert file.stat().st_mode & 0o777 == 0o600
    assert "تصدير" not in upload.stored_name
    assert AuditLog.objects.get(action="upload_created").username == "editor"


def test_viewer_cannot_upload(login, world):
    assert login("viewer").get(reverse("uploads:create", args=[world.one.pk])).status_code == 403
    assert post(login("viewer"), world).status_code == 403
    assert stored() == set()


def test_same_content_is_detected_per_project(login, world):
    client = login("admin")
    first = post(client, world)
    again = post(client, world, name="renamed.xml")
    assert again.url == first.url
    assert "مرفوع من قبل" in client.get(again.url).content.decode()
    assert len(stored()) == 1
    assert OrmQ.objects.count() == 1
    assert post(client, world, project=world.two).url != first.url


@pytest.mark.django_db(transaction=True)
def test_same_file_uploaded_twice_at_once(world):
    barrier = Barrier(2)

    def run(_):
        try:
            barrier.wait()
            return create(world).pk
        except services.DuplicateUpload as duplicate:
            return duplicate.upload.pk
        finally:
            connection.close()

    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(run, range(2))
    assert first == second
    assert len(stored()) == 1


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"PK\x03\x04 not xml", "ليس XML"),
        (b"<html><body/></html>", "POWERMART"),
        (b'<!DOCTYPE POWERMART [<!ENTITY x SYSTEM "file:///etc/passwd">]><POWERMART/>', "كيانات"),
        (b"", "فارغ"),
    ],
)
def test_bad_content_is_rejected_whatever_the_extension(login, world, content, message):
    response = post(login("editor"), world, content, accept="application/json")
    assert response.status_code == 422
    assert message in response.json()["errors"][0]
    assert stored() == set() and OrmQ.objects.count() == 0


def test_size_limit(login, world, settings):
    settings.UPLOAD_MAX_BYTES = 1000
    response = post(login("editor"), world, accept="application/json")
    assert response.status_code == 422
    assert "أكبر من الحد" in response.json()["errors"][0]
    settings.UPLOAD_MAX_BYTES = len(CONTENT)
    assert post(login("editor"), world, accept="application/json").status_code == 200


def test_file_is_removed_when_the_database_fails(world, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError

    monkeypatch.setattr(services, "async_task", broken)
    with pytest.raises(RuntimeError):
        create(world)
    assert stored() == set()
    assert not Upload.objects.filter(status=Status.QUEUED).exists()


# --------------------------------------------------------------------- التحليل
def test_saved_rows_match_the_file(world):
    upload = analyzed(world)
    assert (upload.status, upload.attempts, upload.error) == (Status.DONE, 1, "")
    parsed = parse_file(FIXTURE)
    xml_counts = Counter({t: parsed.xml_counts[t] for t in COUNTED})
    rows = row_counts(upload)
    assert rows["Folder"] == xml_counts["FOLDER"]
    assert rows["Mapping"] == xml_counts["MAPPING"] + xml_counts["MAPPLET"]
    assert rows["Instance"] == xml_counts["INSTANCE"]
    assert rows["Connector"] == xml_counts["CONNECTOR"]
    tables = xml_counts["SOURCE"] + xml_counts["TARGET"]
    assert rows["Transformation"] == xml_counts["TRANSFORMATION"] + tables
    fields = xml_counts["SOURCEFIELD"] + xml_counts["TARGETFIELD"]
    assert rows["Port"] == xml_counts["TRANSFORMFIELD"] + fields
    assert upload.element_counts["MAPPING"] == 1


def test_saved_lineage_equals_the_computed_lineage(world):
    upload = analyzed(world)
    (computed,) = LineageAnalyzer(parse_file(FIXTURE))
    nodes = {n.pk: n for n in results.LineageNode.objects.filter(upload=upload)}

    def key(pk):
        return nodes[pk].kind, nodes[pk].path, nodes[pk].port

    saved = {
        nodes[f.node_id].port: (f.status, {key(o) for o in f.origins}, {key(c) for c in f.controls})
        for f in results.FieldLineage.objects.filter(upload=upload)
    }
    expected = {
        f.target.port: (
            str(f.status),
            {(str(o.kind), "/".join(o.node.path), o.node.port) for o in f.origins},
            {(str(o.kind), "/".join(o.node.path), o.node.port) for o in f.controls},
        )
        for f in computed.fields
    }
    assert saved == expected
    mapping = results.Mapping.objects.get(upload=upload, name="m_DIM_CUSTOMER")
    assert (mapping.fields_complete, mapping.fields_unconnected) == (8, 1)
    assert mapping.edges.count() == computed.graph.number_of_edges()
    assert mapping.edges.exclude(source__mapping=mapping, target__mapping=mapping).count() == 0


def test_instances_point_to_resolved_definitions(world):
    upload = analyzed(world)
    instances = {i.name: i for i in results.Instance.objects.filter(mapping__name="m_DIM_CUSTOMER")}
    assert instances["CUSTOMERS"].transformation.name == "CUSTOMERS"  # عبر Shortcut
    assert instances["CUSTOMERS"].transformation.folder.name == "SHARED_OBJECTS"
    assert instances["LKP_COUNTRY"].transformation.reusable
    assert instances["mplt_CLEAN"].mapplet.name == "mplt_CLEAN"
    nested = results.Instance.objects.get(upload=upload, name="mplt_ROUND1")
    assert nested.mapplet.name == "mplt_ROUND"


def test_expressions_and_special_characters_survive_copy(world):
    expression = "A || '\t\\N\\.' || CHR(10)\n-- \"تعليق\" \\"
    content = document(transformation("E", "Expression", port("O", "OUTPUT", expression)))
    upload = analyzed(world, content.replace(b"\n", b"&#10;").replace(b"\t", b"&#9;"))
    assert results.Port.objects.get(upload=upload).expression == expression


def test_credentials_never_reach_the_database(world, caplog):
    connection_text = "'Server=x;PWD=S3cret;'"
    content = document(
        table("TARGET", "T", "X", "Y", "Z", "W", DESCRIPTION="password='S3cret'"),
        tag(
            "MAPPING",
            transformation(
                "E",
                "Expression",
                port("O1", "OUTPUT", connection_text),
                port("O2", "OUTPUT", f"UPPER({connection_text})"),
                port("DB_PASSWORD", "OUTPUT", "'S3cret'", DEFAULTVALUE="S3cret"),
                port("O4", "OUTPUT", "$$PASSWORD"),
                tag("GROUP", NAME="G", EXPRESSION=f"A = {connection_text}"),
                attribute("Sql Query", "select 1 -- https://u:S3cret@h/"),
                attribute("Connection Password", "S3cret"),
            ),
            instance("E"),
            instance("T", "TARGET"),
            connect("E.O1 > T.X", "E.O2 > T.Y", "E.DB_PASSWORD > T.Z", "E.O4 > T.W"),
            tag("MAPPINGVARIABLE", NAME="$$PASSWORD", DEFAULTVALUE="S3cret"),
            NAME="m",
            DESCRIPTION="connect scott/S3cret@orcl",
        ),
    )
    upload = analyzed(world, content)
    assert upload.status == Status.DONE
    with connection.cursor() as cursor:
        for model in RESULT_MODELS:
            cursor.execute(f'SELECT t::text FROM "{model._meta.db_table}" t')
            assert "S3cret" not in str(cursor.fetchall()), model
    assert "S3cret" not in caplog.text


def test_file_broken_past_its_header_fails_with_a_reason_and_no_rows(login, world):
    upload = analyzed(world, CONTENT[: len(CONTENT) // 2])
    assert upload.status == Status.FAILED
    assert "غير سليم" in upload.error
    assert set(row_counts(upload).values()) == {0}
    page = login("viewer").get(reverse("uploads:detail", args=[world.one.pk, upload.pk]))
    assert upload.error in page.content.decode()


def test_failure_during_saving_keeps_the_previous_results(world, monkeypatch, caplog):
    upload = analyzed(world)
    before = row_counts(upload)
    assert services.request_analysis(upload)

    def import_then_break(upload_id, parsed):
        real(upload_id, parsed)
        raise RuntimeError("secret row content")

    real = tasks.import_parsed
    monkeypatch.setattr(tasks, "import_parsed", import_then_break)
    tasks.process_upload(upload.pk)
    upload.refresh_from_db()
    assert (upload.status, upload.error) == (Status.FAILED, tasks.UNEXPECTED)
    assert row_counts(upload) == before
    assert upload.analyzed_at is not None
    assert "secret row content" not in caplog.text


def test_reanalysis_replaces_rows(login, world):
    upload = analyzed(world)
    before = row_counts(upload)
    url = reverse("uploads:analyze", args=[world.one.pk, upload.pk])
    assert login("viewer").post(url).status_code == 403
    login("editor").post(url)
    tasks.process_upload(upload.pk)
    upload.refresh_from_db()
    assert (upload.status, upload.attempts) == (Status.DONE, 2)
    assert row_counts(upload) == before


def test_redelivered_task_does_nothing(world):
    upload = analyzed(world)
    tasks.process_upload(upload.pk)
    tasks.process_upload(10**9)
    upload.refresh_from_db()
    assert upload.attempts == 1


def test_deleting_during_analysis_discards_the_results(world, monkeypatch):
    upload = create(world)
    real = tasks.parse_file

    def parse_and_delete(path):
        services.request_deletion(upload)
        return real(path)

    monkeypatch.setattr(tasks, "parse_file", parse_and_delete)
    tasks.process_upload(upload.pk)
    upload.refresh_from_db()
    assert upload.status == Status.DELETING
    assert set(row_counts(upload).values()) == {0}


# --------------------------------------------------------------- الحذف والصيانة
def test_delete_removes_rows_and_file_of_that_upload_only(login, world):
    upload = analyzed(world)
    other = analyzed(world, document(table("SOURCE", "S", "A")))
    url = reverse("uploads:delete", args=[world.one.pk, upload.pk])
    assert login("editor").post(url).status_code == 403
    login("admin").post(url)
    detail = reverse("uploads:detail", args=[world.one.pk, upload.pk])
    assert login("admin").get(detail).status_code == 404
    tasks.delete_upload(upload.pk)
    assert not Upload.objects.filter(pk=upload.pk).exists()
    assert set(row_counts(upload).values()) == {0}
    assert row_counts(other)["Port"] == 1
    assert stored() == {other.stored_name}


def test_project_deletion_removes_everything(world):
    upload = analyzed(world)
    world.one.is_deleting = True
    world.one.save()
    tasks.delete_project(world.one.pk)
    assert not Upload.objects.filter(project_id=world.one.pk).exists()
    assert set(row_counts(upload).values()) == {0}
    assert stored() == set()


def test_expired_file_is_removed_and_can_be_restored(
    world, settings, django_capture_on_commit_callbacks
):
    upload = analyzed(world)
    tasks.maintenance()
    assert len(stored()) == 1
    old = timezone.now() - timedelta(days=settings.UPLOAD_RETENTION_DAYS + 1)
    Upload.objects.filter(pk=upload.pk).update(finished_at=old)
    with django_capture_on_commit_callbacks(execute=True):
        tasks.maintenance()
    upload.refresh_from_db()
    assert (upload.stored_name, upload.status) == ("", Status.DONE)
    assert row_counts(upload)["Port"] > 0
    assert AuditLog.objects.filter(action="file_expired", target="export.xml").exists()
    assert not services.request_analysis(upload)
    with pytest.raises(services.DuplicateUpload) as duplicate:
        create(world)
    assert duplicate.value.upload.pk == upload.pk
    assert stored() == {duplicate.value.upload.stored_name}


def test_stalled_analysis_becomes_retryable(world, settings):
    upload = create(world)
    long_ago = timezone.now() - timedelta(minutes=settings.PROCESSING_TIMEOUT_MINUTES + 6)
    Upload.objects.filter(pk=upload.pk).update(status=Status.PROCESSING, started_at=long_ago)
    tasks.maintenance()
    upload.refresh_from_db()
    assert (upload.status, upload.error) == (Status.FAILED, tasks.STALLED)
    assert upload.can_analyze


def test_orphan_files_are_removed_after_a_day(world):
    import os

    upload = create(world)
    orphan, recent = "a" * 32, "b" * 32
    for name in (orphan, recent):
        storage.path(name).write_bytes(b"x")
    for name in (orphan, upload.stored_name):
        os.utime(storage.path(name), (0, 0))
    tasks.maintenance()
    assert stored() == {recent, upload.stored_name}


def test_maintenance_is_scheduled(db):
    assert Schedule.objects.filter(func="uploads.tasks.maintenance").count() == 1


def test_storage_name_cannot_escape_the_folder():
    with pytest.raises(ValueError):
        storage.path("../../etc/passwd")


# --------------------------------------------------------------------- الصفحات
def test_upload_of_another_project_is_not_reachable_through_mine(login, world):
    other = create(world, project=world.two)
    client = login("editor")
    for name, method in (("detail", "get"), ("analyze", "post")):
        url = reverse(f"uploads:{name}", args=[world.one.pk, other.pk])
        assert getattr(client, method)(url).status_code == 404


def test_polling_stops_when_nothing_is_active(login, world):
    page = reverse("uploads:list", args=[world.one.pk])
    client = login("viewer")
    assert "hx-trigger" not in client.get(page).content.decode()
    upload = create(world)
    fragment = client.get(page, headers={"HX-Request": "true"}).content.decode()
    assert "hx-trigger" in fragment and "<html" not in fragment
    detail = reverse("uploads:detail", args=[world.one.pk, upload.pk])
    assert "hx-trigger" in client.get(detail).content.decode()
    tasks.process_upload(upload.pk)
    finished = client.get(detail, headers={"HX-Request": "true"}).content.decode()
    assert "hx-trigger" not in finished and "data-reload" in finished


def test_diagnostics_are_filtered_and_escaped(login, world):
    payload = "<script>alert(1)</script>"
    content = document(
        tag("MAPPING", tag("ODD"), NAME=payload), tag("SOURCE", tag("SOURCEFIELD"), NAME="S")
    )
    upload = analyzed(world, content)
    url = reverse("uploads:detail", args=[world.one.pk, upload.pk])
    page = login("viewer").get(url).content.decode()
    assert payload not in page and "&lt;script&gt;" in page
    filtered = login("viewer").get(url, {"code": "missing_attribute"})
    assert {d.code for d in filtered.context["object_list"]} == {"missing_attribute"}


def test_detail_page_query_count_does_not_grow(login, world, django_assert_max_num_queries):
    upload = analyzed(world, document(*(tag("SOURCE") for _ in range(120))))
    client = login("viewer")
    with django_assert_max_num_queries(12):
        client.get(reverse("uploads:detail", args=[world.one.pk, upload.pk]))
