from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.views import View
from django.views.generic import FormView, ListView, TemplateView

from audit.models import Action
from audit.services import record
from config.htmx import is_fragment
from core.complexity import Weights
from core.rules_engine import RULES
from inspector.exports import workbook_response
from inspector.models import Mapping
from projects.access import Access, ProjectAccessMixin

from . import queries
from .checks import decide, project_rules, project_weights, queue_checks
from .forms import (
    RULE_FORMS,
    AssessmentFilterForm,
    DecisionForm,
    FindingFilterForm,
    WeightsForm,
)
from .models import ComplexityWeights, Rule, Severity


class FindingListView(ProjectAccessMixin, ListView):
    template_name = "rules/finding_list.html"
    paginate_by = 50

    def get_queryset(self):
        self.filters = FindingFilterForm(self.request.GET, project=self.project)
        return self.filters.results()

    def get_template_names(self):
        fragment = is_fragment(self.request)
        return ["rules/_findings.html" if fragment else self.template_name]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(
            filters=self.filters, decision_form=DecisionForm(), **kwargs
        )
        upload = self.filters.selected_upload
        context["findings"] = queries.attach_decisions(self.project, list(context["object_list"]))
        if not is_fragment(self.request):
            context["totals"] = queries.severity_totals(upload)
            context["pending"] = queries.is_pending(upload)
        mapping_id = self.filters.cleaned_data.get("mapping") if upload else None
        if mapping_id:
            context["mapping"] = Mapping.objects.filter(upload=upload, pk=mapping_id).first()
        return context


class CheckStateView(ProjectAccessMixin, TemplateView):
    """يسأل عنه المتصفح دورياً حتى ينتهي الفحص."""

    template_name = "rules/_check_state.html"

    def get_context_data(self, **kwargs):
        upload = FindingFilterForm(self.request.GET, project=self.project).selected_upload
        pending = queries.is_pending(upload)
        return super().get_context_data(pending=pending, finished=not pending, **kwargs)


class FindingExportView(ProjectAccessMixin, View):
    http_method_names = ["get"]

    def get(self, request, project_id):
        filters = FindingFilterForm(request.GET, project=self.project)
        record(request, Action.EXPORTED, project=self.project, target="findings")
        sheet = queries.findings_sheet(self.project, filters.results())
        return workbook_response(f"{self.project.name} findings", [sheet])


class FindingDecideView(ProjectAccessMixin, View):
    """المختار من الصفحة، أو كل ما يطابق التصفية التي في الرابط."""

    required_access = Access.EDIT
    http_method_names = ["post"]

    def post(self, request, project_id):
        form = DecisionForm(request.POST)
        filters = FindingFilterForm(request.GET, project=self.project)
        findings = filters.results()
        if form.is_valid():
            data = form.cleaned_data
            if not data["everything"]:
                chosen = [v for v in request.POST.getlist("finding") if v.isdecimal()]
                findings = findings.filter(pk__in=[int(v) for v in chosen if len(v) < 19])
            total = decide(self.project, request.user, findings, data["status"], data["reason"])
            if total:
                record(
                    request,
                    Action.FINDINGS_DECIDED,
                    project=self.project,
                    target=filters.selected_upload,
                    status=data["status"],
                    reason=data["reason"],
                    count=total,
                )
                messages.success(request, f"تغيرت حالة {total} من المخالفات.")
            else:
                messages.error(request, "لم تختر أي مخالفة.")
        else:
            for errors in form.errors.values():
                messages.error(request, " ".join(errors))
        url = reverse("rules:findings", args=[self.project.pk])
        return redirect(f"{url}?{request.GET.urlencode()}")


class RuleListView(ProjectAccessMixin, TemplateView):
    template_name = "rules/rule_list.html"

    def get_context_data(self, **kwargs):
        changed = {r.code: r for r in self.project.rules.select_related("updated_by")}
        rows = [
            {
                "code": code,
                "name": RULES[code],
                "enabled": config.enabled,
                "severity": Severity(config.severity),
                "changed": changed.get(code),
            }
            for code, config in project_rules(self.project.pk).items()
        ]
        weights = ComplexityWeights.objects.filter(project=self.project)
        return super().get_context_data(
            rows=rows, weights=weights.select_related("updated_by").first(), **kwargs
        )


