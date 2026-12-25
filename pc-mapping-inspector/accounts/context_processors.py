def access(request):
    """لإظهار الروابط فقط؛ المنع الفعلي داخل كل View."""
    return {"is_admin": getattr(getattr(request, "user", None), "is_admin", False)}
