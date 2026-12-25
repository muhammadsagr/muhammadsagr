"""يغذي ``core.impact`` من النتائج المحفوظة لملف واحد."""

import re
from collections import defaultdict

from django.db import connection
from django.db.models.functions import Upper

from core.impact import CONTROL, VALUE, Field, Impact, Link, TableNames, spread

from .models import FieldLineage, LineageNode, Mapping, Port, Transformation
from .queries import MAX_GRAPH_NODES, Definition, is_sql
from .search import attribute_owners

TABLE_TYPES = ("SOURCE", "TARGET")
_READ = ("source", "lookup")
_CHUNK = 10_000

# قفز على الفهرس من اسم إلى الذي يليه؛ DISTINCT يقرأ كل عقد الملف، وقد تبلغ الملايين.
_NODE_TABLES = """
WITH RECURSIVE found(name) AS (
    (SELECT "table" FROM inspector_lineagenode
     WHERE upload_id = %(upload)s AND "table" <> '' ORDER BY "table" LIMIT 1)
    UNION ALL
    SELECT (SELECT n."table" FROM inspector_lineagenode n
            WHERE n.upload_id = %(upload)s AND n."table" <> '' AND n."table" > found.name
            ORDER BY n."table" LIMIT 1)
    FROM found WHERE found.name IS NOT NULL
)
SELECT name FROM found WHERE name IS NOT NULL
"""


def table_names(upload_id: int) -> TableNames:
    """الجداول المعرّفة، وجداول الـ Lookup، والجداول التي غاب تعريفها."""
    defined = Transformation.objects.filter(upload_id=upload_id, type__in=TABLE_TYPES)
    names = set(defined.values_list("name", flat=True))
    with connection.cursor() as cursor:
        cursor.execute(_NODE_TABLES, {"upload": upload_id})
        names.update(row[0] for row in cursor.fetchall())
    return TableNames(names)


def columns_of(upload_id: int, names: TableNames, table: str) -> list[str]:
    written = names.written(table)
    defined = Port.objects.filter(
        transformation__upload_id=upload_id,
        transformation__type__in=TABLE_TYPES,
        transformation__name__in=written,
    )
    used = LineageNode.objects.filter(upload_id=upload_id, table__in=written)
    return sorted(
        {
            *defined.annotate(key=Upper("name")).values_list("key", flat=True).distinct(),
            *used.annotate(key=Upper("column")).values_list("key", flat=True).distinct(),
        }
    )


class _Reader:
    def __init__(self, upload_id: int, names: TableNames) -> None:
        self.upload_id = upload_id
        self.names = names

    def _nodes(self, fields: set[Field], kinds: tuple[str, ...]) -> dict[int, tuple[Field, int]]:
        tables = [raw for table in {f.table for f in fields} for raw in self.names.written(table)]
        rows = (
            LineageNode.objects.annotate(key=Upper("column"))
            .filter(upload_id=self.upload_id, table__in=tables, kind__in=kinds)
            .filter(key__in={f.column for f in fields})
            .values_list("pk", "table", "key", "mapping_id")
        )
        found = {}
        for pk, table, column, mapping_id in rows:
            key = Field(self.names.canonical(table), column)
            if key in fields:
                found[pk] = key, mapping_id
        return found

    def _keys(self, ids: set[int]) -> dict[int, Field]:
        """حقل كل عقدة. ما لا جدول له يأخذ نوعه، فيظهر مصدراً نهائياً."""
        result = {}
        for part in _chunks(ids):
            nodes = LineageNode.objects.filter(pk__in=part).only(
                "table", "column", "kind", "port", "detail"
            )
            for node in nodes:
                if node.table:
                    key = Field(self.names.canonical(node.table), node.column.upper())
                else:
                    key = Field("", node.label, node.kind)
                result[node.pk] = key
        return result

    def downstream(self, fields: set[Field]) -> list[Link]:
        nodes = self._nodes(fields, _READ)
        wanted = nodes.keys()
        hits = []
        for part in _chunks({mapping_id for _, mapping_id in nodes.values()}):
            rows = FieldLineage.objects.filter(mapping_id__in=part).values_list(
                "pk", "mapping_id", "node_id", "status", "origins", "controls"
            )
            for pk, mapping_id, target, status, origins, controls in rows.iterator():
                for kind, sources in ((VALUE, origins), (CONTROL, controls)):
                    hits += [
                        (nodes[source][0], target, mapping_id, pk, kind, status)
                        for source in wanted & set(sources)
                    ]
        targets = self._keys({hit[1] for hit in hits})
        return [Link(source, targets[target], *rest) for source, target, *rest in hits]

    def upstream(self, fields: set[Field]) -> list[Link]:
        nodes = self._nodes(fields, ("target",))
        hits = []
        for part in _chunks(nodes.keys()):
            rows = FieldLineage.objects.filter(node_id__in=part).values_list(
                "pk", "mapping_id", "node_id", "status", "origins", "controls"
            )
            for pk, mapping_id, target, status, origins, controls in rows.iterator():
                for kind, sources in ((VALUE, origins), (CONTROL, controls)):
                    hits += [
                        (source, nodes[target][0], mapping_id, pk, kind, status)
                        for source in sources
                    ]
        sources = self._keys({hit[0] for hit in hits})
        return [Link(sources[source], *rest) for source, *rest in hits]


