"""مهام الخلفية. كل مهمة آمنة عند التكرار أو الانقطاع."""

import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from accounts.throttle import forget_old_failures
from audit.models import Action
from audit.services import record
from comparisons.tasks import fail_stalled
from core.parser import PowerCenterParseError, parse_file
from inspector.importer import delete_results, import_parsed
from projects.models import Project
from rules.checks import check_upload, lock_results, queue_outdated

from . import storage
from .models import Status, Upload

logger = logging.getLogger(__name__)

UNEXPECTED = "حدث خطأ غير متوقع أثناء التحليل. لم تُحفظ أي نتيجة جزئية."
STALLED = "توقف التحليل قبل اكتماله. لم تُحفظ أي نتيجة جزئية."
FILE_MISSING = "الملف الأصلي غير موجود على الخادم. ارفعه مرة أخرى."


class _Superseded(Exception):
    """أُلغيت هذه المحاولة أو بدأت بعدها محاولة أخرى."""


def process_upload(upload_id: int) -> None:
    # الاستلام ذرّي: لا يعالج عاملان الملف نفسه.
    claimed = Upload.objects.filter(pk=upload_id, status=Status.QUEUED)
    with transaction.atomic():
        upload = claimed.select_for_update().first()
        if upload is None:
            return
        upload.status = Status.PROCESSING
        upload.started_at, upload.finished_at = timezone.now(), None
        upload.attempts += 1
        upload.save(update_fields=["status", "started_at", "finished_at", "attempts"])
    try:
        parsed = parse_file(storage.path(upload.stored_name))
        _store(upload, parsed)
        del parsed
    except _Superseded:
        logger.warning("upload %s: attempt %s superseded", upload_id, upload.attempts)
    except PowerCenterParseError as exc:
        _fail(upload, str(exc))
    except FileNotFoundError:
        _fail(upload, FILE_MISSING)
    except Exception as exc:
        # نوع الخطأ فقط: رسائل قاعدة البيانات قد تحوي محتوى الملف.
        logger.error("upload %s failed: %s", upload_id, type(exc).__name__)
        _fail(upload, UNEXPECTED)
    else:
        # منفصل عن الحفظ: عطل في القواعد لا يُضيع التحليل، والصيانة تعيد الفحص.
        check_upload(upload_id)


def _current(upload: Upload):
    return Upload.objects.filter(pk=upload.pk, status=Status.PROCESSING, attempts=upload.attempts)


def _store(upload: Upload, parsed) -> None:
    """النتائج القديمة والجديدة وحالة الملف تتغير في معاملة واحدة."""
    with transaction.atomic():
        lock_results(upload.pk)
        delete_results([upload.pk])
        import_parsed(upload.pk, parsed)
        now = timezone.now()
        finished = _current(upload).update(
            status=Status.DONE,
            error="",
            finished_at=now,
            analyzed_at=now,
            element_counts=dict(parsed.model_counts),
        )
        if not finished:
            raise _Superseded


def _fail(upload: Upload, message: str) -> None:
    _current(upload).update(status=Status.FAILED, error=message[:300], finished_at=timezone.now())


def delete_upload(upload_id: int) -> None:
    upload = Upload.objects.filter(pk=upload_id, status=Status.DELETING).first()
    if upload is None:
        return
    with transaction.atomic():
        lock_results(upload.pk)
        delete_results([upload.pk])
        upload.delete()
    storage.delete(upload.stored_name)


def delete_project(project_id: int) -> None:
    project = Project.objects.filter(pk=project_id, is_deleting=True).first()
    if project is None:
        return
    project.uploads.update(status=Status.DELETING)
    for upload_id in project.uploads.values_list("pk", flat=True):
        delete_upload(upload_id)
    project.delete()


def fail_interrupted(started_before) -> int:
    """لا يُعاد التحليل تلقائياً: ملف يُسقط العامل كان سيسقطه في كل مرة."""
    stuck = Upload.objects.filter(status=Status.PROCESSING, started_at__lt=started_before)
    return stuck.update(status=Status.FAILED, error=STALLED, finished_at=timezone.now())


def maintenance() -> None:
    """كل 10 دقائق: ما انقطع، وما انتهت مدة حفظه، وما لم يكتمل حذفه."""
    now = timezone.now()
    stalled = now - timedelta(minutes=settings.PROCESSING_TIMEOUT_MINUTES + 5)
    fail_interrupted(stalled)

    expired = Upload.objects.filter(
        status__in=[Status.DONE, Status.FAILED],
        finished_at__lt=now - timedelta(days=settings.UPLOAD_RETENTION_DAYS),
    ).exclude(stored_name="")
    for upload in expired.select_related("project"):
        with transaction.atomic():
            # الشرط يتكرر هنا لأن الملف قد يكون أُعيد إلى الطابور بعد القراءة.
            if expired.filter(pk=upload.pk).update(stored_name=""):
                record(None, Action.FILE_EXPIRED, project=upload.project, target=upload)
                transaction.on_commit(lambda name=upload.stored_name: storage.delete(name))

    for project_id in Project.objects.filter(is_deleting=True).values_list("pk", flat=True):
        delete_project(project_id)
    for upload_id in Upload.objects.filter(status=Status.DELETING).values_list("pk", flat=True):
        delete_upload(upload_id)

    queue_outdated()
    fail_stalled(stalled)
    forget_old_failures()

    orphans = storage.names_older_than(24 * 3600)
    for name in orphans - set(Upload.objects.values_list("stored_name", flat=True)):
        storage.delete(name)
