"""حفظ نتيجة التحليل بأمر COPY. يعمل داخل معاملة يفتحها المستدعي."""

import json
from collections.abc import Iterator

from django.db import connection

from core.lineage import LineageAnalyzer, MappingLineage, NodeId, Status
from core.model import Attributes, ParsedFile, Table
from core.model import Folder as CoreFolder
from core.model import Mapping as CoreMapping
from core.model import Transformation as CoreTransformation
from core.redact import redact, redact_named

from .models import (
    Connector,
    Diagnostic,
    FieldLineage,
    Folder,
    Instance,
    LineageEdge,
    LineageNode,
    Mapping,
    Port,
    Transformation,
)

# من الأبناء إلى الآباء
_DELETE_ORDER = (
    FieldLineage,
    LineageEdge,
    LineageNode,
    Connector,
    Diagnostic,
    Instance,
    Port,
    Transformation,
    Mapping,
    Folder,
)
_BATCH = 20_000
_REFERENCED = {Folder, Mapping, Transformation, LineageNode}  # يلزم معرّفها قبل الإرسال


def delete_results(upload_ids: list[int]) -> None:
    """حذف مباشر؛ حذف Django يحمّل ملايين الصفوف في الذاكرة ليتتبع علاقاتها."""
    with connection.cursor() as cursor:
        for model in _DELETE_ORDER:
            table = connection.ops.quote_name(model._meta.db_table)
            cursor.execute(f"DELETE FROM {table} WHERE upload_id = ANY(%s)", [upload_ids])  # noqa: S608


def import_parsed(upload_id: int, parsed: ParsedFile) -> None:
    _Importer(upload_id).run(parsed)


class _Writer:
    """يجمع صفوف جدول واحد ويرسلها على دفعات."""

    def __init__(self, model, upload_id: int) -> None:
        self.model = model
        self.upload_id = upload_id
        self.rows: list[tuple] = []
        meta = model._meta
        columns = [f.column for f in meta.concrete_fields if f.column not in ("id", "upload_id")]
        self.columns = columns
        quote = connection.ops.quote_name
        self.needs_id = model in _REFERENCED
        prefix = ("id", "upload_id") if self.needs_id else ("upload_id",)
        names = ", ".join(quote(c) for c in (*prefix, *columns))
        self.sql = f"COPY {quote(meta.db_table)} ({names}) FROM STDIN"
        self._ids: Iterator[int] = iter(())

    def _next_id(self) -> int:
        value = next(self._ids, None)
        if value is None:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT nextval(pg_get_serial_sequence(%s, 'id')) FROM generate_series(1, %s)",
                    [self.model._meta.db_table, 1000],
                )
                self._ids = iter([row[0] for row in cursor.fetchall()])
            value = next(self._ids)
        return value

    def add(self, **values) -> int:
        """يعيد معرّف الصف، أو 0 لجدول لا يشير إليه غيره."""
        row_id = self._next_id() if self.needs_id else 0
        prefix = (row_id, self.upload_id) if self.needs_id else (self.upload_id,)
        self.rows.append((*prefix, *(values.pop(c) for c in self.columns)))
        if values:
            raise TypeError(f"{self.model.__name__}: {sorted(values)}")
        if len(self.rows) >= _BATCH:
            self.flush()
        return row_id

    def flush(self) -> None:
        if self.rows:
            with connection.cursor() as cursor, cursor.copy(self.sql) as copy:
                for row in self.rows:
                    copy.write_row(row)
            self.rows.clear()


