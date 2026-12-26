"""فحص الصلاحيات على كل مسار مسجل، فيشمل تلقائياً ما يُضاف في المراحل التالية."""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django.urls import URLPattern, get_resolver, reverse
from django.utils import timezone
from django.views.generic import TemplateView

from comparisons.models import Comparison, ComparisonItem
from inspector.models import FieldLineage, Folder, Instance, LineageNode, Mapping
from projects.access import Access, ProjectAccessMixin, access_level
from projects.models import Membership, Project
from uploads.models import Upload

PUBLIC = {"login", "health"}
ANY_USER = {"logout", "password_change", "projects:list"}


def all_routes(patterns=None, prefix="", outer=frozenset()):
    for item in get_resolver().url_patterns if patterns is None else patterns:
        if isinstance(item, URLPattern):
            yield prefix + (item.name or ""), outer | set(item.pattern.converters)
        else:
            namespace = f"{prefix}{item.namespace}:" if item.namespace else prefix
            inherited = outer | set(item.pattern.converters)
            yield from all_routes(item.url_patterns, namespace, inherited)


ROUTES = list(all_routes())
PROJECT_ROUTES = [r for r in ROUTES if "project_id" in r[1]]
ADMIN_ROUTES = [r for r in ROUTES if "project_id" not in r[1] and r[0] not in PUBLIC | ANY_USER]


@pytest.fixture(autouse=True)
def results(world):
    """نتيجة محللة صغيرة في المشروع الأول، فتصل كل المسارات إلى كائن موجود فعلاً."""
    Upload.objects.filter(pk=world.upload.pk).update(analyzed_at=timezone.now())
    folder = Folder.objects.create(upload=world.upload, name="F", repository="R")
    counts = dict.fromkeys(
        ("instance_count", "connector_count", "fields_complete")
        + ("fields_approximate", "fields_partial", "fields_unconnected"),
        1,
    )
    world.mapping = Mapping.objects.create(
        upload=world.upload, folder=folder, name="m", is_mapplet=False, **counts
    )
    owned = {"upload": world.upload, "mapping": world.mapping}
    world.instance = Instance.objects.create(**owned, name="T", type="TARGET")
    node = LineageNode.objects.create(**owned, path="T", port="X", kind="target")
    world.field = FieldLineage.objects.create(
        **owned, node=node, status="unconnected", origins=[], controls=[], reasons=[]
    )

    world.comparison = Comparison.objects.create(
        project=world.one,
        left=world.upload,
        right=world.upload,
        status="done",
        finished_at=timezone.now(),
    )
    world.item = ComparisonItem.objects.create(
        comparison=world.comparison, kind="mapping", name="m", action="added", change_count=0
    )


def url(route, world):
    name, parameters = route
    values = {
        "project_id": world.one.pk,
        "membership_id": world.viewer_member.pk,
        "user_id": world.viewer.pk,
        "upload_id": world.upload.pk,
        "mapping_id": world.mapping.pk,
        "instance_id": world.instance.pk,
        "field_id": world.field.pk,
        "code": "naming",
        "comparison_id": world.comparison.pk,
        "item_id": world.item.pk,
    }
    return reverse(name, kwargs={p: values[p] for p in parameters})


def ids(routes):
    return [name for name, _ in routes]


def test_route_discovery_found_the_known_pages():
    assert {"projects:dashboard", "projects:member_role", "uploads:detail"} <= set(
        ids(PROJECT_ROUTES)
    )
    assert {"users:list", "users:password", "projects:create"} <= set(ids(ADMIN_ROUTES))


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("route", [r for r in ROUTES if r[0] not in PUBLIC], ids=lambda r: r[0])
def test_anonymous_is_sent_to_login(client, world, route, method):
    response = getattr(client, method)(url(route, world))
    if route[0] == "logout" and method == "post":
        assert response.status_code == 302
        return
    assert response.status_code == 302
    assert response.url.startswith(reverse("login"))


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("route", PROJECT_ROUTES, ids=ids(PROJECT_ROUTES))
def test_member_of_another_project_gets_404(login, world, route, method):
    assert getattr(login("outsider"), method)(url(route, world)).status_code == 404


