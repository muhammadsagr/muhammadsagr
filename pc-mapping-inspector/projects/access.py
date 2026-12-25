"""المصدر الوحيد لقرارات الوصول إلى المشاريع.

كل View يخص مشروعاً يرث :class:`ProjectAccessMixin`، ومساره يحمل ``project_id``.
من ليس عضواً يحصل على 404 لا 403، كي لا يعرف أن المشروع موجود.
"""

from enum import IntEnum

from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from .models import Membership, Project, Role


class Access(IntEnum):
    NONE = 0
    VIEW = 1
    EDIT = 2
    ADMIN = 3


_ROLE_ACCESS = {Role.VIEWER: Access.VIEW, Role.EDITOR: Access.EDIT}
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def visible_projects(user):
    projects = Project.objects.filter(is_deleting=False)
    if user.is_admin:
        return projects
    if not user.is_active:
        return projects.none()
    return projects.filter(memberships__user=user)


def access_level(user, project) -> Access:
    if user.is_admin:
        return Access.ADMIN
    if not user.is_active:
        return Access.NONE
    role = Membership.objects.filter(project=project, user=user).values_list("role", flat=True)
    return _ROLE_ACCESS.get(role.first(), Access.NONE)


class ProjectAccessMixin:
    """يضع ``self.project`` و``self.access`` بعد فحص الصلاحية."""

    required_access = Access.VIEW

    def dispatch(self, request, *args, **kwargs):
        self.project = get_object_or_404(visible_projects(request.user), pk=kwargs["project_id"])
        self.access = access_level(request.user, self.project)
        required = self.required_access
        if request.method not in _SAFE_METHODS:
            required = max(required, Access.EDIT)  # لا تعديل بصلاحية عرض ولو نُسي الضبط
        if self.access < required:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            project=self.project, can_edit=self.access >= Access.EDIT, **kwargs
        )
