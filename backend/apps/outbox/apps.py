from django.apps import AppConfig


class OutboxConfig(AppConfig):
    """Messages to people (WhatsApp, SMS) leave through one outbox: each once, never at night
    (plan §13 "notifications(outbox)", task P3-I08). The worker sends them (outbox/tasks.py)."""

    name = "apps.outbox"
    label = "outbox"
    verbose_name = "Outbox"