EDITOR_ROUTES = {"rules:decide", "rules:update", "rules:weights"}
READ_ROUTES = [
    r
    for r in PROJECT_ROUTES
    if r[0].startswith(("inspector:", "rules:", "comparisons:")) and r[0] not in EDITOR_ROUTES
]


@pytest.mark.parametrize("route", READ_ROUTES, ids=ids(READ_ROUTES))
def test_viewer_reads_and_exports_but_never_posts(login, world, route):
    client = login("viewer")
    response = client.get(url(route, world))
    if route[0] == "inspector:impact_export":  # دون جدول مختار يعود إلى صفحة الاختيار
        assert response.url.startswith(reverse("inspector:impact", args=[world.one.pk]))
    else:
        assert response.status_code == 200
    assert client.post(url(route, world)).status_code in (403, 405)


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("user", ["viewer", "editor"])
@pytest.mark.parametrize("route", ADMIN_ROUTES, ids=ids(ADMIN_ROUTES))
def test_admin_pages_are_closed_to_others(login, world, route, user, method):
    assert getattr(login(user), method)(url(route, world)).status_code == 403


@pytest.mark.parametrize("user", ["viewer", "editor"])
@pytest.mark.parametrize("name", ["update", "delete", "members", "member_role", "member_remove"])
def test_members_cannot_administer_their_project(login, world, user, name):
    route = next(r for r in PROJECT_ROUTES if r[0] == f"projects:{name}")
    assert login(user).post(url(route, world), {"role": "editor"}).status_code == 403
    world.viewer_member.refresh_from_db()
    assert world.viewer_member.role == "viewer"
    assert Project.objects.filter(pk=world.one.pk).exists()


def test_project_list_shows_own_projects_only(login, world):
    names = {p.name for p in login("viewer").get("/").context["object_list"]}
    assert names == {"One"}
    item = login("viewer").get("/").context["object_list"][0]
    assert item.member_count == 2
    names = {p.name for p in login("admin").get("/").context["object_list"]}
    assert names == {"One", "Two"}


def test_membership_id_from_another_project_is_rejected(login, world):
    target = reverse("projects:member_remove", args=[world.one.pk, world.outsider_member.pk])
    assert login("admin").post(target).status_code == 404
    assert Membership.objects.filter(pk=world.outsider_member.pk).exists()


def test_access_levels(world):
    levels = {
        name: access_level(getattr(world, name), world.one)
        for name in ("admin", "editor", "viewer", "outsider")
    }
    assert levels == {
        "admin": Access.ADMIN,
        "editor": Access.EDIT,
        "viewer": Access.VIEW,
        "outsider": Access.NONE,
    }
    world.admin.is_active = world.editor.is_active = False
    assert access_level(world.admin, world.one) is Access.NONE
    assert access_level(world.editor, world.one) is Access.NONE


@pytest.mark.parametrize(("user", "status"), [("viewer", 403), ("editor", 200)])
def test_writing_needs_editor_even_if_the_view_forgets(world, user, status):
    from django.core.exceptions import PermissionDenied

    class Forgetful(ProjectAccessMixin, TemplateView):
        template_name = "404.html"

        def post(self, request, **kwargs):
            return self.get(request, **kwargs)

    request = RequestFactory().post("/")
    request.user = getattr(world, user)
    try:
        actual = Forgetful.as_view()(request, project_id=world.one.pk).status_code
    except PermissionDenied:
        actual = 403
    assert actual == status


def test_role_change_and_removal_apply_to_an_open_session(login, world):
    page = reverse("projects:dashboard", args=[world.one.pk])
    client = login("viewer")
    assert client.get(page).status_code == 200
    world.viewer_member.delete()
    assert client.get(page).status_code == 404


def test_anonymous_user_object_is_never_admin():
    assert not getattr(AnonymousUser(), "is_admin", False)
