from django.apps import AppConfig


class AuditConfig(AppConfig):
    name = "audit"
    verbose_name = "سجل التدقيق"

    def ready(self):
        from . import signals  # noqa: F401
