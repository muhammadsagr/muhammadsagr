"""قراءة النتائج المحفوظة وتجهيزها للعرض والرسم والتصدير."""

import re
from collections import defaultdict, deque
from dataclasses import dataclass, field

from django.db.models import Count

from .models import FieldLineage, Instance, LineageEdge, LineageNode, Mapping, Port

MAX_GRAPH_NODES = 400

_SQL_ATTRIBUTE = re.compile(
    r"\bsql\b|user defined join|source filter|update override", re.IGNORECASE
)
_NOT_SQL = re.compile(r"sql type|sql mode|is .* sql", re.IGNORECASE)


@dataclass
class Definition:
    """Instance مع تعريفه: خصائص الـ Instance تتقدم على خصائص التعريف."""

    instance: Instance
    attributes: list[tuple[str, str]] = field(default_factory=list)

    def __post_init__(self):
        merged: dict[str, tuple[str, str]] = {}
        definition = self.instance.transformation
        for name, value in (
            *(definition.attributes if definition else ()),
            *self.instance.attributes,
        ):
            if value.strip():
                merged[name.casefold()] = (name, value)
        self.attributes = list(merged.values())

    @property
    def sql(self) -> list[tuple[str, str]]:
        return [a for a in self.attributes if is_sql(a[0])]

    def attribute(self, name: str) -> str:
        return next((v for n, v in self.attributes if n.casefold() == name.casefold()), "")


def is_sql(name: str) -> bool:
    return bool(_SQL_ATTRIBUTE.search(name)) and not _NOT_SQL.search(name)


def definitions(mapping: Mapping) -> list[Definition]:
    instances = mapping.instances.select_related("transformation", "mapplet").order_by("pk")
    return [Definition(instance) for instance in instances]


def attach_nodes(fields: list[FieldLineage]) -> list[FieldLineage]:
    """يضيف ``target`` و``origin_nodes`` و``control_nodes`` باستعلام واحد."""
    wanted = {pk for f in fields for pk in (f.node_id, *f.origins, *f.controls)}
    nodes = LineageNode.objects.in_bulk(wanted)
    for item in fields:
        item.target = nodes[item.node_id]
        item.origin_nodes = [nodes[pk] for pk in item.origins]
        item.control_nodes = [nodes[pk] for pk in item.controls]
    return fields


# ------------------------------------------------------------------- الرسم العام
def instance_graph(mapping: Mapping) -> dict:
    """عقدة لكل Instance، وحافة لكل زوج موصول بعدد موصلاته."""
    instances = list(mapping.instances.select_related("transformation").order_by("pk"))
    names = {i.name for i in instances}
    nodes = [
        {
            "id": i.name,
            "label": i.name,
            "kind": _instance_kind(i),
            "type": i.transformation_type or i.type,
            "missing": not (i.transformation_id or i.mapplet_id),
        }
        for i in instances
    ]
    links = (
        mapping.connectors.values("from_instance", "to_instance").annotate(n=Count("pk")).order_by()
    )
    edges = [
        {"source": e["from_instance"], "target": e["to_instance"], "count": e["n"], "kind": "value"}
        for e in links
        if e["from_instance"] in names and e["to_instance"] in names
    ]
    # استدعاء :LKP لا موصل له، فيظهر من حواف النسب.
    calls = (
        mapping.edges.filter(via="unconnected lookup")
        .values_list("source__path", "target__path")
        .distinct()
    )
    called = {(a.split("/")[0], b.split("/")[0]) for a, b in calls}
    edges += [
        {"source": a, "target": b, "count": 0, "kind": "call"}
        for a, b in sorted(called)
        if a in names and b in names and a != b
    ]
    return {"nodes": nodes, "edges": edges, "truncated": False}


def _instance_kind(instance: Instance) -> str:
    if instance.type in ("SOURCE", "TARGET", "MAPPLET"):
        return instance.type.lower()
    return "transformation"


# ------------------------------------------------------------------ مسار حقل واحد
@dataclass
class Step:
    node: LineageNode
    distance: int
    in_value: bool  # يدخل في القيمة، لا في التحكم فقط
    expression: str = ""


