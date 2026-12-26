from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views import View
from django.views.generic import ListView, TemplateView
from django.views.generic.edit import FormMixin
from django_q.tasks import async_task

from audit.models import Action
from audit.services import record
from config.htmx import is_fragment
from inspector.exports import workbook_response
from projects.access import ProjectAccessMixin
from uploads.models import Upload

from . import queries
from .forms import ComparisonForm, ItemFilterForm
from .models import Comparison, Status


class ComparisonListView(ProjectAccessMixin, FormMixin, ListView):
    """المقارنات السابقة، ونموذج مقارنة جديدة. الطلب POST يحتاج Editor."""

    template_name = "comparisons/comparison_list.html"
    paginate_by = 25
    form_class = ComparisonForm

    def get_queryset(self):
        return visible(self.project).select_related("requested_by")

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "project": self.project}

    def post(self, request, *args, **kwargs):
        form = self.get_form()
        if not form.is_valid():
            messages.error(request, "اختر ملفين محللين من المشروع.")
            return redirect("comparisons:list", self.project.pk)
        left, right = form.cleaned_data["left"], form.cleaned_data["right"]
        comparison, created = Comparison.objects.select_related("left", "right").get_or_create(
            left=left,
            right=right,
            defaults={"project": self.project, "requested_by": request.user},
        )
        if not created and (comparison.status == Status.FAILED or comparison.is_stale):
            comparison.status, comparison.error = Status.QUEUED, ""
            comparison.queued_at, comparison.requested_by = timezone.now(), request.user
            comparison.save(update_fields=["status", "error", "queued_at", "requested_by"])
            created = True
        if created:
            async_task("comparisons.tasks.run_comparison", comparison.pk)
            record(
                request,
                Action.COMPARED,
                project=self.project,
                target=comparison,
                left=left.sha256,
                right=right.sha256,
            )
        return redirect("comparisons:detail", self.project.pk, comparison.pk)


def visible(project):
    uploads = Upload.objects.filter(project=project).analyzed()
    found = Comparison.objects.filter(project=project, left__in=uploads, right__in=uploads)
    return found.select_related("left", "right")


class ComparisonMixin(ProjectAccessMixin):
    def setup(self, request, *args, **kwargs):
        super().setup(request, *args, **kwargs)
        self.filters = ItemFilterForm(request.GET)

    def get_comparison(self) -> Comparison:
        return get_object_or_404(visible(self.project), pk=self.kwargs["comparison_id"])


class ComparisonDetailView(ComparisonMixin, ListView):
    template_name = "comparisons/comparison_detail.html"
    paginate_by = 50

    def get_queryset(self):
        self.comparison = self.get_comparison()
        return self.filters.results(self.comparison)

    def get_template_names(self):
        fragment = is_fragment(self.request)
        return ["comparisons/_items.html" if fragment else self.template_name]

    def get_context_data(self, **kwargs):
        return super().get_context_data(comparison=self.comparison, filters=self.filters, **kwargs)


class ComparisonStateView(ComparisonMixin, TemplateView):
    template_name = "comparisons/_state.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(comparison=self.get_comparison(), polled=True, **kwargs)


class ComparisonItemView(ComparisonMixin, ListView):
    """فروق عنصر واحد."""

    template_name = "comparisons/item.html"
    paginate_by = 100

    def get_queryset(self):
        self.comparison = self.get_comparison()
        self.item = get_object_or_404(self.comparison.items, pk=self.kwargs["item_id"])
        return self.item.changes.order_by("pk")

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            comparison=self.comparison,
            item=self.item,
            links=queries.mapping_links(self.comparison, self.item),
            used_by=queries.used_by(self.comparison, self.item),
            **kwargs,
        )


class ComparisonExportView(ComparisonMixin, View):
    http_method_names = ["get"]

    def get(self, request, *args, **kwargs):
        comparison = self.get_comparison()
        if comparison.finished_at is None:
            messages.error(request, "لم تكتمل المقارنة بعد.")
            return redirect("comparisons:detail", self.project.pk, comparison.pk)
        record(request, Action.EXPORTED, project=self.project, target=comparison)
        items = self.filters.results(comparison)
        return workbook_response(
            f"{self.project.name} comparison", queries.sheets(comparison, items)
        )
