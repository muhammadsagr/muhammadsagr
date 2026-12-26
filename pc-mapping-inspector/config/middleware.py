"""عنوان العميل خلف nginx، وسياسة المحتوى: لا نص مضمَّن ولا مورد من خارج الخادم."""

import ipaddress

from django.conf import settings

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self'",
        "font-src 'self'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "form-action 'self'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ]
)


class ClientAddressMiddleware:
    """خلف nginx فقط: ``X-Real-IP`` يكتبها nginx فوق ما يرسله العميل."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if settings.BEHIND_TLS_PROXY:
            try:
                address = ipaddress.ip_address(request.headers.get("X-Real-IP", ""))
            except ValueError:
                pass  # طلب من داخل الحاوية، كفحص الصحة
            else:
                request.META["REMOTE_ADDR"] = str(address)
        return self.get_response(request)


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            # صفحات المشاريع لا تبقى في ذاكرة المتصفح بعد الخروج.
            response.headers.setdefault("Cache-Control", "no-store")
        return response
