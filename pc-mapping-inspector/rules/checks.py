"""تشغيل القواعد على ملف محلل، وحفظ المخالفات، وتطبيق القرارات عليها."""

import logging

from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone
from django_q.tasks import async_task

from core import rules_engine
from core.rules_engine import Checker, RuleConfig
from inspector.copy import CopyWriter
from projects.models import Project
from uploads.models import Upload

from .models import Check, Decision, DecisionStatus, Finding, Rule
from .source import Results

logger = logging.getLogger(__name__)

_RESULTS_LOCK, _DECISIONS_LOCK = 7101, 7102
_BATCH = 5000


def project_rules(project_id: int) -> dict[str, RuleConfig]:
    """القواعد الافتراضية، وفوقها ما عدّله المشروع."""
    rules = rules_engine.default_rules()
    for row in Rule.objects.filter(project_id=project_id, code__in=rules):
        severity = rules_engine.Severity(row.severity)
        rules[row.code] = RuleConfig(severity, row.enabled, row.params)
    return rules


def is_current(upload: Upload, signature: str) -> bool:
    return Check.objects.filter(upload=upload, signature=signature).exists()


def lock_results(upload_id: int) -> None:
    """يمنع فحص نتائج ملف أثناء استبدالها أو حذفها. لا ينتظره أي طلب من المتصفح."""
    _lock(_RESULTS_LOCK, upload_id)


def _lock(kind: int, key: int) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [kind, key])


def check_upload(upload_id: int) -> None:
    """يفحص الملف إن تغيرت القواعد بعد آخر فحص له. آمن عند التكرار."""
    try:
        with transaction.atomic():
            lock_results(upload_id)
            upload = Upload.objects.analyzed().filter(pk=upload_id).first()
            if upload is None:
                return
            rules = project_rules(upload.project_id)
            signature = rules_engine.signature(rules)
            if not is_current(upload, signature):
                _check(upload, rules)
                values = {"signature": signature, "checked_at": timezone.now()}
                Check.objects.update_or_create(upload=upload, defaults=values)
    except Exception as exc:
        # نوع الخطأ فقط، كما في uploads.tasks. تبقى المخالفات السابقة، والصيانة تعيد المحاولة.
        logger.error("rules check of upload %s failed: %s", upload_id, type(exc).__name__)


def _check(upload: Upload, rules: dict[str, RuleConfig]) -> None:
    Finding.objects.filter(upload=upload).delete()
    writer, seen = CopyWriter(Finding, upload.pk), set()

    def save(found, mapping_id=None, instance_ids=()):
        for item in found:
            fingerprint = item.fingerprint
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            owner = mapping_id or results.mapping_ids.get((item.folder, item.mapping))
            writer.add(
                mapping_id=owner,
                instance_id=instance_ids.get(item.instance) if instance_ids else None,
                rule=item.rule,
                severity=int(item.severity),
                message=item.message,
                folder=item.folder,
                mapping_name=item.mapping,
                object_type=item.object_type,
                object_name=item.object_name,
                field=item.field,
                detail=item.detail,
                fingerprint=fingerprint,
                status=DecisionStatus.OPEN.value,
                returned=False,
            )

    checker, results = Checker(rules), Results(upload.pk)
    for folder in results.folders.values():
        save(checker.check_folder(folder))
    for loaded in results.mappings():
        found = checker.check_mapping(loaded.folder, loaded.mapping, loaded.definitions)
        save(found, loaded.pk, loaded.instance_ids)
    writer.flush()
    _apply_decisions(upload)


def _apply_decisions(upload: Upload) -> None:
    # القفل حتى نهاية المعاملة: قرار متزامن يرى هذه المخالفات، أو تراه هي.
    _lock(_DECISIONS_LOCK, upload.project_id)
    decided = Decision.objects.filter(project_id=upload.project_id)
    findings = Finding.objects.filter(upload=upload)
    resolved = decided.filter(status=DecisionStatus.RESOLVED)
    before = Q(decided_at__gte=upload.created_at)
    for status, chosen in (
        (DecisionStatus.ACCEPTED, decided.filter(status=DecisionStatus.ACCEPTED)),
        (DecisionStatus.RESOLVED, resolved.filter(before)),
    ):
        findings.filter(fingerprint__in=chosen.values("fingerprint")).update(status=status)
    findings.filter(fingerprint__in=resolved.exclude(before).values("fingerprint")).update(
        returned=True
    )


def decide(project: Project, user, findings, status: str, reason: str) -> int:
    """يغير حالة مخالفات مختارة في كل ملفات المشروع، ويعيد عددها."""
    _lock(_DECISIONS_LOCK, project.pk)
    chosen = list(findings.order_by().values_list("fingerprint", flat=True).distinct())
    now = timezone.now()
    for start in range(0, len(chosen), _BATCH):
        batch = chosen[start : start + _BATCH]
        Decision.objects.bulk_create(
            [
                Decision(
                    project=project,
                    fingerprint=fingerprint,
                    status=status,
                    reason=reason,
                    decided_at=now,
                    decided_by=user,
                )
                for fingerprint in batch
            ],
            update_conflicts=True,
            unique_fields=["project", "fingerprint"],
            update_fields=["status", "reason", "decided_at", "decided_by"],
        )
        Finding.objects.filter(upload__project=project, fingerprint__in=batch).update(
            status=status, returned=False
        )
    return len(chosen)


def queue_checks(project: Project) -> None:
    """بعد تعديل قاعدة. الأحدث أولاً لأنه المعروض عادةً."""
    for pk in project.uploads.analyzed().values_list("pk", flat=True):
        async_task("rules.checks.check_upload", pk)


def queue_outdated() -> None:
    """ملفات لم تُفحص بالقواعد الحالية: حُللت قبل إضافة القواعد، أو تعطل فحصها."""
    uploads = Upload.objects.analyzed().filter(project__is_deleting=False)
    signatures = {}
    for pk, project_id, checked in uploads.values_list(
        "pk", "project_id", "check_result__signature"
    ):
        if project_id not in signatures:
            signatures[project_id] = rules_engine.signature(project_rules(project_id))
        if checked != signatures[project_id]:
            async_task("rules.checks.check_upload", pk)