@dataclass
class Trace:
    steps: list[Step]
    edges: list[tuple[int, int, str]]
    truncated: bool

    def graph(self) -> dict:
        return {
            "nodes": [
                {
                    "id": str(s.node.pk),
                    "label": s.node.label,
                    "kind": s.node.kind,
                    "type": s.node.kind_label,
                    "place": s.node.place,
                    "expression": s.expression,
                    "in_value": s.in_value,
                }
                for s in self.steps
            ],
            "edges": [
                {"source": str(a), "target": str(b), "kind": kind, "count": 0}
                for a, b, kind in self.edges
            ],
            "truncated": self.truncated,
        }


def trace_field(item: FieldLineage) -> Trace:
    """كل ما يصل إلى حقل الهدف، من الأقرب إلى الأبعد، مع تعبير كل خطوة."""
    incoming = defaultdict(list)
    edges = LineageEdge.objects.filter(mapping_id=item.mapping_id)
    for source, target, kind in edges.values_list("source_id", "target_id", "kind"):
        incoming[target].append((source, kind))
    values = _reach(item.node_id, incoming, value_only=True)
    distances = _reach(item.node_id, incoming, value_only=False)
    ordered = sorted(distances, key=lambda pk: (pk not in values, distances[pk], pk))
    kept = set(ordered[:MAX_GRAPH_NODES])
    nodes = LineageNode.objects.in_bulk(kept)
    expressions = _expressions(item.mapping_id, nodes.values())
    steps = [
        Step(nodes[pk], distances[pk], pk in values, expressions.get(pk, ""))
        for pk in ordered[:MAX_GRAPH_NODES]
    ]
    inside = [
        (source, target, kind)
        for target in ordered[:MAX_GRAPH_NODES]
        for source, kind in incoming[target]
        if source in kept
    ]
    return Trace(steps, inside, len(ordered) > MAX_GRAPH_NODES)


def _reach(start: int, incoming: dict, *, value_only: bool) -> dict[int, int]:
    distances = {start: 0}
    queue = deque([start])
    while queue:
        current = queue.popleft()
        for source, kind in incoming[current]:
            if source not in distances and (kind == "value" or not value_only):
                distances[source] = distances[current] + 1
                queue.append(source)
    return distances


def _expressions(mapping_id: int, nodes) -> dict[int, str]:
    """تعبير كل عقدة: من منفذها، أو من خاصية الشرط. يتبع المسار داخل الـ Mapplets."""
    instances: dict[int, dict[str, Definition]] = {}

    def find(path: str) -> Definition | None:
        current, found = mapping_id, None
        for name in path.split("/"):
            if current is None:
                return None
            if current not in instances:
                rows = Instance.objects.filter(mapping_id=current)
                rows = rows.select_related("transformation")
                instances[current] = {i.name: Definition(i) for i in rows}
            found = instances[current].get(name)
            if found is None:
                return None
            current = found.instance.mapplet_id
        return found

    result: dict[int, str] = {}
    wanted: dict[tuple[int, str], list[int]] = defaultdict(list)
    for node in nodes:
        definition = find(node.path) if node.path else None
        if definition is None or definition.instance.transformation_id is None:
            continue
        if node.kind == "condition":
            result[node.pk] = _condition_text(definition, node.port.strip("<>"))
        else:
            wanted[definition.instance.transformation_id, node.port].append(node.pk)
    ports = Port.objects.filter(transformation_id__in={key[0] for key in wanted})
    for transformation_id, name, text in ports.exclude(expression="").values_list(
        "transformation_id", "name", "expression"
    ):
        if text != name:  # منفذ عبور يعيد اسمه
            for pk in wanted.get((transformation_id, name), ()):
                result[pk] = text
    return result


def _condition_text(definition: Definition, label: str) -> str:
    if label.startswith("Group "):
        groups = definition.instance.transformation.groups
        return next((g["expression"] for g in groups if g["name"] == label[6:]), "")
    return definition.attribute(label)
