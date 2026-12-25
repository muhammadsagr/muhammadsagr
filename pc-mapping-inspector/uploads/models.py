from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


class Status(models.TextChoices):
    QUEUED = "queued", "في الانتظار"
    PROCESSING = "processing", "قيد التحليل"
    DONE = "done", "مكتمل"
    FAILED = "failed", "فشل"
    DELETING = "deleting", "قيد الحذف"


class Environment(models.TextChoices):
    DEV = "dev", "تطوير (DEV)"
    TEST = "test", "اختبار (TEST)"
    UAT = "uat", "قبول (UAT)"
    PROD = "prod", "إنتاج (PROD)"


class UploadQuerySet(models.QuerySet):
    def visible(self):
        return self.exclude(status=Status.DELETING)

    def analyzed(self):
        """ما له نتائج محفوظة، ولو كان يُعاد تحليله الآن."""
        return self.visible().filter(analyzed_at__isnull=False)


class Upload(models.Model):
    """ملف مرفوع ونتيجة تحليله. الملف الأصلي مؤقت، والنتائج تبقى بعد حذفه."""

    project = models.ForeignKey(
        "projects.Project", on_delete=models.CASCADE, related_name="uploads"
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    original_name = models.CharField("الملف", max_length=255)
    environment = models.CharField("البيئة", max_length=10, choices=Environment)
    version = models.CharField("الإصدار", max_length=50, blank=True)
    sha256 = models.CharField("البصمة", max_length=64)
    size = models.BigIntegerField("الحجم")
    stored_name = models.CharField(max_length=32, blank=True)  # فارغ بعد حذف الملف الأصلي

    status = models.CharField("الحالة", max_length=10, choices=Status, default=Status.QUEUED)
    error = models.CharField("سبب الفشل", max_length=300, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    element_counts = models.JSONField(default=dict)
    # وقت آخر نتائج ناجحة؛ تبقى متاحة أثناء إعادة التحليل وإن فشلت.
    analyzed_at = models.DateTimeField(null=True)

    created_at = models.DateTimeField("رُفع في", auto_now_add=True)
    queued_at = models.DateTimeField(default=timezone.now)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)

    objects = UploadQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "sha256"],
                condition=~models.Q(status="deleting"),
                name="unique_file_per_project",
            )
        ]
        indexes = [
            models.Index(fields=["project", "-created_at"]),
            models.Index(fields=["status", "started_at"]),
        ]

    def __str__(self):
        return self.original_name

    @property
    def is_active(self) -> bool:
        return self.status in (Status.QUEUED, Status.PROCESSING)

    @property
    def can_analyze(self) -> bool:
        return self.status in (Status.DONE, Status.FAILED) and bool(self.stored_name)

    @property
    def waits_too_long(self) -> bool:
        """غالباً لأن خدمة المعالجة متوقفة."""
        limit = timezone.now() - timedelta(minutes=5)
        return self.status == Status.QUEUED and self.queued_at < limit
