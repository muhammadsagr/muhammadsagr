"""نسب الحقول داخل Mapping واحد، بعد توسيع الـ Mapplets المتداخلة.

الرسم ``MultiDiGraph`` عقدته منفذ (:class:`NodeId`)، ومفتاح الحافة أحد نوعين:

* ``value``: قيمة المنبع تدخل في قيمة المصب.
* ``control``: المنبع يحدد أي صف يمر أو أي سجل يُختار، ولا يدخل في القيمة نفسها.

الشروط (Filter وRouter وJoiner وLookup وGroup By) عقد وسيطة، وكذلك التحويلات التي لا
يظهر منطقها. بذلك يبقى عدد الحواف خطياً بعدد المنافذ بدل ضرب المدخلات في المخرجات.

ما لا يمكن الجزم به يُعلَّم ``approx`` على العقدة، فيرثه كل حقل هدف يمر بها.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from typing import NamedTuple

import networkx as nx

from .diagnostics import Code, Diagnostic, Level
from .expressions import RESERVED, SYSTEM_VALUES, Call, References, extract_references
from .model import (
    Folder,
    Group,
    Instance,
    Mapping,
    ParsedFile,
    Port,
    Shortcut,
    Table,
    Transformation,
    find_attribute,
)

VALUE = "value"
CONTROL = "control"
MAX_SHORTCUT_HOPS = 10


class NodeId(NamedTuple):
    path: tuple[str, ...]  # أسماء الـ Instances من الـ Mapping إلى الداخل
    port: str

    def __str__(self) -> str:
        return ".".join((*self.path, self.port))


class Kind(StrEnum):
    PORT = "port"
    TARGET = "target"
    CONDITION = "condition"
    OPAQUE = "opaque"
    # مصادر معروفة
    SOURCE = "source"
    LOOKUP = "lookup"
    CONSTANT = "constant"
    PARAMETER = "parameter"
    SYSTEM = "system"
    SEQUENCE = "sequence"
    GENERATED = "generated"  # مثل RANKINDEX وNewLookupRow
    STATE = "state"  # متغير يعتمد على قيمته في الصف السابق فقط
    PROCEDURE = "procedure"
    # مصادر ناقصة
    SQL = "sql"  # منفذ قيمته من SQL مخصص وغير موصول بمصدر
    UNCONNECTED = "unconnected"
    UNRESOLVED = "unresolved"


INTERNAL_KINDS = frozenset({Kind.PORT, Kind.TARGET, Kind.CONDITION, Kind.OPAQUE})
INCOMPLETE_KINDS = frozenset({Kind.SQL, Kind.UNCONNECTED, Kind.UNRESOLVED})


class Status(StrEnum):
    COMPLETE = "complete"
    APPROXIMATE = "approximate"
    PARTIAL = "partial"
    UNCONNECTED = "unconnected"


class Origin(NamedTuple):
    kind: Kind
    node: NodeId
    table: str = ""
    column: str = ""
    detail: str = ""  # نص الثابت أو القيمة الافتراضية للمعامل


@dataclass(frozen=True, slots=True)
class FieldLineage:
    target: NodeId
    status: Status
    origins: tuple[Origin, ...]  # ما يدخل في القيمة
    controls: tuple[Origin, ...]  # ما يتحكم في الصفوف أو في اختيار السجل
    reasons: tuple[Code, ...] = ()


@dataclass(slots=True)
class MappingLineage:
    folder: str
    mapping: str
    graph: nx.MultiDiGraph
    fields: list[FieldLineage] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    # تعريف كل Instance في المستوى الأول بعد حل الـ Shortcuts؛ يغيب ما لم يُعثر عليه.
    definitions: dict[str, Transformation | Table | Mapping] = field(default_factory=dict)


class LineageAnalyzer:
    """يبني فهارس الملف مرة واحدة ثم يحلل كل Mapping على حدة."""

    def __init__(self, parsed: ParsedFile) -> None:
        self.parsed = parsed
        self._scopes = [_FolderIndex(folder) for folder in parsed.folders]
        self._by_folder = {id(scope.folder): scope for scope in self._scopes}

    def __iter__(self) -> Iterator[MappingLineage]:
        for folder in self.parsed.folders:
            for mapping in folder.mappings:
                yield self.analyze(folder, mapping)

    def analyze(self, folder: Folder, mapping: Mapping) -> MappingLineage:
        return _Builder(self, self._by_folder[id(folder)], mapping).build()

    def find_scope(self, shortcut: Shortcut, current: _FolderIndex) -> _FolderIndex | None:
        named = [s for s in self._scopes if s.folder.name == shortcut.folder_name]
        exact = [s for s in named if s.folder.repository == shortcut.repository_name]
        local = [s for s in named if s.folder.repository == current.folder.repository]
        return next(iter(exact or local or named), None)


class _FolderIndex:
    def __init__(self, folder: Folder) -> None:
        self.folder = folder
        self.transformations = _index(folder.transformations)
        self.mapplets = _index(folder.mapplets)
        self.shortcuts = _index(folder.shortcuts)
        self.tables = {"SOURCE": folder.sources, "TARGET": folder.targets}
        self._tables_by_name: dict[tuple[str, str], list[Table]] = {}
        for kind, tables in self.tables.items():
            for table in tables:
                self._tables_by_name.setdefault((kind, table.name), []).append(table)

    def table(self, kind: str, name: str, database: str) -> Table | None:
        candidates = self._tables_by_name.get((kind, name), [])
        exact = [t for t in candidates if t.database_name == database]
        if exact:
            return exact[0]
        # بلا DBDNAME مطابق لا نختار بين جدولين يحملان الاسم نفسه.
        return candidates[0] if len(candidates) == 1 else None


def _index(items: Iterable) -> dict:
    result: dict = {}
    for item in items:
        result.setdefault(item.name, item)
    return result


@dataclass(slots=True)
class _Scope:
    """Mapping أو Mapplet أثناء التوسيع."""

    container: Mapping
    index: _FolderIndex
    path: tuple[str, ...]
    ancestors: tuple[int, ...]
    transformations: dict[str, Transformation]
    instances: dict[str, Instance]
    fed: set[str]  # أسماء الـ Instances التي يدخلها موصل
    resolved: dict[str, Transformation] = field(default_factory=dict)
    missing: set[str] = field(default_factory=set)
    boundaries: dict[str, _Boundary] = field(default_factory=dict)


@dataclass(slots=True)
class _Boundary:
    """منافذ Mapplet الخارجية وما يقابلها داخله."""

    inputs: dict[str, list[NodeId]] = field(default_factory=dict)
    outputs: dict[str, list[NodeId]] = field(default_factory=dict)


# أنواع تحويلات يظهر منطقها كاملاً في المنافذ والتعبيرات والخصائص.
_TRANSPARENT = frozenset(
    {
        "source qualifier",
        "app source qualifier",
        "xml source qualifier",
        "expression",
        "aggregator",
        "filter",
        "joiner",
        "router",
        "sorter",
        "rank",
        "update strategy",
        "transaction control",
        "lookup procedure",
        "sequence",
        "sequence generator",
        "input transformation",
        "output transformation",
    }
)
_OPAQUE = frozenset(
    {
        "custom transformation",
        "stored procedure",
        "external procedure",
        "advanced external procedure",
        "normalizer",
        "java",
        "sql",
        "xml parser",
        "xml generator",
        "http",
        "unstructured data",
        "data masking",
    }
)
_ROW_CONDITIONS = {
    "filter": "Filter Condition",
    "joiner": "Join Condition",
    "update strategy": "Update Strategy Expression",
}
_PORT_ROLES = frozenset(
    {"INPUT", "OUTPUT", "LOCAL VARIABLE", "VARIABLE", "LOOKUP", "RETURN", "MASTER"}
    | {"GENERATED KEY", "GENERATED COLUMN ID"}
)


class _Builder:
    def __init__(self, analyzer: LineageAnalyzer, index: _FolderIndex, mapping: Mapping) -> None:
        self.analyzer = analyzer
        self.index = index
        self.mapping = mapping
        self.graph = nx.MultiDiGraph()
        self.diagnostics: dict[Diagnostic, None] = {}  # مجموعة تحفظ الترتيب
        self.definitions: dict[str, Transformation | Table | Mapping] = {}
        self.session_sql = {
            instance
            for session in index.folder.sessions
            if session.mapping_name == mapping.name
            for instance, _ in session.sql_overrides
        }

    def build(self) -> MappingLineage:
        self._expand(self.mapping, self.index, (), ())
        self._mark_unconnected()
        self._mark_state()
        fields = self._trace()
        return MappingLineage(
            self.index.folder.name,
            self.mapping.name,
            self.graph,
            fields,
            list(self.diagnostics),
            self.definitions,
        )

    # ------------------------------------------------------------- أدوات الرسم
    def _warn(
        self,
        code: Code,
        path: tuple[str, ...] = (),
        port: str = "",
        detail: str = "",
        level: Level = Level.WARNING,
    ) -> None:
        self.diagnostics[
            Diagnostic(
                code,
                level,
                self.index.folder.name,
                self.mapping.name,
                ".".join(path),
                port,
                detail,
            )
        ] = None

    def _node(self, node: NodeId, kind: Kind, **attributes: object) -> NodeId:
        if node not in self.graph:
            self.graph.add_node(node, kind=kind, **attributes)
        return node

    def _edge(self, source: NodeId, target: NodeId, kind: str, via: str, text: str = "") -> None:
        self.graph.add_edge(source, target, key=kind, via=via, expression=text)

    # ----------------------------------------------------------------- التوسيع
    def _expand(
        self,
        container: Mapping,
        index: _FolderIndex,
        path: tuple[str, ...],
        ancestors: tuple[int, ...],
    ) -> _Scope:
        scope = _Scope(
            container,
            index,
            path,
            (*ancestors, id(container)),
            _index(container.transformations),
            _index(container.instances),
            {c.to_instance for c in container.connectors},
        )
        # العقد والتعريفات أولاً، لأن :LKP قد يشير إلى Instance لاحق.
        for instance in scope.instances.values():
            self._add_instance(scope, instance)
        for name, transformation in scope.resolved.items():
            self._link_transformation(scope, name, transformation)
        for connector in container.connectors:
            source = self._endpoint(
                scope, connector.from_instance, connector.from_field, is_source=True
            )
            target = self._endpoint(
                scope, connector.to_instance, connector.to_field, is_source=False
            )
            if source and target:
                self._edge(source, target, VALUE, "connector")
        return scope

    def _add_instance(self, scope: _Scope, instance: Instance) -> None:
        path = (*scope.path, instance.name)
        type_name = instance.transformation_type.casefold()
        if instance.type in ("SOURCE", "TARGET"):
            self._add_table(scope, instance, path)
        elif instance.type == "MAPPLET" or type_name == "mapplet":
            self._add_mapplet(scope, instance, path)
        else:
            transformation = self._resolve_transformation(scope, instance, path)
            if transformation is None:
                scope.missing.add(instance.name)
                return
            scope.resolved[instance.name] = transformation
            self._define(scope, instance, transformation)
            for port in transformation.ports:
                self._node(
                    NodeId(path, port.name),
                    Kind.PORT,
                    expression=port.expression,
                    datatype=port.datatype,
                )

    def _define(
        self, scope: _Scope, instance: Instance, item: Transformation | Table | Mapping
    ) -> None:
        if not scope.path:
            self.definitions[instance.name] = item

    def _add_table(self, scope: _Scope, instance: Instance, path: tuple[str, ...]) -> None:
        name = instance.transformation_name or instance.name
        lookup = _follow_shortcuts(self.analyzer, scope.index, name, instance.type)
        table = None
        if lookup:
            index, name, shortcut = lookup
            database = shortcut.ref_database_name if shortcut else instance.database_name
            table = index.table(instance.type, name, database)
        if table is None:
            code = Code.DEFINITION_MISSING
            if lookup is None or lookup[2]:
                code = Code.SHORTCUT_UNRESOLVED
            self._warn(code, path, detail=f"{instance.type} {name}")
            scope.missing.add(instance.name)
            return
        self._define(scope, instance, table)
        kind = Kind.SOURCE if instance.type == "SOURCE" else Kind.TARGET
        for item in table.fields:
            self._node(
                NodeId(path, item.name),
                kind,
                table=table.name,
                column=item.name,
                datatype=item.datatype,
            )

    def _add_mapplet(self, scope: _Scope, instance: Instance, path: tuple[str, ...]) -> None:
        name = instance.transformation_name or instance.name
        lookup = _follow_shortcuts(self.analyzer, scope.index, name, "MAPPLET")
        mapplet = lookup[0].mapplets.get(lookup[1]) if lookup else None
        if lookup is None or mapplet is None:
            code = Code.DEFINITION_MISSING
            if lookup is None or lookup[2]:
                code = Code.SHORTCUT_UNRESOLVED
            self._warn(code, path, detail=f"MAPPLET {name}")
            scope.missing.add(instance.name)
            return
        self._define(scope, instance, mapplet)
        if id(mapplet) in scope.ancestors:
            self._warn(Code.MAPPLET_RECURSION, path, detail=name)
            scope.missing.add(instance.name)
            return
        inner = self._expand(mapplet, lookup[0], path, scope.ancestors)
        boundary = _Boundary()
        for inner_name, transformation in inner.resolved.items():
            side = {
                "input transformation": boundary.inputs,
                "output transformation": boundary.outputs,
            }.get(transformation.type.casefold())
            if side is not None:
                for port in transformation.ports:
                    side.setdefault(port.name, []).append(NodeId((*path, inner_name), port.name))
        scope.boundaries[instance.name] = boundary

    def _resolve_transformation(
        self, scope: _Scope, instance: Instance, path: tuple[str, ...]
    ) -> Transformation | None:
        name = instance.transformation_name or instance.name
        local = scope.transformations.get(name)
        if local is not None and not instance.reusable:
            return local
        lookup = _follow_shortcuts(self.analyzer, scope.index, name, "TRANSFORMATION")
        if lookup:
            found = lookup[0].transformations.get(lookup[1])
            if found is not None:
                return found
        if local is not None:
            return local
        code = Code.DEFINITION_MISSING
        if lookup is None or lookup[2]:
            code = Code.SHORTCUT_UNRESOLVED
        self._warn(code, path, detail=f"{instance.transformation_type or 'TRANSFORMATION'} {name}")
        return None

    # ---------------------------------------------------------------- الموصلات
    def _endpoint(
        self, scope: _Scope, instance_name: str, port: str, *, is_source: bool
    ) -> NodeId | None:
        if not instance_name or not port:
            return None  # سجّل المحلل السمة الناقصة
        path = (*scope.path, instance_name)
        node = NodeId(path, port)
        instance = scope.instances.get(instance_name)
        if instance is None:
            self._warn(Code.CONNECTOR_INSTANCE_MISSING, path, port)
            return self._node(node, Kind.UNRESOLVED)
        if instance_name in scope.missing:
            # التعريف غائب وسُجل تحذيره؛ اسم الجدول والحقل معروفان من الموصل.
            if instance.type in ("SOURCE", "TARGET"):
                kind = Kind.SOURCE if instance.type == "SOURCE" else Kind.TARGET
                table = instance.transformation_name or instance.name
                return self._node(node, kind, table=table, column=port)
            return self._node(node, Kind.UNRESOLVED)
        boundary = scope.boundaries.get(instance_name)
        if boundary is not None:
            matches = (boundary.outputs if is_source else boundary.inputs).get(port, [])
            if len(matches) == 1:
                return matches[0]
            self._warn(Code.MAPPLET_PORT_NOT_FOUND, path, port, f"matches={len(matches)}")
            return self._node(node, Kind.UNRESOLVED)
        if node not in self.graph:
            self._warn(Code.CONNECTOR_PORT_MISSING, path, port)
            return self._node(node, Kind.UNRESOLVED)
        return node

    # --------------------------------------------------------- داخل كل تحويل
    def _link_transformation(self, scope: _Scope, name: str, item: Transformation) -> None:
        path = (*scope.path, name)
        type_name = item.type.casefold()
        if type_name not in _TRANSPARENT and type_name not in _OPAQUE:
            self._warn(Code.UNKNOWN_TRANSFORMATION_TYPE, path, detail=item.type)
        for port in item.ports:
            unknown = port.roles - _PORT_ROLES
            if unknown or not port.roles:
                self._warn(Code.UNKNOWN_PORT_TYPE, path, port.name, port.port_type)

        def attribute(attribute_name: str) -> str:
            """قيمة الـ Instance تتقدم على قيمة التعريف."""
            instance = scope.instances[name]
            return find_attribute(instance.attributes, attribute_name) or find_attribute(
                item.attributes, attribute_name
            )

        ports = _Ports(item.ports)
        if type_name in _TRANSPARENT:
            for port in item.ports:
                self._link_port(scope, path, type_name, port, ports)
        else:
            self._link_opaque(scope, path, item, ports)

        if type_name in _ROW_CONDITIONS:
            label = _ROW_CONDITIONS[type_name]
            outputs = [p for p in item.ports if "OUTPUT" in p.roles]
            self._condition(scope, path, label, attribute(label), ports, outputs)
        elif type_name == "router":
            self._link_router_groups(scope, path, item, ports)
        elif type_name in ("aggregator", "rank"):
            self._link_group_by(path, item)
        elif type_name == "lookup procedure":
            self._link_lookup(scope, name, path, item, ports, attribute)
        elif type_name.endswith("source qualifier"):
            custom_sql = attribute("Sql Query").strip()
            if custom_sql or (not scope.path and name in self.session_sql):
                self._warn(Code.SQL_NOT_ANALYZED, path, detail="Sql Query")
                for port in item.ports:
                    self.graph.nodes[NodeId(path, port.name)].update(
                        approx=Code.SQL_NOT_ANALYZED, custom_sql=True
                    )
            for label in ("User Defined Join", "Source Filter"):
                if attribute(label).strip():
                    self._warn(Code.SQL_NOT_ANALYZED, path, detail=label, level=Level.INFO)

    def _link_port(
        self, scope: _Scope, path: tuple[str, ...], type_name: str, port: Port, ports: _Ports
    ) -> None:
        node = NodeId(path, port.name)
        attributes = self.graph.nodes[node]
        expression = port.expression.strip()
        roles = port.roles
        if "LOOKUP" in roles or type_name == "input transformation":
            return
        if type_name in ("sequence", "sequence generator"):
            attributes["kind"] = Kind.SEQUENCE
            return
        if "INPUT" in roles and (not expression or expression == port.name):
            return  # منفذ عبور: الدخل والخرج عقدة واحدة
        if expression:
            self._link_expression(scope, path, node, expression, ports)
        elif type_name == "router":
            source = ports.get(port.ref_field)
            if source is None:
                self._warn(Code.ROUTER_REF_FIELD_MISSING, path, port.name, port.ref_field)
                attributes["kind"] = Kind.UNRESOLVED
            else:
                self._edge(NodeId(path, source.name), node, VALUE, "router")
        elif type_name in ("rank", "lookup procedure"):
            attributes["kind"] = Kind.GENERATED
        elif "INPUT" not in roles:
            self._warn(Code.EXPRESSION_EMPTY, path, port.name)
            attributes["kind"] = Kind.UNRESOLVED

    def _link_opaque(
        self, scope: _Scope, path: tuple[str, ...], item: Transformation, ports: _Ports
    ) -> None:
        """تحويل لا يظهر منطقه: كل المدخلات تغذي كل المخرجات عبر عقدة واحدة."""
        mapped: set[str] = set()
        for source, target in item.field_dependencies:
            source_port, target_port = ports.get(source), ports.get(target)
            if source_port and target_port:
                self._edge(
                    NodeId(path, source_port.name),
                    NodeId(path, target_port.name),
                    VALUE,
                    "field dependency",
                )
                mapped.add(target_port.name)
            else:
                self._warn(Code.UNKNOWN_REFERENCE, path, target, f"FIELDDEPENDENCY {source}")
        rest: list[Port] = []
        passing = False
        for port in item.ports:
            if port.name in mapped:
                continue
            if "INPUT" in port.roles:
                if "OUTPUT" in port.roles:  # قد يغيّر المنطق المخفي قيمة منفذ العبور
                    self.graph.nodes[NodeId(path, port.name)]["approx"] = Code.OPAQUE_TRANSFORMATION
                    passing = True
                continue
            if port.expression.strip():
                self._link_expression(
                    scope, path, NodeId(path, port.name), port.expression.strip(), ports
                )
            else:
                rest.append(port)
        if rest or passing:
            self._warn(Code.OPAQUE_TRANSFORMATION, path, detail=item.type)
        if not rest:
            return
        inputs = [p for p in item.ports if "INPUT" in p.roles]
        hub = self._node(NodeId(path, f"<{item.type}>"), Kind.OPAQUE)
        self.graph.nodes[hub]["approx"] = Code.OPAQUE_TRANSFORMATION
        if not inputs:
            self.graph.nodes[hub]["kind"] = Kind.UNRESOLVED
        for port in inputs:
            self._edge(NodeId(path, port.name), hub, VALUE, "opaque")
        for port in rest:
            self._edge(hub, NodeId(path, port.name), VALUE, "opaque")

    def _condition(
        self,
        scope: _Scope,
        path: tuple[str, ...],
        label: str,
        expression: str,
        ports: _Ports,
        affected: Iterable[Port],
    ) -> None:
        if not expression.strip():
            return
        condition = self._node(NodeId(path, f"<{label}>"), Kind.CONDITION, expression=expression)
        refs = self._references(path, label, expression)
        self._link_references(scope, path, condition, refs, ports, CONTROL, expression)
        for port in affected:
            self._edge(condition, NodeId(path, port.name), CONTROL, "condition")

    def _link_router_groups(
        self, scope: _Scope, path: tuple[str, ...], item: Transformation, ports: _Ports
    ) -> None:
        def members(group: Group) -> list[Port]:
            return [p for p in item.ports if p.group == group.name and "INPUT" not in p.roles]

        conditional = [g for g in item.groups if g.expression.strip()]
        for group in conditional:
            self._condition(
                scope, path, f"Group {group.name}", group.expression, ports, members(group)
            )
        for group in item.groups:
            # المجموعة الافتراضية تستقبل ما لم يحقق أي شرط، فتتأثر بكل الشروط.
            if "DEFAULT" in group.type.upper():
                for other in conditional:
                    for port in members(group):
                        self._edge(
                            NodeId(path, f"<Group {other.name}>"),
                            NodeId(path, port.name),
                            CONTROL,
                            "condition",
                        )

    def _link_group_by(self, path: tuple[str, ...], item: Transformation) -> None:
        keys = []
        for port in item.ports:
            kind = port.expression_type.upper()
            if kind == "GROUPBY":
                keys.append(port)
            elif kind not in ("", "GENERAL"):
                self._warn(Code.UNKNOWN_EXPRESSION_TYPE, path, port.name, kind)
        if not keys:
            return
        condition = self._node(NodeId(path, "<Group By>"), Kind.CONDITION)
        for port in keys:
            self._edge(NodeId(path, port.name), condition, CONTROL, "group by")
        for port in item.ports:
            if port not in keys and "OUTPUT" in port.roles:
                self._edge(condition, NodeId(path, port.name), CONTROL, "group by")

    def _link_lookup(
        self,
        scope: _Scope,
        name: str,
        path: tuple[str, ...],
        item: Transformation,
        ports: _Ports,
        attribute: Callable[[str], str],
    ) -> None:
        table = attribute("Lookup table name")
        custom_sql = attribute("Lookup Sql Override").strip()
        columns = [p for p in item.ports if "LOOKUP" in p.roles]
        approx: Code | None = None
        if custom_sql or (not scope.path and name in self.session_sql):
            approx = Code.SQL_NOT_ANALYZED
            self._warn(approx, path, detail="Lookup Sql Override")
        elif attribute("Dynamic Lookup Cache").strip().upper() == "YES":
            approx = Code.DYNAMIC_LOOKUP
            self._warn(approx, path)
        for port in columns:
            attributes = self.graph.nodes[NodeId(path, port.name)]
            attributes.update(kind=Kind.LOOKUP, table=table, column=port.name)
            if approx:
                attributes["approx"] = approx
        # الـ Lookup غير الموصول تأتي مفاتيحه من وسائط :LKP، لا من منافذ دخله.
        if name in scope.fed:
            expression = attribute("Lookup condition")
            if expression.strip():
                label = "Lookup condition"
                condition = self._node(
                    NodeId(path, f"<{label}>"), Kind.CONDITION, expression=expression
                )
                refs = self._references(path, label, expression)
                lookup_names = {p.name.casefold() for p in columns}
                refs.names = [n for n in refs.names if n.casefold() not in lookup_names]
                self._link_references(scope, path, condition, refs, ports, CONTROL, expression)
                for port in columns:
                    self._edge(condition, NodeId(path, port.name), CONTROL, "condition")

    # --------------------------------------------------------------- التعبيرات
    def _references(self, path: tuple[str, ...], port: str, expression: str) -> References:
        refs = extract_references(expression)
        if refs.malformed:
            self._warn(Code.EXPRESSION_MALFORMED, path, port)
        return refs

    def _link_expression(
        self,
        scope: _Scope,
        path: tuple[str, ...],
        node: NodeId,
        expression: str,
        ports: _Ports,
    ) -> None:
        refs = self._references(path, node.port, expression)
        if refs.malformed:
            self.graph.nodes[node]["approx"] = Code.EXPRESSION_MALFORMED
        if not self._link_references(scope, path, node, refs, ports, VALUE, expression):
            self.graph.nodes[node].update(kind=Kind.CONSTANT, detail=expression)

    def _link_references(
        self,
        scope: _Scope,
        path: tuple[str, ...],
        target: NodeId,
        refs: References,
        ports: _Ports,
        kind: str,
        expression: str,
    ) -> bool:
        """يربط مراجع التعبير بالعقدة، ويعيد هل وُجد مرجع واحد على الأقل."""
        sources: list[NodeId] = []
        for name in refs.names:
            port = ports.get(name)
            if port is not None:
                sources.append(NodeId(path, port.name))
            elif name.upper() in SYSTEM_VALUES:
                sources.append(self._node(NodeId((), name.upper()), Kind.SYSTEM))
            elif name.upper() not in RESERVED:
                self._warn(Code.UNKNOWN_REFERENCE, path, target.port, name)
                sources.append(self._node(NodeId(path, name), Kind.UNRESOLVED))
        sources += [self._parameter(scope, path, target, name) for name in refs.params]
        for source in sources:
            self._edge(source, target, kind, "expression", expression)
        for number, call in enumerate(refs.calls, start=1):
            self._link_call(scope, path, target, number, call, ports, kind, expression)
        return bool(sources or refs.calls)

    def _parameter(self, scope: _Scope, path: tuple[str, ...], target: NodeId, name: str) -> NodeId:
        detail = ""
        if name.startswith("$$"):
            wanted = name.casefold()
            variable = next(
                (v for v in scope.container.variables if v.name.casefold() == wanted), None
            )
            if variable is None:
                self._warn(Code.PARAMETER_NOT_DECLARED, path, target.port, name)
            else:
                name, detail = variable.name, variable.default_value
        return self._node(NodeId(scope.path, name), Kind.PARAMETER, detail=detail)

    def _link_call(
        self,
        scope: _Scope,
        path: tuple[str, ...],
        target: NodeId,
        number: int,
        call: Call,
        ports: _Ports,
        kind: str,
        expression: str,
    ) -> None:
        label = f":{call.prefix}.{call.name}"
        if call.prefix == "LKP":
            returned = self._lookup_return(scope, path, target, call)
            self._edge(returned, target, kind, "unconnected lookup", expression)
            if call.args:
                # الوسائط تختار السجل ولا تدخل في القيمة. العقدة خاصة بهذا الاستدعاء
                # كي لا تختلط مفاتيح استدعاءين للـ Lookup نفسه.
                key = self._node(
                    NodeId(path, f"<{target.port} {label} #{number}>"),
                    Kind.CONDITION,
                    expression=expression,
                )
                for argument in call.args:
                    self._link_references(scope, path, key, argument, ports, CONTROL, expression)
                self._edge(key, target, CONTROL, "lookup arguments")
            return
        if call.prefix == "UDF":
            # نتيجة الدالة تعتمد على وسائطها فقط.
            linked = [
                self._link_references(scope, path, target, argument, ports, kind, expression)
                for argument in call.args
            ]
            if any(linked):
                return
        elif call.prefix == "SP":
            self._warn(Code.EXTERNAL_PROCEDURE, path, target.port, label)
            for argument in call.args:
                self._link_references(scope, path, target, argument, ports, kind, expression)
        else:
            self._warn(Code.UNKNOWN_CALL, path, target.port, label)
            for argument in call.args:
                self._link_references(scope, path, target, argument, ports, kind, expression)
            unknown = self._node(NodeId(path, label), Kind.UNRESOLVED)
            self._edge(unknown, target, kind, "call", expression)
            return
        procedure = self._node(NodeId(path, label), Kind.PROCEDURE)
        if call.prefix == "SP":
            self.graph.nodes[procedure]["approx"] = Code.EXTERNAL_PROCEDURE
        self._edge(procedure, target, kind, "call", expression)

    def _lookup_return(
        self, scope: _Scope, path: tuple[str, ...], target: NodeId, call: Call
    ) -> NodeId:
        name = call.name
        if name not in scope.resolved:
            by_definition = [
                i.name
                for i in scope.instances.values()
                if i.transformation_name == call.name and i.name in scope.resolved
            ]
            if len(by_definition) != 1:
                self._warn(Code.LOOKUP_NOT_FOUND, path, target.port, call.name)
                return self._node(NodeId(path, f":LKP.{call.name}"), Kind.UNRESOLVED)
            name = by_definition[0]
        lookup = scope.resolved[name]
        inputs = [p for p in lookup.ports if "INPUT" in p.roles]
        if len(inputs) != len(call.args):
            self._warn(
                Code.LOOKUP_ARGUMENT_COUNT,
                path,
                target.port,
                f"{call.name}: {len(call.args)}/{len(inputs)}",
            )
        returned = [p for p in lookup.ports if "RETURN" in p.roles]
        if len(returned) != 1:
            self._warn(Code.LOOKUP_NO_RETURN_PORT, path, target.port, call.name)
            return self._node(NodeId(path, f":LKP.{call.name}"), Kind.UNRESOLVED)
        return NodeId((*scope.path, name), returned[0].name)

    # ---------------------------------------------------------- ما بعد التوسيع
    def _value_parents(self, node: NodeId) -> list[NodeId]:
        return [u for u, _, key in self.graph.in_edges(node, keys=True) if key == VALUE]

    def _mark_unconnected(self) -> None:
        for node, attributes in self.graph.nodes(data=True):
            if attributes["kind"] is Kind.PORT and not self._value_parents(node):
                custom_sql = attributes.get("custom_sql")
                attributes["kind"] = Kind.SQL if custom_sql else Kind.UNCONNECTED

    def _mark_state(self) -> None:
        """متغيرات مثل ``v_count = v_count + 1``: دورة لا يدخلها منبع خارجي."""
        values = nx.DiGraph()
        values.add_edges_from((u, v) for u, v, key in self.graph.edges(keys=True) if key == VALUE)
        for component in list(nx.strongly_connected_components(values)):
            first = min(component)
            if len(component) == 1 and not values.has_edge(first, first):
                continue
            external = any(u not in component for n in component for u in values.predecessors(n))
            if not external:
                self.graph.nodes[first]["kind"] = Kind.STATE

    # ------------------------------------------------------------------ التتبع
    def _trace(self) -> list[FieldLineage]:
        condition_cache: dict[NodeId, frozenset[NodeId]] = {}
        result = []
        for node, attributes in self.graph.nodes(data=True):
            if attributes["kind"] is Kind.TARGET:
                result.append(self._trace_field(node, condition_cache))
        return result

    def _ancestors(self, start: NodeId, *, value_only: bool) -> set[NodeId]:
        seen = {start}
        queue = deque([start])
        while queue:
            for source, _, key in self.graph.in_edges(queue.popleft(), keys=True):
                if source not in seen and (key == VALUE or not value_only):
                    seen.add(source)
                    queue.append(source)
        return seen

    def _origin(self, node: NodeId) -> Origin:
        a = self.graph.nodes[node]
        return Origin(a["kind"], node, a.get("table", ""), a.get("column", ""), a.get("detail", ""))

    def _is_origin(self, node: NodeId) -> bool:
        return self.graph.nodes[node]["kind"] not in INTERNAL_KINDS

    def _trace_field(self, target: NodeId, cache: dict[NodeId, frozenset[NodeId]]) -> FieldLineage:
        nodes = self.graph.nodes
        if not self._value_parents(target):
            self._warn(Code.TARGET_FIELD_UNCONNECTED, target.path, target.port)
            return FieldLineage(target, Status.UNCONNECTED, (), ())

        values = self._ancestors(target, value_only=True)
        origins = sorted(self._origin(n) for n in values if self._is_origin(n))
        controls: set[NodeId] = set()
        for node in values:
            for source, _, key in self.graph.in_edges(node, keys=True):
                if key == CONTROL:
                    if source not in cache:
                        upstream = self._ancestors(source, value_only=False)
                        cache[source] = frozenset(n for n in upstream if self._is_origin(n))
                    controls |= cache[source]

        reasons = sorted({nodes[n]["approx"] for n in values if nodes[n].get("approx")})
        incomplete = [o for o in origins if o.kind in INCOMPLETE_KINDS]
        if incomplete or not origins:
            status = Status.PARTIAL
            detail = ", ".join(f"{o.kind}: {o.node}" for o in incomplete)
            self._warn(Code.TARGET_FIELD_PARTIAL, target.path, target.port, detail)
        elif reasons:
            status = Status.APPROXIMATE
            self._warn(Code.TARGET_FIELD_APPROXIMATE, target.path, target.port, ", ".join(reasons))
        else:
            status = Status.COMPLETE
        return FieldLineage(
            target,
            status,
            tuple(origins),
            tuple(sorted(self._origin(n) for n in controls)),
            tuple(reasons),
        )


class _Ports:
    """بحث عن منفذ بالاسم المطابق، ثم دون حساسية لحالة الأحرف."""

    def __init__(self, ports: list[Port]) -> None:
        self._exact = _index(ports)
        self._folded: dict[str, Port] = {}
        for port in ports:
            self._folded.setdefault(port.name.casefold(), port)

    def get(self, name: str) -> Port | None:
        return self._exact.get(name) or self._folded.get(name.casefold())


def _follow_shortcuts(
    analyzer: LineageAnalyzer, index: _FolderIndex, name: str, object_type: str
) -> tuple[_FolderIndex, str, Shortcut | None] | None:
    """يعيد المجلد والاسم الفعليين وآخر Shortcut، أو None إذا غاب مجلد الهدف."""
    last: Shortcut | None = None
    for _ in range(MAX_SHORTCUT_HOPS):
        if _defines(index, name, object_type):
            return index, name, last
        shortcut = index.shortcuts.get(name)
        if shortcut is None:
            return index, name, last
        target = analyzer.find_scope(shortcut, index)
        if target is None:
            return None
        index, name, last = target, shortcut.ref_name, shortcut
    return None


def _defines(index: _FolderIndex, name: str, object_type: str) -> bool:
    if object_type == "TRANSFORMATION":
        return name in index.transformations
    if object_type == "MAPPLET":
        return name in index.mapplets
    return (object_type, name) in index._tables_by_name
