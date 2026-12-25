from django.apps import AppConfig
from django.db.models.signals import post_migrate


def schedule_maintenance(**kwargs):
    from django_q.models import Schedule

    Schedule.objects.get_or_create(
        name="uploads-maintenance",
        defaults={
            "func": "uploads.tasks.maintenance",
            "schedule_type": Schedule.MINUTES,
            "minutes": 10,
        },
    )


class UploadsConfig(AppConfig):
    name = "uploads"
    verbose_name = "الملفات"

    def ready(self):
        post_migrate.connect(schedule_maintenance, sender=self)
