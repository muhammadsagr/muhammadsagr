import json

from django.conf import settings
from django.db import models


class Action(models.TextChoices):
    LOGIN = "login", "دخول"
    LOGIN_FAILED = "login_failed", "محاولة دخول فاشلة"
    LOGIN_BLOCKED = "login_blocked", "إيقاف مؤقت لمحاولات الدخول"
    LOGOUT = "logout", "خروج"
    USER_CREATED = "user_created", "إنشاء مستخدم"
    USER_CHANGED = "user_changed", "تعديل مستخدم"
    PASSWORD_CHANGED = "password_changed", "تغيير كلمة المرور"  # noqa: S105
    PROJECT_CREATED = "project_created", "إنشاء مشروع"
    PROJECT_CHANGED = "project_changed", "تعديل مشروع"
    PROJECT_DELETED = "project_deleted", "حذف مشروع"
    MEMBER_ADDED = "member_added", "إضافة عضو"
    MEMBER_CHANGED = "member_changed", "تغيير دور عضو"
    MEMBER_REMOVED = "member_removed", "إزالة عضو"
    UPLOAD_CREATED = "upload_created", "رفع ملف"
    UPLOAD_REANALYZED = "upload_reanalyzed", "إعادة تحليل ملف"
    UPLOAD_DELETED = "upload_deleted", "حذف ملف ونتائجه"
    RULE_CHANGED = "rule_changed", "تعديل قاعدة فحص"
    FINDINGS_DECIDED = "findings_decided", "تغيير حالة مخالفات"
    COMPARED = "compared", "مقارنة ملفين"
    EXPORTED = "exported", "تصدير"
    FILE_EXPIRED = "file_expired", "حذف ملف أصلي بعد مدة الحفظ"


class AuditLog(models.Model):
    """حدث لا يُعدَّل. الأسماء منسوخة نصاً كي تبقى مفهومة بعد حذف أصحابها."""

    created_at = models.DateTimeField("الوقت", auto_now_add=True)
    action = models.CharField("الحدث", max_length=32, choices=Action)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    username = models.CharField("المستخدم", max_length=150, blank=True)
    project = models.ForeignKey(
        "projects.Project", null=True, on_delete=models.SET_NULL, related_name="+"
    )
    project_name = models.CharField("المشروع", max_length=120, blank=True)
    target = models.CharField("العنصر", max_length=200, blank=True)
    details = models.JSONField("التفاصيل", default=dict)
    ip_address = models.GenericIPAddressField("العنوان", null=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["-created_at", "-id"]),
            models.Index(fields=["action", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.get_action_display()} {self.target}".strip()

    @property
    def detail_rows(self) -> list[tuple[str, str]]:
        return [
            (name, value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
            for name, value in self.details.items()
        ]
