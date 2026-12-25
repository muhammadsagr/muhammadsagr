"""نتائج التحليل. تُكتب دفعة واحدة من importer ولا تُعدَّل بعدها.

كل صف يحمل ``upload`` مباشرةً للتصفية والحذف السريع. في الجداول الكبيرة تُحذف قيود
قاعدة البيانات عن المفاتيح المكررة (``db_constraint=False``): كاتبها واحد، وتُكتب
وتُحذف كاملةً في معاملة واحدة، وفحصها لملايين الصفوف مكلف.
"""

from django.contrib.postgres.fields import ArrayField
from django.db import models


def _link(model: str, **options):
    options.setdefault("related_name", "+")
    return models.ForeignKey(model, on_delete=models.CASCADE, **options)


def _loose(model: str, **options):
    return _link(model, db_constraint=False, **options)


class Folder(models.Model):
    upload = _link("uploads.Upload", related_name="folders")
    name = models.TextField()
    repository = models.TextField()
    shortcuts = models.JSONField(default=list)
    sessions = models.JSONField(default=list)
    workflows = models.JSONField(default=list)

    def __str__(self):
        return self.name


class Mapping(models.Model):
    """Mapping أو Mapplet."""

    upload = _link("uploads.Upload", related_name="mappings")
    folder = _link("Folder", related_name="mappings")
    name = models.TextField()
    is_mapplet = models.BooleanField()
    description = models.TextField()
    is_valid = models.TextField()
    variables = models.JSONField(default=list)
    # ملخصات للقوائم، كي لا تُحسب عند كل عرض
    instance_count = models.IntegerField()
    connector_count = models.IntegerField()
    fields_complete = models.IntegerField()
    fields_approximate = models.IntegerField()
    fields_partial = models.IntegerField()
    fields_unconnected = models.IntegerField()

    class Meta:
        indexes = [models.Index(fields=["upload", "is_mapplet", "name"])]

    def __str__(self):
        return self.name


class Transformation(models.Model):
    """تعريف تحويل أو مصدر أو هدف. المصادر والأهداف نوعها SOURCE وTARGET."""

    upload = _link("uploads.Upload", related_name="transformations")
    folder = _link("Folder", related_name="transformations")
    mapping = _link("Mapping", null=True, related_name="transformations")  # فارغ لما في المجلد
    name = models.TextField()
    type = models.TextField()
    description = models.TextField()
    reusable = models.BooleanField()
    database_name = models.TextField()
    owner = models.TextField()
    attributes = models.JSONField(default=list)  # [[الاسم، القيمة]] بترتيب الملف
    groups = models.JSONField(default=list)

    class Meta:
        indexes = [
            models.Index(fields=["upload", "name"]),
            models.Index(fields=["upload", "type"]),
        ]

    def __str__(self):
        return self.name


class Port(models.Model):
    """منفذ تحويل، أو حقل مصدر أو هدف."""

    upload = _loose("uploads.Upload")
    transformation = _link("Transformation", related_name="ports")
    position = models.IntegerField()
    name = models.TextField()
    port_type = models.TextField()
    datatype = models.TextField()
    precision = models.TextField()
    scale = models.TextField()
    expression = models.TextField()
    expression_type = models.TextField()
    default_value = models.TextField()
    group = models.TextField()
    ref_field = models.TextField()
    key_type = models.TextField()
    nullable = models.TextField()
    description = models.TextField()

    class Meta:
        indexes = [models.Index(fields=["upload", "name"])]

    def __str__(self):
        return self.name


class Instance(models.Model):
    """استخدام تعريف داخل Mapping. التعريفان فارغان إذا لم يوجد التعريف في الملف."""

    upload = _loose("uploads.Upload")
    mapping = _link("Mapping", related_name="instances")
    name = models.TextField()
    type = models.TextField()
    transformation_name = models.TextField()
    transformation_type = models.TextField()
    transformation = _link("Transformation", null=True, related_name="instances")
    mapplet = _link("Mapping", null=True, related_name="used_in")
    description = models.TextField()
    attributes = models.JSONField(default=list)

    class Meta:
        indexes = [models.Index(fields=["upload"])]

    def __str__(self):
        return self.name