def _chunks(ids):
    ids = sorted(ids)
    return [ids[start : start + _CHUNK] for start in range(0, len(ids), _CHUNK)]


def analyze(
    upload_id: int, names: TableNames, table: str, columns: list[str], *, downstream: bool
) -> Impact:
    reader = _Reader(upload_id, names)
    seeds = {Field(names.canonical(table), column.upper()) for column in columns}
    neighbours = reader.downstream if downstream else reader.upstream
    return spread(seeds, neighbours, downstream=downstream)


# --------------------------------------------------------------------------- العرض
def attach_mappings(rows, *, per_field: int | None = None) -> list[dict]:
    """صف لكل حقل مع الـ Mappings التي أوصلت إليه، وعدد ما لم يُعرض منها."""
    prepared = []
    for item in rows:
        routes: dict[tuple[int, int], set[str]] = defaultdict(set)
        ends = {}
        for link in item.links:
            routes[link.mapping, link.lineage].add(link.kind)
            ends[link.lineage] = link
        shown = list(routes.items())[:per_field]
        prepared.append((item, shown, len(routes) - len(shown), ends))
    ids = {mapping for _, shown, _, _ in prepared for (mapping, _), _ in shown}
    mappings = Mapping.objects.select_related("folder").in_bulk(ids)
    return [
        {
            "item": item,
            "hidden": hidden,
            "routes": [
                {
                    "mapping": mappings[mapping],
                    "lineage": lineage,
                    "in_value": VALUE in kinds,
                    "status": ends[lineage].status,
                    "target": ends[lineage].target,
                }
                for (mapping, lineage), kinds in shown
            ],
        }
        for item, shown, hidden, ends in prepared
    ]


def graph(impact: Impact, *, by_table: bool) -> dict:
    """عقدة لكل حقل، أو لكل جدول إذا كان التحليل لجدول كامل."""

    def key(item: Field) -> Field:
        return Field(item.table, "") if by_table and item.table else item

    ordered = dict.fromkeys(key(f) for f in sorted(impact.seeds))
    seeds = set(ordered)
    ordered |= dict.fromkeys(
        key(r.field) for r in sorted(impact.reached, key=lambda r: (r.distance, not r.in_value))
    )
    kept = {item: str(n) for n, item in enumerate(list(ordered)[:MAX_GRAPH_NODES])}
    routes: dict[tuple[Field, Field], tuple[set[int], set[str]]] = {}
    for link in impact.links:
        source, target = key(link.source), key(link.target)
        if source in kept and target in kept and source != target:
            mappings, kinds = routes.setdefault((source, target), (set(), set()))
            mappings.add(link.mapping)
            kinds.add(link.kind)
    return {
        "nodes": [
            {
                "id": number,
                "label": item.table if by_table and item.table else str(item),
                "kind": "seed" if item in seeds else item.kind or "field",
            }
            for item, number in kept.items()
        ],
        "edges": [
            {
                "source": kept[source],
                "target": kept[target],
                "count": len(mappings),
                "kind": VALUE if VALUE in kinds else CONTROL,
            }
            for (source, target), (mappings, kinds) in routes.items()
        ],
        "truncated": len(ordered) > len(kept),
    }


def sql_mentions(upload_id: int, names: TableNames, table: str, column: str, limit: int) -> list:
    """نصوص SQL تذكر الجدول. لا تُحلَّل هذه النصوص، فقد يفوت الرسم أثرها."""
    last = names.canonical(table).rpartition(".")[2]
    pattern = _word(last)
    owners = attribute_owners(upload_id, regex=pattern.pattern)
    found = []
    for owner in owners:
        definition = Definition(owner.instance) if owner.instance else None
        attributes = definition.attributes if definition else owner.attributes
        texts = [(n, v) for n, v in attributes if is_sql(n) and pattern.search(v)]
        if texts:
            mentions_column = bool(column) and any(_word(column).search(v) for _, v in texts)
            found.append((owner, [n for n, _ in texts], mentions_column))
        if len(found) == limit:
            break
    return found


def _word(name: str) -> re.Pattern:
    return re.compile(rf"(?<![\w$#]){re.escape(name)}(?![\w$#])", re.IGNORECASE)
