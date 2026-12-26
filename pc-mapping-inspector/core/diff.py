"""مقارنة نسختين من ملف. العناصر تُطابق بأسمائها، فإعادة التسمية حذف وإضافة."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any

from .model import Folder, Mapping, Table, Transformation

ADDED, REMOVED, CHANGED, SAME = "added", "removed", "changed", "same"

KINDS = {
    "mapping": "Mapping",
    "mapplet": "Mapplet",
    "transformation": "تحويل قابل لإعادة الاستخدام",
    "source": "مصدر",
    "target": "هدف",
    "workflow": "Workflow",
    "session": "Session",
    "shortcut": "Shortcut",
    "folder": "مجلد",
}
PARTS = {
    "self": "العنصر نفسه",
    "variable": "متغير أو معامل",
    "transformation": "تحويل",
    "port": "منفذ",
    "group": "مجموعة",
    "attribute": "خاصية",
    "instance": "Instance",
    "connector": "موصل",
    "field": "حقل",
}
_ASPECTS = {
    "name": "الاسم",
    "description": "الوصف",
    "is_valid": "الصلاحية",
    "datatype": "نوع البيانات",
    "precision": "الدقة",
    "scale": "المنازل",
    "default_value": "القيمة الافتراضية",
    "is_param": "معامل",
    "type": "النوع",
    "reusable": "قابل لإعادة الاستخدام",
    "port_type": "نوع المنفذ",
    "expression": "التعبير",
    "expression_type": "نوع التعبير",
    "group": "المجموعة",
    "ref_field": "الحقل المرجعي",
    "key_type": "المفتاح",
    "nullable": "يقبل NULL",
    "transformation_name": "التعريف",
    "transformation_type": "نوع التعريف",
    "database_name": "قاعدة البيانات",
    "owner": "المالك",
    "mapping_name": "الـ Mapping",
    "workflow_name": "الـ Workflow",
    "sql_overrides": "خصائص SQL المخصصة",
    "object_type": "نوع العنصر",
    "ref_name": "العنصر المشار إليه",
    "folder_name": "المجلد المشار إليه",
    "value": "القيمة",
    "order": "الترتيب",
}


def aspect_label(code: str) -> str:
    return _ASPECTS.get(code, code)


@dataclass(frozen=True, slots=True)
class Change:
    """فرق واحد. ``before`` فارغ (None) للمضاف، و``after`` فارغ للمحذوف."""

    part: str
    element: str
    aspect: str = ""  # الخاصية التي تغيرت، وفارغ للعنصر كله
    before: str | None = None
    after: str | None = None

    @property
    def action(self) -> str:
        if self.before is None:
            return ADDED
        return REMOVED if self.after is None else CHANGED


@dataclass(frozen=True, slots=True)
class Item:
    kind: str
    name: str
    action: str
    changes: list[Change] = field(default_factory=list)


def pair_folders(left: Iterable[str], right: Iterable[str]) -> list[tuple[str | None, str | None]]:
    """المجلدات بأسمائها. إن بقي مجلد واحد في كل جهة قورنا معاً، كاختلاف الاسم بين بيئتين."""
    left, right = list(dict.fromkeys(left)), list(dict.fromkeys(right))
    pairs: list[tuple[str | None, str | None]] = [(name, name) for name in left if name in right]
    only_left = [name for name in left if name not in right]
    only_right = [name for name in right if name not in left]
    if len(only_left) == len(only_right) == 1:
        return [*pairs, (only_left[0], only_right[0])]
    return [*pairs, *((n, None) for n in only_left), *((None, n) for n in only_right)]


def compare_folders(left: Folder, right: Folder) -> Iterator[Item]:
    """كل ما في المجلد عدا الـ Mappings والـ Mapplets، ومنه ما لم يتغير."""
    yield from _items("source", left.sources, right.sources, compare_tables)
    yield from _items("target", left.targets, right.targets, compare_tables)
    yield from _items(
        "transformation", left.transformations, right.transformations, compare_transformations
    )
    yield from _items("workflow", left.workflows, right.workflows, _own("description"))
    session = _own("mapping_name", "workflow_name", "sql_overrides")
    yield from _items("session", left.sessions, right.sessions, session)
    shortcut = _own("object_type", "ref_name", "folder_name")
    yield from _items("shortcut", left.shortcuts, right.shortcuts, shortcut)


def compare_mappings(left: Mapping, right: Mapping) -> list[Change]:
    changes = _properties("self", "", left, right, "description", "is_valid")
    changes += _parts(
        "variable",
        left.variables,
        right.variables,
        ("datatype", "default_value", "is_param", "description"),
    )
    before, after = _index(left.transformations), _index(right.transformations)
    for name in _union(before, after):
        if name in before and name in after:
            changes += compare_transformations(before[name], after[name], name)
        else:
            changes.append(_whole("transformation", name, before.get(name), after.get(name)))
    whole = set(before) ^ set(after)
    # Instance يُضاف أو يُحذف مع تعريفه المحلي: يكفي ذكر التعريف.
    old = [i for i in left.instances if not (i.name in whole and i.name in before)]
    new = [i for i in right.instances if not (i.name in whole and i.name in after)]
    changes += _parts(
        "instance", old, new, ("type", "transformation_name", "transformation_type", "description")
    )
    before, after = _index(old), _index(new)
    for name in before:
        if name in after:
            changes += _attributes(name, before[name].attributes, after[name].attributes)
    before, after = _links(left), _links(right)
    changes += [Change("connector", link, before=link) for link in before if link not in after]
    changes += [Change("connector", link, after=link) for link in after if link not in before]
    return changes


def compare_transformations(
    left: Transformation, right: Transformation, owner: str = ""
) -> list[Change]:
    part = "transformation" if owner else "self"
    changes = _properties(part, owner, left, right, "type", "reusable", "description")
    changes += _parts(
        "port",
        left.ports,
        right.ports,
        ("port_type", "datatype", "precision", "scale", "expression", "expression_type")
        + ("default_value", "group", "ref_field", "description"),
        owner,
    )
    changes += _order(part, owner, left.ports, right.ports)
    changes += _parts("group", left.groups, right.groups, ("type", "expression"), owner)
    changes += _attributes(owner, left.attributes, right.attributes)
    return changes


def compare_tables(left: Table, right: Table) -> list[Change]:
    changes = _properties("self", "", left, right, "database_name", "owner", "description")
    names = ("datatype", "precision", "scale", "key_type", "nullable", "description")
    changes += _parts("field", left.fields, right.fields, names)
    changes += _order("self", "", left.fields, right.fields)
    return changes + _attributes("", left.attributes, right.attributes)


def highlight(before: str, after: str) -> tuple[tuple[str, str, str], tuple[str, str, str]]:
    """(بداية مشتركة، المختلف، نهاية مشتركة) لكل نص. خطي الزمن ولو طال النص."""
    limit = min(len(before), len(after))
    start = 0
    while start < limit and before[start] == after[start]:
        start += 1
    end = 0
    while end < limit - start and before[-1 - end] == after[-1 - end]:
        end += 1
    # يبدأ التظليل وينتهي عند حدود الكلمة
    texts = (before, after)
    while start and _word(before[start - 1]) and any(_word(t[start : start + 1]) for t in texts):
        start -= 1
    while end and _word(before[-end]) and any(_word(t[: len(t) - end][-1:]) for t in texts):
        end -= 1

    def split(text: str) -> tuple[str, str, str]:
        stop = len(text) - end
        return text[:start], text[start:stop], text[stop:]

    return split(before), split(after)


def _word(character: str) -> bool:
    return character.isalnum() or (character != "" and character in "_$")


# ------------------------------------------------------------------------- أدوات
def _items(
    kind: str, left: list, right: list, compare: Callable[[Any, Any], list[Change]]
) -> Iterator[Item]:
    before, after = _index(left), _index(right)
    for name in _union(before, after):
        if name not in after:
            yield Item(kind, name, REMOVED)
        elif name not in before:
            yield Item(kind, name, ADDED)
        else:
            changes = compare(before[name], after[name])
            yield Item(kind, name, CHANGED if changes else SAME, changes)


def _index(items: Iterable) -> dict[str, Any]:
    """الاسم المكرر يُميز بترتيبه: ``X`` ثم ``X #2``."""
    result, seen = {}, Counter()
    for item in items:
        seen[item.name] += 1
        number = seen[item.name]
        result[item.name if number == 1 else f"{item.name} #{number}"] = item
    return result


