import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django_q.models import OrmQ

from audit.models import AuditLog
from core.complexity import FACTORS, default_weights
from inspector.importer import delete_results
from rules import checks
from rules.models import ComplexityScore, ComplexityWeights
from tests.core.builders import document, instance, tag, transformation
from tests.web.test_inspector import SCRIPT, book_of, rows_of
from tests.web.test_uploads import analyzed
from uploads import tasks


def portfolio(name="m_easy"):
    """بسيط، ومتوسط فيه Java داخل Mapplet، ومعقد فيه 4 Java وSQL في الـ Session."""

    def mapping(name, count):
        java = [transformation(f"J{n}", "Java") for n in range(count)]
        return tag("MAPPING", *java, *(instance(f"J{n}") for n in range(count)), NAME=name)

    inner = tag("MAPPLET", transformation("J", "Java"), instance("J"), NAME="mplt_java")
    outer = tag("MAPPLET", instance("I", "MAPPLET", ref="mplt_java"), NAME="mplt_outer")
    user = tag("MAPPING", instance("U", "MAPPLET", ref="mplt_outer"), NAME="m_middle")
    override = tag(
        "SESSTRANSFORMATIONINST",
        tag("ATTRIBUTE", NAME="Sql Query", VALUE="x"),
        SINSTANCENAME="SQ",
    )
    session = tag("SESSION", override, NAME="s", MAPPINGNAME="m_hard")
    return document(outer, inner, tag("MAPPING", NAME=name), user, mapping("m_hard", 4), session)


@pytest.fixture
def upload(world):
    return analyzed(world, portfolio())


def url(name, world, **query):
    return reverse(f"rules:{name}", args=[world.one.pk], query=query)


def test_scores_match_hand_written_values(world, upload):
    rows = {s.mapping.name: s for s in ComplexityScore.objects.select_related("mapping")}
    assert {n: (s.points, s.level) for n, s in rows.items()} == {
        "m_easy": (0, 1),
        "m_middle": (15, 2),  # 2×Mapplet بنقطتين، وتحويل بنقطة، وJava بعشر
        "m_hard": (49, 3),  # 4×11، وSQL الـ Session بخمس
    }
    assert rows["m_hard"].reasons == [
        ["custom", 4, 40],
        ["session_sql", 1, 5],
        ["transformations", 4, 4],
    ]


def test_page_lists_the_hardest_first_with_reasons(login, world, upload):
    response = login("viewer").get(url("assessment", world))
    assert [s.mapping.name for s in response.context["object_list"]] == [
        "m_hard",
        "m_middle",
        "m_easy",
    ]
    assert [(level.name, n) for level, n in response.context["levels"]] == [
        ("COMPLEX", 1),
        ("MEDIUM", 1),
        ("SIMPLE", 1),
    ]
    body = response.content.decode()
    assert "تقدير أولي" in body and FACTORS["custom"] in body


def test_filters(login, world, upload):
    client = login("viewer")
    folder = upload.folders.get().pk
    cases = {
        "level=3": {"m_hard"},
        "q=MID": {"m_middle"},
        f"folder={folder}": {"m_hard", "m_middle", "m_easy"},
        "level=9&folder=x": {"m_hard", "m_middle", "m_easy"},
    }
    for query, expected in cases.items():
        rows = client.get(f"{url('assessment', world)}?{query}").context["object_list"]
        assert {s.mapping.name for s in rows} == expected, query


def test_other_project_never_sees_the_scores(login, world, upload):
    page = reverse("rules:assessment", args=[world.two.pk], query={"upload": upload.pk})
    assert list(login("outsider").get(page).context["object_list"]) == []


def test_changing_weights_rescores(login, world, upload):
    client, page = login("editor"), url("weights", world)
    form = client.get(page).context["form"]
    data = {name: form[name].value() for name in form.fields}
    client.post(page, data)
    assert not ComplexityWeights.objects.exists()  # لم يتغير شيء
    OrmQ.objects.all().delete()
    assert client.post(page, {**data, "custom": 0, "medium": 3}).status_code == 302
    assert OrmQ.objects.count() == 1
    entry = AuditLog.objects.get(action="rule_changed")
    assert entry.details["before"]["weights"]["custom"] == 10
    assert entry.details["after"]["weights"]["custom"] == 0
    assert "ينتظر هذا الملف الفحص" in client.get(url("assessment", world)).content.decode()
    checks.check_upload(upload.pk)
    rows = ComplexityScore.objects.values_list("mapping__name", "points", "level")
    assert set(rows) == {("m_easy", 0, 1), ("m_middle", 5, 2), ("m_hard", 9, 2)}
    assert world.editor.username in client.get(url("list", world)).content.decode()


@pytest.mark.parametrize(
    "bad", [{"medium": 40}, {"custom": -1}, {"custom": "nan"}, {"custom": ""}, {"complex": "inf"}]
)
def test_invalid_weights_are_refused(login, world, bad):
    weights = default_weights()
    data = {"medium": weights.medium, "complex": weights.complex, **weights.weights, **bad}
    assert login("editor").post(url("weights", world), data).status_code == 200
    assert not ComplexityWeights.objects.exists()


def test_viewer_cannot_change_weights(login, world):
    client = login("viewer")
    assert client.get(url("weights", world)).status_code == 403
    assert client.post(url("weights", world), {"medium": 1}).status_code == 403


def test_export_has_reasons_and_the_weights_used(login, world, upload):
    book = book_of(login("viewer").get(url("assessment_export", world)))
    rows = rows_of(book, "تقييم الترحيل")
    assert rows[0][1:4] == ["m_hard", 49, "معقد"]
    assert rows[0][4].startswith(FACTORS["custom"] + ": 4 (40)")
    weights = dict(rows_of(book, "الأوزان المستخدمة"))
    assert weights[FACTORS["custom"]] == 10 and "تنبيه" in weights
    assert AuditLog.objects.get(action="exported").target == "assessment"


def test_reanalysis_and_deletion_leave_no_old_scores(world, upload):
    type(upload).objects.filter(pk=upload.pk).update(status="queued")
    tasks.process_upload(upload.pk)
    assert ComplexityScore.objects.count() == 3
    type(upload).objects.filter(pk=upload.pk).update(status="deleting")
    tasks.delete_upload(upload.pk)
    assert not ComplexityScore.objects.exists()


def test_scores_go_with_the_results_they_describe(world, upload):
    delete_results([upload.pk])
    assert not ComplexityScore.objects.exists()


def test_name_is_escaped_and_queries_do_not_grow(login, world):
    client = login("viewer")
    analyzed(world, portfolio(SCRIPT))
    with CaptureQueriesContext(connection) as few:
        assert SCRIPT not in client.get(url("assessment", world)).content.decode()
    analyzed(world, document(*(tag("MAPPING", NAME=f"m{n}") for n in range(40))))
    with CaptureQueriesContext(connection) as many:
        assert len(client.get(url("assessment", world)).context["object_list"]) == 40
    assert len(many) == len(few)


def test_dashboard_shows_the_distribution(login, world, upload):
    page = reverse("projects:dashboard", args=[world.one.pk])
    assert [n for _, n in login("viewer").get(page).context["levels"]] == [1, 1, 1]