class _Importer:
    def __init__(self, upload_id: int) -> None:
        self.writers = {model: _Writer(model, upload_id) for model in _DELETE_ORDER}
        self.definitions: dict[int, int] = {}  # id(كائن النواة) إلى معرّف الصف

    def add(self, model, **values) -> int:
        return self.writers[model].add(**values)

    def run(self, parsed: ParsedFile) -> None:
        analyzer = LineageAnalyzer(parsed)
        folder_ids = [self._folder(folder) for folder in parsed.folders]
        # الـ Mapplets في كل المجلدات أولاً، لأن الـ Mappings تشير إليها.
        pending = [
            (folder, folder_id, item)
            for folder, folder_id in zip(parsed.folders, folder_ids, strict=True)
            for item in (*folder.mapplets, *folder.mappings)
        ]
        for item in parsed.diagnostics:
            self._diagnostic(item, None)
        lineages = []
        for folder, folder_id, item in pending:
            if item.is_mapplet:
                lineages.append(self._mapping(analyzer, folder, folder_id, item))
        for lineage, mapping_id, item in lineages:
            self._instances(lineage, mapping_id, item)
        for folder, folder_id, item in pending:
            if not item.is_mapplet:
                lineage, mapping_id, _ = self._mapping(analyzer, folder, folder_id, item)
                self._instances(lineage, mapping_id, item)
        # الآباء أولاً عند الإرسال الأخير
        for model in reversed(_DELETE_ORDER):
            self.writers[model].flush()

    def _folder(self, folder: CoreFolder) -> int:
        folder_id = self.add(
            Folder,
            name=folder.name,
            repository=folder.repository,
            shortcuts=_json(
                {
                    "name": s.name,
                    "type": s.object_type,
                    "ref": s.ref_name,
                    "folder": s.folder_name,
                }
                for s in folder.shortcuts
            ),
            sessions=_json(
                {
                    "name": s.name,
                    "mapping": s.mapping_name,
                    "workflow": s.workflow_name,
                    "sql_overrides": s.sql_overrides,
                }
                for s in folder.sessions
            ),
            workflows=_json(
                {"name": w.name, "description": redact(w.description)} for w in folder.workflows
            ),
        )
        for kind, tables in (("SOURCE", folder.sources), ("TARGET", folder.targets)):
            for table in tables:
                self._table(folder_id, kind, table)
        for item in folder.transformations:
            self._transformation(folder_id, None, item)
        return folder_id

    def _table(self, folder_id: int, kind: str, table: Table) -> None:
        table_id = self.add(
            Transformation,
            folder_id=folder_id,
            mapping_id=None,
            name=table.name,
            type=kind,
            description=redact(table.description),
            reusable=True,
            database_name=table.database_name,
            owner=table.owner,
            attributes=_attributes(table.attributes),
            groups="[]",
        )
        self.definitions[id(table)] = table_id
        for position, item in enumerate(table.fields):
            self.add(
                Port,
                transformation_id=table_id,
                position=position,
                name=item.name,
                port_type="",
                datatype=item.datatype,
                precision=item.precision,
                scale=item.scale,
                expression="",
                expression_type="",
                default_value="",
                group="",
                ref_field="",
                key_type=item.key_type,
                nullable=item.nullable,
                description=redact(item.description),
            )

    def _transformation(
        self, folder_id: int, mapping_id: int | None, item: CoreTransformation
    ) -> None:
        item_id = self.add(
            Transformation,
            folder_id=folder_id,
            mapping_id=mapping_id,
            name=item.name,
            type=item.type,
            description=redact(item.description),
            reusable=item.reusable,
            database_name="",
            owner="",
            attributes=_attributes(item.attributes),
            groups=_json(
                {"name": g.name, "type": g.type, "expression": redact(g.expression)}
                for g in item.groups
            ),
        )
        self.definitions[id(item)] = item_id
        for position, port in enumerate(item.ports):
            self.add(
                Port,
                transformation_id=item_id,
                position=position,
                name=port.name,
                port_type=port.port_type,
                datatype=port.datatype,
                precision=port.precision,
                scale=port.scale,
                expression=redact_named(port.name, port.expression)
                if port.expression.startswith("'")
                else redact(port.expression),
                expression_type=port.expression_type,
                default_value=redact_named(port.name, port.default_value),
                group=port.group,
                ref_field=port.ref_field,
                key_type="",
                nullable="",
                description=redact(port.description),
            )

    def _mapping(
        self, analyzer: LineageAnalyzer, folder: CoreFolder, folder_id: int, item: CoreMapping
    ) -> tuple[MappingLineage, int, CoreMapping]:
        lineage = analyzer.analyze(folder, item)
        statuses = [field.status for field in lineage.fields]
        mapping_id = self.add(
            Mapping,
            folder_id=folder_id,
            name=item.name,
            is_mapplet=item.is_mapplet,
            description=redact(item.description),
            is_valid=item.is_valid,
            variables=_json(
                {
                    "name": v.name,
                    "datatype": v.datatype,
                    "default": redact_named(v.name, v.default_value),
                    "is_param": v.is_param,
                    "description": redact(v.description),
                }
                for v in item.variables
            ),
            instance_count=len(item.instances),
            connector_count=len(item.connectors),
            fields_complete=statuses.count(Status.COMPLETE),
            fields_approximate=statuses.count(Status.APPROXIMATE),
            fields_partial=statuses.count(Status.PARTIAL),
            fields_unconnected=statuses.count(Status.UNCONNECTED),
        )
        self.definitions[id(item)] = mapping_id
        for transformation in item.transformations:
            self._transformation(folder_id, mapping_id, transformation)
        for connector in item.connectors:
            self.add(
                Connector,
                mapping_id=mapping_id,
                from_instance=connector.from_instance,
                from_field=connector.from_field,
                to_instance=connector.to_instance,
                to_field=connector.to_field,
            )
        self._lineage(lineage, mapping_id)
        for diagnostic in lineage.diagnostics:
            self._diagnostic(diagnostic, mapping_id)
        # الرسم كبير ولم يعد مطلوباً؛ التعريفات وحدها لازمة للـ Instances.
        lineage.graph.clear()
        return lineage, mapping_id, item

    def _instances(self, lineage: MappingLineage, mapping_id: int, item: CoreMapping) -> None:
        for instance in item.instances:
            definition = lineage.definitions.get(instance.name)
            row_id = self.definitions[id(definition)] if definition is not None else None
            is_mapplet = isinstance(definition, CoreMapping)
            self.add(
                Instance,
                mapping_id=mapping_id,
                name=instance.name,
                type=instance.type,
                transformation_name=instance.transformation_name,
                transformation_type=instance.transformation_type,
                transformation_id=None if is_mapplet else row_id,
                mapplet_id=row_id if is_mapplet else None,
                description=redact(instance.description),
                attributes=_attributes(instance.attributes),
            )

    def _lineage(self, lineage: MappingLineage, mapping_id: int) -> None:
        ids: dict[NodeId, int] = {}
        for node, a in lineage.graph.nodes(data=True):
            ids[node] = self.add(
                LineageNode,
                mapping_id=mapping_id,
                path="/".join(node.path),
                port=node.port,
                kind=str(a["kind"]),
                table=a.get("table", ""),
                column=a.get("column", ""),
                detail=redact_named(node.port, a.get("detail", "")),
                approx=str(a.get("approx") or ""),
            )
        for source, target, kind, a in lineage.graph.edges(keys=True, data=True):
            self.add(
                LineageEdge,
                mapping_id=mapping_id,
                source_id=ids[source],
                target_id=ids[target],
                kind=kind,
                via=a["via"],
            )
        for field in lineage.fields:
            self.add(
                FieldLineage,
                mapping_id=mapping_id,
                node_id=ids[field.target],
                status=str(field.status),
                origins=[ids[o.node] for o in field.origins],
                controls=[ids[o.node] for o in field.controls],
                reasons=[str(r) for r in field.reasons],
            )

    def _diagnostic(self, item, mapping_id: int | None) -> None:
        self.add(
            Diagnostic,
            mapping_id=mapping_id,
            code=str(item.code),
            level=str(item.level),
            folder=item.folder,
            owner=item.owner,
            instance=item.instance,
            field=item.field,
            detail=redact(item.detail),
            count=item.count,
        )


def _json(items) -> str:
    return json.dumps(list(items), ensure_ascii=False)


def _attributes(attributes: Attributes) -> str:
    return _json([name, redact_named(name, value)] for name, value in attributes)