class Connector(models.Model):
    upload = _loose("uploads.Upload")
    mapping = _link("Mapping", related_name="connectors")
    from_instance = models.TextField()
    from_field = models.TextField()
    to_instance = models.TextField()
    to_field = models.TextField()


KIND_LABELS = {
    "port": "منفذ",
    "target": "حقل هدف",
    "condition": "شرط",
    "opaque": "منطق غير ظاهر",
    "source": "حقل مصدر",
    "lookup": "عمود Lookup",
    "constant": "ثابت",
    "parameter": "معامل",
    "system": "قيمة نظام",
    "sequence": "Sequence",
    "generated": "قيمة مولّدة",
    "state": "متغير متراكم",
    "procedure": "إجراء خارجي",
    "sql": "من SQL مخصص",
    "unconnected": "منفذ غير موصول",
    "unresolved": "غير محلول",
}


class LineageNode(models.Model):
    """عقدة في رسم النسب؛ أنواعها في ``core.lineage.Kind``."""

    upload = _loose("uploads.Upload")
    mapping = _link("Mapping", related_name="nodes")
    path = models.TextField()  # الـ Instances من الخارج إلى الداخل، مفصولة بـ /
    port = models.TextField()
    kind = models.CharField(max_length=20)
    table = models.TextField()
    column = models.TextField()
    detail = models.TextField()
    approx = models.CharField(max_length=40)  # سبب كونها تقديرية، أو فارغ

    class Meta:
        indexes = [
            models.Index(
                fields=["upload", "table", "column"],
                condition=~models.Q(table=""),
                name="node_table_column",
            ),
        ]

    @property
    def kind_label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind)

    @property
    def label(self) -> str:
        """أوضح اسم للمصدر: الجدول والحقل، أو نص الثابت، أو المنفذ."""
        if self.table:
            return f"{self.table}.{self.column}"
        if self.kind == "constant" and self.detail:
            return self.detail
        return self.port

    @property
    def place(self) -> str:
        return " / ".join(self.path.split("/")) if self.path else ""


class LineageEdge(models.Model):
    upload = _loose("uploads.Upload")
    mapping = _loose("Mapping", related_name="edges")
    source = _loose("LineageNode", related_name="outgoing")
    target = _loose("LineageNode", related_name="incoming")
    kind = models.CharField(max_length=10)  # value أو control
    via = models.CharField(max_length=30)


class LineageStatus(models.TextChoices):
    COMPLETE = "complete", "كامل"
    APPROXIMATE = "approximate", "تقديري"
    PARTIAL = "partial", "ناقص"
    UNCONNECTED = "unconnected", "غير موصول"


class FieldLineage(models.Model):
    """خلاصة نسب حقل هدف واحد."""

    upload = _loose("uploads.Upload")
    mapping = _link("Mapping", related_name="field_lineages")
    node = _loose("LineageNode")
    status = models.CharField(max_length=20, choices=LineageStatus)
    origins = ArrayField(models.BigIntegerField())  # معرّفات LineageNode
    controls = ArrayField(models.BigIntegerField())
    reasons = ArrayField(models.CharField(max_length=40))

    class Meta:
        indexes = [models.Index(fields=["upload", "status"])]

    @property
    def reason_messages(self) -> list[str]:
        from core.diagnostics import MESSAGES

        return [MESSAGES.get(code, code) for code in self.reasons]


class Diagnostic(models.Model):
    upload = _link("uploads.Upload", related_name="diagnostics")
    mapping = _link("Mapping", null=True, related_name="diagnostics")
    code = models.CharField(max_length=40)
    level = models.CharField(max_length=10)
    folder = models.TextField()
    owner = models.TextField()
    instance = models.TextField()
    field = models.TextField()
    detail = models.TextField()
    count = models.IntegerField()

    class Meta:
        ordering = ["-level", "pk"]  # warning قبل info
        indexes = [models.Index(fields=["upload", "code"])]

    @property
    def message(self) -> str:
        from core.diagnostics import MESSAGES

        return MESSAGES.get(self.code, self.code)

    @property
    def location(self) -> str:
        return " / ".join(p for p in (self.folder, self.owner, self.instance, self.field) if p)
