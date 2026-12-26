from django.conf import settings
from django.db import models
from django.utils import timezone

from core.diff import KINDS, PARTS, aspect_label, highlight


class Status(models.TextChoices):
    QUEUED = "queued", "قيد المقارنة"
    DONE = "done", "مكتملة"
    FAILED = "failed", "فشلت"


class ActionKind(models.TextChoices):
    ADDED = "added", "مضاف"
    REMOVED = "removed", "محذوف"
    CHANGED = "changed", "معدّل"


class Comparison(models.Model):
    """مقارنة ملفين محللين: ``left`` قبل، و``right`` بعد."""

    project = models.ForeignKey(
        "projects.Project", on_delete=models.CASCADE, related_name="comparisons"
    )
    left = models.ForeignKey("uploads.Upload", on_delete=models.CASCADE, related_name="+")
    right = models.ForeignKey("uploads.Upload", on_delete=models.CASCADE, related_name="+")
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    status = models.CharField("الحالة", max_length=10, choices=Status, default=Status.QUEUED)
    error = models.CharField(max_length=300, blank=True)
    queued_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True)  # آخر نتيجة مكتملة
    # وقت تحليل كل ملف حين قورن؛ اختلافه يعني أن الملف أُعيد تحليله بعدها.
    left_analyzed_at = models.DateTimeField(null=True)
    right_analyzed_at = models.DateTimeField(null=True)
    summary = models.JSONField(default=dict)  # {النوع: {الفعل: العدد}}، ومنه ما لم يتغير

    class Meta:
        ordering = ["-queued_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["left", "right"], name="one_per_pair")]

    def __str__(self):
        return f"{self.left} ← {self.right}"

    @property
    def is_stale(self) -> bool:
        return self.finished_at is not None and (
            self.left_analyzed_at != self.left.analyzed_at
            or self.right_analyzed_at != self.right.analyzed_at
        )

    @property
    def summary_rows(self) -> list[tuple[str, list[int]]]:
        order = ("added", "removed", "changed", "same")
        return [
            (label, [self.summary[kind].get(action, 0) for action in order])
            for kind, label in KINDS.items()
            if kind in self.summary
        ]


class ComparisonItem(models.Model):
    """عنصر مضاف أو محذوف أو معدّل. ما لم يتغير يُعد في الملخص فقط."""

    comparison = models.ForeignKey(Comparison, on_delete=models.CASCADE, related_name="items")
    kind = models.CharField("النوع", max_length=20, choices=list(KINDS.items()))
    left_folder = models.TextField()
    right_folder = models.TextField()
    name = models.TextField()
    action = models.CharField("الفرق", max_length=10, choices=ActionKind)
    change_count = models.IntegerField()

    class Meta:
        indexes = [models.Index(fields=["comparison", "action", "kind"])]

    @property
    def folder(self) -> str:
        return self.right_folder or self.left_folder


class ComparisonChange(models.Model):
    """فرق داخل عنصر معدّل."""

    comparison = models.ForeignKey(
        Comparison, on_delete=models.CASCADE, db_constraint=False, related_name="changes"
    )
    item = models.ForeignKey(
        ComparisonItem, on_delete=models.CASCADE, db_constraint=False, related_name="changes"
    )
    part = models.CharField(max_length=20)
    element = models.TextField()
    aspect = models.CharField(max_length=30)  # الخاصية التي تغيرت، وفارغ للعنصر كله
    before = models.TextField(null=True)  # NULL للمضاف، ويختلف عن نص فارغ
    after = models.TextField(null=True)  # NULL للمحذوف

    @property
    def action(self) -> ActionKind:
        if self.before is None:
            return ActionKind.ADDED
        return ActionKind.REMOVED if self.after is None else ActionKind.CHANGED

    @property
    def part_label(self) -> str:
        return PARTS.get(self.part, self.part)

    @property
    def aspect_label(self) -> str:
        return aspect_label(self.aspect) if self.aspect else ""

    @property
    def sides(self) -> tuple[tuple[str, str, str] | None, tuple[str, str, str] | None]:
        """النصان مقسومين حول الجزء المختلف. المضاف والمحذوف نصه كامل دون تظليل."""
        if self.before is None or self.after is None:
            texts = (self.before, self.after)
            return tuple(None if text is None else (text, "", "") for text in texts)
        return highlight(self.before, self.after)
