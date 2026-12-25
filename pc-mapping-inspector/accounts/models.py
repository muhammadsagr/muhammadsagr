from django.contrib.auth.models import AbstractUser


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
