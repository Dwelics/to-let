"""Make the demo homes (ADR-0010 D-57): python manage.py seed_demo [--if-empty] [--count N]
[--with-clips] [--remove]. Only in demo mode (TOLET_DEMO=1); never in production. Without
--count, also the homes posted on the website (ADR-0011): one by its owner, one shared by a
tenant (the owner said yes), one shared by a neighbour that waits for the owner's yes.

Every start runs `seed_demo --if-empty` in demo mode (backend/docker/start.sh): the first start
makes the homes, the next ones leave them alone.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.demo import seed


class Command(BaseCommand):
    help = "Make (or take down) the drawn demo homes. Demo mode only."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--if-empty", action="store_true", help="Only if there are none yet.")
        parser.add_argument("--count", type=int, default=len(seed.HOMES))
        parser.add_argument(
            "--with-clips", action="store_true", help="Draw the videos now (~20 s each)."
        )
        parser.add_argument("--remove", action="store_true", help="Take every demo home down.")
        parser.add_argument("--force", action="store_true", help="Run without demo mode (tests).")

    def handle(self, *args, **options) -> None:
        if settings.DJANGO_ENV == "production":
            raise CommandError("seed_demo never runs in production.")
        if not settings.DEMO_MODE and not options["force"]:
            raise CommandError("Demo mode is off (TOLET_DEMO=1 turns it on).")
        if options["remove"]:
            count = seed.remove_all()
            self.stdout.write(f"Took {count} demo home(s) down.")
            return
        if options["if_empty"] and seed.demo_homes().exists():
            self._sample(options)
            self.stdout.write("Demo homes are there already: nothing to do.")
            return
        count = max(0, min(options["count"], len(seed.HOMES)))
        defer = None
        if not options["with_clips"]:
            from apps.demo.tasks import queue_clip  # the jobs app is loaded by now

            defer = queue_clip
        self._sample(options)
        result = seed.seed(count, with_clips=options["with_clips"], defer_clips=defer)
        waiting = len(result.clips_waiting)
        posted = []
        if count == len(seed.HOMES):  # the whole demo: also the homes posted on the website
            posted = seed.seed_posts(with_clips=options["with_clips"], defer_clips=defer)
        self.stdout.write(
            f"Made {len(result.made)} demo home(s)"
            + (f" and {len(posted)} posted on the website" if posted else "")
            + (f"; {waiting} video(s) are being drawn in the background." if waiting else ".")
        )

    def _sample(self, options) -> None:
        """Post a home's sample walkthrough (ADR-0011 §4): drawn now, or by a job."""
        if options["with_clips"]:
            from apps.demo import samples

            samples.ensure_walkthrough()
        else:
            from apps.demo.tasks import queue_sample

            queue_sample()
