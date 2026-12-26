"""قواعد كل مشروع، ومخالفات كل ملف، وقرارات المستخدمين فيها.

المخالفات تُحذف وتُكتب مع كل فحص، والقرار مرتبط ببصمة المخالفة في المشروع فيبقى.
"""

from django.conf import settings
from django.db import models

from core.complexity import FACTORS
from core.rules_engine import MESSAGES, RULES


class Severity(models.IntegerChoices):
    HIGH = 3, "عالية"
    MEDIUM = 2, "متوسطة"
    LOW = 1, "منخفضة"


class Rule(models.Model):
    """تعديل المشروع لقاعدة. ما لا صف له يعمل بقيمه الافتراضية."""

    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="rules")
    code = models.CharField(max_length=30, choices=list(RULES.items()))
    enabled = models.BooleanField("مفعّلة", default=True)
    severity = models.SmallIntegerField("الشدة", choices=Severity)
    params = models.JSONField(default=dict)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["project", "code"], name="one_rule_per_project")
        ]

    def __str__(self):
        return self.get_code_display()


class ComplexityWeights(models.Model):
    """أوزان المشروع. من لا صف له يعمل بالأوزان الافتراضية."""

    project = models.OneToOneField(
        "projects.Project",
        primary_key=True,
        on_delete=models.CASCADE,
        related_name="complexity_weights",
    )
    weights = models.JSONField(default=dict)
    medium = models.FloatField("بداية المتوسط")
    complex = models.FloatField("بداية المعقد")
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )


class Check(models.Model):
    """آخر فحص مكتمل لملف. اختلاف البصمة يعني أن القواعد أو الأوزان تغيرت بعده."""

    upload = models.OneToOneField(
        "uploads.Upload", primary_key=True, on_delete=models.CASCADE, related_name="check_result"
    )
    signature = models.CharField(max_length=64)
    checked_at = models.DateTimeField()


class DecisionStatus(models.TextChoices):
    OPEN = "open", "مفتوحة"
    ACCEPTED = "accepted", "مقبولة"
    RESOLVED = "resolved", "معالجة"


class Decision(models.Model):
    """آخر قرار في مخالفة. ما سبقه في سجل التدقيق."""

    project = models.ForeignKey(
        "projects.Project", on_delete=models.CASCADE, related_name="decisions"
    )
    fingerprint = models.CharField(max_length=64)
    status = models.CharField("الحالة", max_length=10, choices=DecisionStatus)
    reason = models.CharField("السبب", max_length=500, blank=True)
    decided_at = models.DateTimeField()
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["project", "fingerprint"], name="one_decision"),
            models.CheckConstraint(
                condition=~models.Q(status="accepted", reason=""), name="accepted_needs_reason"
            ),
        ]


def _loose(model: str):
    """كما في inspector.models: كاتب واحد يكتب ويحذف في معاملة، فلا حاجة لقيد."""
    return models.ForeignKey(
        model, null=True, on_delete=models.CASCADE, db_constraint=False, related_name="+"
    )


class Finding(models.Model):
    upload = models.ForeignKey("uploads.Upload", on_delete=models.CASCADE, related_name="findings")
    mapping = _loose("inspector.Mapping")
    instance = _loose("inspector.Instance")
    rule = models.CharField("القاعدة", max_length=30, choices=list(RULES.items()))
    severity = models.SmallIntegerField("الشدة", choices=Severity)
    message = models.CharField(max_length=30)
    folder = models.TextField()
    mapping_name = models.TextField()
    object_type = models.TextField()
    object_name = models.TextField()
    field = models.TextField()
    detail = models.TextField()
    fingerprint = models.CharField(max_length=64)
    # منسوخة من Decision كي تُصفّى القائمة دون ربط
    status = models.CharField("الحالة", max_length=10, choices=DecisionStatus)
    returned = models.BooleanField()  # عولجت، ثم ظهرت في ملف رُفع بعد ذلك

    class Meta:
        indexes = [
            models.Index(fields=["upload", "status", "severity"]),
            models.Index(fields=["upload", "rule"]),
            models.Index(fields=["upload", "fingerprint"]),
        ]

    @property
    def message_text(self) -> str:
        return MESSAGES.get(self.message, self.message)


class Level(models.IntegerChoices):
    COMPLEX = 3, "معقد"
    MEDIUM = 2, "متوسط"
    SIMPLE = 1, "بسيط"


class ComplexityScore(models.Model):
    """تقدير تعقيد Mapping واحد وأسبابه، بأوزان المشروع وقت الفحص."""

    upload = models.ForeignKey("uploads.Upload", on_delete=models.CASCADE, related_name="+")
    mapping = models.OneToOneField(
        "inspector.Mapping",
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name="complexity",
    )
    points = models.FloatField("الدرجة")
    level = models.SmallIntegerField("المستوى", choices=Level)
    reasons = models.JSONField(default=list)  # [[العامل، العدد، النقاط]] الأعلى أولاً

    class Meta:
        indexes = [
            models.Index(fields=["upload", "-points"]),
            models.Index(fields=["upload", "level"]),
        ]

    @property
    def reason_rows(self) -> list[tuple[str, int, float]]:
        return [(FACTORS.get(code, code), n, points) for code, n, points in self.reasons]
