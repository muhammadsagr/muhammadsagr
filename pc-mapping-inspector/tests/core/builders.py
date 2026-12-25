"""بناء ملفات PowerCenter اصطناعية صغيرة، يوضح كل اختبار فيها ما يخصه فقط."""

from __future__ import annotations

import io
from xml.sax.saxutils import quoteattr

from core.lineage import LineageAnalyzer, MappingLineage
from core.model import ParsedFile
from core.parser import parse_file


def tag(name: str, *children: str, **attributes: str) -> str:
    text = "".join(f" {key}={quoteattr(value)}" for key, value in attributes.items())
    return f"<{name}{text}>{''.join(children)}</{name}>"


def port(name: str, roles: str, expression: str = "", **extra: str) -> str:
    return tag("TRANSFORMFIELD", NAME=name, PORTTYPE=roles, EXPRESSION=expression, **extra)


def attribute(name: str, value: str) -> str:
    return tag("TABLEATTRIBUTE", NAME=name, VALUE=value)


def transformation(name: str, type_: str, *children: str, **extra: str) -> str:
    return tag("TRANSFORMATION", *children, NAME=name, TYPE=type_, **extra)


def instance(name: str, type_: str = "TRANSFORMATION", ref: str = "", **extra: str) -> str:
    return tag("INSTANCE", NAME=name, TYPE=type_, TRANSFORMATION_NAME=ref or name, **extra)


def connect(*links: str) -> str:
    """``"A.x > B.y"`` لكل موصل."""
    result = []
    for link in links:
        source, target = (end.strip().split(".") for end in link.split(">"))
        result.append(
            tag(
                "CONNECTOR",
                FROMINSTANCE=source[0],
                FROMFIELD=source[1],
                TOINSTANCE=target[0],
                TOFIELD=target[1],
            )
        )
    return "".join(result)


def table(kind: str, name: str, *fields: str, **extra: str) -> str:
    return tag(kind, *(tag(f"{kind}FIELD", NAME=f) for f in fields), NAME=name, **extra)


def document(*folder_children: str, before: str = "") -> bytes:
    folder = tag("FOLDER", *folder_children, NAME="F")
    body = tag("POWERMART", tag("REPOSITORY", before, folder, NAME="R"))
    return body.encode()


def parse(*folder_children: str, before: str = "") -> ParsedFile:
    return parse_file(io.BytesIO(document(*folder_children, before=before)))


SOURCE = table("SOURCE", "S", "A", "B", "C")
TARGET = table("TARGET", "T", "X", "Y", "Z")


def lineage(*mapping_children: str, folder: str = "") -> MappingLineage:
    """Mapping فيه المصدر S(A,B,C) والهدف T(X,Y,Z)، إضافة إلى المحتوى المعطى."""
    mapping = tag(
        "MAPPING", instance("S", "SOURCE"), instance("T", "TARGET"), *mapping_children, NAME="m"
    )
    (result,) = LineageAnalyzer(parse(SOURCE, TARGET, folder, mapping))
    return result


def field(result: MappingLineage, name: str):
    return next(f for f in result.fields if f.target.port == name)


def names(origins) -> set[str]:
    """``source:S.A`` للجداول، و``kind:node`` لغيرها."""
    return {f"{o.kind}:{o.table}.{o.column}" if o.table else f"{o.kind}:{o.node}" for o in origins}


def codes(result) -> set[str]:
    return {str(d.code) for d in result.diagnostics}
