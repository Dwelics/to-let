from django.apps import AppConfig
from django.db.models.signals import post_migrate


class OpsConfig(AppConfig):
    name = "apps.ops"
    label = "ops"
    verbose_name = "Ops console"

    def ready(self) -> None:
        from apps.ops.roles import sync_roles  # here: models must be loaded first

        # After every `migrate` (the permissions exist by then): the groups match the code.
        post_migrate.connect(sync_roles, sender=self, dispatch_uid="apps.ops.sync_roles")
