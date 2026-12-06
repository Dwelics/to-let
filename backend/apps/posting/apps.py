from django.apps import AppConfig


class PostingConfig(AppConfig):
    """Anyone can put a home on To-Let from the website (ADR-0011): the owner, or a tenant or
    neighbour who shares it. A shared home waits for the owner's own yes; the automatic checks
    show it without a person when nothing looks wrong."""

    name = "apps.posting"
    label = "posting"
    verbose_name = "Homes posted on the website"

    def ready(self) -> None:
        from apps.listings.signals import listing_approved, listing_closed
        from apps.media.signals import media_ready
        from apps.posting import service

        listing_closed.connect(service.on_listing_closed, dispatch_uid="posting-strikes")
        listing_approved.connect(service.on_listing_approved, dispatch_uid="posting-rewards")
        media_ready.connect(service.on_media_ready, dispatch_uid="posting-media-ready")
