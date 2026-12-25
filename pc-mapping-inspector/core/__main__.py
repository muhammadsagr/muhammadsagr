"""فحص ملف من سطر الأوامر.

    python -m core export.xml              ملخص وتحذيرات ونسب حقول الهدف
    python -m core export.xml --structure  بنية الملف فقط، دون أسماء أو قيم عمل

الخيار الثاني لمشاركة شكل ملف حقيقي عند الحاجة إلى التحقق من بنية غير معروفة.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter

from lxml import etree

from .lineage import LineageAnalyzer, Origin
from .parser import PowerCenterParseError, parse_file

# سمات قيمها تعداد ثابت من PowerCenter نفسه، لا بيانات المستخدم.
_ENUM_ATTRIBUTES = {
    "TRANSFORMATION": ("TYPE",),
    "TRANSFORMFIELD": ("PORTTYPE", "EXPRESSIONTYPE"),
    "INSTANCE": ("TYPE", "TRANSFORMATION_TYPE"),
    "SHORTCUT": ("OBJECTTYPE", "OBJECTSUBTYPE", "REFERENCETYPE"),
}


def main() -> int:
    arguments = argparse.ArgumentParser(prog="python -m core")
    arguments.add_argument("file")
    arguments.add_argument("--structure", action="store_true")
    options = arguments.parse_args()
    try:
        parsed = parse_file(options.file)  # يطبق فحوص الأمان في الحالتين
        if options.structure:
            _print_structure(options.file)
        else:
            _print_summary(parsed)
    except (PowerCenterParseError, OSError) as exc:
        print(f"خطأ: {exc}", file=sys.stderr)
        return 1
    return 0


def _print_summary(parsed) -> None:
    print("== العناصر")
    for tag, count in sorted(parsed.model_counts.items()):
        print(f"{tag}: {count}")
    diagnostics = list(parsed.diagnostics)
    print("== النسب")
    for lineage in LineageAnalyzer(parsed):
        diagnostics += lineage.diagnostics
        print(f"[{lineage.folder}] {lineage.mapping}")
        for item in lineage.fields:
            print(f"  {item.target}  <{item.status}>")
            for origin in item.origins:
                print(f"      <- {_describe(origin)}")
            for origin in item.controls:
                print(f"      ~~ {_describe(origin)}")
    print("== التشخيصات")
    for d in diagnostics:
        where = "/".join(x for x in (d.folder, d.owner, d.instance, d.field) if x)
        print(f"{d.level} {d.code} x{d.count} [{where}] {d.message}: {d.detail}")


def _describe(origin: Origin) -> str:
    name = f"{origin.table}.{origin.column}" if origin.table else str(origin.node)
    return f"{origin.kind}: {name}"


def _print_structure(path: str) -> None:
    elements: Counter[str] = Counter()
    attributes: dict[str, set[str]] = {}
    values: Counter[str] = Counter()
    stack: list[str] = []
    for event, elem in etree.iterparse(
        path, events=("start", "end"), load_dtd=False, no_network=True, resolve_entities=False
    ):
        if event == "end":
            stack.pop()
            elem.clear()
            continue
        stack.append(elem.tag)
        location = "/".join(stack)
        elements[location] += 1
        attributes.setdefault(location, set()).update(elem.attrib)
        for name in _ENUM_ATTRIBUTES.get(elem.tag, ()):
            if name in elem.attrib:
                values[f"{elem.tag}@{name}={elem.get(name)}"] += 1
    for location, count in sorted(elements.items()):
        print(f"{location} x{count}: {' '.join(sorted(attributes[location]))}")
    for value, count in sorted(values.items()):
        print(f"{value} x{count}")


if __name__ == "__main__":
    raise SystemExit(main())
