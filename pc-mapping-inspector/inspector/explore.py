"""البحث الشامل وتحليل الأثر."""

from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views import View
from django.views.generic import TemplateView

from audit.models import Action
from audit.services import record
from config.htmx import is_fragment
from projects.access import ProjectAccessMixin

from . import exports, impact, search
from .forms import ImpactForm, SearchForm

MAX_SUGGESTIONS = 500
MAX_ROUTES = 10
MAX_MENTIONS = 50


class SearchView(ProjectAccessMixin, TemplateView):
    page_size = 50
    SECTIONS = {
        "tables": "الجداول",
        "columns": "حقول الجداول",
        "ports": "منافذ التحويلات",
        "expressions": "التعبيرات",
        "attributes": "SQL والخصائص",
    }

    def get_template_names(self):
        name = "_search_results" if is_fragment(self.request) else "search"
        return [f"inspector/{name}.html"]

    def get_context_data(self, **kwargs):
        form = SearchForm(self.request.GET, project=self.project)
        section = self.request.GET.get("in", "")
        if section not in self.SECTIONS:
            section = "tables"
        context = super().get_context_data(
            form=form, sections=self.SECTIONS.items(), section=section, **kwargs
        )
        # الفراغ عند فتح الصفحة ليس خطأً
        if form.selected_upload and self.request.GET.get("q") and form.is_valid():
            context |= self.results(form.selected_upload.pk, form.cleaned_data["q"], section)
        return context

    def results(self, upload_id: int, text: str, section: str) -> dict:
        names = None
        if section == "tables":
            names = impact.table_names(upload_id)
            found = search.find_tables(names, text)
        else:
            found = getattr(search, f"find_{section}")(upload_id, text)
        paginator = Paginator(found, self.page_size)
        page = paginator.get_page(self.request.GET.get("page"))
        rows = list(page.object_list)
        if section == "tables":
            rows = search.table_usage(upload_id, names, rows)
        elif section == "attributes":
            search.attach_usage(o.transformation for o in rows)
            for owner in rows:
                owner.matches = search.matching_attributes(owner, text)
        else:
            search.attach_usage(p.transformation for p in rows)
            if section == "expressions":
                for port in rows:
                    port.excerpt = search.excerpt(port.expression, text)
        return {
            "searched": True,
            "rows": rows,
            "page_obj": page,
            "paginator": paginator,
            "is_paginated": page.has_other_pages(),
            "capped": paginator.count >= search.MAX_RESULTS,
        }


class ImpactMixin(ProjectAccessMixin):
    """يقرأ الاختيار من الرابط. اسم جدول غير معروف يعيد اقتراحات بدل خطأ."""

    def read(self) -> bool:
        """هل يوجد اختيار صالح للتحليل؟"""
        self.form = form = ImpactForm(self.request.GET, project=self.project)
        self.upload = form.selected_upload
        self.table = self.column = ""
        self.unknown = False
        self.names = impact.table_names(self.upload.pk) if self.upload else None
        typed = self.request.GET.get("table", "").strip()
        if not typed or self.upload is None:
            return False
        if typed not in self.names:
            self.unknown = True
            return False
        self.table = self.names.canonical(typed)
        self.columns = impact.columns_of(self.upload.pk, self.names, typed)
        form.set_columns(self.columns)
        column = self.request.GET.get("column", "").upper()
        self.column = column if column in self.columns else ""
        self.downstream = self.request.GET.get("direction") != ImpactForm.UP
        return True

    def analyze(self):
        columns = [self.column] if self.column else self.columns
        return impact.analyze(
            self.upload.pk, self.names, self.table, columns, downstream=self.downstream
        )

    def mentions(self):
        return impact.sql_mentions(
            self.upload.pk, self.names, self.table, self.column, MAX_MENTIONS
        )

    @property
    def subject(self) -> str:
        return f"{self.table}.{self.column}" if self.column else self.table


class ImpactView(ImpactMixin, TemplateView):
    template_name = "inspector/impact.html"
    page_size = 100

    def get_context_data(self, **kwargs):
        ready = self.read()
        context = super().get_context_data(form=self.form, ready=ready, **kwargs)
        if not ready:
            typed = self.request.GET.get("table", "").strip()
            names = self.names.matching(typed) if self.names else []
            return context | {
                "unknown": self.unknown,
                "typed": typed,
                "suggestions": names[:20] if self.unknown else [],
                "tables": list(self.names)[:MAX_SUGGESTIONS] if self.names else [],
            }
        result = self.analyze()
        paginator = Paginator(result.reached, self.page_size)
        page = paginator.get_page(self.request.GET.get("page"))
        mentions = self.mentions()
        search.attach_usage(owner.transformation for owner, _, _ in mentions)
        return context | {
            "tables": list(self.names)[:MAX_SUGGESTIONS],
            "subject": self.subject,
            "column": self.column,
            "table": self.table,
            "downstream": self.downstream,
            "truncated": result.truncated,
            "totals": {
                "fields": len(result.reached),
                "tables": len({r.field.table for r in result.reached if r.field.table}),
                "mappings": len(result.mappings),
                "in_value": sum(r.in_value for r in result.reached),
            },
            "rows": impact.attach_mappings(page.object_list, per_field=MAX_ROUTES),
            "page_obj": page,
            "paginator": paginator,
            "is_paginated": page.has_other_pages(),
            "mentions": mentions,
        }


class ImpactGraphDataView(ImpactMixin, View):
    http_method_names = ["get"]

    def get(self, request, project_id):
        if not self.read():
            return JsonResponse({"nodes": [], "edges": [], "truncated": False})
        return JsonResponse(impact.graph(self.analyze(), by_table=not self.column))


class ImpactExportView(ImpactMixin, View):
    http_method_names = ["get"]

    def get(self, request, project_id):
        if not self.read():
            page = reverse("inspector:impact", args=[project_id])
            return redirect(f"{page}?{request.GET.urlencode()}")
        sheets = exports.impact_sheets(self, self.analyze(), self.mentions())
        record(request, Action.EXPORTED, project=self.project, target=f"impact {self.subject}")
        return exports.workbook_response(f"impact {self.subject}", sheets)
