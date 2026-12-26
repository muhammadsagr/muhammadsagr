from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django_q.models import OrmQ

from audit.models import AuditLog
from core.rules_engine import RULES
from inspector.models import Mapping
from rules import checks
from rules.forms import NamingForm
from rules.models import Check, Decision, Finding, Rule
from tests.core.builders import attribute, document, instance, port, tag, transformation
from tests.web.test_inspector import SCRIPT, book_of, rows_of
from tests.web.test_uploads import analyzed, create
from uploads import tasks


def bad_file(*extra, literal="10.1.1.1", name="bad"):
    """Mapping فيه: اسمان مخالفان، ووصف غائب، وقيمة ثابتة، وعنصر معزول."""
    item = transformation("X", "Expression", port("O", "OUTPUT", f"'{literal}'"), *extra)
    return document(tag("MAPPING", item, instance("X"), NAME=name))


def url(name, world, *args, **query):
    return reverse(f"rules:{name}", args=[world.one.pk, *args], query=query)


def found(upload, **filters):
    rows = Finding.objects.filter(upload=upload, **filters)
    return {(f.message, f.object_name) for f in rows}


ALL_BAD = {
    ("naming", "bad"),
    ("naming", "X"),
    ("description", "bad"),
    ("literal_ip", "X"),
    ("isolated", "X"),
}


@pytest.fixture
def upload(world):
    return analyzed(world, bad_file())


# ------------------------------------------------------------------------ الفحص
def test_analysis_ends_with_findings(world, upload):
    assert found(upload) == ALL_BAD
    item = Finding.objects.get(message="literal_ip")
    assert (item.field, item.detail, item.status) == ("O", "10.1.1.1", "open")
    assert item.mapping.name == "bad" and item.instance.name == "X"
    assert item.folder == "F" and item.object_type == "Expression"
    assert Check.objects.filter(upload=upload).exists()


def test_synthetic_customers_file_matches_a_hand_written_list(world):
    upload = analyzed(world)
    assert found(upload) == {
        ("description", "mplt_ROUND"),
        ("description", "mplt_CLEAN"),
        ("description", "wf_DIM"),
        ("targets", "DIM_CUSTOMER"),
    }
    assert Finding.objects.get(message="targets").detail == "NOTES"


def test_session_finding_opens_its_mapping(world):
    session = tag("SESSION", NAME="load", MAPPINGNAME="m_a")
    upload = analyzed(world, document(tag("MAPPING", NAME="m_a", DESCRIPTION="d"), session))
    assert Finding.objects.get(upload=upload).mapping.name == "m_a"


def test_secret_is_reported_but_never_stored(login, world):
    extra = attribute("Connection Password", "hunter2"), port("P", "OUTPUT", "'pwd=hunter3;'")
    upload = analyzed(world, bad_file(*extra))
    fields = Finding.objects.filter(upload=upload, rule="credentials").values_list("field")
    assert {f for (f,) in fields} == {"Connection Password", "P"}
    body = login("viewer").get(url("findings", world, status="all")).content.decode()
    assert "بيانات اعتماد" in body and "hunter" not in body


def test_check_runs_once_per_rule_set_and_survives_repeats(world, upload):
    first = Check.objects.get().checked_at
    checks.check_upload(upload.pk)
    assert Check.objects.get().checked_at == first
    Rule.objects.create(project=world.one, code="naming", enabled=False, severity=1)
    checks.check_upload(upload.pk)
    assert found(upload) == {f for f in ALL_BAD if f[0] != "naming"}
    checks.check_upload(10**9)


def test_failed_check_keeps_the_analysis_and_previous_findings(world, upload, monkeypatch, caplog):
    Rule.objects.create(project=world.one, code="naming", enabled=False, severity=1)

    def explode(*args):
        raise RuntimeError("SELECT secret")

    monkeypatch.setattr(checks, "Checker", explode)
    checks.check_upload(upload.pk)
    assert found(upload) == ALL_BAD
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text
    OrmQ.objects.all().delete()
    tasks.maintenance()
    assert OrmQ.objects.count() == 1


def test_maintenance_queues_only_outdated_uploads(world, upload):
    OrmQ.objects.all().delete()
    tasks.maintenance()
    assert OrmQ.objects.count() == 0
    Check.objects.all().delete()  # كملف حُلل قبل إضافة القواعد
    tasks.maintenance()
    assert OrmQ.objects.count() == 1


