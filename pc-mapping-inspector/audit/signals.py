from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver

from .models import Action
from .services import record


@receiver(user_logged_in)
def on_login(request, user, **kwargs):
    record(request, Action.LOGIN, user=user)


@receiver(user_logged_out)
def on_logout(request, user, **kwargs):
    if user is not None:
        record(request, Action.LOGOUT, user=user)


@receiver(user_login_failed)
def on_login_failed(credentials, request=None, **kwargs):
    # يُحفظ الاسم إذا كان حساباً قائماً فقط، فقد يكتب المستخدم كلمة مروره في حقل الاسم.
    model = get_user_model()
    username = str(credentials.get(model.USERNAME_FIELD) or "")
    known = "\x00" not in username and model.objects.filter(username=username).exists()
    record(request, Action.LOGIN_FAILED, target=username if known else "")
