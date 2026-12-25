from django.urls import path

from . import views

app_name = "projects"

urlpatterns = [
    path("", views.ProjectListView.as_view(), name="list"),
    path("projects/new/", views.ProjectCreateView.as_view(), name="create"),
    path("projects/<int:project_id>/", views.ProjectDashboardView.as_view(), name="dashboard"),
    path("projects/<int:project_id>/edit/", views.ProjectUpdateView.as_view(), name="update"),
    path("projects/<int:project_id>/delete/", views.ProjectDeleteView.as_view(), name="delete"),
    path("projects/<int:project_id>/members/", views.MemberListView.as_view(), name="members"),
    path(
        "projects/<int:project_id>/members/<int:membership_id>/role/",
        views.MemberRoleView.as_view(),
        name="member_role",
    ),
    path(
        "projects/<int:project_id>/members/<int:membership_id>/remove/",
        views.MemberRemoveView.as_view(),
        name="member_remove",
    ),
]