class RuleUpdateView(ProjectAccessMixin, FormView):
    required_access = Access.EDIT
    template_name = "rules/rule_form.html"

    def setup(self, request, *args, **kwargs):
        super().setup(request, *args, **kwargs)
        if kwargs["code"] not in RULE_FORMS:
            raise Http404

    def get_form_class(self):
        return RULE_FORMS[self.kwargs["code"]]

    def get_initial(self):
        self.config = project_rules(self.project.pk)[self.kwargs["code"]]
        return self.get_form_class().initial_from(self.config)

    def get_context_data(self, **kwargs):
        return super().get_context_data(title=RULES[self.kwargs["code"]], **kwargs)

    def form_valid(self, form):
        code, before = self.kwargs["code"], self.config.as_dict()
        data = form.cleaned_data
        values = {
            "enabled": data["enabled"],
            "severity": data["severity"],
            "params": form.params(),
        }
        after = {**values, "severity": Severity(data["severity"]).name.lower()}
        if after == before:
            messages.info(self.request, "لم يتغير شيء.")
        else:
            Rule.objects.update_or_create(
                project=self.project,
                code=code,
                defaults={**values, "updated_by": self.request.user},
            )
            record(
                self.request,
                Action.RULE_CHANGED,
                project=self.project,
                target=code,
                before=before,
                after=after,
            )
            queue_checks(self.project)
            messages.success(self.request, "حُفظت القاعدة، ويُعاد فحص ملفات المشروع بها.")
        return redirect("rules:list", self.project.pk)


class AssessmentView(ProjectAccessMixin, ListView):
    """الأعلى تعقيداً أولاً."""

    template_name = "rules/assessment.html"
    paginate_by = 50

    def get_queryset(self):
        self.filters = AssessmentFilterForm(self.request.GET, project=self.project)
        return self.filters.results()

    def get_template_names(self):
        fragment = is_fragment(self.request)
        return ["rules/_assessment.html" if fragment else self.template_name]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(filters=self.filters, **kwargs)
        if not is_fragment(self.request):
            upload = self.filters.selected_upload
            context["levels"] = queries.level_totals(upload)
            context["pending"] = queries.is_pending(upload)
        return context


class AssessmentExportView(ProjectAccessMixin, View):
    http_method_names = ["get"]

    def get(self, request, project_id):
        filters = AssessmentFilterForm(request.GET, project=self.project)
        record(request, Action.EXPORTED, project=self.project, target="assessment")
        sheets = [
            queries.assessment_sheet(filters.results()),
            queries.weights_sheet(project_weights(self.project.pk)),
        ]
        return workbook_response(f"{self.project.name} assessment", sheets)


class WeightsUpdateView(ProjectAccessMixin, FormView):
    required_access = Access.EDIT
    form_class = WeightsForm
    template_name = "rules/rule_form.html"
    extra_context = {"title": "أوزان التعقيد"}

    def get_initial(self):
        self.weights = project_weights(self.project.pk)
        return WeightsForm.initial_from(self.weights)

    def form_valid(self, form):
        data = dict(form.cleaned_data)
        after = Weights(medium=data.pop("medium"), complex=data.pop("complex"), weights=data)
        if after == self.weights:
            messages.info(self.request, "لم يتغير شيء.")
        else:
            ComplexityWeights.objects.update_or_create(
                project=self.project,
                defaults={**after.as_dict(), "updated_by": self.request.user},
            )
            record(
                self.request,
                Action.RULE_CHANGED,
                project=self.project,
                target="complexity",
                before=self.weights.as_dict(),
                after=after.as_dict(),
            )
            queue_checks(self.project)
            messages.success(self.request, "حُفظت الأوزان، ويُعاد تقييم ملفات المشروع بها.")
        return redirect("rules:list", self.project.pk)
