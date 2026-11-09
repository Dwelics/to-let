from django.apps import AppConfig


class SeekerConfig(AppConfig):
    """The seeker website (P4, ADR-0009): pages the server draws for people looking for a home.
    First a home's page (P4-I01, the F2-04/F2-05 designs). No models of its own."""

    name = "apps.seeker"
    label = "seeker"
    verbose_name = "Seeker website"
