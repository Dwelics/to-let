"""Load the places people search for (D-68, D-69): Bengaluru's areas with their PIN codes
(apps/geo/data/bengaluru-areas.json) and India's cities, towns, suburbs and neighbourhoods,
state by state (apps/geo/data/india/*.json).

`docker compose exec web python manage.py load_areas` — safe to re-run: it creates what is
missing, updates what changed and leaves the rest. `--dry-run` checks everything, saves nothing.
`--if-empty` loads only the files whose places are not in the database yet: every start runs it
(backend/docker/start.sh), so a new laptop or server has them, a file added later is loaded
once, and a place changed by staff is never put back by itself.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.geo.areas import AreaFileError, default_files, load_areas


class Command(BaseCommand):
    help = "Create or update the places people search for (apps/geo/data/)."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--file", type=Path, action="append", help="Only these files.")
        parser.add_argument("--dry-run", action="store_true", help="Check only; save nothing.")
        parser.add_argument(
            "--if-empty",
            action="store_true",
            help="Load only the files whose places are not in the database yet.",
        )

    def handle(self, *args, file: list[Path] | None, dry_run: bool, if_empty: bool, **options):
        files = file or default_files()
        try:
            result = load_areas(files, dry_run=dry_run, only_new=if_empty)
        except AreaFileError as error:
            raise CommandError(f"Nothing was saved: {error}") from error
        if if_empty and len(result.skipped_files) == len(files):
            self.stdout.write("The areas are loaded already: nothing to do (--if-empty).")
            return
        summary = (
            f"{len(result.created)} created, {len(result.updated)} updated, "
            f"{len(result.unchanged)} unchanged, {len(result.merged)} given to a drawn area, "
            f"from {len(files) - len(result.skipped_files)} file(s)."
        )
        if dry_run:
            summary += " Dry run: nothing was saved."
        self.stdout.write(self.style.SUCCESS(summary))
        self.stdout.write("Area data © OpenStreetMap contributors, ODbL 1.0.")
