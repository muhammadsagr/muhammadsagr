from django.urls import include, path

from .views import health

urlpatterns = [
    path("health/", health, name="health"),
    path("audit/", include("audit.urls")),
    path("accounts/", include("accounts.urls")),
    path("", include("projects.urls")),
    path("projects/<int:project_id>/uploads/", include("uploads.urls")),
    path("projects/<int:project_id>/", include("inspector.urls")),
    path("projects/<int:project_id>/", include("rules.urls")),
    path("projects/<int:project_id>/comparisons/", include("comparisons.urls")),
]
