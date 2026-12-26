from django.urls import path

from . import views

app_name = "rules"

urlpatterns = [
    path("findings/", views.FindingListView.as_view(), name="findings"),
    path("findings/state/", views.CheckStateView.as_view(), name="state"),
    path("findings/export/", views.FindingExportView.as_view(), name="export"),
    path("findings/decide/", views.FindingDecideView.as_view(), name="decide"),
    path("rules/", views.RuleListView.as_view(), name="list"),
    path("rules/<str:code>/", views.RuleUpdateView.as_view(), name="update"),
]
