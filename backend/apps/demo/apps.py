from django.apps import AppConfig


class DemoConfig(AppConfig):
    """Demo homes (ADR-0010 D-57): rooms drawn with Pillow and a walkthrough video per home, each
    marked DEMO, shown only in demo mode. The drawing lives in apps/demo/render/."""

    name = "apps.demo"
    label = "demo"
    verbose_name = "Demo homes"
