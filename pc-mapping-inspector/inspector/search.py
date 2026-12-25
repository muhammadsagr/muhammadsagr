"""البحث الشامل داخل ملف واحد: جدول، أو حقل، أو نص داخل تعبير أو خاصية."""

import re
from dataclasses import dataclass
from itertools import islice

from django.db.models import BooleanField, Count, Min
from django.db.models.expressions import RawSQL

from .models import Instance, LineageNode, Port, Transformation

MAX_RESULTS = 1000
MIN_LENGTH = 2
_TABLES = ("SOURCE", "TARGET")
_CONTEXT = 90

# القيم وحدها، لا أسماء الخصائص؛ وإلا طابقت كلمة sql كل Source Qualifier.
_VALUE = """EXISTS (SELECT 1 FROM jsonb_array_elements({table}.attributes) a
    WHERE {test})"""
_GROUP = """EXISTS (SELECT 1 FROM jsonb_array_elements({table}.groups) a
    WHERE {test})"""
_CONTAINS = "upper(a->>{key}) LIKE upper(%s)"
_REGEX = "a->>{key} ~* %s"


@dataclass
class Owner:
    """صاحب خاصية: تعريف تحويل، أو Instance يستبدل خاصية في تعريفه."""

    transformation: Transformation | None = None
    instance: Instance | None = None

    @property
    def name(self) -> str:
        return (self.instance or self.transformation).name

    @property
    def type(self) -> str:
        if self.instance:
            return self.instance.transformation_type or self.instance.type
        return self.transformation.type

    @property
    def attributes(self) -> list[tuple[str, str]]:
        if self.instance:
            return [tuple(a) for a in self.instance.attributes]
        groups = [(f"Group {g['name']}", g["expression"]) for g in self.transformation.groups]
        return [*(tuple(a) for a in self.transformation.attributes), *groups]


def attribute_owners(upload_id: int, *, contains: str = "", regex: str = ""):
    """أصحاب الخصائص التي تطابق قيمة منها النص؛ مولّد كي يتوقف المستدعي متى اكتفى."""
    test, value = (_REGEX, regex) if regex else (_CONTAINS, f"%{_escape_like(contains)}%")

    def exists(template: str, model, key: str) -> RawSQL:
        # الأجزاء المدمجة ثوابت من هذا الملف، ونص المستخدم معامل.
        sql = template.format(table=model._meta.db_table, test=test.format(key=key))
        return RawSQL(sql, [value], output_field=BooleanField())  # noqa: S611

    definitions = Transformation.objects.filter(upload_id=upload_id).filter(
        exists(_VALUE, Transformation, "1")
    ) | Transformation.objects.filter(upload_id=upload_id).filter(
        exists(_GROUP, Transformation, "'expression'")
    )
    for item in definitions.order_by("name", "pk").iterator(chunk_size=500):
        yield Owner(transformation=item)
    overrides = (
        Instance.objects.filter(upload_id=upload_id)
        .exclude(attributes=[])
        .filter(exists(_VALUE, Instance, "1"))
        .select_related("mapping", "transformation")
    )
    for item in overrides.order_by("name", "pk").iterator(chunk_size=500):
        yield Owner(instance=item)


def _escape_like(text: str) -> str:
    return re.sub(r"([\\%_])", r"\\\1", text)


# ------------------------------------------------------------------------- الأقسام
def find_tables(names, text: str) -> list[str]:
    return names.matching(text)[:MAX_RESULTS]


def find_columns(upload_id: int, text: str):
    return (
        _ports(upload_id)
        .filter(transformation__type__in=_TABLES, name__icontains=text)
        .order_by("name", "transformation__name", "pk")[:MAX_RESULTS]
    )


def find_ports(upload_id: int, text: str):
    return (
        _ports(upload_id)
        .exclude(transformation__type__in=_TABLES)
        .filter(name__icontains=text)
        .order_by("pk")[:MAX_RESULTS]
    )


def find_expressions(upload_id: int, text: str):
    return _ports(upload_id).filter(expression__icontains=text).order_by("pk")[:MAX_RESULTS]


def find_attributes(upload_id: int, text: str) -> list[Owner]:
    return list(islice(attribute_owners(upload_id, contains=text), MAX_RESULTS))


def _ports(upload_id: int):
    return Port.objects.filter(upload_id=upload_id).select_related("transformation")


# -------------------------------------------------------------------- تجهيز الصفحة
def table_usage(upload_id: int, names, tables: list[str]) -> list[dict]:
    """عدد الـ Mappings التي تقرأ كل جدول أو تكتب فيه أو تبحث فيه."""
    written = {raw: name for name in tables for raw in names.written(name)}
    counts = {name: dict.fromkeys(("source", "target", "lookup"), 0) for name in tables}
    rows = (
        LineageNode.objects.filter(upload_id=upload_id, table__in=list(written))
        .values_list("table", "kind")
        .annotate(n=Count("mapping", distinct=True))
    )
    for table, kind, number in rows:
        if kind in counts[written[table]]:
            counts[written[table]][kind] += number
    return [{"name": name, **counts[name]} for name in tables]


def attach_usage(transformations) -> None:
    """يضيف ``usage``: أول Instance يستخدم التعريف، وعدد الباقي."""
    items = [t for t in transformations if t is not None]
    rows = (
        Instance.objects.filter(transformation__in={t.pk for t in items})
        .values_list("transformation_id")
        .annotate(n=Count("pk"), first=Min("pk"))
    )
    found = {pk: (number, first) for pk, number, first in rows}
    first = Instance.objects.select_related("mapping").in_bulk([f for _, f in found.values()])
    for item in items:
        number, pk = found.get(item.pk, (0, None))
        item.usage = {"instance": first.get(pk), "others": number - 1} if number else None


@dataclass(frozen=True)
class Excerpt:
    before: str
    match: str
    after: str


def excerpt(text: str, wanted: str) -> Excerpt:
    """جزء النص حول أول تطابق؛ يهربه القالب كأي نص."""
    found = re.search(re.escape(wanted), text, re.IGNORECASE)
    if found is None:
        return Excerpt(text[: 2 * _CONTEXT], "", "…" if len(text) > 2 * _CONTEXT else "")
    start, end = found.span()
    left, right = max(0, start - _CONTEXT), end + _CONTEXT
    return Excerpt(
        ("…" if left else "") + text[left:start],
        text[start:end],
        text[end:right] + ("…" if right < len(text) else ""),
    )


def matching_attributes(owner: Owner, wanted: str) -> list[tuple[str, Excerpt]]:
    pattern = re.compile(re.escape(wanted), re.IGNORECASE)
    return [(n, excerpt(v, wanted)) for n, v in owner.attributes if pattern.search(v)]
