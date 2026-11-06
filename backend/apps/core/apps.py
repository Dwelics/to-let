from django.apps import AppConfig


class CoreConfig(AppConfig):
    """Shared building blocks: health endpoints, object-storage access."""

    name = "apps.core"
    verbose_name = "Core"
