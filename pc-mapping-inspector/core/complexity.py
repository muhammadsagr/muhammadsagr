"""تقدير تعقيد الترحيل: عدد كل عامل في الـ Mapping مضروباً في وزنه.

تقدير أولي لترتيب العمل، وليس حكماً على قابلية الترحيل. كل درجة ترافقها أسبابها.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping as MappingType
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

import yaml

from .expressions import extract_references
from .model import Mapping, Transformation, sql_kind

ENGINE_VERSION = 1  # يُرفع عند تغيير طريقة العد
_DEFAULTS = Path(__file__).with_name("default_weights.yaml")

FACTORS = {
    "transformations": "تحويلات",
    "expressions": "تعبيرات محسوبة",
    "extra_sources": "مصادر بعد الأول",
    "extra_targets": "أهداف بعد الأول",
    "joins": "Joiner",
    "lookups": "Lookup",
    "called_lookups": "Lookup يُستدعى من تعبير",
    "grouping": "Aggregator أو Sorter أو Rank",
    "routing": "Router أو Update Strategy أو Transaction Control",
    "mapplets": "Mapplet",
    "variables": "متغيرات محفوظة بين التشغيلات",
    "normalizers": "Normalizer",
    "sql": "SQL مخصص",
    "session_sql": "SQL مخصص في الـ Session",
    "procedures": "Stored أو External Procedure",
    "custom": "Java أو Custom أو SQL أو HTTP أو XML",
    "unknown": "تحويل من نوع غير معروف",
    "missing": "عنصر تعريفه غير موجود في الملف",
}

_TYPES = {
    "joiner": "joins",
    "lookup procedure": "lookups",
    "aggregator": "grouping",
    "sorter": "grouping",
    "rank": "grouping",
    "router": "routing",
    "update strategy": "routing",
    "transaction control": "routing",
    "normalizer": "normalizers",
    "stored procedure": "procedures",
    "external procedure": "procedures",
    "advanced external procedure": "procedures",
    "custom transformation": "custom",
    "java": "custom",
    "sql": "custom",
    "http": "custom",
    "xml parser": "custom",
    "xml generator": "custom",
}
_PLAIN = {"expression", "filter", "sequence", "sequence generator"}
_PLAIN |= {"input transformation", "output transformation"}
_STRING = re.compile(r"'[^']*'")
_COMPUTED = re.compile(r"[(|+*/<>=-]|\b(?:AND|OR|NOT)\b", re.IGNORECASE)


class Level(IntEnum):
    SIMPLE = 1
    MEDIUM = 2
    COMPLEX = 3


@dataclass(frozen=True)
class Weights:
    weights: dict[str, float]
    medium: float
    complex: float

    def as_dict(self) -> dict:
        return {"weights": self.weights, "medium": self.medium, "complex": self.complex}


@dataclass(frozen=True)
class Score:
    points: float
    level: Level
    reasons: list[tuple[str, int, float]]  # (العامل، العدد، النقاط)، الأعلى أولاً


def default_weights() -> Weights:
    content = yaml.safe_load(_DEFAULTS.read_text(encoding="utf-8"))
    if set(content["weights"]) != set(FACTORS):
        raise ValueError(f"default_weights.yaml: {sorted(set(content['weights']) ^ set(FACTORS))}")
    weights = {code: float(content["weights"][code]) for code in FACTORS}
    return Weights(weights, float(content["medium"]), float(content["complex"]))


def signature(weights: Weights) -> str:
    content = json.dumps([ENGINE_VERSION, weights.as_dict()], sort_keys=True)
    return hashlib.sha256(content.encode()).hexdigest()


def score(factors: MappingType[str, int], weights: Weights) -> Score:
    reasons = [
        (code, count, round(count * weights.weights.get(code, 0), 1))
        for code, count in factors.items()
        if count
    ]
    reasons = sorted((r for r in reasons if r[2]), key=lambda r: -r[2])
    points = round(sum(r[2] for r in reasons), 1)
    if points >= weights.complex:
        level = Level.COMPLEX
    else:
        level = Level.MEDIUM if points >= weights.medium else Level.SIMPLE
    return Score(points, level, reasons)


class FactorCounter:
    """يعد عوامل كل Mapping، ومنها ما داخل الـ Mapplets التي يستخدمها.

    تُضاف الـ Mapplets كلها قبل أول ``count``، لأن بعضها يستخدم بعضاً.
    """

    def __init__(self) -> None:
        self._own: dict[int, tuple[Counter[str], list[int]]] = {}
        self._total: dict[int, Counter[str]] = {}

    def add_mapplet(self, key: int, mapplet: Mapping, definitions: MappingType) -> None:
        """``key`` هو ``id`` الكائن الذي تشير إليه تعريفات من يستخدم هذا الـ Mapplet."""
        self._own[key] = _own_factors(mapplet, definitions)

    def count(self, mapping: Mapping, definitions: MappingType) -> Counter[str]:
        own, nested = _own_factors(mapping, definitions)
        total = own + Counter()
        for key in nested:
            total += self._expand(key, frozenset())
        sources = sum(1 for i in mapping.instances if i.type == "SOURCE")
        targets = sum(1 for i in mapping.instances if i.type == "TARGET")
        total["extra_sources"] = max(0, sources - 1)
        total["extra_targets"] = max(0, targets - 1)
        return total

    def _expand(self, key: int, parents: frozenset[int]) -> Counter[str]:
        if key in parents or key not in self._own:  # مرجع دائري أو تعريف ناقص
            return Counter()
        if key not in self._total:
            own, nested = self._own[key]
            total = own + Counter()
            for child in nested:
                total += self._expand(child, parents | {key})
            self._total[key] = total
        return self._total[key]


def _own_factors(mapping: Mapping, definitions: MappingType) -> tuple[Counter[str], list[int]]:
    found: Counter[str] = Counter()
    nested, called = [], set()
    found["variables"] = sum(1 for v in mapping.variables if not v.is_param)
    for instance in mapping.instances:
        definition = definitions.get(instance.name)
        if definition is None:
            found["missing"] += 1
        elif isinstance(definition, Mapping):
            found["mapplets"] += 1
            nested.append(id(definition))
        else:
            # خاصية الـ Instance تتقدم على خاصية تعريفه
            pairs = (*definition.attributes, *instance.attributes)
            attributes = {name.casefold(): value for name, value in pairs if value.strip()}
            found["sql"] += sum(sql_kind(name) in ("query", "command") for name in attributes)
            if isinstance(definition, Transformation):
                _transformation(definition, found, called)
    found["called_lookups"] = len(called)
    return found, nested


def _transformation(item: Transformation, found: Counter[str], called: set[str]) -> None:
    found["transformations"] += 1
    kind = item.type.casefold()
    if kind in _TYPES:
        found[_TYPES[kind]] += 1
    elif kind not in _PLAIN and not kind.endswith("source qualifier"):
        found["unknown"] += 1
    for port in item.ports:
        text = port.expression
        if not text or text == port.name:
            continue
        if _COMPUTED.search(_STRING.sub("", text)):
            found["expressions"] += 1
        if ":" in text:
            _lookups(extract_references(text).calls, called)


def _lookups(calls, called: set[str]) -> None:
    for call in calls:
        if call.prefix == "LKP":
            called.add(call.name)
        for argument in call.args:
            _lookups(argument.calls, called)
