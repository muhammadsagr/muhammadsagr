"""تمثيل محتوى ملف PowerCenter كما هو، قبل حل المراجع وحساب النسب."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .diagnostics import Diagnostic


@dataclass(slots=True)
class Port:
    name: str
    port_type: str = ""
    datatype: str = ""
    precision: str = ""
    scale: str = ""
    expression: str = ""
    expression_type: str = ""
    default_value: str = ""
    group: str = ""
    ref_field: str = ""
    description: str = ""

    @property
    def roles(self) -> frozenset[str]:
        """أجزاء PORTTYPE، مثل ``LOOKUP/RETURN/OUTPUT``."""
        return frozenset(p.strip().upper() for p in self.port_type.split("/") if p.strip())


@dataclass(slots=True)
class Group:
    name: str
    type: str = ""
    expression: str = ""


Attributes = list[tuple[str, str]]


def find_attribute(attributes: Attributes, name: str) -> str:
    """قيمة TABLEATTRIBUTE دون حساسية لحالة الأحرف، أو نص فارغ."""
    wanted = name.casefold()
    return next((value for key, value in attributes if key.casefold() == wanted), "")


_SQL_ATTRIBUTE = re.compile(
    r"\bsql\b|user defined join|source filter|update override", re.IGNORECASE
)
_NOT_SQL = re.compile(r"sql type|sql mode|is .* sql", re.IGNORECASE)
_SQL_QUERY = frozenset({"sql query", "lookup sql override", "update override"})


def is_sql(name: str) -> bool:
    """هل قيمة الخاصية نص SQL يكتبه المطور؟"""
    return bool(_SQL_ATTRIBUTE.search(name)) and not _NOT_SQL.search(name)


def sql_kind(name: str) -> str:
    """``query`` يحل محل المولّد، و``fragment`` شرط يُضاف إليه، و``command`` غيرهما، أو فارغ."""
    if not is_sql(name):
        return ""
    if name.casefold() in _SQL_QUERY:
        return "query"
    return "command" if "sql" in name.casefold() else "fragment"


@dataclass(slots=True)
class Transformation:
    name: str
    type: str
    description: str = ""
    reusable: bool = False
    ports: list[Port] = field(default_factory=list)
    groups: list[Group] = field(default_factory=list)
    attributes: Attributes = field(default_factory=list)
    field_dependencies: list[tuple[str, str]] = field(default_factory=list)  # (دخل، خرج)


@dataclass(slots=True)
class TableField:
    name: str
    datatype: str = ""
    precision: str = ""
    scale: str = ""
    key_type: str = ""
    nullable: str = ""
    description: str = ""


@dataclass(slots=True)
class Table:
    """تعريف SOURCE أو TARGET."""

    name: str
    database_name: str = ""  # DBDNAME
    database_type: str = ""
    owner: str = ""
    description: str = ""
    fields: list[TableField] = field(default_factory=list)
    attributes: Attributes = field(default_factory=list)


@dataclass(slots=True)
class Instance:
    name: str
    type: str  # SOURCE أو TARGET أو TRANSFORMATION أو MAPPLET
    transformation_name: str = ""
    transformation_type: str = ""
    database_name: str = ""
    description: str = ""
    reusable: bool = False
    attributes: Attributes = field(default_factory=list)


@dataclass(slots=True)
class Connector:
    from_instance: str
    from_field: str
    to_instance: str
    to_field: str


@dataclass(slots=True)
class MappingVariable:
    name: str
    datatype: str = ""
    default_value: str = ""
    is_param: bool = False
    description: str = ""


@dataclass(slots=True)
class Mapping:
    """MAPPING أو MAPPLET؛ البنية الداخلية واحدة."""

    name: str
    is_mapplet: bool = False
    description: str = ""
    is_valid: str = ""
    transformations: list[Transformation] = field(default_factory=list)
    instances: list[Instance] = field(default_factory=list)
    connectors: list[Connector] = field(default_factory=list)
    variables: list[MappingVariable] = field(default_factory=list)


@dataclass(slots=True)
class Shortcut:
    name: str
    object_type: str
    ref_name: str
    folder_name: str = ""
    repository_name: str = ""
    ref_database_name: str = ""


@dataclass(slots=True)
class Session:
    name: str
    mapping_name: str
    workflow_name: str = ""
    # (اسم الـ Instance، اسم الخاصية) لكل خاصية SQL غير فارغة في الـ Session
    sql_overrides: list[tuple[str, str]] = field(default_factory=list)


@dataclass(slots=True)
class Workflow:
    name: str
    description: str = ""


@dataclass(slots=True)
class Folder:
    name: str
    repository: str = ""
    sources: list[Table] = field(default_factory=list)
    targets: list[Table] = field(default_factory=list)
    transformations: list[Transformation] = field(default_factory=list)
    mapplets: list[Mapping] = field(default_factory=list)
    mappings: list[Mapping] = field(default_factory=list)
    shortcuts: list[Shortcut] = field(default_factory=list)
    sessions: list[Session] = field(default_factory=list)
    workflows: list[Workflow] = field(default_factory=list)


@dataclass(slots=True)
class ParsedFile:
    folders: list[Folder] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    xml_counts: Counter[str] = field(default_factory=Counter)  # من تيار XML مباشرة
    model_counts: Counter[str] = field(default_factory=Counter)  # مما دخل النموذج
