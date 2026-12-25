"""التشخيصات: رموز ثابتة يُبنى عليها، ورسائل عربية للعرض.

لا تُوضع نصوص SQL ولا قيم الاتصال في ``detail``، لأنها قد تحوي بيانات اعتماد.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Level(StrEnum):
    INFO = "info"
    WARNING = "warning"


class Code(StrEnum):
    # البنية
    UNKNOWN_ELEMENT = "unknown_element"
    ELEMENT_NOT_ANALYZED = "element_not_analyzed"
    MISSING_ATTRIBUTE = "missing_attribute"
    DUPLICATE_NAME = "duplicate_name"
    COUNT_MISMATCH = "count_mismatch"
    # المراجع
    DEFINITION_MISSING = "definition_missing"
    SHORTCUT_UNRESOLVED = "shortcut_unresolved"
    MAPPLET_RECURSION = "mapplet_recursion"
    MAPPLET_PORT_NOT_FOUND = "mapplet_port_not_found"
    CONNECTOR_INSTANCE_MISSING = "connector_instance_missing"
    CONNECTOR_PORT_MISSING = "connector_port_missing"
    # التعبيرات
    EXPRESSION_MALFORMED = "expression_malformed"
    EXPRESSION_EMPTY = "expression_empty"
    UNKNOWN_REFERENCE = "unknown_reference"
    UNKNOWN_CALL = "unknown_call"
    PARAMETER_NOT_DECLARED = "parameter_not_declared"
    LOOKUP_NOT_FOUND = "lookup_not_found"
    LOOKUP_NO_RETURN_PORT = "lookup_no_return_port"
    LOOKUP_ARGUMENT_COUNT = "lookup_argument_count"
    # حدود التحليل
    UNKNOWN_TRANSFORMATION_TYPE = "unknown_transformation_type"
    UNKNOWN_PORT_TYPE = "unknown_port_type"
    UNKNOWN_EXPRESSION_TYPE = "unknown_expression_type"
    OPAQUE_TRANSFORMATION = "opaque_transformation"
    EXTERNAL_PROCEDURE = "external_procedure"
    ROUTER_REF_FIELD_MISSING = "router_ref_field_missing"
    SQL_NOT_ANALYZED = "sql_not_analyzed"
    SESSION_SQL_OVERRIDE = "session_sql_override"
    DYNAMIC_LOOKUP = "dynamic_lookup"
    # حقول الهدف
    TARGET_FIELD_UNCONNECTED = "target_field_unconnected"
    TARGET_FIELD_PARTIAL = "target_field_partial"
    TARGET_FIELD_APPROXIMATE = "target_field_approximate"


MESSAGES: dict[Code, str] = {
    Code.UNKNOWN_ELEMENT: "عنصر XML غير معروف لم يُحلَّل",
    Code.ELEMENT_NOT_ANALYZED: "عنصر معروف خارج نطاق التحليل الحالي",
    Code.MISSING_ATTRIBUTE: "سمة مطلوبة ناقصة",
    Code.DUPLICATE_NAME: "اسم مكرر في النطاق نفسه، واستُخدم الأول",
    Code.COUNT_MISMATCH: "عدد العناصر المحللة لا يطابق عددها في XML",
    Code.DEFINITION_MISSING: "تعريف العنصر غير موجود في الملف",
    Code.SHORTCUT_UNRESOLVED: "هدف الـ Shortcut غير موجود في الملف",
    Code.MAPPLET_RECURSION: "Mapplet يحتوي نفسه، فتوقف التوسيع",
    Code.MAPPLET_PORT_NOT_FOUND: "تعذر ربط منفذ الـ Mapplet بمنفذ داخلي واحد",
    Code.CONNECTOR_INSTANCE_MISSING: "موصل يشير إلى Instance غير موجود",
    Code.CONNECTOR_PORT_MISSING: "موصل يشير إلى منفذ غير موجود",
    Code.EXPRESSION_MALFORMED: "تعبير غير سليم البنية، وقد يكون نسبه ناقصاً",
    Code.EXPRESSION_EMPTY: "منفذ خرج بلا تعبير",
    Code.UNKNOWN_REFERENCE: "التعبير يذكر اسماً لا يقابله منفذ",
    Code.UNKNOWN_CALL: "استدعاء غير معروف داخل التعبير",
    Code.PARAMETER_NOT_DECLARED: "معامل أو متغير غير معرّف في الـ Mapping",
    Code.LOOKUP_NOT_FOUND: "الـ Lookup المستدعى غير موجود",
    Code.LOOKUP_NO_RETURN_PORT: "الـ Lookup المستدعى ليس له منفذ إرجاع واحد",
    Code.LOOKUP_ARGUMENT_COUNT: "عدد وسائط الـ Lookup لا يطابق منافذ دخله",
    Code.UNKNOWN_TRANSFORMATION_TYPE: "نوع تحويل غير معروف، والنسب داخله تقديري",
    Code.UNKNOWN_PORT_TYPE: "نوع منفذ غير معروف",
    Code.UNKNOWN_EXPRESSION_TYPE: "قيمة EXPRESSIONTYPE غير معروفة",
    Code.OPAQUE_TRANSFORMATION: "منطق التحويل غير ظاهر في XML، والنسب داخله تقديري",
    Code.EXTERNAL_PROCEDURE: "استدعاء إجراء خارجي، والنسب عبره تقديري",
    Code.ROUTER_REF_FIELD_MISSING: "منفذ خرج في Router بلا REF_FIELD صالح",
    Code.SQL_NOT_ANALYZED: "نص SQL مخصص لم يُحلَّل، والنسب مبني على المنافذ",
    Code.SESSION_SQL_OVERRIDE: "الـ Session يستبدل SQL المعرّف في الـ Mapping",
    Code.DYNAMIC_LOOKUP: "Lookup ديناميكي، وقد تأتي القيمة من الدخل لا من الجدول",
    Code.TARGET_FIELD_UNCONNECTED: "حقل هدف غير موصول",
    Code.TARGET_FIELD_PARTIAL: "نسب حقل الهدف ناقص",
    Code.TARGET_FIELD_APPROXIMATE: "نسب حقل الهدف تقديري",
}


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: Code
    level: Level = Level.WARNING
    folder: str = ""
    owner: str = ""  # اسم الـ Mapping أو الـ Mapplet أو العنصر المالك
    instance: str = ""
    field: str = ""
    detail: str = ""  # أسماء تقنية فقط
    count: int = 1

    @property
    def message(self) -> str:
        return MESSAGES[self.code]
