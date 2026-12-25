"""إخفاء بيانات الاعتماد في النصوص قبل حفظها.

يُطبَّق عند الاستيراد، فلا تصل القيمة إلى الواجهة أو البحث أو التصدير أصلاً. الكشف
بالأنماط، فلا يضمن اكتشاف سر مكتوب بصيغة غير معتادة.
"""

from __future__ import annotations

import re

MASK = "••••"

_KEY = r"(?:password|passwd|passwort|pwd|secret|api[_-]?key|access[_-]?key|auth[_-]?token)"
_HINT = re.compile(rf"{_KEY}|identified|://|connect|sqlplus|sqlldr", re.IGNORECASE)
_SECRET_NAME = re.compile(_KEY, re.IGNORECASE)
_RULES = [
    # password = 'x'   password := "x"
    (re.compile(rf"(\b\w*{_KEY}\w*\s*(?::=|=>|=|:)\s*)(['\"])[^'\"]+\2", re.I), rf"\1\2{MASK}\2"),
    # سلسلة اتصال: ...;PWD=x;...  لا يطابق مقارنة منفذين مثل PWD = NEW_PWD
    (re.compile(rf"(\b{_KEY}=)[^\s;&'\"]+(?=[;&'\"])", re.I), rf"\1{MASK}"),
    (re.compile(rf"([;&?]\s*{_KEY}=)[^\s;&'\"]+", re.I), rf"\1{MASK}"),
    (re.compile(r"(\bidentified\s+by\s+)(?:'[^']*'|\"[^\"]*\"|[^\s;]+)", re.I), rf"\1{MASK}"),
    (re.compile(r"(://[^\s:/@'\"]+:)[^\s@'\"]+(?=@)"), rf"\1{MASK}"),
    (re.compile(r"(\b(?:connect|sqlplus|sqlldr)\s+[^\s/'\"]+/)[^\s@;'\"]+", re.I), rf"\1{MASK}"),
]


def redact(text: str) -> str:
    if not text or not _HINT.search(text):
        return text
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text


def redact_named(name: str, value: str) -> str:
    """لخاصية لها اسم: ``Connection Password`` تُخفى قيمتها كاملة."""
    return MASK if value and _SECRET_NAME.search(name) else redact(value)
