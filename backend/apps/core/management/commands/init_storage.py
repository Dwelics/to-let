"""Create the media bucket if it is missing, and set its browser rules (CORS). Safe to re-run."""

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.core import storage


class Command(BaseCommand):
    help = "Create the object-storage media bucket if needed, and set which websites may upload."

    def handle(self, *args, **options) -> None:
        bucket = settings.S3_MEDIA_BUCKET
        if storage.ensure_bucket(bucket):
            self.stdout.write(self.style.SUCCESS(f"Created bucket '{bucket}'."))
        else:
            self.stdout.write(f"Bucket '{bucket}' already exists.")
        origins = settings.S3_CORS_ALLOWED_ORIGINS
        storage.configure_cors(origins, bucket)
        if origins:
            self.stdout.write(f"Browser uploads allowed from: {', '.join(origins)}.")
        else:
            self.stdout.write("No browser upload origins set (S3_CORS_ALLOWED_ORIGINS is empty).")
