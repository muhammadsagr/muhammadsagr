"""محتوى ملفات Excel. القيم مرّت على إخفاء بيانات الاعتماد عند الاستيراد."""

import tempfile
from collections.abc import Iterator

from django.http import FileResponse

from core.export import Sheet, write_workbook

from .impact import attach_mappings
from .models import KIND_LABELS, LineageStatus, Mapping, Port
from .queries import attach_nodes, definitions

CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_CHUNK = 500
_EFFECT = {True: "القيمة", False: "الصفوف"}


def workbook_response(filename: str, sheets: list[Sheet]) -> FileResponse:
    file = tempfile.TemporaryFile()  # noqa: SIM115 يغلقه FileResponse
    write_workbook(file, sheets)
    file.seek(0)
    safe = filename.replace("/", "_").replace("\\", "_")[:150]
    return FileResponse(
        file, as_attachment=True, filename=f"{safe}.xlsx", content_type=CONTENT_TYPE
    )


def mapping_sheets(mapping: Mapping) -> list[Sheet]:
    items = definitions(mapping)
    return [
        Sheet("ملخص", [("البند", 24, False), ("القيمة", 70, True)], _summary(mapping)),
        Sheet(
            "نسب الحقول",
            [
                ("الهدف", 28, True),
                ("الحقل", 28, True),
                ("الحالة", 14, False),
                ("مصادر القيمة", 60, True),
                ("ما يتحكم في الصفوف", 50, True),
                ("السبب", 45, False),
            ],
            _lineage(mapping),
        ),
        Sheet(
            "المنافذ والتعبيرات",
            [
                ("الـ Instance", 28, True),
                ("النوع", 22, True),
                ("المنفذ", 28, True),
                ("نوع المنفذ", 20, True),
                ("نوع البيانات", 18, True),
                ("الدقة", 9, True),
                ("المنازل", 9, True),
                ("التعبير", 70, True),
                ("الوصف", 40, False),
            ],
            _ports(items),
        ),
        Sheet(
            "SQL والخصائص",
            [("الـ Instance", 28, True), ("الخاصية", 32, True), ("القيمة", 90, True)],
            ((i.instance.name, name, value) for i in items for name, value in i.attributes),
        ),
        Sheet(
            "الموصلات",
            [
                ("من Instance", 28, True),
                ("من منفذ", 28, True),
                ("إلى Instance", 28, True),
                ("إلى منفذ", 28, True),
            ],
            mapping.connectors.order_by("pk")
            .values_list("from_instance", "from_field", "to_instance", "to_field")
            .iterator(),
        ),
        Sheet(
            "التحذيرات",
            [
                ("المستوى", 12, False),
                ("الوصف", 50, False),
                ("الموضع", 50, True),
                ("التفصيل", 50, True),
            ],
            (
                ("تحذير" if d.level == "warning" else "معلومة", d.message, d.location, d.detail)
                for d in mapping.diagnostics.all()
            ),
        ),
    ]


def list_sheet(mappings) -> Sheet:
    return Sheet(
        "الـ Mappings",
        [
            ("المجلد", 24, True),
            ("الاسم", 40, True),
            ("النوع", 12, True),
            ("الوصف", 50, False),
            ("عدد الـ Instances", 14, False),
            ("عدد الموصلات", 14, False),
            ("حقول كاملة", 12, False),
            ("حقول تقديرية", 12, False),
            ("حقول ناقصة", 12, False),
            ("حقول غير موصولة", 14, False),
        ],
        (
            (
                m.folder.name,
                m.name,
                "Mapplet" if m.is_mapplet else "Mapping",
                m.description,
                m.instance_count,
                m.connector_count,
                m.fields_complete,
                m.fields_approximate,
                m.fields_partial,
                m.fields_unconnected,
            )
            for m in mappings.iterator(chunk_size=_CHUNK)
        ),
    )


