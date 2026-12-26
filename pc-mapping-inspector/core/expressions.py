"""استخراج المراجع من تعبيرات PowerCenter. لا يقيّم التعبير ولا يتحقق من أنواعه."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_CALL_DEPTH = 50

_TOKEN = re.compile(
    r"""
      (?P<string>'[^']*')
    | (?P<comment>(?:--|//)[^\r\n]*)
    | (?P<call>:(?P<prefix>\w+)\.(?P<callee>[\w$\#@]+))
    | (?P<param>\$\$?\w+)
    | (?P<number>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?(?!\w)|\.\d+)
    | (?P<name>\w[\w$\#@]*)
    | (?P<open>\()
    | (?P<close>\))
    | (?P<comma>,)
    | (?P<quote>')
    """,
    re.VERBOSE,
)
_FUNCTION = re.compile(r"\s*\(")

# قيم مدمجة تختلف من تشغيل إلى آخر، فهي مصدر للقيمة.
SYSTEM_VALUES = frozenset({"SYSDATE", "SYSTIMESTAMP", "SESSSTARTTIME", "WORKFLOWSTARTTIME"})

# كلمات محجوزة وثوابت مدمجة، ليست منافذ.
RESERVED = frozenset(
    "AND OR NOT NULL TRUE FALSE DD_INSERT DD_UPDATE DD_DELETE DD_REJECT PROC_RESULT SPOUTPUT "
    "TC_CONTINUE_TRANSACTION TC_COMMIT_BEFORE TC_COMMIT_AFTER TC_ROLLBACK_BEFORE "
    "TC_ROLLBACK_AFTER".split()
)


@dataclass(slots=True)
class Call:
    prefix: str  # LKP أو SP أو UDF
    name: str
    args: list[References] = field(default_factory=list)


@dataclass(slots=True)
class References:
    names: list[str] = field(default_factory=list)
    params: list[str] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    malformed: bool = False


def string_literals(text: str) -> list[str]:
    """القيم المكتوبة بين علامتي اقتباس مفردتين، دون ما داخل التعليقات."""
    return [m.group()[1:-1] for m in _TOKEN.finditer(text) if m.lastgroup == "string"]


def extract_references(expression: str) -> References:
    """المراجع في التعبير، مع فصل وسائط الاستدعاءات مثل ``:LKP.x(a, b)``."""
    tokens = [m for m in _TOKEN.finditer(expression) if m.lastgroup not in ("string", "comment")]
    return _Reader(expression, tokens).read()


class _Reader:
    def __init__(self, text: str, tokens: list[re.Match[str]]) -> None:
        self.text = text
        self.tokens = tokens
        self.position = 0
        self.malformed = False

    def read(self) -> References:
        refs, _ = self._sequence(depth=0)
        refs.malformed = self.malformed
        return refs

    def _sequence(self, depth: int) -> tuple[References, str]:
        """يقرأ حتى فاصلة أو قوس إغلاق في مستوى الاستدعاء الحالي، أو نهاية النص."""
        refs = References()
        nesting = 0
        while self.position < len(self.tokens):
            token = self.tokens[self.position]
            self.position += 1
            kind, value = token.lastgroup, token.group()
            if kind == "open":
                nesting += 1
            elif kind == "close":
                if nesting:
                    nesting -= 1
                elif depth:
                    return refs, ")"
                else:
                    self.malformed = True
            elif kind == "comma":
                if depth and not nesting:
                    return refs, ","
            elif kind == "quote":  # نص لم يُغلق
                self.malformed = True
            elif kind == "param":
                _add(refs.params, value)
            elif kind == "call":
                refs.calls.append(self._call(token, depth))
            elif kind == "name" and not _FUNCTION.match(self.text, token.end()):
                _add(refs.names, value)
        if depth or nesting:
            self.malformed = True
        return refs, ""

    def _call(self, token: re.Match[str], depth: int) -> Call:
        call = Call(token["prefix"].upper(), token["callee"])
        following = self.tokens[self.position] if self.position < len(self.tokens) else None
        if following is None or following.lastgroup != "open":
            return call
        if depth >= MAX_CALL_DEPTH:
            self.malformed = True
            return call
        self.position += 1
        first = self.position
        end = ","
        while end == ",":
            argument, end = self._sequence(depth + 1)
            call.args.append(argument)
        if self.position == first + 1 and end == ")":  # أقواس فارغة أو وسيط ثابت
            inner = self.text[self.tokens[first - 1].end() : self.tokens[first].start()]
            if not inner.strip():
                call.args.clear()
        return call


def _add(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)
