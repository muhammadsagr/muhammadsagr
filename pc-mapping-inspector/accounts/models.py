from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """``is_superuser`` هو دور Admin. دورا Editor وViewer لكل مشروع في Membership."""

    class Meta(AbstractUser.Meta):
        ordering = ["username"]

    @property
    def is_admin(self) -> bool:
        # يُفحص التفعيل هنا أيضاً لأن بعض مزودي الدخول الخارجيين لا يفحصونه.
        return self.is_active and self.is_superuser

    @property
    def display_name(self) -> str:
        return self.get_full_name() or self.username


class LoginFailure(models.Model):
    """محاولة دخول فاشلة حديثة. تُحذف بعد انتهاء مدتها، والأثر الدائم في سجل التدقيق."""

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    username_key = models.CharField(max_length=64)
    ip_address = models.GenericIPAddressField(null=True)

    class Meta:
        indexes = [models.Index(fields=["ip_address", "created_at"])]
