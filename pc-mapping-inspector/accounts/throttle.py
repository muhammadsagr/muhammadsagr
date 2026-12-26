"""حد محاولات الدخول الفاشلة، في قاعدة البيانات لأن عمليات الويب لا تتشارك الذاكرة.

الحد الأول للحساب من عنوان واحد، فلا يستطيع أحد إيقاف حساب غيره من جهاز آخر.
والثاني للعنوان كله، ضد تجربة كلمة مرور واحدة على حسابات كثيرة.
"""

from datetime import timedelta

from django.conf import settings
from django.db import connection
from django.utils import timezone
from django.utils.crypto import salted_hmac

from audit.models import Action
from audit.services import record
from audit.signals import known_username

from .models import LoginFailure

_LOCK = 7102


class LoginGuard:
    def __init__(self, request, username: str) -> None:
        self.request, self.username = request, username
        self.ip = request.META.get("REMOTE_ADDR") or None
        # بصمة لا نص: قد يكتب المستخدم كلمة مروره في حقل الاسم.
        self.key = salted_hmac("accounts.login", username.casefold()).hexdigest()

    def _counts(self) -> tuple[int, int]:
        since = timezone.now() - timedelta(minutes=settings.LOGIN_WINDOW_MINUTES)
        recent = LoginFailure.objects.filter(ip_address=self.ip, created_at__gte=since)
        return recent.filter(username_key=self.key).count(), recent.count()

    def allows(self) -> bool:
        """القفل يمنع إرسال محاولات متوازية تتجاوز العدّ. ولا ينتظر، كي لا تُحجز الخوادم."""
        number = int(salted_hmac("accounts.login.lock", f"{self.key}{self.ip}").hexdigest()[:7], 16)
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_xact_lock(%s, %s)", [_LOCK, number])
            if not cursor.fetchone()[0]:
                return False
        account, address = self._counts()
        return account < settings.LOGIN_LIMIT and address < settings.LOGIN_LIMIT_PER_IP

    def failed(self) -> None:
        LoginFailure.objects.create(username_key=self.key, ip_address=self.ip)
        account, address = self._counts()
        if account == settings.LOGIN_LIMIT or address == settings.LOGIN_LIMIT_PER_IP:
            record(
                self.request,
                Action.LOGIN_BLOCKED,
                target=known_username(self.username),
                scope="account" if account == settings.LOGIN_LIMIT else "address",
            )

    def succeeded(self) -> None:
        LoginFailure.objects.filter(username_key=self.key, ip_address=self.ip).delete()


def forget_old_failures() -> None:
    limit = timezone.now() - timedelta(minutes=settings.LOGIN_WINDOW_MINUTES)
    LoginFailure.objects.filter(created_at__lt=limit).delete()
