from django.apps import AppConfig


class SeekerConfig(AppConfig):
    """The seeker website (P4, ADR-0009): pages the server draws for people looking for a home.
    A home's page (P4-I01), search (P4-I02), the phone code -> the owner's number (P4-I04) and
    "Tell me when one comes" (P4-I14). Models: ContactReveal, SavedSearch."""

    name = "apps.seeker"
    label = "seeker"
    verbose_name = "Seeker website"