def _union(before: dict, after: dict) -> list[str]:
    return [*before, *(name for name in after if name not in before)]


def _own(*names: str) -> Callable[[Any, Any], list[Change]]:
    return lambda left, right: _properties("self", "", left, right, *names)


def _properties(part: str, element: str, left, right, *names: str) -> list[Change]:
    return [
        Change(part, element, name, _text(getattr(left, name)), _text(getattr(right, name)))
        for name in names
        if _text(getattr(left, name)) != _text(getattr(right, name))
    ]


def _parts(
    part: str, left: Iterable, right: Iterable, names: tuple[str, ...], owner: str = ""
) -> list[Change]:
    before, after, changes = _index(left), _index(right), []
    for name in _union(before, after):
        element = f"{owner}.{name}" if owner else name
        if name in before and name in after:
            changes += _properties(part, element, before[name], after[name], *names)
        else:
            changes.append(_whole(part, element, before.get(name), after.get(name)))
    return changes


def _whole(part: str, element: str, before, after) -> Change:
    return Change(
        part,
        element,
        before=None if before is None else _summary(before),
        after=None if after is None else _summary(after),
    )


def _summary(item) -> str:
    """ما يعرّف العنصر المضاف أو المحذوف: تعبيره، وإلا نوعه."""
    names = ("expression", "default_value", "transformation_name", "datatype", "type")
    return next((getattr(item, n) for n in names if getattr(item, n, "")), "")


def _order(part: str, element: str, left: list, right: list) -> list[Change]:
    """ترتيب المشترك فقط. ترتيب المتغيرات المحلية يغير القيمة، وترتيب حقول الملف موضعها."""
    before, after = _index(left), _index(right)
    old = [name for name in before if name in after]
    new = [name for name in after if name in before]
    if old == new:
        return []
    return [Change(part, element, "order", ", ".join(old), ", ".join(new))]


def _attributes(owner: str, left: Iterable, right: Iterable) -> list[Change]:
    """خاصية فارغة كخاصية غائبة."""
    before, after = _values(left), _values(right)
    return [
        Change(
            "attribute", f"{owner}.{name}" if owner else name, "", before.get(name), after.get(name)
        )
        for name in _union(before, after)
        if before.get(name) != after.get(name)
    ]


def _values(attributes: Iterable[tuple[str, str]]) -> dict[str, str]:
    result, seen = {}, Counter()
    for name, value in attributes:
        seen[name] += 1
        if value:
            result[name if seen[name] == 1 else f"{name} #{seen[name]}"] = value
    return result


def _links(mapping: Mapping) -> dict[str, None]:
    return dict.fromkeys(
        f"{c.from_instance}.{c.from_field} → {c.to_instance}.{c.to_field}"
        for c in mapping.connectors
    )


def _text(value) -> str:
    if isinstance(value, bool):
        return "نعم" if value else "لا"
    if isinstance(value, str):
        return value
    return "\n".join(" / ".join(row) for row in value)
