from django.urls import path

from . import views

app_name = "inspector"

urlpatterns = [
    path("", views.MappingListView.as_view(), name="list"),
    path("export/", views.MappingListExportView.as_view(), name="list_export"),
    path("<int:mapping_id>/", views.MappingLineageView.as_view(), name="lineage"),
    path("<int:mapping_id>/instances/", views.MappingInstancesView.as_view(), name="instances"),
    path(
        "<int:mapping_id>/instances/<int:instance_id>/",
        views.InstanceView.as_view(),
        name="instance",
    ),
    path("<int:mapping_id>/sql/", views.MappingSqlView.as_view(), name="sql"),
    path("<int:mapping_id>/graph/", views.MappingGraphView.as_view(), name="graph"),
    path("<int:mapping_id>/graph/data/", views.MappingGraphDataView.as_view(), name="graph_data"),
    path(
        "<int:mapping_id>/diagnostics/", views.MappingDiagnosticsView.as_view(), name="diagnostics"
    ),
    path("<int:mapping_id>/export/", views.MappingExportView.as_view(), name="export"),
    path("<int:mapping_id>/fields/<int:field_id>/", views.FieldView.as_view(), name="field"),
    path(
        "<int:mapping_id>/fields/<int:field_id>/data/",
        views.FieldGraphDataView.as_view(),
        name="field_data",
    ),
]
