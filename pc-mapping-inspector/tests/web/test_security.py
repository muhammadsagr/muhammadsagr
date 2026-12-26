"""حد محاولات الدخول، وعنوان العميل خلف nginx، ورد غير المسجل قبل استقبال ملفه."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import LoginFailure, User
from accounts.throttle import forget_old_failures
from audit.models import AuditLog
from uploads import handlers
from uploads.models import Upload

from .conftest import PASSWORD

LOGIN = "/accounts/login/"


def attempt(client, username="viewer", password="wrong", ip="10.0.0.1"):
    data = {"username": username, "password": password}
    return client.post(LOGIN, data, REMOTE_ADDR=ip).status_code


def test_account_is_paused_for_one_address_only(client, world, settings):
    assert [attempt(client) for _ in range(settings.LOGIN_LIMIT)] == [200] * 5
    assert attempt(client, password=PASSWORD) == 429  # ولو كانت صحيحة
    assert attempt(client, username="VIEWER") == 429  # تغيير حالة الأحرف لا يلتف على الحد
    assert attempt(client, username="editor") == 200
    assert AuditLog.objects.filter(action="login_failed").count() == 6  # الموقوفة لا تُغرق السجل
    blocked = AuditLog.objects.get(action="login_blocked")
    assert (blocked.target, blocked.ip_address) == ("viewer", "10.0.0.1")
    assert attempt(client, password=PASSWORD, ip="10.0.0.2") == 302


def test_pause_ends_with_time_and_old_rows_are_removed(client, world, settings):
    for _ in range(settings.LOGIN_LIMIT):
        attempt(client)
    LoginFailure.objects.update(created_at=timezone.now() - timedelta(minutes=16))
    attempt(client, username="editor")
    forget_old_failures()
    assert LoginFailure.objects.count() == 1
    assert attempt(client, password=PASSWORD) == 302


def test_success_clears_that_account_only(client, world):
    for name in ("viewer", "viewer", "editor"):
        attempt(client, username=name)
    assert attempt(client, password=PASSWORD) == 302
    assert LoginFailure.objects.count() == 1


def test_one_address_cannot_try_many_accounts(client, world, settings):
    settings.LOGIN_LIMIT_PER_IP = 4
    assert [attempt(client, username=f"user{n}") for n in range(5)] == [200] * 4 + [429]
    entry = AuditLog.objects.get(action="login_blocked")
    assert entry.details == {"scope": "address"} and entry.target == ""


def test_unknown_names_behave_the_same_and_are_not_stored(client, world):
    assert [attempt(client, username="my-secret") for _ in range(6)] == [200] * 5 + [429]
    assert not LoginFailure.objects.filter(username_key__contains="secret").exists()
    assert "my-secret" not in str(list(AuditLog.objects.values()))


@pytest.mark.django_db(transaction=True)
def test_parallel_attempts_do_not_pass_the_limit():
    User.objects.create_user("viewer", password=PASSWORD)

    def one(_):
        try:
            return attempt(Client())
        finally:
            connection.close()

    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(one, range(40)))
    assert codes.count(200) <= 5 and set(codes) == {200, 429}


@pytest.mark.parametrize(
    ("trusted", "header", "expected"),
    [
        (True, "10.9.8.7", "10.9.8.7"),
        (True, "not-an-ip", "127.0.0.1"),
        (True, None, "127.0.0.1"),
        (False, "10.9.8.7", "127.0.0.1"),
    ],
)
def test_client_address_comes_from_the_proxy_only_when_configured(
    client, world, settings, trusted, header, expected
):
    settings.BEHIND_TLS_PROXY = trusted
    headers = {"X-Forwarded-For": "1.1.1.1", **({"X-Real-IP": header} if header else {})}
    client.post(LOGIN, {"username": "viewer", "password": PASSWORD}, headers=headers)
    assert AuditLog.objects.get().ip_address == expected


def test_anonymous_upload_is_refused_before_its_body_is_read(world, monkeypatch):
    def read(*args):
        raise AssertionError("body was read")

    monkeypatch.setattr(handlers.SizeLimitHandler, "receive_data_chunk", read)
    page = reverse("uploads:create", args=[world.one.pk])
    client = Client(enforce_csrf_checks=True)
    response = client.post(page, {"file": SimpleUploadedFile("a.xml", b"x" * 100)})
    assert response.status_code == 302 and response.url.startswith(LOGIN)


def test_health(client, db):
    assert client.get("/health/").content == b"ok"


def test_interrupted_uploads_are_released_when_the_worker_starts(world):
    uploads = Upload.objects.filter(pk=world.upload.pk)
    uploads.update(started_at=timezone.now())
    call_command("release_interrupted")
    assert uploads.get().status == "done"
    uploads.update(status="processing", started_at=timezone.now())
    call_command("release_interrupted")
    upload = uploads.get()
    assert upload.status == "failed" and "توقف التحليل" in upload.error and upload.finished_at
