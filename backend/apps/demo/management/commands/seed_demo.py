"""Make the demo homes (ADR-0010 D-57): python manage.py seed_demo [--if-empty] [--count N]
[--with-clips] [--remove] [--redraw-clips [--since T]] [--tidy].
Only in demo mode (TOLET_DEMO=1); never in production. Without
--count, also the homes posted on the website (ADR-0011): one by its owner, one shared by a
tenant (the owner said yes), one shared by a neighbour that waits for the owner's yes.

Every start runs `seed_demo --if-empty` in demo mode (backend/docker/start.sh): the first start
makes the homes, the next ones leave them alone.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.demo import seed
from apps.listings.models import Locality


class Command(BaseCommand):
    help = "Make (or take down) the drawn demo homes. Demo mode only."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--if-empty", action="store_true", help="Only if there are none yet.")
        parser.add_argument("--count", type=int, default=len(seed.HOMES))
        parser.add_argument(
            "--with-clips", action="store_true", help="Draw the videos now (~20 s each)."
        )
        parser.add_argument("--remove", action="store_true", help="Take every demo home down.")
        parser.add_argument(
            "--redraw-clips",
            action="store_true",
            help="Draw every demo home's video and the sample walkthrough again (after the "
            "drawing changed, e.g. where the DEMO mark sits).",
        )
        parser.add_argument(
            "--tidy",
            action="store_true",
            help="Take down every home visitors posted on the tour, now (the daily job does it "
            "after 12 hours).",
        )
        parser.add_argument(
            "--since",
            type=datetime.fromisoformat,
            default=None,
            help="With --redraw-clips: keep the videos made at or after this time (ISO, with a "
            "zone), so a run that stopped goes on where it was.",
        )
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
        if options["tidy"]:
            count = seed.tidy_visitor_homes(stay=timedelta(0))
            self.stdout.write(f"Took {count} visitor home(s) down.")
            return
        if options["redraw_clips"]:
            count = seed.redraw_clips(since=options["since"])
            self.stdout.write(f"Drew {count} demo video(s) again.")
            from apps.demo import samples

            if options["since"] is None or not samples.drawn_since(options["since"]):
                samples.forget_walkthrough()
                samples.ensure_walkthrough()
                self.stdout.write("Drew the sample walkthrough again.")
            return
        if options["if_empty"] and seed.demo_homes().exists():
            self._sample(options)
            # A demo made before Bengaluru's areas and the eye (D-68) gets them once.
            self._city(options)
            seed.sample_views()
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
            self._city(options)
        self.stdout.write(
            f"Made {len(result.made)} demo home(s)"
            + (f" and {len(posted)} posted on the website" if posted else "")
            + (f"; {waiting} video(s) are being drawn in the background." if waiting else ".")
        )

    def _city(self, options) -> None:
        """The homes across Bengaluru (D-68): now with --with-clips, else by the worker (the
        site starts at once). Only once Bengaluru's areas are loaded."""
        if not Locality.objects.filter(kind="suburb", boundary__isnull=True).exists():
            return
        if options["with_clips"]:
            seed.seed_city(with_clips=True)
            return
        from apps.demo.tasks import queue_city  # the jobs app is loaded by now

        queue_city()

    def _sample(self, options) -> None:
        """Post a home's sample walkthrough (ADR-0011 §4): drawn now, or by a job."""
        if options["with_clips"]:
            from apps.demo import samples

            samples.ensure_walkthrough()
        else:
            from apps.demo.tasks import queue_sample

            queue_sample()
