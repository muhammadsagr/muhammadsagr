from django.urls import path

from . import views

app_name = "comparisons"

urlpatterns = [
    path("", views.ComparisonListView.as_view(), name="list"),
    path("<int:comparison_id>/", views.ComparisonDetailView.as_view(), name="detail"),
    path("<int:comparison_id>/state/", views.ComparisonStateView.as_view(), name="state"),
    path("<int:comparison_id>/export/", views.ComparisonExportView.as_view(), name="export"),
    path(
        "<int:comparison_id>/items/<int:item_id>/", views.ComparisonItemView.as_view(), name="item"
    ),
]