def test_deleting_an_upload_removes_its_findings(world, upload):
    type(upload).objects.filter(pk=upload.pk).update(status="deleting")
    tasks.delete_upload(upload.pk)
    assert not Finding.objects.exists() and not Check.objects.exists()


# ----------------------------------------------------------------------- القرار
def decide(client, world, *findings, query=None, **data):
    ids = [f.pk for f in findings]
    target = url("decide", world, **(query or {}))
    return client.post(target, {"finding": ids, "status": "accepted", **data}, follow=True)


def test_accepting_needs_a_reason(login, world, upload):
    item = Finding.objects.get(message="literal_ip")
    for reason in ("", "   "):
        response = decide(login("editor"), world, item, reason=reason)
        assert "اكتب سبب قبول المخالفة" in response.content.decode()
    assert not Decision.objects.exists()
    response = decide(
        login("editor"), world, item, reason="خادم اختبار", query={"rule": "literals"}
    )
    assert response.redirect_chain[-1][0].endswith("?rule=literals")
    item.refresh_from_db()
    assert item.status == "accepted"
    entry = AuditLog.objects.get(action="findings_decided")
    assert entry.details == {"status": "accepted", "reason": "خادم اختبار", "count": 1}
    assert entry.user == world.editor
    page = login("viewer").get(url("findings", world, status="accepted")).content.decode()
    assert "خادم اختبار" in page


def test_database_also_rejects_acceptance_without_reason(world, upload):
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError), transaction.atomic():
        chosen = Finding.objects.filter(message="literal_ip")
        checks.decide(world.one, world.editor, chosen, "accepted", "")


def test_decisions_survive_reanalysis_and_reach_later_files(login, world, upload):
    decide(login("editor"), world, Finding.objects.get(message="literal_ip"), reason="ok")
    decide(login("editor"), world, Finding.objects.get(message="isolated"), status="resolved")
    type(upload).objects.filter(pk=upload.pk).update(status="queued")
    tasks.process_upload(upload.pk)
    assert found(upload, status="accepted") == {("literal_ip", "X")}
    assert found(upload, status="resolved") == {("isolated", "X")}

    later = analyzed(world, bad_file(attribute("A", "b")))
    assert found(later, status="accepted") == {("literal_ip", "X")}
    assert found(later, returned=True) == {("isolated", "X")}  # عولجت ثم ظهرت من جديد
    assert found(later, status="open", returned=True) == {("isolated", "X")}

    changed = analyzed(world, bad_file(literal="10.1.1.2"))
    assert ("literal_ip", "X") in found(changed, status="open")  # قيمة أخرى لم تُقبل


def test_reopening_and_deciding_again(login, world, upload):
    item = Finding.objects.get(message="isolated")
    client = login("editor")
    decide(client, world, item, status="resolved")
    later = analyzed(world, bad_file(attribute("A", "b")))
    again = Finding.objects.get(upload=later, message="isolated")
    decide(client, world, again, reason="مقصود")
    assert found(later, returned=True) == set()
    assert set(Finding.objects.filter(message="isolated").values_list("status", flat=True)) == {
        "accepted"
    }
    decide(client, world, again, status="open", query={"status": "accepted"})
    item.refresh_from_db()
    assert item.status == "open"
    assert Decision.objects.count() == 1


def test_everything_means_what_the_filter_shows(login, world, upload):
    client = login("editor")
    decide(client, world, query={"rule": "naming"}, everything="on", reason="قديم")
    assert found(upload, status="accepted") == {("naming", "bad"), ("naming", "X")}
    assert "لم تختر أي مخالفة" in decide(client, world, reason="x").content.decode()
    assert Decision.objects.count() == 2


def test_decision_stays_inside_the_project(login, world, upload):
    ours = Finding.objects.get(message="literal_ip")
    target = reverse("rules:decide", args=[world.two.pk])
    data = {"finding": [ours.pk], "status": "accepted", "reason": "x"}
    login("outsider").post(target, data)
    login("outsider").post(f"{target}?upload={upload.pk}", {**data, "everything": "on"})
    assert not Decision.objects.exists()
    assert login("viewer").post(url("decide", world), data).status_code == 403
    assert found(upload, status="open") == ALL_BAD


