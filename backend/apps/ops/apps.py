from django.apps import AppConfig, apps
from django.db.models.signals import post_migrate


def last_app_with_models() -> AppConfig:
    """`migrate` sends post_migrate only to apps that have a models module, so an app without
    models (e.g. apps.seeker, P4-I01) at the end of INSTALLED_APPS never gets a turn."""
    return [config for config in apps.get_app_configs() if config.models_module is not None][-1]


def _sync_after_the_last_app(sender, **kwargs) -> None:
    """`migrate` sends post_migrate once per app, in INSTALLED_APPS order, and each app's
    permissions are created at its own turn. Roles may name permissions of apps listed after
    this one (e.g. the outbox), so the groups are set only at the last app's turn."""
    if sender is last_app_with_models():
        from apps.ops.roles import sync_roles  # here: models must be loaded first

        sync_roles(**kwargs)


class OpsConfig(AppConfig):
    name = "apps.ops"
    label = "ops"
    verbose_name = "Ops console"

    def ready(self) -> None:
        # After every `migrate` (every permission exists by then): the groups match the code.
        post_migrate.connect(_sync_after_the_last_app, dispatch_uid="apps.ops.sync_roles")
