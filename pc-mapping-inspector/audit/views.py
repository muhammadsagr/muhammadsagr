from django.utils import timezone
from django.views import View
from django.views.generic import ListView

from accounts.permissions import AdminRequiredMixin
from config.htmx import is_fragment
from core.export import Sheet
from inspector.exports import workbook_response

from .forms import AuditFilterForm
from .models import Action
from .services import record


class AuditLogView(AdminRequiredMixin, ListView):
    paginate_by = 50

    def get_queryset(self):
        self.filters = AuditFilterForm(self.request.GET)
        return self.filters.results()

    def get_template_names(self):
        return ["audit/_entries.html" if is_fragment(self.request) else "audit/log.html"]

    def get_context_data(self, **kwargs):
        return super().get_context_data(filters=self.filters, **kwargs)


class AuditExportView(AdminRequiredMixin, View):
    http_method_names = ["get"]

    def get(self, request):
        entries = AuditFilterForm(request.GET).results()
        sheet = Sheet(
            "سجل التدقيق",
            [
                ("الوقت", 20, True),
                ("الحدث", 26, False),
                ("المستخدم", 24, True),
                ("المشروع", 28, True),
                ("العنصر", 44, True),
                ("العنوان", 18, True),
                ("التفاصيل", 80, True),
            ],
            (
                (
                    f"{timezone.localtime(e.created_at):%Y-%m-%d %H:%M:%S}",
                    e.get_action_display(),
                    e.username,
                    e.project_name,
                    e.target,
                    e.ip_address or "",
                    "\n".join(f"{name}: {value}" for name, value in e.detail_rows),
                )
                for e in entries.iterator(chunk_size=1000)
            ),
        )
        response = workbook_response("audit log", [sheet])
        record(request, Action.EXPORTED, target="audit log")
        return response
