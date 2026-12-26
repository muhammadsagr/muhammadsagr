from core.export import Sheet
from inspector.models import Instance, Mapping

from .models import ComparisonChange

_CHUNK = 500
_USAGE_LIMIT = 50


def mapping_links(comparison, item) -> list[tuple[str, Mapping]]:
    """الـ Mapping نفسه في كل ملف. يُبحث عنه بالاسم لأن إعادة التحليل تغيّر المعرّفات."""
    if item.kind not in ("mapping", "mapplet"):
        return []
    sides = [
        ("قبل", comparison.left_id, item.left_folder, item.action != "added"),
        ("بعد", comparison.right_id, item.right_folder, item.action != "removed"),
    ]
    links = []
    for label, upload_id, folder, present in sides:
        if present:
            found = Mapping.objects.filter(
                upload_id=upload_id,
                folder__name=folder,
                name=item.name,
                is_mapplet=item.kind == "mapplet",
            ).first()
            links += [(label, found)] if found else []
    return links


def used_by(comparison, item) -> list[Mapping]:
    """من يستخدم عنصراً مشتركاً معدّلاً: قد يتغير سلوكه دون أن يظهر هو نفسه معدّلاً."""
    if item.action != "changed":
        return []
    owner = {"upload_id": comparison.right_id}
    if item.kind == "mapplet":
        owner |= {
            "mapplet__name": item.name,
            "mapplet__folder__name": item.right_folder,
        }
    elif item.kind in ("transformation", "source", "target"):
        owner |= {
            "transformation__name": item.name,
            "transformation__folder__name": item.right_folder,
            "transformation__mapping": None,
        }
        if item.kind != "transformation":
            owner["transformation__type"] = item.kind.upper()
    else:
        return []
    users = Instance.objects.filter(**owner).values("mapping")
    found = Mapping.objects.filter(pk__in=users).select_related("folder")
    return list(found.order_by("name", "pk")[:_USAGE_LIMIT])


def sheets(comparison, items) -> list[Sheet]:
    summary = [("قبل", _describe(comparison.left)), ("بعد", _describe(comparison.right))]
    summary.append(("وقت المقارنة", f"{comparison.finished_at:%Y-%m-%d %H:%M} UTC"))
    for label, (added, removed, changed, same) in comparison.summary_rows:
        text = f"مضاف {added}، محذوف {removed}، معدّل {changed}، دون تغيير {same}"
        summary.append((label, text))
    return [
        Sheet("ملخص", [("البند", 30, False), ("القيمة", 90, False)], summary),
        Sheet(
            "العناصر",
            [
                ("الفرق", 12, False),
                ("النوع", 28, False),
                ("المجلد", 28, True),
                ("الاسم", 44, True),
                ("عدد الفروق", 12, False),
            ],
            (
                (
                    i.get_action_display(),
                    i.get_kind_display(),
                    i.folder,
                    i.name,
                    i.change_count,
                )
                for i in items.iterator(chunk_size=_CHUNK)
            ),
        ),
        Sheet(
            "الفروق",
            [
                ("النوع", 28, False),
                ("المجلد", 28, True),
                ("العنصر", 40, True),
                ("الفرق", 12, False),
                ("الجزء", 16, False),
                ("موضعه", 40, True),
                ("الخاصية", 20, False),
                ("قبل", 60, True),
                ("بعد", 60, True),
            ],
            (
                (
                    c.item.get_kind_display(),
                    c.item.folder,
                    c.item.name,
                    c.action.label,
                    c.part_label,
                    c.element,
                    c.aspect_label,
                    c.before,
                    c.after,
                )
                for c in ComparisonChange.objects.filter(item__in=items.order_by())
                .select_related("item")
                .order_by("item_id", "pk")
                .iterator(chunk_size=_CHUNK)
            ),
        ),
    ]


def _describe(upload) -> str:
    version = f"، {upload.version}" if upload.version else ""
    name = f"{upload.original_name}، {upload.get_environment_display()}{version}"
    return f"{name}، SHA-256 {upload.sha256}"
