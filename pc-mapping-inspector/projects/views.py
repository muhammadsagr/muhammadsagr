from django.contrib import messages
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.views import View
from django.views.generic import CreateView, FormView, ListView, TemplateView, UpdateView
from django_q.tasks import async_task

from accounts.permissions import AdminRequiredMixin
from audit.models import Action
from audit.services import record
from rules.queries import is_pending, level_totals, severity_totals

from .access import Access, ProjectAccessMixin, visible_projects
from .forms import MemberAddForm, MemberRoleForm, ProjectDeleteForm, ProjectForm
from .models import Membership, Project


class ProjectListView(ListView):
    template_name = "projects/project_list.html"
    paginate_by = 50

    def get_queryset(self):
        # pk__in كي لا يتأثر عدد الأعضاء بشرط العضوية.
        visible = visible_projects(self.request.user).values("pk")
        return (
            Project.objects.filter(pk__in=visible)
            .annotate(member_count=Count("memberships"))
            .order_by("name")
        )


class ProjectDashboardView(ProjectAccessMixin, TemplateView):
    template_name = "projects/dashboard.html"

    def get_context_data(self, **kwargs):
        latest = self.project.uploads.analyzed().first()
        return super().get_context_data(
            uploads=self.project.uploads.visible()[:5],
            latest=latest,
            totals=severity_totals(latest),
            levels=level_totals(latest),
            pending=is_pending(latest),
            **kwargs,
        )


class ProjectCreateView(AdminRequiredMixin, CreateView):
    form_class = ProjectForm
    template_name = "form.html"
    extra_context = {"title": "إنشاء مشروع", "submit": "إنشاء المشروع"}

    def form_valid(self, form):
        self.object = form.save()
        record(self.request, Action.PROJECT_CREATED, project=self.object, target=self.object)
        messages.success(self.request, "أُنشئ المشروع. أضف أعضاءه الآن.")
        return redirect("projects:members", self.object.pk)


class ProjectUpdateView(ProjectAccessMixin, UpdateView):
    required_access = Access.ADMIN
    form_class = ProjectForm
    template_name = "form.html"
    extra_context = {"title": "تعديل المشروع", "submit": "حفظ التعديلات"}

    def get_object(self, queryset=None):
        # نسخة منفصلة، كي لا يظهر الاسم غير الصالح في ترويسة الصفحة.
        return Project.objects.get(pk=self.project.pk)

    def form_valid(self, form):
        self.object = form.save()
        if form.changed_data:
            record(
                self.request,
                Action.PROJECT_CHANGED,
                project=self.object,
                target=self.object,
                fields=form.changed_data,
            )
        messages.success(self.request, "حُفظت التعديلات.")
        return redirect("projects:dashboard", self.object.pk)


class ProjectDeleteView(ProjectAccessMixin, FormView):
    required_access = Access.ADMIN
    form_class = ProjectDeleteForm
    template_name = "form.html"
    success_url = reverse_lazy("projects:list")
    extra_context = {
        "title": "حذف المشروع",
        "submit": "حذف المشروع نهائياً",
        "danger": True,
        "intro": "يُحذف المشروع وعضوياته وكل ما يتبعه، ولا يمكن التراجع. يبقى الحدث في سجل التدقيق.",
    }

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "project": self.project}

    def form_valid(self, form):
        record(self.request, Action.PROJECT_DELETED, project=self.project, target=self.project.name)
        self.project.is_deleting = True
        self.project.save(update_fields=["is_deleting"])
        async_task("uploads.tasks.delete_project", self.project.pk)
        messages.success(self.request, "حُذف المشروع.")
        return super().form_valid(form)


class MemberListView(ProjectAccessMixin, FormView):
    """قائمة الأعضاء ونموذج الإضافة."""

    required_access = Access.ADMIN
    form_class = MemberAddForm
    template_name = "projects/members.html"

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "project": self.project}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        members = self.project.memberships.select_related("user")
        context["members"] = [(m, MemberRoleForm(instance=m, auto_id=False)) for m in members]
        return context

    def form_valid(self, form):
        member = form.save()
        record(
            self.request,
            Action.MEMBER_ADDED,
            project=self.project,
            target=member.user,
            role=member.role,
        )
        messages.success(self.request, f"أُضيف {member.user.display_name} إلى المشروع.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("projects:members", args=[self.project.pk])


class MemberActionView(ProjectAccessMixin, View):
    """إجراء على عضو. العضوية تُجلب من المشروع نفسه دائماً."""

    required_access = Access.ADMIN
    http_method_names = ["post"]

    def post(self, request, project_id, membership_id):
        member = get_object_or_404(
            Membership.objects.select_related("user"), pk=membership_id, project=self.project
        )
        self.perform(member)
        return redirect("projects:members", self.project.pk)


class MemberRoleView(MemberActionView):
    def perform(self, member):
        previous = member.role
        form = MemberRoleForm(self.request.POST, instance=member)
        if not form.is_valid():
            messages.error(self.request, "الدور المختار غير صالح.")
            return
        if form.changed_data:
            form.save()
            record(
                self.request,
                Action.MEMBER_CHANGED,
                project=self.project,
                target=member.user,
                before=previous,
                after=member.role,
            )
        messages.success(self.request, f"حُفظ دور {member.user.display_name}.")


class MemberRemoveView(MemberActionView):
    def perform(self, member):
        record(
            self.request,
            Action.MEMBER_REMOVED,
            project=self.project,
            target=member.user,
            role=member.role,
        )
        member.delete()
        messages.success(self.request, f"أُزيل {member.user.display_name} من المشروع.")
