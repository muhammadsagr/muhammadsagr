from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views import View
from django.views.generic import ListView, TemplateView

from audit.models import Action
from audit.services import record
from config.htmx import is_fragment
from projects.access import ProjectAccessMixin

from . import exports, queries
from .forms import MappingFilterForm
from .models import LineageStatus, Mapping


class MappingListView(ProjectAccessMixin, ListView):
    template_name = "inspector/mapping_list.html"
    paginate_by = 50

    def get_queryset(self):
        self.filters = MappingFilterForm(self.request.GET, project=self.project)
        return self.filters.results()

    def get_template_names(self):
        fragment = is_fragment(self.request)
        return ["inspector/_mapping_table.html" if fragment else self.template_name]

    def get_context_data(self, **kwargs):
        return super().get_context_data(filters=self.filters, **kwargs)


class MappingListExportView(ProjectAccessMixin, View):
    http_method_names = ["get"]

    def get(self, request, project_id):
        filters = MappingFilterForm(request.GET, project=self.project)
        record(request, Action.EXPORTED, project=self.project, target="mappings")
        return exports.workbook_response(
            f"{self.project.name} mappings", [exports.list_sheet(filters.results())]
        )


class MappingMixin(ProjectAccessMixin):
    """يجلب الـ Mapping من ملفات المشروع الذي فُحصت صلاحيته فقط."""

    tab = ""

    def get_mapping(self) -> Mapping:
        return get_object_or_404(
            Mapping.objects.select_related("upload", "folder"),
            pk=self.kwargs["mapping_id"],
            upload__in=self.project.uploads.analyzed(),
        )

    def dispatch_mapping(self):
        self.mapping = self.get_mapping()
        return self.mapping

    def get_context_data(self, **kwargs):
        return super().get_context_data(mapping=self.mapping, tab=self.tab, **kwargs)

    def get(self, request, *args, **kwargs):
        self.dispatch_mapping()
        return super().get(request, *args, **kwargs)


class MappingLineageView(MappingMixin, ListView):
    template_name = "inspector/lineage.html"
    paginate_by = 100
    tab = "lineage"

    def get_queryset(self):
        fields = self.mapping.field_lineages.order_by("pk")
        self.status = self.request.GET.get("status", "")
        if self.status in LineageStatus.values:
            fields = fields.filter(status=self.status)
        return fields

    def get_context_data(self, **kwargs):
        mapping = self.mapping
        context = super().get_context_data(
            status=self.status,
            totals=[(s, getattr(mapping, f"fields_{s.value}")) for s in LineageStatus],
            used_in=mapping.used_in.select_related("mapping").order_by("mapping__name")[:100],
            **kwargs,
        )
        context["fields"] = queries.attach_nodes(list(context["object_list"]))
        return context


class MappingInstancesView(MappingMixin, TemplateView):
    template_name = "inspector/instances.html"
    tab = "instances"

    def get_context_data(self, **kwargs):
        instances = self.mapping.instances.select_related("transformation", "mapplet")
        opened = self.request.GET.get("open", "")
        return super().get_context_data(
            instances=instances.order_by("pk"),
            opened=int(opened) if opened.isdecimal() else None,
            **kwargs,
        )


class InstanceView(MappingMixin, TemplateView):
    """منافذ Instance واحد وخصائصه؛ تُحمَّل عند فتحه."""

    template_name = "inspector/_instance.html"

    def get_context_data(self, **kwargs):
        instance = get_object_or_404(
            self.mapping.instances.select_related("transformation"),
            pk=self.kwargs["instance_id"],
        )
        definition = instance.transformation
        return super().get_context_data(
            instance=instance,
            definition=queries.Definition(instance),
            ports=definition.ports.order_by("position") if definition else [],
            **kwargs,
        )


class MappingSqlView(MappingMixin, TemplateView):
    template_name = "inspector/sql.html"
    tab = "sql"

    def get_context_data(self, **kwargs):
        items = [d for d in queries.definitions(self.mapping) if d.sql]
        return super().get_context_data(items=items, **kwargs)


class MappingGraphView(MappingMixin, TemplateView):
    template_name = "inspector/graph.html"
    tab = "graph"


class MappingGraphDataView(MappingMixin, View):
    http_method_names = ["get"]

    def get(self, request, *args, **kwargs):
        return JsonResponse(queries.instance_graph(self.dispatch_mapping()))


class MappingDiagnosticsView(MappingMixin, ListView):
    template_name = "inspector/diagnostics.html"
    paginate_by = 100
    tab = "diagnostics"

    def get_queryset(self):
        return self.mapping.diagnostics.all()


class FieldMixin(MappingMixin):
    tab = "lineage"

    def get_field(self):
        item = get_object_or_404(self.mapping.field_lineages, pk=self.kwargs["field_id"])
        return queries.attach_nodes([item])[0]


class FieldView(FieldMixin, TemplateView):
    template_name = "inspector/field.html"

    def get_context_data(self, **kwargs):
        item = self.get_field()
        return super().get_context_data(field=item, trace=queries.trace_field(item), **kwargs)


class FieldGraphDataView(FieldMixin, View):
    http_method_names = ["get"]

    def get(self, request, *args, **kwargs):
        self.dispatch_mapping()
        return JsonResponse(queries.trace_field(self.get_field()).graph())


class MappingExportView(MappingMixin, View):
    http_method_names = ["get"]

    def get(self, request, *args, **kwargs):
        mapping = self.dispatch_mapping()
        record(request, Action.EXPORTED, project=self.project, target=mapping)
        return exports.workbook_response(mapping.name, exports.mapping_sheets(mapping))
