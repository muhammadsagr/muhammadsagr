from django.core.management.base import BaseCommand
from django.utils import timezone

from uploads.tasks import fail_interrupted


class Command(BaseCommand):
    help = "قبل بدء خدمة المعالجة الوحيدة: ما بقي قيد التحليل انقطع مع توقفها."

    def handle(self, *args, **options):
        count = fail_interrupted(timezone.now())
        if count:
            self.stdout.write(f"released {count} interrupted uploads")
