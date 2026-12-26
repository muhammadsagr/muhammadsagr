"""إعادة بناء نموذج النواة من النتائج المحفوظة، للفحص والتقييم والمقارنة.

القراءة من القاعدة لا من الملف: الأصل يُحذف بعد مدة الحفظ، وتعديل القواعد لا يستحق
تحليلاً جديداً، والنص هنا مرّ على إخفاء بيانات الاعتماد.
"""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass

from core import model as core
from inspector.models import Connector, Folder, Instance, Mapping, Port, Transformation

CHUNK = 200  # Mapping في كل دفعة
_PORT = ("name", "port_type", "datatype", "precision", "scale", "expression", "expression_type")
_PORT += ("default_value", "group", "ref_field", "description")  # بترتيب core.Port


@dataclass
class LoadedMapping:
    pk: int
    folder: str
    mapping: core.Mapping
    definitions: dict
    instance_ids: dict[str, int]


class Results:
    def __init__(self, upload_id: int) -> None:
        self.upload_id = upload_id
        rows = Folder.objects.filter(upload_id=upload_id).order_by("pk")
        self.folders = {row.pk: _folder(row) for row in rows}
        self.shared: dict[int, core.Transformation | core.Table] = {}
        for row, item in self._definitions(mapping=None):
            self.shared[row.pk] = item
            folder = self.folders[row.folder_id]
            kinds = {"SOURCE": folder.sources, "TARGET": folder.targets}
            kinds.get(row.type, folder.transformations).append(item)
        named = Mapping.objects.filter(upload_id=upload_id).order_by("pk")
        self.mapping_ids: dict[tuple[str, str], int] = {}
        self.mapplets: dict[int, core.Mapping] = {}
        for pk, folder_id, name, is_mapplet in named.values_list(
            "pk", "folder_id", "name", "is_mapplet"
        ):
            if is_mapplet:
                self.mapplets[pk] = core.Mapping(name, is_mapplet=True)
            else:
                self.mapping_ids.setdefault((self.folders[folder_id].name, name), pk)

    def _definitions(self, **filters) -> Iterator[tuple[Transformation, object]]:
        rows = Transformation.objects.filter(upload_id=self.upload_id, **filters).order_by("pk")
        for chunk in _chunks(rows.iterator(chunk_size=2000), 2000):
            ports = defaultdict(list)
            found = Port.objects.filter(transformation_id__in=[r.pk for r in chunk])
            for owner, *values in (
                found.order_by("transformation_id", "position")
                .values_list("transformation_id", *_PORT, "key_type", "nullable")
                .iterator(chunk_size=5000)
            ):
                ports[owner].append(values)
            for row in chunk:
                yield row, _definition(row, ports[row.pk])

    def mappings(self, ids: list[int] | None = None) -> Iterator[LoadedMapping]:
        """كلها أو المطلوب منها. الـ Mapplets أولاً."""
        rows = Mapping.objects.filter(upload_id=self.upload_id).order_by("-is_mapplet", "pk")
        if ids is not None:
            rows = rows.filter(pk__in=ids)
        for chunk in _chunks(rows.iterator(chunk_size=CHUNK), CHUNK):
            ids = [row.pk for row in chunk]
            local, owned = {}, defaultdict(list)
            for row, item in self._definitions(mapping_id__in=ids):
                local[row.pk] = item
                owned[row.mapping_id].append(item)
            instances, links = defaultdict(list), defaultdict(list)
            for row in Instance.objects.filter(mapping_id__in=ids).order_by("pk"):
                instances[row.mapping_id].append(row)
            for mapping_id, *ends in (
                Connector.objects.filter(mapping_id__in=ids)
                .values_list("mapping_id", "from_instance", "from_field", "to_instance", "to_field")
                .iterator(chunk_size=5000)
            ):
                links[mapping_id].append(core.Connector(*ends))
            for row in chunk:
                yield self._mapping(row, owned[row.pk], instances[row.pk], links[row.pk], local)

    def _mapping(self, row, transformations, instances, links, local) -> LoadedMapping:
        definitions = {}
        for item in instances:
            definition = (
                self.mapplets[item.mapplet_id]
                if item.mapplet_id
                else local.get(item.transformation_id) or self.shared.get(item.transformation_id)
            )
            if definition is not None:
                definitions[item.name] = definition
        mapping = core.Mapping(
            row.name,
            row.is_mapplet,
            row.description,
            row.is_valid,
            transformations=transformations,
            instances=[
                core.Instance(
                    i.name,
                    i.type,
                    i.transformation_name,
                    i.transformation_type,
                    description=i.description,
                    attributes=i.attributes,
                )
                for i in instances
            ],
            connectors=links,
            variables=[
                core.MappingVariable(
                    v["name"], v["datatype"], v["default"], v["is_param"], v["description"]
                )
                for v in row.variables
            ],
        )
        return LoadedMapping(
            row.pk,
            self.folders[row.folder_id].name,
            mapping,
            definitions,
            {i.name: i.pk for i in instances},
        )


def _folder(row: Folder) -> core.Folder:
    return core.Folder(
        row.name,
        row.repository,
        workflows=[core.Workflow(w["name"], w["description"]) for w in row.workflows],
        sessions=[
            core.Session(s["name"], s["mapping"], s["workflow"], s["sql_overrides"])
            for s in row.sessions
        ],
        shortcuts=[
            core.Shortcut(s["name"], s["type"], s["ref"], s["folder"]) for s in row.shortcuts
        ],
    )


def _definition(row: Transformation, ports: list) -> core.Transformation | core.Table:
    if row.type in ("SOURCE", "TARGET"):
        return core.Table(
            row.name,
            row.database_name,
            owner=row.owner,
            description=row.description,
            fields=[core.TableField(v[0], *v[2:5], *v[11:], v[10]) for v in ports],
            attributes=row.attributes,
        )
    return core.Transformation(
        row.name,
        row.type,
        row.description,
        row.reusable,
        ports=[core.Port(*values[:11]) for values in ports],
        groups=[core.Group(g["name"], g["type"], g["expression"]) for g in row.groups],
        attributes=row.attributes,
    )


def _chunks(items, size: int) -> Iterator[list]:
    chunk = []
    for item in items:
        chunk.append(item)
        if len(chunk) == size:
            yield chunk
            chunk = []
    if chunk:
        yield chunk
