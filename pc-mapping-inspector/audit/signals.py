from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver

from .models import Action
from .services import record


def known_username(username: str) -> str:
    """الاسم إن كان حساباً قائماً، وإلا فارغ: قد يكتب المستخدم كلمة مروره في حقل الاسم."""
    users = get_user_model().objects
    known = "\x00" not in username and users.filter(username=username).exists()
    return username if known else ""


@receiver(user_logged_in)
def on_login(request, user, **kwargs):
    record(request, Action.LOGIN, user=user)


@receiver(user_logged_out)
def on_logout(request, user, **kwargs):
    if user is not None:
        record(request, Action.LOGOUT, user=user)


@receiver(user_login_failed)
def on_login_failed(credentials, request=None, **kwargs):
    username = str(credentials.get(get_user_model().USERNAME_FIELD) or "")
    record(request, Action.LOGIN_FAILED, target=known_username(username))
