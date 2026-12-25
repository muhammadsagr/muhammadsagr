import re
from pathlib import Path

import pytest
from django.urls import reverse

from audit.models import AuditLog
from projects.models import Membership, Project
from uploads.tasks import delete_project

ROOT = Path(__file__).parents[2]


def actions():
    return list(AuditLog.objects.exclude(action="login").values_list("action", flat=True))


def test_project_lifecycle(login, world):
    client = login("admin")
    client.post(reverse("projects:create"), {"name": "DWH", "description": "وصف"})
    project = Project.objects.get(name="DWH")
    client.post(reverse("projects:update", args=[project.pk]), {"name": "DWH2"})
    delete = reverse("projects:delete", args=[project.pk])
    assert client.post(delete, {"name": "wrong"}).status_code == 200
    assert Project.objects.filter(pk=project.pk).exists()
    assert client.post(delete, {"name": "DWH2"}).status_code == 302
    assert client.get(reverse("projects:dashboard", args=[project.pk])).status_code == 404
    client.post(reverse("projects:create"), {"name": "DWH2"})  # الاسم متاح فوراً
    assert Project.objects.filter(name="DWH2", is_deleting=False).count() == 1
    delete_project(project.pk)
    assert not Project.objects.filter(pk=project.pk).exists()
    entry = AuditLog.objects.get(action="project_deleted")
    assert (entry.project, entry.project_name) == (None, "DWH2")


def test_duplicate_name_is_rejected(login, world):
    assert login("admin").post(reverse("projects:create"), {"name": "One"}).status_code == 200
    assert Project.objects.count() == 2


def test_member_management_is_audited(login, world):
    client = login("admin")
    page = reverse("projects:members", args=[world.one.pk])
    client.post(page, {"user": world.outsider.pk, "role": "viewer"})
    member = Membership.objects.get(project=world.one, user=world.outsider)
    role = reverse("projects:member_role", args=[world.one.pk, member.pk])
    client.post(role, {"role": "owner"})  # دور غير موجود
    client.post(role, {"role": "editor"})
    member.refresh_from_db()
    assert member.role == "editor"
    client.post(reverse("projects:member_remove", args=[world.one.pk, member.pk]))
    assert not Membership.objects.filter(pk=member.pk).exists()
    changed = AuditLog.objects.get(action="member_changed")
    assert changed.details == {"before": "viewer", "after": "editor"}
    assert set(actions()) == {"member_added", "member_changed", "member_removed"}


def test_existing_member_cannot_be_added_twice(login, world):
    page = reverse("projects:members", args=[world.one.pk])
    response = login("admin").post(page, {"user": world.viewer.pk, "role": "editor"})
    assert response.status_code == 200
    assert Membership.objects.filter(project=world.one, user=world.viewer).count() == 1


def test_change_and_audit_roll_back_together(login, world, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError

    monkeypatch.setattr("projects.views.record", broken)
    client = login("admin")
    client.raise_request_exception = False
    assert client.post(reverse("projects:create"), {"name": "Ghost"}).status_code == 500
    assert not Project.objects.filter(name="Ghost").exists()


def test_empty_states(login, world):
    Membership.objects.all().delete()
    assert "لست عضواً في أي مشروع" in login("viewer").get("/").content.decode()
    page = reverse("projects:members", args=[world.one.pk])
    assert "لا يوجد أعضاء" in login("admin").get(page).content.decode()


@pytest.mark.parametrize("user", ["admin", "viewer"])
def test_names_are_escaped(login, world, user):
    payload = "<script>alert(1)</script>"
    Project.objects.filter(pk=world.one.pk).update(name=payload, description=payload)
    for page in ("/", reverse("projects:dashboard", args=[world.one.pk])):
        content = login(user).get(page).content.decode()
        assert payload not in content
        assert "&lt;script&gt;" in content


def test_no_external_or_inline_resources():
    files = [*ROOT.glob("templates/**/*.html"), *ROOT.glob("static/[cj]s/*")]
    assert len(files) > 10
    for file in files:
        text = file.read_text()
        assert not re.search(r"(?:https?:)?//[a-z0-9-]+\.[a-z]", text), file
        assert not re.search(r"\sstyle=|\son[a-z]+=|<style|<script(?![^>]*\ssrc=)", text), file
