def is_fragment(request) -> bool:
    """هل يريد HTMX جزءاً من الصفحة؟ الرجوع في المتصفح يحتاج الصفحة كاملة."""
    headers = request.headers
    return bool(headers.get("HX-Request")) and not headers.get("HX-History-Restore-Request")
