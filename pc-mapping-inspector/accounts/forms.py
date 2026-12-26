from django import forms
from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm, BaseUserCreationForm

from .models import User
from .throttle import LoginGuard

ADMIN_LABEL = "مدير النظام (Admin)"
ADMIN_HELP = "يدير المستخدمين والمشاريع، ويصل إلى كل المشاريع."


class LoginForm(AuthenticationForm):
    throttled = False

    def clean(self):
        username = self.cleaned_data.get("username")
        if not username or not self.cleaned_data.get("password"):
            return super().clean()
        guard = LoginGuard(self.request, username)
        if not guard.allows():
            self.throttled = True
            raise forms.ValidationError(
                "أُوقفت محاولات الدخول مؤقتاً لكثرتها. "
                f"حاول بعد {settings.LOGIN_WINDOW_MINUTES} دقيقة، أو تواصل مع مدير النظام."
            )
        try:
            data = super().clean()
        except forms.ValidationError:
            guard.failed()
            raise
        guard.succeeded()
        return data


class UserCreateForm(BaseUserCreationForm):
    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email", "is_superuser"]
        labels = {"is_superuser": ADMIN_LABEL}
        help_texts = {"is_superuser": ADMIN_HELP}


class UserUpdateForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email", "is_superuser", "is_active"]
        labels = {"is_superuser": ADMIN_LABEL, "is_active": "الحساب مفعّل"}
        help_texts = {
            "is_superuser": ADMIN_HELP,
            "is_active": "ألغِ التفعيل لمنع الدخول مع بقاء السجل.",
        }

    def clean(self):
        data = super().clean()
        stays_admin = data.get("is_superuser") and data.get("is_active")
        if not stays_admin:
            # القفل يمنع مديرين من إلغاء صلاحية بعضهما في اللحظة نفسها.
            admins = User.objects.select_for_update().filter(is_superuser=True, is_active=True)
            remaining = {user.pk for user in admins} - {self.instance.pk}
            if not remaining:
                raise forms.ValidationError("يجب أن يبقى مدير نظام مفعّل واحد على الأقل.")
        return data
