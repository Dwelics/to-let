from django.apps import AppConfig


class CaptureConfig(AppConfig):
    """Field capture: the team's drafts from To-Let boards (ADR-0007, P3-I13)."""

    name = "apps.capture"
    label = "capture"
    verbose_name = "Field capture"