# ---------------------------------------------------------------- القائمة والتصدير
def test_list_filters(login, world, upload):
    client = login("viewer")
    mapping = Mapping.objects.get(upload=upload)
    cases = {
        "": ALL_BAD,
        "severity=2": {("literal_ip", "X")},
        "severity=3": set(),
        "rule=naming": {("naming", "bad"), ("naming", "X")},
        "q=10.1.1": {("literal_ip", "X")},
        f"mapping={mapping.pk}": ALL_BAD,
        "mapping=999999": set(),
        "status=accepted": set(),
        "status=returned": set(),
        "status=nope&severity=x&rule=y&mapping=z&upload=q": ALL_BAD,
    }
    for query, expected in cases.items():
        rows = client.get(f"{url('findings', world)}?{query}").context["findings"]
        assert {(f.message, f.object_name) for f in rows} == expected, query


def test_viewer_sees_no_controls(login, world, upload):
    page = url("findings", world)
    assert 'name="finding"' in login("editor").get(page).content.decode()
    assert 'name="finding"' not in login("viewer").get(page).content.decode()


def test_text_from_xml_is_escaped(login, world):
    analyzed(world, bad_file(attribute("Sql Query", SCRIPT), literal=f"/a/{SCRIPT}", name=SCRIPT))
    body = login("editor").get(url("findings", world)).content.decode()
    assert SCRIPT not in body and "&lt;script&gt;alert(1)" in body


def test_queries_do_not_grow_with_rows(login, world):
    client = login("viewer")
    analyzed(world, bad_file())
    with CaptureQueriesContext(connection) as few:
        client.get(url("findings", world))
    items = [transformation(f"X{n}", "Expression") for n in range(40)]
    analyzed(world, document(tag("MAPPING", *items, NAME="big")))
    with CaptureQueriesContext(connection) as many:
        assert len(client.get(url("findings", world)).context["findings"]) == 42
    assert len(many) == len(few)


def test_export_follows_the_filter_and_writes_text(login, world):
    upload = analyzed(world, bad_file(attribute("Sql Query", "=cmd|' /C calc'!A0")))
    chosen = Finding.objects.filter(upload=upload, message="literal_ip")
    checks.decide(world.one, world.editor, chosen, "accepted", "=1+1")
    book = book_of(login("viewer").get(url("export", world, status="all")))
    rows = {(r[2], r[6]): r for r in rows_of(book, "المخالفات")}
    assert len(rows) == 6
    row = next(r for r in rows.values() if r[8] == "10.1.1.1")
    assert row[9:12] == ["مقبولة", "=1+1", world.editor.display_name]
    kinds = {c.data_type for r in book["المخالفات"].iter_rows() for c in r if c.value is not None}
    assert kinds == {"s"}
    assert AuditLog.objects.get(action="exported").target == "findings"
    assert len(rows_of(book_of(login("viewer").get(url("export", world))), "المخالفات")) == 5


def test_dashboard_counts_open_findings_of_the_latest_file(login, world, upload):
    page = reverse("projects:dashboard", args=[world.one.pk])
    totals = login("viewer").get(page).context["totals"]
    assert [(s.name, n) for s, n in totals] == [("HIGH", 0), ("MEDIUM", 1), ("LOW", 4)]


# --------------------------------------------------------------------- القواعد
def test_editing_a_rule_rechecks_every_file(login, world, upload):
    client, page = login("editor"), url("update", world, "literals")
    form = client.get(page).context["form"]
    assert "9999-12-31" in form["allowed"].value()
    OrmQ.objects.all().delete()
    data = {"enabled": "on", "severity": 3, "categories": ["url"], "words": "10.1\n\n10.1"}
    assert client.post(page, data).status_code == 302
    rule = Rule.objects.get()
    assert rule.params == {"categories": ["url"], "words": ["10.1"], "allowed": []}
    assert rule.updated_by == world.editor
    entry = AuditLog.objects.get(action="rule_changed")
    assert entry.details["before"]["severity"] == "medium"
    assert entry.details["after"]["severity"] == "high"
    assert OrmQ.objects.count() == 1

    assert "ينتظر هذا الملف الفحص" in client.get(url("findings", world)).content.decode()
    state = client.get(url("state", world), headers={"HX-Request": "true"}).content.decode()
    assert "hx-get" in state and "data-reload" not in state
    checks.check_upload(upload.pk)
    state = client.get(url("state", world), headers={"HX-Request": "true"}).content.decode()
    assert "hx-get" not in state and "data-reload" in state
    assert "data-reload" not in client.get(url("findings", world)).content.decode()
    item = Finding.objects.get(rule="literals")
    assert (item.message, item.severity) == ("literal_word", 3)


