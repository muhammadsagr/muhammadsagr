"""قواعد الفحص. مستقلة عن قاعدة البيانات، وتعمل على نموذج ``core.model``.

كل مخالفة لها ``fingerprint`` من موضعها ودليلها بالاسم، لا برقم صف. بذلك يُعرف أن
المخالفة نفسها ظهرت في ملف لاحق، وأن تغيّر القيمة أو الاستعلام مخالفة جديدة.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Iterator
from collections.abc import Mapping as MappingType
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path

import yaml

from .expressions import extract_references, string_literals
from .model import Folder, Instance, Mapping, Table, Transformation, sql_kind
from .redact import MASK

ENGINE_VERSION = 1  # يُرفع عند تغيير منطق الفحص، فتُفحص الملفات السابقة من جديد
MAX_DETAIL = 300
_DEFAULTS = Path(__file__).with_name("default_rules.yaml")


class Severity(IntEnum):
    LOW = 1
    MEDIUM = 2
    HIGH = 3


RULES = {
    "credentials": "بيانات اعتماد مكتوبة",
    "literals": "قيم ثابتة مشبوهة",
    "sql_override": "استعلام SQL مخصص",
    "unconnected": "منافذ غير موصولة",
    "naming": "بادئات التسمية",
    "description": "وصف غائب",
}

LITERALS = {
    "path": "مسار ملف",
    "url": "عنوان URL أو اتصال",
    "ip": "عنوان IP",
    "email": "بريد إلكتروني",
    "date": "تاريخ ثابت",
}
UNCONNECTED = {
    "targets": "حقول هدف بلا مصدر",
    "inputs": "منافذ دخل بلا مصدر",
    "outputs": "منافذ خرج لا يستخدمها شيء",
    "isolated": "عنصر غير موصول بشيء",
}
DESCRIBED = {
    "mapping": "Mapping",
    "mapplet": "Mapplet",
    "workflow": "Workflow",
    "reusable": "تحويل قابل لإعادة الاستخدام",
    "transformation": "تحويل داخل Mapping",
    "table": "مصدر أو هدف",
}

MESSAGES = {
    "credentials": "بيانات اعتماد مكتوبة في الملف",
    "literal_word": "قيمة ثابتة فيها نص محظور",
    **{f"literal_{key}": f"قيمة ثابتة: {label}" for key, label in LITERALS.items()},
    "sql_query": "استعلام مخصص يحل محل المولّد",
    "sql_command": "أمر SQL مخصص، مثل Pre SQL وPost SQL",
    "sql_fragment": "شرط SQL مخصص",
    "sql_session": "استعلام مخصص في الـ Session",
    **UNCONNECTED,
    "naming": "الاسم لا يبدأ بالبادئة المعتمدة",
    "description": "الوصف فارغ",
}

# محددة الطول، كي لا يبطئها نص مصنوع لذلك.
_PATTERNS = {
    "path": re.compile(r"\s*(?:[A-Za-z]:\\|\\\\\w|/[\w.-]{1,255}/)"),
    "url": re.compile(r"(?:\b(?:https?|s?ftps?|ldaps?|file|s3)://|\bjdbc:)", re.IGNORECASE),
    "ip": re.compile(
        r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])"
    ),
    "email": re.compile(r"\b[\w.+-]{1,64}@[\w-]{1,63}\.[A-Za-z]{2,}"),
    "date": re.compile(
        r"\s*(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{4}"
        r"|\d{1,2}-[A-Za-z]{3}-\d{2,4}"
        r"|(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))(?!\d)"
    ),
}
_ANCHORED = {"path", "date"}  # من بداية القيمة


@dataclass(frozen=True)
class RuleConfig:
    severity: Severity
    enabled: bool = True
    params: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "severity": self.severity.name.lower(),
            "params": self.params,
        }


@dataclass(frozen=True, slots=True)
class Finding:
    rule: str
    severity: Severity
    message: str  # رمز في MESSAGES
    folder: str
    mapping: str
    object_type: str
    object_name: str
    field: str = ""
    detail: str = ""
    evidence: str = ""
    instance: str = ""  # اسم الـ Instance الذي يفتح موضعها، إن وجد

    @property
    def fingerprint(self) -> str:
        parts = (self.rule, self.message, self.folder, self.mapping, self.object_type)
        parts += (self.object_name, self.field, self.evidence)
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def default_rules() -> dict[str, RuleConfig]:
    content = yaml.safe_load(_DEFAULTS.read_text(encoding="utf-8"))
    if set(content) != set(RULES):
        raise ValueError(f"default_rules.yaml: {sorted(set(content) ^ set(RULES))}")
    return {
        code: RuleConfig(
            Severity[content[code]["severity"].upper()],
            content[code].get("enabled", True),
            content[code].get("params", {}),
        )
        for code in RULES
    }


def signature(rules: MappingType[str, RuleConfig]) -> str:
    """بصمة القواعد نفسها: نتيجة فحص بصمتها مختلفة نتيجة قديمة."""
    content = [ENGINE_VERSION, {code: rule.as_dict() for code, rule in rules.items()}]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


Definition = Transformation | Table | Mapping


class Checker:
    def __init__(self, rules: MappingType[str, RuleConfig]) -> None:
        self.rules = {code: rule for code, rule in rules.items() if rule.enabled}
        naming = self._params("naming")
        self._case = naming.get("case_sensitive", False)
        self._prefixes = {
            kind.casefold(): prefixes for kind, prefixes in naming.get("prefixes", {}).items()
        }
        literals = self._params("literals")
        self._categories = [c for c in LITERALS if c in literals.get("categories", ())]
        self._words = [w.casefold() for w in literals.get("words", ()) if w]
        self._allowed = {a.casefold() for a in literals.get("allowed", ())}
        self._kinds = set(self._params("unconnected").get("kinds", ()))
        self._described = set(self._params("description").get("kinds", ()))

    def _params(self, code: str) -> dict:
        return self.rules[code].params if code in self.rules else {}

    # ---------------------------------------------------------------- نقاط الدخول
    def check_folder(self, folder: Folder) -> Iterator[Finding]:
        """ما يملكه المجلد نفسه: المشترك، والـ Workflows، والـ Sessions."""
        for item in folder.transformations:
            place = _Place(self, folder.name, "", item.type, item.name)
            yield from self._definition(place, item, "reusable")
        for kind, tables in (("SOURCE", folder.sources), ("TARGET", folder.targets)):
            for table in tables:
                place = _Place(self, folder.name, "", kind, table.name)
                yield from self._description(place, table.description, "table")
                yield from self._attributes(place, table.attributes)
        for workflow in folder.workflows:
            place = _Place(self, folder.name, "", "Workflow", workflow.name)
            yield from self._naming(place)
            yield from self._description(place, workflow.description, "workflow")
        for session in folder.sessions:
            place = _Place(self, folder.name, session.mapping_name, "Session", session.name)
            yield from self._naming(place)
            for instance, name in session.sql_overrides:
                yield from place.report(
                    "sql_override", "sql_session", field=instance, detail=name, evidence=name
                )

    def check_mapping(
        self, folder: str, mapping: Mapping, definitions: MappingType[str, Definition]
    ) -> Iterator[Finding]:
        """``definitions``: تعريف كل Instance باسمه. ما غاب تعريفه لا يظهر فيها."""
        kind = "Mapplet" if mapping.is_mapplet else "Mapping"
        place = _Place(self, folder, mapping.name, kind, mapping.name)
        yield from self._naming(place)
        yield from self._description(place, mapping.description, kind.lower())
        for variable in mapping.variables:
            if MASK in variable.default_value or MASK in variable.description:
                yield from place.report("credentials", "credentials", field=variable.name)

        user = {}  # أول Instance يستخدم كل تعريف محلي
        for instance in mapping.instances:
            definition = definitions.get(instance.name)
            if definition is not None:
                user.setdefault(id(definition), instance.name)
            place = _Place(
                self,
                folder,
                mapping.name,
                _type_of(instance, definition),
                instance.name,
                instance.name,
            )
            if MASK in instance.description:
                yield from place.report("credentials", "credentials", field="DESCRIPTION")
            yield from self._attributes(place, instance.attributes)
        for item in mapping.transformations:
            place = _Place(self, folder, mapping.name, item.type, item.name, user.get(id(item), ""))
            yield from self._definition(place, item, "transformation")
        if self._kinds:
            yield from self._unconnected(folder, mapping, definitions)

    # -------------------------------------------------------------------- القواعد
    def _definition(self, place: _Place, item: Transformation, kind: str) -> Iterator[Finding]:
        yield from self._naming(place)
        yield from self._description(place, item.description, kind)
        yield from self._attributes(place, item.attributes)
        for port in item.ports:
            yield from self._text(place, port.name, port.expression)
            yield from self._text(place, port.name, port.default_value)
            if MASK in port.description:
                yield from place.report("credentials", "credentials", field=port.name)
        for group in item.groups:
            yield from self._text(place, f"Group {group.name}", group.expression)

    def _naming(self, place: _Place) -> Iterator[Finding]:
        prefixes = self._prefixes.get(place.object_type.casefold())
        if not prefixes:
            return
        name = place.object_name
        accepted = tuple(prefixes)
        if not self._case:
            name, accepted = name.casefold(), tuple(p.casefold() for p in prefixes)
        if not name.startswith(accepted):
            yield from place.report("naming", "naming", detail=", ".join(prefixes))

    def _description(self, place: _Place, text: str, kind: str) -> Iterator[Finding]:
        if MASK in text:
            yield from place.report("credentials", "credentials", field="DESCRIPTION")
        if kind in self._described and not text.strip():
            yield from place.report("description", "description")

    def _attributes(
        self, place: _Place, attributes: Iterable[tuple[str, str]]
    ) -> Iterator[Finding]:
        for name, value in attributes:
            if not value.strip():
                continue
            yield from self._text(place, name, value)
            kind = sql_kind(name)
            if kind and (kind != "fragment" or self._params("sql_override").get("fragments")):
                yield from place.report(
                    "sql_override",
                    f"sql_{kind}",
                    field=name,
                    detail=" ".join(value[: MAX_DETAIL + 1].split()),
                    evidence=hashlib.sha256(value.encode()).hexdigest(),
                )

    def _text(self, place: _Place, name: str, text: str) -> Iterator[Finding]:
        """نص فيه قيم بين علامتي اقتباس: تعبير أو شرط أو SQL."""
        if not text:
            return
        if MASK in text:
            yield from place.report("credentials", "credentials", field=name)
        if "'" not in text or not (self._categories or self._words):
            return
        seen = set()
        for value in string_literals(text):
            kind = self._suspicious(value)
            if kind and value not in seen:
                seen.add(value)
                yield from place.report(
                    "literals", f"literal_{kind}", field=name, detail=value, evidence=value
                )

    def _suspicious(self, value: str) -> str:
        folded = value.strip().casefold()
        if len(folded) < 2 or folded in self._allowed or MASK in value:
            return ""
        if any(word in folded for word in self._words):
            return "word"
        for kind in self._categories:
            pattern = _PATTERNS[kind]
            if (pattern.match if kind in _ANCHORED else pattern.search)(value):
                return kind
        return ""

    def _unconnected(
        self, folder: str, mapping: Mapping, definitions: MappingType[str, Definition]
    ) -> Iterator[Finding]:
        fed = {(c.to_instance, c.to_field) for c in mapping.connectors}
        used = {(c.from_instance, c.from_field) for c in mapping.connectors}
        connected = {name for name, _ in fed | used}
        called = _called(definitions)
        for instance in mapping.instances:
            definition = definitions.get(instance.name)
            if definition is None:
                continue  # سجّل التحليل غياب تعريفه
            found: dict[str, list[str]] = {}
            if instance.name not in connected:
                # الـ Lookup غير الموصول يُستدعى من تعبير، فلا موصل له.
                if not called & {instance.name, definition.name}:
                    found["isolated"] = []
            elif isinstance(definition, Table):
                if instance.type == "TARGET":
                    found["targets"] = [
                        f.name for f in definition.fields if (instance.name, f.name) not in fed
                    ]
            elif isinstance(definition, Transformation):
                found["inputs"], found["outputs"] = _loose_ports(instance, definition, fed, used)
            place = _Place(
                self,
                folder,
                mapping.name,
                _type_of(instance, definition),
                instance.name,
                instance.name,
            )
            for kind, names in found.items():
                if kind in self._kinds and (names or kind == "isolated"):
                    yield from place.report(
                        "unconnected", kind, detail=_listed(names), evidence="\n".join(names)
                    )


@dataclass(frozen=True, slots=True)
class _Place:
    checker: Checker
    folder: str
    mapping: str
    object_type: str
    object_name: str
    instance: str = ""

    def report(
        self, rule: str, message: str, *, field: str = "", detail: str = "", evidence: str = ""
    ) -> Iterator[Finding]:
        config = self.checker.rules.get(rule)
        if config is not None:
            yield Finding(
                rule,
                config.severity,
                message,
                self.folder,
                self.mapping,
                self.object_type,
                self.object_name,
                field,
                detail if len(detail) <= MAX_DETAIL else detail[: MAX_DETAIL - 1] + "…",
                evidence,
                self.instance,
            )


def _type_of(instance: Instance, definition: Definition | None) -> str:
    if isinstance(definition, Transformation):
        return definition.type
    return instance.transformation_type or instance.type


def _called(definitions: MappingType[str, Definition]) -> set[str]:
    """أسماء ما تستدعيه التعبيرات، مثل ``:LKP.x`` و``:SP.y``."""
    names: set[str] = set()

    def collect(calls) -> None:
        for call in calls:
            names.add(call.name)
            for argument in call.args:
                collect(argument.calls)

    for definition in definitions.values():
        if isinstance(definition, Transformation):
            for text in _expressions(definition):
                if ":" in text:
                    collect(extract_references(text).calls)
    return names


def _expressions(item: Transformation) -> Iterator[str]:
    for port in item.ports:
        yield port.expression
    for group in item.groups:
        yield group.expression
    for _, value in item.attributes:
        yield value


def _loose_ports(
    instance: Instance, item: Transformation, fed: set, used: set
) -> tuple[list[str], list[str]]:
    inputs, outputs = [], []
    # مجموعات الـ Router التي لم يوصل منها شيء مقصودة غالباً، كالمجموعة الافتراضية.
    live_groups = {p.group for p in item.ports if (instance.name, p.name) in used}
    is_sequence = item.type.casefold().startswith("sequence")
    is_router = item.type.casefold() == "router"
    candidates = []
    for port in item.ports:
        roles = port.roles
        if "INPUT" in roles and (instance.name, port.name) not in fed:
            inputs.append(port.name)
        elif (
            "OUTPUT" in roles
            and (instance.name, port.name) not in used
            and not is_sequence
            and not any(r == "LOOKUP" or r == "RETURN" or r.startswith("GENERATED") for r in roles)
            and not (is_router and port.group not in live_groups)
        ):
            candidates.append(port)
    if candidates:
        inside = _used_inside(item)
        outputs = [p.name for p in candidates if p.name.casefold() not in inside]
    return inputs, outputs


def _used_inside(item: Transformation) -> set[str]:
    """منافذ يستخدمها التحويل نفسه: في تعبير منفذ آخر، أو شرط، أو Group By."""
    names = {p.name.casefold() for p in item.ports if p.expression_type.upper() == "GROUPBY"}
    for port in item.ports:
        if port.expression and port.expression != port.name:
            refs = {n.casefold() for n in _names(port.expression)}
            names |= refs - {port.name.casefold()}
    for text in (*(g.expression for g in item.groups), *(v for _, v in item.attributes)):
        names |= {n.casefold() for n in _names(text)}
    return names


def _names(text: str) -> Iterator[str]:
    def walk(refs) -> Iterator[str]:
        yield from refs.names
        for call in refs.calls:
            for argument in call.args:
                yield from walk(argument)

    return walk(extract_references(text))


def _listed(names: list[str], limit: int = 15) -> str:
    more = f" (+{len(names) - limit})" if len(names) > limit else ""
    return ", ".join(names[:limit]) + more
