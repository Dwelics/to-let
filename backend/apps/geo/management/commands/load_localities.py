"""Load locality boundaries (HSR Layout and its 7 sectors) from apps/geo/data into the database.

`docker compose exec web python manage.py load_localities` — safe to re-run: it creates what is
missing, updates what changed and leaves the rest. `--dry-run` checks everything, saves nothing.
`--if-empty` loads only into an empty table: every start runs it (backend/docker/start.sh), so a
new laptop or server has the areas, and a shape changed by staff is never put back by itself.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.geo.localities import LocalityFileError, default_files, load_localities
from apps.listings.models import Locality


class Command(BaseCommand):
    help = "Create or update localities from GeoJSON files (default: apps/geo/data/*.geojson)."

    def add_arguments(self, parser) -> None:
        parser.add_argument("files", nargs="*", type=Path, help="GeoJSON files to load.")
        parser.add_argument("--dry-run", action="store_true", help="Check only; save nothing.")
        parser.add_argument(
            "--if-empty", action="store_true", help="Do nothing when localities exist already."
        )

    def handle(self, *args, files: list[Path], dry_run: bool, if_empty: bool, **options) -> None:
        if if_empty and Locality.objects.exists():
            self.stdout.write("Localities are loaded already: nothing to do (--if-empty).")
            return
        files = files or default_files()
        try:
            result = load_localities(files, dry_run=dry_run)
        except LocalityFileError as error:
            raise CommandError(f"Nothing was saved: {error}") from error
        for label, slugs in (
            ("created", result.created),
            ("updated", result.updated),
            ("unchanged", result.unchanged),
        ):
            for slug in slugs:
                self.stdout.write(f"  {label:9} {slug}")
        summary = (
            f"{len(result.created)} created, {len(result.updated)} updated, "
            f"{len(result.unchanged)} unchanged, from {', '.join(f.name for f in files)}."
        )
        if dry_run:
            summary += " Dry run: nothing was saved."
        self.stdout.write(self.style.SUCCESS(summary))
        self.stdout.write("Boundary data © OpenStreetMap contributors, ODbL 1.0.")
