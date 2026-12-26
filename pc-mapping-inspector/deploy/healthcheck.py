"""فحص حاوية web من داخلها، كما يصلها الطلب من nginx."""

import os
import urllib.request

host = os.environ.get("ALLOWED_HOSTS", "localhost").split(",")[0].strip().lstrip(".")
request = urllib.request.Request(  # noqa: S310
    "http://127.0.0.1:8000/health/",
    headers={"Host": "localhost" if host == "*" else host, "X-Forwarded-Proto": "https"},
)
urllib.request.urlopen(request, timeout=4)  # noqa: S310  يرفع خطأ لغير 2xx
