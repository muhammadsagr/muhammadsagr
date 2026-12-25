"""الملفات الأصلية على القرص بأسماء عشوائية لا علاقة لها باسم المستخدم."""

import hashlib
import os
import re
import time
import uuid
from pathlib import Path

from django.conf import settings

_NAME = re.compile(r"[0-9a-f]{32}")


def path(stored_name: str) -> Path:
    if not _NAME.fullmatch(stored_name):
        raise ValueError("اسم تخزين غير صالح")
    return settings.UPLOAD_ROOT / stored_name


def save(file) -> tuple[str, str, int]:
    """يكتب الملف ويعيد (اسم التخزين، البصمة، الحجم)."""
    settings.UPLOAD_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = uuid.uuid4().hex
    digest, size = hashlib.sha256(), 0
    descriptor = os.open(path(name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as target:
            for chunk in file.chunks(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
                target.write(chunk)
    except BaseException:
        delete(name)
        raise
    return name, digest.hexdigest(), size


def delete(stored_name: str) -> None:
    if stored_name:
        path(stored_name).unlink(missing_ok=True)


def names_older_than(seconds: float) -> set[str]:
    if not settings.UPLOAD_ROOT.is_dir():
        return set()
    limit = time.time() - seconds
    return {
        entry.name
        for entry in os.scandir(settings.UPLOAD_ROOT)
        if _NAME.fullmatch(entry.name) and entry.stat().st_mtime < limit
    }
