"""المقارنة في الخلفية. تُكتب نتيجتها كاملة في معاملة واحدة، أو لا يتغير شيء."""

import logging
from collections import Counter, defaultdict
from collections.abc import Iterator

from django.db import transaction
from django.utils import timezone

from core import diff
from core.model import Folder as CoreFolder
from inspector.copy import CopyWriter
from inspector.models import Mapping
from inspector.source import CHUNK, Results
from rules.checks import lock_results
from uploads.models import Upload

from .models import Comparison, ComparisonChange, ComparisonItem, Status

logger = logging.getLogger(__name__)

UNEXPECTED = "حدث خطأ غير متوقع أثناء المقارنة. لم تُحفظ أي نتيجة جزئية."
STALLED = "لم تكتمل المقارنة في الوقت المتوقع. تأكد من خدمة المعالجة ثم أعد المحاولة."


def run_comparison(comparison_id: int) -> None:
    try:
        with transaction.atomic():
            comparison = Comparison.objects.filter(pk=comparison_id).first()
            if comparison is None:
                return
            # ترتيب ثابت، كي لا تنتظر مقارنتان متعاكستان إحداهما الأخرى.
            for upload_id in sorted({comparison.left_id, comparison.right_id}):
                lock_results(upload_id)
            pair = Upload.objects.analyzed().in_bulk([comparison.left_id, comparison.right_id])
            comparison = Comparison.objects.filter(pk=comparison_id).first()
            if comparison is None or {comparison.left_id, comparison.right_id} - pair.keys():
                return
            if comparison.status != Status.DONE or comparison.is_stale:
                _compare(comparison)
    except Exception as exc:
        # نوع الخطأ فقط، كما في uploads.tasks.
        logger.error("comparison %s failed: %s", comparison_id, type(exc).__name__)
        Comparison.objects.filter(pk=comparison_id).update(status=Status.FAILED, error=UNEXPECTED)


def fail_stalled(before) -> None:
    Comparison.objects.filter(status=Status.QUEUED, queued_at__lt=before).update(
        status=Status.FAILED, error=STALLED
    )


def _compare(comparison: Comparison) -> None:
    ComparisonChange.objects.filter(comparison=comparison).delete()
    ComparisonItem.objects.filter(comparison=comparison).delete()
    writer = _Writer(comparison.pk)
    left, right = Results(comparison.left_id), Results(comparison.right_id)
    left_folders, right_folders = _folders(left), _folders(right)
    left_mappings, right_mappings = _mappings(left), _mappings(right)
    for old, new in diff.pair_folders(left_folders, right_folders):
        folders = old or "", new or ""
        writer.add(_folder_item(old, new), *folders)
        before = left.folders[left_folders[old]] if old else CoreFolder("")
        after = right.folders[right_folders[new]] if new else CoreFolder("")
        for item in diff.compare_folders(before, after):
            writer.add(item, *folders)
        before = left_mappings[left_folders[old]] if old else {}
        after = right_mappings[right_folders[new]] if new else {}
        for item in _compare_mappings(left, right, before, after):
            writer.add(item, *folders)
    writer.flush()
    Comparison.objects.filter(pk=comparison.pk).update(
        status=Status.DONE,
        error="",
        finished_at=timezone.now(),
        left_analyzed_at=comparison.left.analyzed_at,
        right_analyzed_at=comparison.right.analyzed_at,
        summary=writer.summary,
    )


def _folders(results: Results) -> dict[str, int]:
    """اسم المجلد إلى معرّفه. الاسم المكرر، كما بين مستودعين، يُميز برقم."""
    names, seen = {}, Counter()
    for pk, folder in results.folders.items():
        seen[folder.name] += 1
        number = seen[folder.name]
        names[folder.name if number == 1 else f"{folder.name} #{number}"] = pk
    return names


def _mappings(results: Results) -> dict[int, dict[tuple[str, str], int]]:
    """لكل مجلد: (النوع، الاسم) إلى المعرّف."""
    found, seen = defaultdict(dict), Counter()
    rows = Mapping.objects.filter(upload_id=results.upload_id).order_by("pk")
    for pk, folder_id, name, is_mapplet in rows.values_list("pk", "folder", "name", "is_mapplet"):
        kind = "mapplet" if is_mapplet else "mapping"
        seen[folder_id, kind, name] += 1
        number = seen[folder_id, kind, name]
        found[folder_id][kind, name if number == 1 else f"{name} #{number}"] = pk
    return found


def _folder_item(old: str | None, new: str | None) -> diff.Item:
    if old is None:
        return diff.Item("folder", new, diff.ADDED)
    if new is None:
        return diff.Item("folder", old, diff.REMOVED)
    if old == new:
        return diff.Item("folder", new, diff.SAME)
    return diff.Item("folder", new, diff.CHANGED, [diff.Change("self", "", "name", old, new)])


def _compare_mappings(left: Results, right: Results, before, after) -> Iterator[diff.Item]:
    for (kind, name), _ in before.items():
        if (kind, name) not in after:
            yield diff.Item(kind, name, diff.REMOVED)
    for (kind, name), _ in after.items():
        if (kind, name) not in before:
            yield diff.Item(kind, name, diff.ADDED)
    common = [key for key in before if key in after]
    for start in range(0, len(common), CHUNK):
        keys = common[start : start + CHUNK]
        old = {m.pk: m.mapping for m in left.mappings([before[k] for k in keys])}
        new = {m.pk: m.mapping for m in right.mappings([after[k] for k in keys])}
        for key in keys:
            changes = diff.compare_mappings(old[before[key]], new[after[key]])
            yield diff.Item(*key, diff.CHANGED if changes else diff.SAME, changes)


class _Writer:
    def __init__(self, comparison_id: int) -> None:
        self.items = CopyWriter(ComparisonItem, comparison_id, owner="comparison_id", needs_id=True)
        self.changes = CopyWriter(ComparisonChange, comparison_id, owner="comparison_id")
        self.summary: dict[str, Counter] = defaultdict(Counter)

    def add(self, item: diff.Item, left_folder: str, right_folder: str) -> None:
        self.summary[item.kind][item.action] += 1
        if item.action == diff.SAME:
            return
        item_id = self.items.add(
            kind=item.kind,
            left_folder=left_folder,
            right_folder=right_folder,
            name=item.name,
            action=item.action,
            change_count=len(item.changes),
        )
        for change in item.changes:
            self.changes.add(
                item_id=item_id,
                part=change.part,
                element=change.element,
                aspect=change.aspect,
                before=change.before,
                after=change.after,
            )

    def flush(self) -> None:
        self.items.flush()
        self.changes.flush()
