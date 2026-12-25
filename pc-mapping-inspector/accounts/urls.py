from django.contrib.auth import views as auth_views
from django.urls import include, path

from . import views

users = [
    path("", views.UserListView.as_view(), name="list"),
    path("new/", views.UserCreateView.as_view(), name="create"),
    path("<int:user_id>/", views.UserUpdateView.as_view(), name="update"),
    path("<int:user_id>/password/", views.UserPasswordView.as_view(), name="password"),
]

urlpatterns = [
    path(
        "login/",
        auth_views.LoginView.as_view(
            template_name="accounts/login.html", redirect_authenticated_user=True
        ),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("password/", views.PasswordChangeView.as_view(), name="password_change"),
    path("users/", include((users, "users"))),
]