def _summary(mapping: Mapping) -> Iterator[tuple]:
    upload = mapping.upload
    yield "الاسم", mapping.name
    yield "النوع", "Mapplet" if mapping.is_mapplet else "Mapping"
    yield "المجلد", mapping.folder.name
    yield "الوصف", mapping.description
    yield "الملف", upload.original_name
    yield "البيئة", upload.get_environment_display()
    yield "الإصدار", upload.version
    yield "البصمة SHA-256", upload.sha256
    yield "وقت التحليل", f"{upload.analyzed_at:%Y-%m-%d %H:%M} UTC"
    yield "حقول كاملة النسب", mapping.fields_complete
    yield "حقول تقديرية", mapping.fields_approximate
    yield "حقول ناقصة", mapping.fields_partial
    yield "حقول غير موصولة", mapping.fields_unconnected
    for variable in mapping.variables:
        yield f"متغير {variable['name']}", variable["default"]


def _lineage(mapping: Mapping) -> Iterator[tuple]:
    fields = list(mapping.field_lineages.order_by("pk"))
    for start in range(0, len(fields), _CHUNK):
        for item in attach_nodes(fields[start : start + _CHUNK]):
            yield (
                item.target.place,
                item.target.port,
                item.get_status_display(),
                "\n".join(f"{n.label} [{n.kind}]" for n in item.origin_nodes),
                "\n".join(f"{n.label} [{n.kind}]" for n in item.control_nodes),
                "\n".join(item.reason_messages),
            )


def _ports(items) -> Iterator[tuple]:
    for item in items:
        instance = item.instance
        if instance.transformation_id is None:
            continue
        rows = Port.objects.filter(transformation_id=instance.transformation_id)
        for port in rows.order_by("position"):
            yield (
                instance.name,
                instance.transformation_type or instance.type,
                port.name,
                port.port_type,
                port.datatype,
                port.precision,
                port.scale,
                port.expression,
                port.description,
            )


def impact_sheets(choice, result, mentions) -> list[Sheet]:
    """``choice`` هو اختيار المستخدم: الملف والجدول والحقل والاتجاه."""
    upload = choice.upload
    summary = [
        ("الاختيار", choice.subject),
        ("الاتجاه", "ما يتأثر به" if choice.downstream else "ما يعتمد عليه"),
        ("الملف", upload.original_name),
        ("البيئة", upload.get_environment_display()),
        ("الإصدار", upload.version),
        ("البصمة SHA-256", upload.sha256),
        ("عدد الحقول", len(result.reached)),
        ("عدد الـ Mappings", len(result.mappings)),
        ("النتيجة", "مقطوعة: تجاوزت الحد" if result.truncated else "كاملة ضمن حدود التحليل"),
    ]
    return [
        Sheet("ملخص", [("البند", 24, False), ("القيمة", 70, True)], summary),
        Sheet(
            "الأثر",
            [
                ("الجدول", 30, True),
                ("الحقل", 30, True),
                ("النوع", 14, False),
                ("عدد الخطوات", 12, False),
                ("الأثر", 12, False),
                ("المجلد", 24, True),
                ("الـ Mapping", 40, True),
                ("حقل الهدف في الـ Mapping", 40, True),
                ("أثره في هذا الـ Mapping", 16, False),
                ("حالة النسب", 14, False),
            ],
            _impact_rows(result),
        ),
        Sheet(
            "SQL يذكر الجدول",
            [("العنصر", 30, True), ("النوع", 24, True), ("الخصائص", 50, True)]
            + [("يذكر الحقل", 12, False)],
            ((o.name, o.type, "\n".join(names), "نعم" if c else "") for o, names, c in mentions),
        ),
    ]


def _impact_rows(result) -> Iterator[tuple]:
    for start in range(0, len(result.reached), _CHUNK):
        for row in attach_mappings(result.reached[start : start + _CHUNK]):
            item = row["item"]
            for route in row["routes"]:
                yield (
                    item.field.table,
                    item.field.column,
                    KIND_LABELS.get(item.field.kind, "حقل"),
                    item.distance,
                    _EFFECT[item.in_value],
                    route["mapping"].folder.name,
                    route["mapping"].name,
                    str(route["target"]),
                    _EFFECT[route["in_value"]],
                    LineageStatus(route["status"]).label,
                )
