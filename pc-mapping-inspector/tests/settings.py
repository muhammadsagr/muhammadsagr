"""إعدادات الاختبار: قاعدة PostgreSQL حقيقية، وبقية الإعدادات كالإنتاج."""

import os

os.environ.setdefault("SECRET_KEY", "test-only-key")
os.environ.setdefault("POSTGRES_PASSWORD", "pcmi")
os.environ["DEBUG"] = "false"
os.environ["HTTPS_ONLY"] = "true"

from config.settings import *  # noqa: E402, F403

ALLOWED_HOSTS = ["testserver"]
SECURE_SSL_REDIRECT = False  # عميل الاختبار يستخدم HTTP، والتحويل مختبر على حدة
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # للسرعة فقط
