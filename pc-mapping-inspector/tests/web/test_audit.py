from datetime import datetime, timedelta

import pytest
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from audit.models import Action, AuditLog
from audit.services import record
from tests.web.test_inspector import SCRIPT, book_of, rows_of

LOG = "/audit/"


def add(**values):
    return AuditLog.objects.create(**{"action": "login", **values})


def targets(response):
    return [e.target for e in response.context["object_list"]]


def test_filters(login, world):
    client = login("admin")
    add(target="a", username="sara", ip_address="10.1.2.3")
    add(target="b", action="exported", project_name="DWH")
    cases = {
        "": ["b", "a", ""],  # الأخير دخول المدير نفسه
        "action=exported": ["b"],
        "q=SAR": ["a"],
        "q=dwh": ["b"],
        "q=10.1.": ["a"],
        "q=none": [],
        "action=x&since=y&until=z": ["b", "a", ""],
        "until=9999-12-31": ["b", "a", ""],
    }
    for query, expected in cases.items():
        assert targets(client.get(f"{LOG}?{query}")) == expected, query


def test_dates_are_whole_days_in_the_local_zone(login, world, settings, monkeypatch):
    settings.TIME_ZONE = "Asia/Riyadh"
    zone = timezone.get_default_timezone()
    moments = [(9, 23, 59), (10, 0, 0), (10, 23, 59), (11, 0, 0)]
    for day, hour, minute in moments:
        moment = datetime(2026, 5, day, hour, minute, tzinfo=zone)
        monkeypatch.setattr(timezone, "now", lambda moment=moment: moment)
        add(target=f"{day}-{hour}")
    monkeypatch.undo()
    response = login("admin").get(f"{LOG}?since=2026-05-10&until=2026-05-10")
    assert targets(response) == ["10-23", "10-0"]
    assert "2026-05-10 23:59:00" in response.content.decode()


def test_text_is_escaped_and_details_are_shown(login, world):
    add(target=SCRIPT, username=SCRIPT, details={"before": {"role": SCRIPT}, "size": 5})
    body = login("admin").get(LOG).content.decode()
    assert SCRIPT not in body and "size: 5" in body and "&lt;script&gt;" in body


def test_export_follows_the_filter_and_is_itself_recorded(login, world):
    add(target="=1+1", action="exported", details={"x": [1]})
    add(target="other")
    book = book_of(login("admin").get(reverse("audit:export"), {"action": "exported"}))
    (row,) = rows_of(book, "سجل التدقيق")
    assert row[1] == "تصدير" and row[4] == "=1+1" and row[6] == "x: [1]"
    assert AuditLog.objects.filter(action="exported", target="audit log").count() == 1


def test_queries_do_not_grow(login, world):
    client = login("admin")
    add()
    with CaptureQueriesContext(connection) as few:
        client.get(LOG)
    for _ in range(30):
        record(None, Action.LOGIN, user=world.admin, project=world.one)
    with CaptureQueriesContext(connection) as many:
        client.get(LOG)
    assert len(many) == len(few)


def test_database_refuses_to_change_or_delete_entries(world):
    entry = record(None, Action.LOGIN, user=world.viewer, project=world.one)
    entries = AuditLog.objects.filter(pk=entry.pk)
    changes = [
        lambda: entries.update(target="x"),
        lambda: entries.update(created_at=timezone.now() - timedelta(days=1)),
        lambda: entries.update(user=world.admin),
        lambda: entries.update(project=world.two),
        lambda: entries.delete(),
        lambda: entries.update(user=None, target="x"),
    ]
    for change in changes:
        with pytest.raises(IntegrityError, match="append-only"), transaction.atomic():
            change()
    world.viewer.delete()
    world.one.uploads.all().delete()
    world.one.delete()
    entry.refresh_from_db()
    assert (entry.user, entry.project) == (None, None)
    assert (entry.username, entry.project_name) == ("viewer", "One")
