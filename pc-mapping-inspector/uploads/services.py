from django.db import IntegrityError, transaction
from django.utils import timezone
from django_q.tasks import async_task

from . import storage
from .models import Status, Upload


class DuplicateUpload(Exception):
    def __init__(self, upload: Upload):
        self.upload = upload


def create_upload(*, project, user, file, environment: str, version: str) -> Upload:
    """يخزن الملف ويضيف مهمته. يرفع DuplicateUpload إن كان محتواه مرفوعاً من قبل."""
    stored_name, sha256, size = storage.save(file)
    try:
        with transaction.atomic():
            upload = Upload.objects.create(
                project=project,
                uploaded_by=user,
                original_name=file.name,
                environment=environment,
                version=version,
                sha256=sha256,
                size=size,
                stored_name=stored_name,
            )
            async_task("uploads.tasks.process_upload", upload.pk)
            return upload
    except IntegrityError:
        existing = _restore_file(project, sha256, stored_name)
        raise DuplicateUpload(existing) from None
    except BaseException:
        storage.delete(stored_name)
        raise


def _restore_file(project, sha256: str, stored_name: str) -> Upload:
    """المحتوى نفسه موجود: يعيد الملف الأصلي إن كان قد حُذف، وإلا يحذف النسخة."""
    try:
        existing = Upload.objects.visible().get(project=project, sha256=sha256)
    except BaseException:
        storage.delete(stored_name)
        raise
    restored = Upload.objects.filter(pk=existing.pk, stored_name="").update(stored_name=stored_name)
    if not restored:
        storage.delete(stored_name)
    existing.refresh_from_db()
    return existing


def request_analysis(upload: Upload) -> bool:
    """يعيد ملفاً مكتملاً أو فاشلاً إلى الطابور. يعيد False إن لم يكن ذلك ممكناً."""
    changed = (
        Upload.objects.filter(pk=upload.pk, status__in=[Status.DONE, Status.FAILED])
        .exclude(stored_name="")
        .update(status=Status.QUEUED, error="", queued_at=timezone.now())
    )
    if changed:
        async_task("uploads.tasks.process_upload", upload.pk)
    return bool(changed)


def request_deletion(upload: Upload) -> None:
    Upload.objects.filter(pk=upload.pk).update(status=Status.DELETING)
    async_task("uploads.tasks.delete_upload", upload.pk)
