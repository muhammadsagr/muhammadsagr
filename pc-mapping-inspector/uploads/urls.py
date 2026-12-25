from django.urls import path

from . import views

app_name = "uploads"

urlpatterns = [
    path("", views.UploadListView.as_view(), name="list"),
    path("new/", views.UploadCreateView.as_view(), name="create"),
    path("<int:upload_id>/", views.UploadDetailView.as_view(), name="detail"),
    path("<int:upload_id>/analyze/", views.UploadAnalyzeView.as_view(), name="analyze"),
    path("<int:upload_id>/delete/", views.UploadDeleteView.as_view(), name="delete"),
]
