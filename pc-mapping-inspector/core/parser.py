"""قراءة آمنة ومتدفقة لملفات XML المصدّرة من PowerCenter.

الأمان: لا يُحمَّل DTD ولا تُستخدم الشبكة، وأي ملف يعرّف كيانات يُرفض. الرفض الصريح
ضروري لأن libxml2 يفك الكيانات داخل السمات حتى مع ``resolve_entities=False``.

الذاكرة: يُحوَّل كل ابن مباشر لـ FOLDER إلى النموذج ثم تُحرَّر شجرته.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from os import PathLike
from sys import intern
from typing import BinaryIO

from lxml import etree

from .diagnostics import Code, Diagnostic, Level
from .model import (
    Attributes,
    Connector,
    Folder,
    Group,
    Instance,
    Mapping,
    MappingVariable,
    ParsedFile,
    Port,
    Session,
    Shortcut,
    Table,
    TableField,
    Transformation,
    Workflow,
)


class PowerCenterParseError(Exception):
    """أصل أخطاء القراءة. الرسالة صالحة للعرض ولا تحوي محتوى الملف."""


class MalformedXMLError(PowerCenterParseError):
    pass


class UnsafeXMLError(PowerCenterParseError):
    pass


class NotPowerCenterError(PowerCenterParseError):
    pass


# عناصر معروفة لا تدخل النموذج في هذه المرحلة؛ تُسجَّل بمستوى info ولا تُهمل بصمت.
NOT_ANALYZED = frozenset(
    {
        "CONFIG",
        "ERPINFO",
        "FLATFILE",
        "INITPROP",
        "METADATAEXTENSION",
        "SCHEDULER",
        "TARGETINDEX",
        "TARGETLOADORDER",
        "TASK",
        "USERDEFINEDFUNCTION",
    }
)

# عناصر يجب أن يتطابق عددها في XML مع عددها في النموذج.
COUNTED = (
    "FOLDER SOURCE SOURCEFIELD TARGET TARGETFIELD TRANSFORMATION TRANSFORMFIELD "
    "MAPPLET MAPPING INSTANCE CONNECTOR MAPPINGVARIABLE SHORTCUT SESSION WORKFLOW"
).split()


def parse_file(source: str | PathLike[str] | BinaryIO) -> ParsedFile:
    """يقرأ الملف كاملاً أو يرفع :class:`PowerCenterParseError`، دون نتيجة جزئية."""
    return _Parser().parse(source)


def check_header(source: BinaryIO) -> None:
    """يفحص أول الملف فقط: XML من PowerCenter وبلا كيانات. يرفع الأخطاء نفسها."""
    try:
        _, root = next(
            etree.iterparse(
                source, events=("start",), load_dtd=False, no_network=True, resolve_entities=False
            )
        )
    except (etree.XMLSyntaxError, StopIteration) as exc:
        raise MalformedXMLError("الملف ليس XML سليماً") from exc
    _Parser._check_document(root)


class _Parser:
    def __init__(self) -> None:
        self.result = ParsedFile()
        self.folder = Folder(name="")
        self.owner = ""
        self.repository = ""
        self.skipped: Counter[tuple[Code, str, str, str]] = Counter()

    # ---------------------------------------------------------------- التيار
    def parse(self, source: str | PathLike[str] | BinaryIO) -> ParsedFile:
        depth = 0
        path: list[str] = []
        xml_counts = self.result.xml_counts
        try:
            for event, elem in etree.iterparse(
                source if hasattr(source, "read") else str(source),
                events=("start", "end"),
                load_dtd=False,
                no_network=True,
                resolve_entities=False,
                dtd_validation=False,
                attribute_defaults=False,
                huge_tree=False,
            ):
                if event == "start":
                    if depth == 0:
                        self._check_document(elem)
                    depth += 1
                    path.append(elem.tag)
                    xml_counts[elem.tag] += 1
                    if depth == 2 and elem.tag == "REPOSITORY":
                        self.repository = elem.get("NAME", "")
                    elif path == ["POWERMART", "REPOSITORY", "FOLDER"]:
                        self._start_folder(elem)
                    continue

                if depth == 4 and path[1:3] == ["REPOSITORY", "FOLDER"]:
                    self._folder_child(elem)
                elif (depth == 3 and path[1] == "REPOSITORY" and elem.tag != "FOLDER") or (
                    depth == 2 and elem.tag != "REPOSITORY"
                ):
                    self.owner = ""
                    self._skip(elem)
                path.pop()
                depth -= 1
                if 1 <= depth <= 3:
                    self._release(elem)
        except etree.XMLSyntaxError as exc:
            raise MalformedXMLError(f"ملف XML غير سليم قرب السطر {exc.lineno or 0}") from exc
        self._finish()
        return self.result

    @staticmethod
    def _check_document(root: etree._Element) -> None:
        dtd = root.getroottree().docinfo.internalDTD
        if dtd is not None and next(iter(dtd.iterentities()), None) is not None:
            raise UnsafeXMLError("الملف يعرّف كيانات XML، وهذا غير مسموح")
        if root.tag != "POWERMART":
            raise NotPowerCenterError("الملف ليس تصديراً من PowerCenter: الجذر ليس POWERMART")

    @staticmethod
    def _release(elem: etree._Element) -> None:
        elem.clear()
        parent = elem.getparent()
        while parent is not None and elem.getprevious() is not None:
            del parent[0]

    def _finish(self) -> None:
        result = self.result
        for (code, folder, owner, detail), count in self.skipped.items():
            level = Level.INFO if code is Code.ELEMENT_NOT_ANALYZED else Level.WARNING
            result.diagnostics.append(
                Diagnostic(code, level, folder=folder, owner=owner, detail=detail, count=count)
            )
        for tag in COUNTED:
            expected, actual = result.xml_counts[tag], result.model_counts[tag]
            if expected != actual:
                self._warn(Code.COUNT_MISMATCH, owner="", detail=f"{tag}: XML={expected}, {actual}")

    # ------------------------------------------------------------- أدوات مساعدة
    def _warn(self, code: Code, *, owner: str | None = None, **kwargs: str) -> None:
        self.result.diagnostics.append(
            Diagnostic(
                code,
                folder=self.folder.name,
                owner=self.owner if owner is None else owner,
                **kwargs,
            )
        )

    def _skip(self, elem: etree._Element) -> None:
        """يسجل عنصراً لم يُحلَّل، مجمَّعاً حسب المالك والنوع."""
        parent = elem.getparent()
        detail = f"{parent.tag if parent is not None else ''}/{elem.tag}"
        if elem.tag in NOT_ANALYZED:
            self.skipped[Code.ELEMENT_NOT_ANALYZED, "", "", detail] += 1
        else:
            self.skipped[Code.UNKNOWN_ELEMENT, self.folder.name, self.owner, detail] += 1

    def _required(self, elem: etree._Element, attribute: str) -> str:
        value = elem.get(attribute, "")
        if not value:
            self._warn(Code.MISSING_ATTRIBUTE, detail=f"{elem.tag}@{attribute}")
        return intern(value)

    def _dispatch(
        self, elem: etree._Element, handlers: dict[str, Callable[[etree._Element], None]]
    ) -> None:
        for child in elem:
            if not isinstance(child.tag, str):  # تعليق أو تعليمة معالجة
                continue
            handler = handlers.get(child.tag)
            if handler is None:
                self._skip(child)
            else:
                handler(child)

    def _check_duplicates(self, kind: str, names: list[str]) -> None:
        for name, count in Counter(n for n in names if n).items():
            if count > 1:
                self._warn(Code.DUPLICATE_NAME, detail=f"{kind} {name}")

    # ----------------------------------------------------------- محتوى FOLDER
    def _start_folder(self, elem: etree._Element) -> None:
        self.owner = ""
        self.folder = Folder(name=elem.get("NAME", ""), repository=self.repository)
        self._required(elem, "NAME")
        self.result.folders.append(self.folder)
        self.result.model_counts["FOLDER"] += 1

    def _folder_child(self, elem: etree._Element) -> None:
        folder = self.folder
        self.owner = elem.get("NAME", "")
        match elem.tag:
            case "SOURCE":
                folder.sources.append(self._table(elem, "SOURCEFIELD"))
            case "TARGET":
                folder.targets.append(self._table(elem, "TARGETFIELD"))
            case "TRANSFORMATION":
                folder.transformations.append(self._transformation(elem))
            case "MAPPLET":
                folder.mapplets.append(self._mapping(elem, is_mapplet=True))
            case "MAPPING":
                folder.mappings.append(self._mapping(elem, is_mapplet=False))
            case "SHORTCUT":
                folder.shortcuts.append(self._shortcut(elem))
            case "SESSION":
                self._session(elem, workflow="")
            case "WORKFLOW":
                self._workflow(elem)
            case "WORKLET":
                self.skipped[Code.ELEMENT_NOT_ANALYZED, "", "", "FOLDER/WORKLET"] += 1
                for child in elem.iter("SESSION"):
                    self._session(child, workflow=elem.get("NAME", ""))
            case _:
                self._skip(elem)

    def _table(self, elem: etree._Element, field_tag: str) -> Table:
        counts = self.result.model_counts
        counts[elem.tag] += 1
        table = Table(
            name=self._required(elem, "NAME"),
            database_name=intern(elem.get("DBDNAME", "")),
            database_type=intern(elem.get("DATABASETYPE", "")),
            owner=intern(elem.get("OWNERNAME", "")),
            description=elem.get("DESCRIPTION", ""),
        )

        def on_field(child: etree._Element) -> None:
            counts[field_tag] += 1
            table.fields.append(
                TableField(
                    name=self._required(child, "NAME"),
                    datatype=intern(child.get("DATATYPE", "")),
                    precision=intern(child.get("PRECISION", "")),
                    scale=intern(child.get("SCALE", "")),
                    key_type=intern(child.get("KEYTYPE", "")),
                    nullable=intern(child.get("NULLABLE", "")),
                    description=child.get("DESCRIPTION", ""),
                )
            )

        self._dispatch(
            elem, {field_tag: on_field, "TABLEATTRIBUTE": self._attribute_into(table.attributes)}
        )
        return table

    @staticmethod
    def _attribute_into(target: Attributes) -> Callable[[etree._Element], None]:
        def handler(child: etree._Element) -> None:
            target.append((intern(child.get("NAME", "")), child.get("VALUE", "")))

        return handler

    def _transformation(self, elem: etree._Element) -> Transformation:
        counts = self.result.model_counts
        counts["TRANSFORMATION"] += 1
        result = Transformation(
            name=self._required(elem, "NAME"),
            type=self._required(elem, "TYPE"),
            description=elem.get("DESCRIPTION", ""),
            reusable=elem.get("REUSABLE", "").upper() == "YES",
        )

        def on_port(child: etree._Element) -> None:
            counts["TRANSFORMFIELD"] += 1
            result.ports.append(
                Port(
                    name=self._required(child, "NAME"),
                    port_type=self._required(child, "PORTTYPE"),
                    datatype=intern(child.get("DATATYPE", "")),
                    precision=intern(child.get("PRECISION", "")),
                    scale=intern(child.get("SCALE", "")),
                    expression=child.get("EXPRESSION", ""),
                    expression_type=intern(child.get("EXPRESSIONTYPE", "")),
                    default_value=child.get("DEFAULTVALUE", ""),
                    group=intern(child.get("GROUP", "")),
                    ref_field=intern(child.get("REF_FIELD", "")),
                    description=child.get("DESCRIPTION", ""),
                )
            )

        def on_group(child: etree._Element) -> None:
            result.groups.append(
                Group(
                    name=self._required(child, "NAME"),
                    type=child.get("TYPE", ""),
                    expression=child.get("EXPRESSION", ""),
                )
            )

        def on_dependency(child: etree._Element) -> None:
            result.field_dependencies.append(
                (self._required(child, "INPUTFIELD"), self._required(child, "OUTPUTFIELD"))
            )

        self._dispatch(
            elem,
            {
                "TRANSFORMFIELD": on_port,
                "GROUP": on_group,
                "FIELDDEPENDENCY": on_dependency,
                "TABLEATTRIBUTE": self._attribute_into(result.attributes),
            },
        )
        self._check_duplicates(f"{result.name} port", [p.name for p in result.ports])
        return result

    def _mapping(self, elem: etree._Element, *, is_mapplet: bool) -> Mapping:
        counts = self.result.model_counts
        counts[elem.tag] += 1
        result = Mapping(
            name=self._required(elem, "NAME"),
            is_mapplet=is_mapplet,
            description=elem.get("DESCRIPTION", ""),
            is_valid=elem.get("ISVALID", ""),
        )

        def on_connector(child: etree._Element) -> None:
            counts["CONNECTOR"] += 1
            result.connectors.append(
                Connector(
                    from_instance=self._required(child, "FROMINSTANCE"),
                    from_field=self._required(child, "FROMFIELD"),
                    to_instance=self._required(child, "TOINSTANCE"),
                    to_field=self._required(child, "TOFIELD"),
                )
            )

        def on_variable(child: etree._Element) -> None:
            counts["MAPPINGVARIABLE"] += 1
            result.variables.append(
                MappingVariable(
                    name=self._required(child, "NAME"),
                    datatype=child.get("DATATYPE", ""),
                    default_value=child.get("DEFAULTVALUE", ""),
                    is_param=child.get("ISPARAM", "").upper() == "YES",
                    description=child.get("DESCRIPTION", ""),
                )
            )

        self._dispatch(
            elem,
            {
                "TRANSFORMATION": lambda c: result.transformations.append(self._transformation(c)),
                "INSTANCE": lambda c: result.instances.append(self._instance(c)),
                "CONNECTOR": on_connector,
                "MAPPINGVARIABLE": on_variable,
            },
        )
        self._check_duplicates("INSTANCE", [i.name for i in result.instances])
        self._check_duplicates("TRANSFORMATION", [t.name for t in result.transformations])
        return result

    def _instance(self, elem: etree._Element) -> Instance:
        self.result.model_counts["INSTANCE"] += 1
        result = Instance(
            name=self._required(elem, "NAME"),
            type=intern(elem.get("TYPE", "").upper()),
            transformation_name=self._required(elem, "TRANSFORMATION_NAME"),
            transformation_type=intern(elem.get("TRANSFORMATION_TYPE", "")),
            database_name=intern(elem.get("DBDNAME", "")),
            description=elem.get("DESCRIPTION", ""),
            reusable=elem.get("REUSABLE", "").upper() == "YES",
        )
        self._dispatch(
            elem,
            {
                "TABLEATTRIBUTE": self._attribute_into(result.attributes),
                # مصادر الـ Source Qualifier؛ تظهر العلاقة نفسها في الموصلات.
                "ASSOCIATED_SOURCE_INSTANCE": lambda c: None,
            },
        )
        return result

    def _shortcut(self, elem: etree._Element) -> Shortcut:
        self.result.model_counts["SHORTCUT"] += 1
        return Shortcut(
            name=self._required(elem, "NAME"),
            object_type=elem.get("OBJECTTYPE", "").upper(),
            ref_name=self._required(elem, "REFOBJECTNAME"),
            folder_name=elem.get("FOLDERNAME", ""),
            repository_name=elem.get("REPOSITORYNAME", ""),
            ref_database_name=elem.get("REFERENCEDDBD", ""),
        )

    def _session(self, elem: etree._Element, workflow: str) -> None:
        self.result.model_counts["SESSION"] += 1
        session = Session(
            name=self._required(elem, "NAME"),
            mapping_name=self._required(elem, "MAPPINGNAME"),
            workflow_name=workflow,
        )
        for transformation in elem.iter("SESSTRANSFORMATIONINST"):
            for attribute in transformation.iter("ATTRIBUTE"):
                name = attribute.get("NAME", "")
                if is_sql_query_attribute(name) and attribute.get("VALUE", "").strip():
                    instance = transformation.get("SINSTANCENAME", "")
                    session.sql_overrides.append((instance, name))
                    self._warn(
                        Code.SESSION_SQL_OVERRIDE,
                        owner=session.mapping_name,
                        instance=instance,
                        detail=f"{session.name}: {name}",
                    )
        self.folder.sessions.append(session)

    def _workflow(self, elem: etree._Element) -> None:
        self.result.model_counts["WORKFLOW"] += 1
        name = self._required(elem, "NAME")
        self.folder.workflows.append(Workflow(name, elem.get("DESCRIPTION", "")))
        for child in elem.iter("SESSION"):
            self._session(child, workflow=name)
        # بقية محتوى الـ Workflow (روابط ومهام وجدولة) لا يؤثر في نسب الحقول.
        others = sum(1 for c in elem if isinstance(c.tag, str) and c.tag != "SESSION")
        if others:
            self.skipped[Code.ELEMENT_NOT_ANALYZED, "", "", "WORKFLOW/*"] += others


def is_sql_query_attribute(name: str) -> bool:
    """خصائص تستبدل الاستعلام كاملاً، فتغيّر مصدر أعمدة المنافذ."""
    return name.casefold() in {"sql query", "lookup sql override"}
