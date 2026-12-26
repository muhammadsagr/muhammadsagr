from django.db.models import Count, Q

from core.export import Sheet
from core.rules_engine import signature

from .checks import is_current, project_rules
from .models import Decision, DecisionStatus, Finding, Severity

_CHUNK = 500


def severity_totals(upload) -> list[tuple[Severity, int]]:
    """المفتوح من كل درجة، ومنها ما عدده صفر."""
    if upload is None:
        return [(s, 0) for s in Severity]
    counts = {f"s{s.value}": Count("pk", filter=Q(severity=s.value)) for s in Severity}
    found = Finding.objects.filter(upload=upload, status=DecisionStatus.OPEN).aggregate(**counts)
    return [(s, found[f"s{s.value}"]) for s in Severity]


def is_pending(upload) -> bool:
    """هل ينتظر الملف فحصاً بالقواعد الحالية؟"""
    return upload is not None and not is_current(
        upload, signature(project_rules(upload.project_id))
    )


def attach_decisions(project, findings: list[Finding]) -> list[Finding]:
    rows = Decision.objects.filter(
        project=project, fingerprint__in={f.fingerprint for f in findings}
    ).select_related("decided_by")
    decisions = {d.fingerprint: d for d in rows}
    for item in findings:
        item.decision = decisions.get(item.fingerprint)
    return findings


def findings_sheet(project, findings) -> Sheet:
    return Sheet(
        "المخالفات",
        [
            ("الشدة", 12, False),
            ("القاعدة", 24, False),
            ("المخالفة", 36, False),
            ("المجلد", 24, True),
            ("الـ Mapping", 36, True),
            ("النوع", 22, True),
            ("العنصر", 32, True),
            ("الحقل أو الخاصية", 28, True),
            ("التفصيل", 60, True),
            ("الحالة", 12, False),
            ("السبب", 40, False),
            ("صاحب القرار", 20, False),
            ("وقت القرار", 20, True),
        ],
        _rows(project, findings),
    )


def _rows(project, findings):
    ids = list(findings.values_list("pk", flat=True))
    for start in range(0, len(ids), _CHUNK):
        batch = ids[start : start + _CHUNK]
        found = Finding.objects.in_bulk(batch)
        for item in attach_decisions(project, [found[pk] for pk in batch if pk in found]):
            decision = item.decision
            who = decision.decided_by if decision else None
            yield (
                item.get_severity_display(),
                item.get_rule_display(),
                item.message_text,
                item.folder,
                item.mapping_name,
                item.object_type,
                item.object_name,
                item.field,
                item.detail,
                item.get_status_display() + (" (عادت)" if item.returned else ""),
                decision.reason if decision else "",
                who.display_name if who else "",
                f"{decision.decided_at:%Y-%m-%d %H:%M} UTC" if decision else "",
            )
