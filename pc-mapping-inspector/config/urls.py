from django.urls import include, path

urlpatterns = [
    path("accounts/", include("accounts.urls")),
    path("", include("projects.urls")),
    path("projects/<int:project_id>/uploads/", include("uploads.urls")),
    path("projects/<int:project_id>/mappings/", include("inspector.urls")),
]
