from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import SetPasswordForm
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from django.urls import reverse_lazy
from django.views.generic import CreateView, FormView, ListView, UpdateView

from audit.models import Action
from audit.services import record

from .forms import LoginForm, UserCreateForm, UserUpdateForm
from .models import User
from .permissions import AdminRequiredMixin


class LoginView(auth_views.LoginView):
    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def form_invalid(self, form):
        response = super().form_invalid(form)
        if form.throttled:
            response.status_code = 429
        return response


class PasswordChangeView(auth_views.PasswordChangeView):
    template_name = "form.html"
    success_url = reverse_lazy("projects:list")
    extra_context = {"title": "تغيير كلمة المرور", "submit": "تغيير كلمة المرور"}

    def dispatch(self, request, *args, **kwargs):
        if not request.user.has_usable_password():  # كلمة المرور لدى مزود خارجي
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        record(self.request, Action.PASSWORD_CHANGED, target=self.request.user)
        messages.success(self.request, "تغيرت كلمة المرور.")
        return response


class UserListView(AdminRequiredMixin, ListView):
    model = User
    template_name = "accounts/user_list.html"
    paginate_by = 50


class UserFormMixin(AdminRequiredMixin):
    model = User
    template_name = "form.html"
    success_url = reverse_lazy("users:list")


class UserCreateView(UserFormMixin, CreateView):
    form_class = UserCreateForm
    extra_context = {"title": "إضافة مستخدم", "submit": "إضافة المستخدم"}

    def form_valid(self, form):
        response = super().form_valid(form)
        record(
            self.request, Action.USER_CREATED, target=self.object, admin=self.object.is_superuser
        )
        messages.success(self.request, f"أُضيف المستخدم {self.object.username}.")
        return response


class UserUpdateView(UserFormMixin, UpdateView):
    form_class = UserUpdateForm
    context_object_name = "account"  # كي لا يحجب متغير user في القالب
    pk_url_kwarg = "user_id"
    extra_context = {"title": "تعديل مستخدم", "submit": "حفظ التعديلات"}

    def form_valid(self, form):
        response = super().form_valid(form)
        if form.changed_data:
            record(
                self.request,
                Action.USER_CHANGED,
                target=self.object,
                fields=form.changed_data,
                admin=self.object.is_superuser,
                active=self.object.is_active,
            )
        messages.success(self.request, f"حُفظت بيانات {self.object.username}.")
        return response


class UserPasswordView(AdminRequiredMixin, FormView):
    form_class = SetPasswordForm
    template_name = "form.html"
    success_url = reverse_lazy("users:list")

    def get_form_kwargs(self):
        self.account = get_object_or_404(User, pk=self.kwargs["user_id"])
        return {**super().get_form_kwargs(), "user": self.account}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        title = f"كلمة مرور جديدة للمستخدم {self.account.username}"
        return {**context, "title": title, "submit": "تعيين كلمة المرور"}

    def form_valid(self, form):
        form.save()
        record(self.request, Action.PASSWORD_CHANGED, target=self.account)
        messages.success(self.request, f"تغيرت كلمة مرور {self.account.username}.")
        return super().form_valid(form)
