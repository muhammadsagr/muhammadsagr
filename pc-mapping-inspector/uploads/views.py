from django.conf import settings
from django.contrib import messages
from django.db.models import Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import FormView, ListView

from audit.models import Action
from audit.services import record
from config.htmx import is_fragment
from core.diagnostics import MESSAGES
from inspector.models import Diagnostic
from projects.access import Access, ProjectAccessMixin

from .forms import UploadForm
from .models import Upload
from .services import DuplicateUpload, create_upload, request_analysis, request_deletion


class UploadListView(ProjectAccessMixin, ListView):
    """القائمة. طلبات HTMX الدورية تحصل على الجدول وحده."""

    template_name = "uploads/upload_list.html"
    paginate_by = 25

    def get_queryset(self):
        return self.project.uploads.visible().select_related("uploaded_by")

    def get_template_names(self):
        if is_fragment(self.request):
            return ["uploads/_table.html"]
        return [self.template_name]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["polling"] = any(upload.is_active for upload in context["object_list"])
        return context


class UploadCreateView(ProjectAccessMixin, FormView):
    """يرد بـ JSON على static/js/upload.js، وبصفحة كاملة على النموذج العادي."""

    required_access = Access.EDIT
    form_class = UploadForm
    template_name = "uploads/upload_form.html"
    extra_context = {
        "max_bytes": settings.UPLOAD_MAX_BYTES,
        "retention_days": settings.UPLOAD_RETENTION_DAYS,
    }

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()  # يقرأ جسم الطلب، فتُضبط العلامة بعده
        return {**kwargs, "too_large": getattr(self.request, "upload_too_large", False)}

    def form_valid(self, form):
        try:
            upload = create_upload(
                project=self.project,
                user=self.request.user,
                file=form.cleaned_data["file"],
                environment=form.cleaned_data["environment"],
                version=form.cleaned_data["version"],
            )
        except DuplicateUpload as duplicate:
            messages.warning(self.request, "هذا الملف مرفوع من قبل في المشروع. هذه نتيجته.")
            return self._finish(duplicate.upload)
        record(
            self.request,
            Action.UPLOAD_CREATED,
            project=self.project,
            target=upload,
            sha256=upload.sha256,
            size=upload.size,
        )
        return self._finish(upload)

    def _finish(self, upload):
        url = reverse("uploads:detail", args=[self.project.pk, upload.pk])
        return JsonResponse({"url": url}) if self._wants_json() else redirect(url)

    def form_invalid(self, form):
        if self._wants_json():
            errors = [error for group in form.errors.values() for error in group]
            return JsonResponse({"errors": errors}, status=422)
        return super().form_invalid(form)

    def _wants_json(self) -> bool:
        return self.request.headers.get("Accept") == "application/json"


class UploadMixin(ProjectAccessMixin):
    """يجلب الملف من المشروع الذي فُحصت صلاحيته فقط."""

    def get_upload(self) -> Upload:
        return get_object_or_404(self.project.uploads.visible(), pk=self.kwargs["upload_id"])


class UploadDetailView(UploadMixin, ListView):
    """حالة الملف وأعداد عناصره وتشخيصاته."""

    template_name = "uploads/upload_detail.html"
    paginate_by = 50

    def get_queryset(self):
        self.upload = self.get_upload()
        diagnostics = Diagnostic.objects.filter(upload=self.upload)
        self.code = self.request.GET.get("code", "")
        if self.code:
            diagnostics = diagnostics.filter(code=self.code)
        return diagnostics

    def get_template_names(self):
        if is_fragment(self.request):
            return ["uploads/_status.html"]
        return [self.template_name]

    def get_context_data(self, **kwargs):
        totals = (
            Diagnostic.objects.filter(upload=self.upload)
            .order_by()
            .values("code", "level")
            .annotate(total=Sum("count"))
            .order_by("-level", "-total")
        )
        summary = [{**row, "message": MESSAGES.get(row["code"], row["code"])} for row in totals]
        return super().get_context_data(
            upload=self.upload, summary=summary, code=self.code, **kwargs
        )


class UploadAnalyzeView(UploadMixin, View):
    required_access = Access.EDIT
    http_method_names = ["post"]

    def post(self, request, project_id, upload_id):
        upload = self.get_upload()
        if request_analysis(upload):
            record(request, Action.UPLOAD_REANALYZED, project=self.project, target=upload)
            messages.success(request, "أُضيف الملف إلى قائمة التحليل.")
        else:
            messages.error(request, "تعذرت إعادة التحليل: الملف قيد المعالجة أو حُذف أصله.")
        return redirect("uploads:detail", self.project.pk, upload.pk)


class UploadDeleteView(UploadMixin, View):
    required_access = Access.ADMIN
    http_method_names = ["post"]

    def post(self, request, project_id, upload_id):
        upload = self.get_upload()
        request_deletion(upload)
        record(
            request,
            Action.UPLOAD_DELETED,
            project=self.project,
            target=upload,
            sha256=upload.sha256,
        )
        messages.success(request, "حُذف الملف ونتائجه.")
        return redirect("uploads:list", self.project.pk)
