from django.urls import path

from . import explore, views

app_name = "inspector"

urlpatterns = [
    path("search/", explore.SearchView.as_view(), name="search"),
    path("impact/", explore.ImpactView.as_view(), name="impact"),
    path("impact/data/", explore.ImpactGraphDataView.as_view(), name="impact_data"),
    path("impact/export/", explore.ImpactExportView.as_view(), name="impact_export"),
    path("mappings/", views.MappingListView.as_view(), name="list"),
    path("mappings/export/", views.MappingListExportView.as_view(), name="list_export"),
    path("mappings/<int:mapping_id>/", views.MappingLineageView.as_view(), name="lineage"),
    path(
        "mappings/<int:mapping_id>/instances/",
        views.MappingInstancesView.as_view(),
        name="instances",
    ),
    path(
        "mappings/<int:mapping_id>/instances/<int:instance_id>/",
        views.InstanceView.as_view(),
        name="instance",
    ),
    path("mappings/<int:mapping_id>/sql/", views.MappingSqlView.as_view(), name="sql"),
    path("mappings/<int:mapping_id>/graph/", views.MappingGraphView.as_view(), name="graph"),
    path(
        "mappings/<int:mapping_id>/graph/data/",
        views.MappingGraphDataView.as_view(),
        name="graph_data",
    ),
    path(
        "mappings/<int:mapping_id>/diagnostics/",
        views.MappingDiagnosticsView.as_view(),
        name="diagnostics",
    ),
    path("mappings/<int:mapping_id>/export/", views.MappingExportView.as_view(), name="export"),
    path(
        "mappings/<int:mapping_id>/fields/<int:field_id>/", views.FieldView.as_view(), name="field"
    ),
    path(
        "mappings/<int:mapping_id>/fields/<int:field_id>/data/",
        views.FieldGraphDataView.as_view(),
        name="field_data",
    ),
]
