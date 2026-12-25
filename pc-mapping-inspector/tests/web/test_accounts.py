from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.contrib.auth.backends import BaseBackend
from django.core import checks
from django.db import connection
from django.test import Client
from django.urls import reverse

from accounts.models import User
from audit.models import AuditLog

from .conftest import PASSWORD

LOGIN = "/accounts/login/"


def test_login_and_logout(client, world):
    response = client.post(LOGIN, {"username": "viewer", "password": PASSWORD})
    assert (response.status_code, response.url) == (302, "/")
    client.post(reverse("logout"))
    assert client.get("/").status_code == 302
    assert list(AuditLog.objects.values_list("action", "username").order_by("pk")) == [
        ("login", "viewer"),
        ("logout", "viewer"),
    ]


def test_failed_login_is_audited_without_leaking_input(client, world):
    client.post(LOGIN, {"username": "viewer", "password": "wrong"})
    client.post(LOGIN, {"username": "my-secret-password", "password": "x"})
    assert list(AuditLog.objects.values_list("action", "target").order_by("pk")) == [
        ("login_failed", "viewer"),
        ("login_failed", ""),
    ]


def test_login_does_not_redirect_to_another_site(client, world):
    data = {"username": "viewer", "password": PASSWORD, "next": "https://evil.example/"}
    assert client.post(LOGIN, data).url == "/"


def test_deactivation_ends_an_open_session(login, world):
    client = login("viewer")
    assert client.get("/").status_code == 200
    User.objects.filter(pk=world.viewer.pk).update(is_active=False)
    assert client.get("/").status_code == 302


def test_admin_creates_user(login, world):
    data = {"username": "new", "password1": PASSWORD, "password2": PASSWORD}
    assert login("admin").post(reverse("users:create"), data).status_code == 302
    user = User.objects.get(username="new")
    assert user.check_password(PASSWORD) and not user.is_superuser
    entry = AuditLog.objects.get(action="user_created")
    assert (entry.username, entry.target) == ("admin", "new")
    assert PASSWORD not in str(entry.details)


def test_weak_password_is_rejected(login, world):
    data = {"username": "new", "password1": "short", "password2": "short"}
    assert login("admin").post(reverse("users:create"), data).status_code == 200
    assert not User.objects.filter(username="new").exists()


@pytest.mark.parametrize("change", [{"is_active": "on"}, {"is_superuser": "on"}])
def test_last_admin_cannot_be_removed(login, world, change):
    page = reverse("users:update", args=[world.admin.pk])
    client = login("admin")
    assert client.post(page, {"username": "admin", **change}).status_code == 200
    world.admin.refresh_from_db()
    assert world.admin.is_admin
    User.objects.create_superuser("second", password=PASSWORD)
    assert client.post(page, {"username": "admin", **change}).status_code == 302
    world.admin.refresh_from_db()
    assert not world.admin.is_admin


@pytest.mark.django_db(transaction=True)
def test_two_admins_cannot_demote_each_other_at_once():
    admins = [User.objects.create_superuser(n, password=PASSWORD) for n in ("a", "b")]
    barrier = Barrier(2)

    def demote(actor, target):
        client = Client()
        client.force_login(actor)
        barrier.wait()
        try:
            page = reverse("users:update", args=[target.pk])
            return client.post(page, {"username": target.username, "is_active": "on"}).status_code
        finally:
            connection.close()

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(demote, admins, reversed(admins)))
    assert User.objects.filter(is_superuser=True, is_active=True).count() == 1


def test_permission_change_is_audited(login, world):
    page = reverse("users:update", args=[world.viewer.pk])
    login("admin").post(page, {"username": "viewer", "is_superuser": "on", "is_active": "on"})
    entry = AuditLog.objects.get(action="user_changed")
    assert entry.details == {"fields": ["is_superuser"], "admin": True, "active": True}


def test_password_pages(login, world):
    client = login("viewer")
    new = "another-long-passphrase"
    data = {"old_password": PASSWORD, "new_password1": new, "new_password2": new}
    assert client.post(reverse("password_change"), data).status_code == 302
    page = reverse("users:password", args=[world.viewer.pk])
    data = {"new_password1": PASSWORD, "new_password2": PASSWORD}
    assert login("admin").post(page, data).status_code == 302
    world.viewer.refresh_from_db()
    assert world.viewer.check_password(PASSWORD)
    assert AuditLog.objects.filter(action="password_changed", target="viewer").count() == 2


class ExternalBackend(BaseBackend):
    """بديل اختباري لـ LDAP: يتحقق من كلمة المرور خارج التطبيق."""

    def authenticate(self, request, username=None, password=None):
        if password != "external":
            return None
        user, created = User.objects.get_or_create(username=username)
        if created:
            user.set_unusable_password()
            user.save()
        return user

    def get_user(self, user_id):  # لا يفحص is_active، كما تفعل بعض المزودات
        return User.objects.filter(pk=user_id).first()


def test_authentication_backend_is_replaceable(client, world, settings):
    settings.AUTHENTICATION_BACKENDS = [f"{__name__}.ExternalBackend"]
    client.post(LOGIN, {"username": "viewer", "password": "external"})
    page = reverse("projects:dashboard", args=[world.one.pk])
    assert client.get(page).status_code == 200  # الدور من Membership لا من المزود
    User.objects.filter(pk=world.viewer.pk).update(is_active=False)
    assert client.get(page).status_code == 404

    other = Client()
    other.post(LOGIN, {"username": "ldap-only", "password": "external"})
    assert other.get("/").status_code == 200
    assert other.get(reverse("password_change")).status_code == 403


# --------------------------------------------------------------------- الأمان
def test_csrf_is_enforced(world):
    client = Client(enforce_csrf_checks=True)
    client.force_login(world.admin)
    response = client.post(reverse("projects:create"), {"name": "X"})
    assert response.status_code == 403
    assert "انتهت صلاحية النموذج" in response.content.decode()


def test_security_headers_and_cookies(client, world):
    response = client.post(LOGIN, {"username": "viewer", "password": PASSWORD})
    cookie = response.cookies["sessionid"]
    assert cookie["secure"] and cookie["httponly"]
    page = client.get("/")
    policy = page.headers["Content-Security-Policy"]
    assert "script-src 'self'" in policy and "unsafe-inline" not in policy
    assert page.headers["Cache-Control"] == "no-store"
    assert page.headers["X-Frame-Options"] == "DENY"


def test_http_is_redirected_to_https(client, settings):
    settings.SECURE_SSL_REDIRECT = True
    assert Client().get(LOGIN).url.startswith("https://")


def test_deployment_checks_pass(settings):
    settings.SECURE_SSL_REDIRECT = True
    settings.SECRET_KEY = "k" * 25 + "abcdefghijklmnopqrstuvwxyz0123456789"
    found = checks.run_checks(tags=["security"], include_deployment_checks=True)
    # W005 وW021 عن HSTS للنطاقات الفرعية، وهو قرار يخص شبكة الجهة.
    assert {m.id for m in found} <= {"security.W005", "security.W021"}
