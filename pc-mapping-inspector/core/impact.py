"""أثر تغيير جدول أو حقل عبر كل الـ Mappings، في الاتجاهين.

كل :class:`Link` خلاصة نسب داخل Mapping واحد: حقل يصل إلى حقل. يربط هذا الملف
الـ Mappings ببعضها حين يكون هدف أحدها مصدراً أو جدول Lookup في آخر.

المطابقة بين الـ Mappings بالاسم، دون فرق بين الأحرف الكبيرة والصغيرة.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

VALUE = "value"
CONTROL = "control"
MAX_FIELDS = 2000


class Field(NamedTuple):
    table: str
    column: str
    kind: str = ""  # لما ليس حقلاً في جدول: ثابت أو معامل أو Sequence

    @property
    def is_column(self) -> bool:
        return not self.kind

    def __str__(self) -> str:
        return f"{self.table}.{self.column}" if self.table else self.column


class Link(NamedTuple):
    source: Field
    target: Field
    mapping: int
    lineage: int  # معرّف خلاصة نسب حقل الهدف
    kind: str
    status: str


@dataclass(frozen=True, slots=True)
class Reached:
    field: Field
    distance: int  # عدد الـ Mappings في أقصر مسار
    in_value: bool  # يوجد مسار كله قيمة، لا يمر بتحكم في الصفوف فقط
    links: tuple[Link, ...]  # الروابط التي أوصلت إليه


@dataclass(slots=True)
class Impact:
    seeds: frozenset[Field]
    reached: list[Reached] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    truncated: bool = False

    @property
    def mappings(self) -> set[int]:
        return {link.mapping for link in self.links}


def spread(
    seeds: Iterable[Field],
    neighbours: Callable[[set[Field]], Iterable[Link]],
    *,
    downstream: bool,
    limit: int = MAX_FIELDS,
) -> Impact:
    """يتتبع الأثر طبقة بعد طبقة. ``neighbours`` يعيد روابط طبقة كاملة باستدعاء واحد."""
    impact = Impact(frozenset(seeds))
    distances = dict.fromkeys(impact.seeds, 0)
    outgoing: dict[Field, list[Link]] = defaultdict(list)
    arriving: dict[Field, dict[Link, None]] = defaultdict(dict)
    frontier, level = set(impact.seeds), 0
    while frontier:
        level += 1
        found: set[Field] = set()
        for link in sorted(set(neighbours(frontier))):
            near, far = _ends(link, downstream)
            if far not in distances:
                if len(distances) - len(impact.seeds) >= limit:
                    impact.truncated = True
                    continue
                distances[far] = level
                found.add(far)
            impact.links.append(link)
            outgoing[near].append(link)
            arriving[far][link] = None
        frontier = {f for f in found if f.is_column}

    values = _value_reach(impact.seeds, outgoing, downstream)
    # الحقل المختار لا يُعد متأثراً بنفسه، ولو عاد المسار إليه.
    impact.reached = sorted(
        (
            Reached(item, distance, item in values, tuple(arriving[item]))
            for item, distance in distances.items()
            if item not in impact.seeds
        ),
        key=lambda r: (not r.in_value, r.distance, r.field),
    )
    return impact


def _ends(link: Link, downstream: bool) -> tuple[Field, Field]:
    return (link.source, link.target) if downstream else (link.target, link.source)


def _value_reach(
    seeds: frozenset[Field], outgoing: dict[Field, list[Link]], downstream: bool
) -> set[Field]:
    seen = set(seeds)
    queue = deque(seeds)
    while queue:
        for link in outgoing.get(queue.popleft(), ()):
            far = _ends(link, downstream)[1]
            if link.kind == VALUE and far not in seen:
                seen.add(far)
                queue.append(far)
    return seen


class TableNames:
    """يوحّد كتابة أسماء الجداول.

    اسم جدول الـ Lookup قد يُكتب مع المخطط، مثل ``DWH.DIM_X``. يُعد هو ``DIM_X`` إذا ظهر
    ``DIM_X`` وحده في الملف، وإلا يبقى كما كُتب، فلا يندمج ``A.X`` مع ``B.X``.
    """

    def __init__(self, names: Iterable[str]) -> None:
        self.raw = sorted({n for n in names if n.strip()}, key=lambda n: (n.casefold(), n))
        self._plain = {_clean(n) for n in self.raw if "." not in n}
        self._written: dict[str, list[str]] = defaultdict(list)
        for name in self.raw:
            self._written[self.canonical(name)].append(name)

    def __iter__(self):
        return iter(sorted(self._written))

    def __contains__(self, name: str) -> bool:
        return self.canonical(name) in self._written

    def canonical(self, name: str) -> str:
        full = _clean(name)
        last = full.rpartition(".")[2]
        return last if last in self._plain else full

    def written(self, name: str) -> Sequence[str]:
        """كل صور كتابة الاسم في الملف."""
        return self._written.get(self.canonical(name), ())

    def matching(self, text: str) -> list[str]:
        """الأسماء التي يحتوي أي من صورها على النص."""
        text = text.casefold()
        return [name for name in self if any(text in raw.casefold() for raw in self._written[name])]


def _clean(name: str) -> str:
    return "".join(c for c in name.strip() if c not in '"`[]').upper()
