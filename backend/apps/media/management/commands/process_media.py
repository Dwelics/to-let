"""Process uploaded media (clips -> 720p H.264) and delete abandoned uploads.

Run it after uploading clips: `docker compose exec web python manage.py process_media`.
Photos are processed when their upload finishes; clips wait for this command until the
background jobs exist (P3-I08 will run it every minute).
"""

from django.core.management.base import BaseCommand

from apps.media import pipeline
from apps.media.models import MediaStatus


class Command(BaseCommand):
    help = "Process waiting photos and clips, then delete uploads abandoned for over a day."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--limit", type=int, default=None, help="Process at most this many.")

    def handle(self, *args, limit: int | None = None, **options) -> None:
        outcome = pipeline.process_pending(limit=limit)
        purged = pipeline.purge_abandoned()
        self.stdout.write(
            f"Processed {sum(outcome.values())}: {outcome[MediaStatus.READY]} ready, "
            f"{outcome[MediaStatus.FAILED]} failed, {outcome[MediaStatus.UPLOADED]} to retry. "
            f"Deleted {purged} abandoned or failed upload(s)."
        )
