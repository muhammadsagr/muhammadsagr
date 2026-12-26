from .models import Action, AuditLog


def record(request, action: Action, *, user=None, project=None, target="", **details) -> AuditLog:
    """يسجل حدثاً داخل معاملة الطلب نفسها. لا تمرّر كلمات مرور أو نصوص SQL."""
    actor = user or getattr(request, "user", None)
    if actor is not None and not actor.is_authenticated:
        actor = None
    return AuditLog.objects.create(
        action=action,
        user=actor,
        username=actor.get_username() if actor else "",
        project=project,
        project_name=project.name if project else "",
        target=str(target)[:200],
        details=details,
        # خلف nginx يضبطه ClientAddressMiddleware. لا يُقرأ X-Forwarded-For لأن العميل يزوّره.
        ip_address=(request.META.get("REMOTE_ADDR") or None) if request else None,
    )
