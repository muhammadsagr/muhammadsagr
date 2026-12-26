from django.db.models import Count, Q

from core.complexity import FACTORS
from core.export import Sheet

from .checks import is_current, project_signature
from .models import ComplexityScore, Decision, DecisionStatus, Finding, Level, Severity

_CHUNK = 500


def severity_totals(upload) -> list[tuple[Severity, int]]:
    """المفتوح من كل درجة، ومنها ما عدده صفر."""
    if upload is None:
        return [(s, 0) for s in Severity]
    counts = {f"s{s.value}": Count("pk", filter=Q(severity=s.value)) for s in Severity}
    found = Finding.objects.filter(upload=upload, status=DecisionStatus.OPEN).aggregate(**counts)
    return [(s, found[f"s{s.value}"]) for s in Severity]


def level_totals(upload) -> list[tuple[Level, int]]:
    if upload is None:
        return [(level, 0) for level in Level]
    rows = ComplexityScore.objects.filter(upload=upload).values_list("level")
    counts = dict(rows.annotate(n=Count("pk")).order_by())
    return [(level, counts.get(level.value, 0)) for level in Level]


def is_pending(upload) -> bool:
    """هل ينتظر الملف فحصاً بالقواعد والأوزان الحالية؟"""
    return upload is not None and not is_current(upload, project_signature(upload.project_id))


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


def assessment_sheet(scores) -> Sheet:
    def rows():
        for item in scores.iterator(chunk_size=_CHUNK):
            counts = {code: n for code, n, _ in item.reasons}
            yield (
                item.mapping.folder.name,
                item.mapping.name,
                item.points,
                item.get_level_display(),
                "\n".join(f"{label}: {n} ({points:g})" for label, n, points in item.reason_rows),
                *(counts.get(code, 0) for code in FACTORS),
            )

    columns = [
        ("المجلد", 24, True),
        ("الـ Mapping", 40, True),
        ("الدرجة", 10, False),
        ("المستوى", 12, False),
        ("الأسباب: العدد (النقاط)", 50, False),
    ]
    return Sheet("تقييم الترحيل", [*columns, *((n, 14, False) for n in FACTORS.values())], rows())


def weights_sheet(weights) -> Sheet:
    rows = [(label, weights.weights[code]) for code, label in FACTORS.items()]
    rows += [("بداية المتوسط", weights.medium), ("بداية المعقد", weights.complex)]
    rows.append(("تنبيه", "تقدير أولي، وليس حكماً على قابلية الترحيل"))
    return Sheet("الأوزان المستخدمة", [("العامل", 44, False), ("الوزن", 44, False)], rows)