@pytest.mark.parametrize("code", RULES)
def test_saving_a_rule_unchanged_changes_nothing(login, world, code):
    client, page = login("editor"), url("update", world, code)
    form = client.get(page).context["form"]
    data = {name: form[name].value() for name in form.fields}
    data = {k: v for k, v in data.items() if v is not False}
    client.post(page, data)
    assert not Rule.objects.exists()


def test_rules_are_separate_between_projects(login, world, upload):
    Rule.objects.create(project=world.two, code="naming", enabled=False, severity=1)
    Check.objects.all().delete()
    checks.check_upload(upload.pk)
    assert found(upload) == ALL_BAD


def test_viewer_reads_rules_but_cannot_edit(login, world):
    client = login("viewer")
    body = client.get(url("list", world)).content.decode()
    assert "بادئات التسمية" in body and url("update", world, "naming") not in body
    assert client.get(url("update", world, "naming")).status_code == 403
    assert client.post(url("update", world, "naming"), {"severity": 1}).status_code == 403
    assert not Rule.objects.exists()


def test_unknown_rule_is_404(login, world):
    assert login("editor").get(url("update", world, "nope")).status_code == 404


@pytest.mark.parametrize(
    ("text", "result"),
    [
        ("Filter: FIL_, F_\n\n Java :JV_", {"Filter": ["FIL_", "F_"], "Java": ["JV_"]}),
        ("Filter", None),
        ("Filter:", None),
        (": X_", None),
        ("Filter: A_\nfilter: B_", None),
        ("\n".join(f"T{n}: P_" for n in range(201)), None),
        ("", {}),
    ],
)
def test_naming_prefix_text(text, result):
    form = NamingForm({"severity": 1, "prefixes": text})
    assert form.is_valid() == (result is not None)
    if result is not None:
        assert form.params()["prefixes"] == result


def test_resolved_before_upload_time_is_what_counts(world, upload):
    chosen = Finding.objects.filter(message="isolated")
    checks.decide(world.one, world.editor, chosen, "resolved", "")
    Decision.objects.update(decided_at=timezone.now() - timedelta(days=1))
    Check.objects.all().delete()
    checks.check_upload(upload.pk)
    assert found(upload, returned=True) == {("isolated", "X")}


def test_same_finding_in_another_project_keeps_its_status(world, upload):
    theirs = create(world, bad_file(), project=world.two)
    tasks.process_upload(theirs.pk)
    chosen = Finding.objects.filter(upload=upload)
    checks.decide(world.one, world.editor, chosen, "accepted", "x")
    assert found(upload, status="accepted") == ALL_BAD
    assert found(theirs, status="open") == ALL_BAD
    Check.objects.filter(upload=theirs).delete()
    checks.check_upload(theirs.pk)
    assert found(theirs, status="open") == ALL_BAD


def test_repeated_finding_is_listed_once(world):
    twice = attribute("Sql Query", "select 1"), attribute("Sql Query", "select 1")
    upload = analyzed(world, bad_file(*twice))
    assert Finding.objects.filter(upload=upload, message="sql_query").count() == 1


def test_reanalysis_with_a_broken_check_leaves_no_stale_findings(world, upload, monkeypatch):
    monkeypatch.setattr(checks, "Checker", None)
    type(upload).objects.filter(pk=upload.pk).update(status="queued")
    tasks.process_upload(upload.pk)
    upload.refresh_from_db()
    assert upload.status == "done"
    # صفوف الـ Mappings استُبدلت، فالمخالفات القديمة تشير إلى ما لم يعد موجوداً
    assert not Finding.objects.exists() and not Check.objects.exists()


def test_dashboard_leaves_out_what_was_decided(login, world, upload):
    chosen = Finding.objects.filter(rule="naming")
    checks.decide(world.one, world.editor, chosen, "accepted", "x")
    page = reverse("projects:dashboard", args=[world.one.pk])
    assert [n for _, n in login("viewer").get(page).context["totals"]] == [0, 1, 2]
