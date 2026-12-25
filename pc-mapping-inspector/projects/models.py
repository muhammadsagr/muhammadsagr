from django.conf import settings
from django.db import models


class Project(models.Model):
    name = models.CharField("الاسم", max_length=120)
    description = models.TextField("الوصف", blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    # يختفي المشروع فوراً، ثم يحذف العامل نتائجه لأنها قد تبلغ ملايين الصفوف.
    is_deleting = models.BooleanField(default=False, editable=False)
    members = models.ManyToManyField(
        settings.AUTH_USER_MODEL, through="Membership", related_name="projects"
    )

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["name"],
                condition=models.Q(is_deleting=False),
                name="unique_project_name",
            )
        ]

    def __str__(self):
        return self.name


class Role(models.TextChoices):
    VIEWER = "viewer", "Viewer: عرض وتصدير"
    EDITOR = "editor", "Editor: رفع وتحليل وتعديل القواعد"


class Membership(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="memberships",
        verbose_name="المستخدم",
    )
    role = models.CharField("الدور", max_length=10, choices=Role, default=Role.VIEWER)

    class Meta:
        ordering = ["user__username"]
        constraints = [
            models.UniqueConstraint(fields=["project", "user"], name="one_membership_per_project"),
            models.CheckConstraint(condition=models.Q(role__in=Role.values), name="valid_role"),
        ]

    def __str__(self):
        return f"{self.user} / {self.project}: {self.role}"
