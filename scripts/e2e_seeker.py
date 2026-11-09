"""End-to-end test of the seeker website in Microsoft Edge: a home's page (/homes/<id>/,
P4-I01) and search (/find/, /homes/, /homes/map/, P4-I02).

Usage (repository root; Docker running; the venv from docs/screens/designs/README.md; Node for
Lighthouse):
    .venv-design\\Scripts\\python scripts\\e2e_seeker.py           # the test
    .venv-design\\Scripts\\python scripts\\e2e_seeker.py --shots   # + screenshots for the docs

What it does:
1. Starts a live test server in a one-off web container (apps/seeker/tests/e2e_serve.py): a
   temporary test database with the HSR areas and four made-up homes (real photos and a video
   processed by the media pipeline into a temporary bucket). The dev database is never touched.
2. Opens each home in Edge at 360 x 720 (a phone), in English and in Kannada (through the
   page's own language switch, which must be remembered):
   A: everything known, photos + video, Call + WhatsApp (F2-04, then scrolled: F2-05);
   B: a lease through a broker, many facts unknown, the answer 6 days old (amber);
   C: a caretaker, no number allowed, no photos allowed (the main button is Help);
   D: the answer 8 days old: the "not shown now" page (404).
3. Checks on every page: the design checks of the approved designs (docs/screens/designs/_src/
   kit.js: SC-1, 3, 6, 7, 9, 10, 11), no sideways scrolling at 320 px, the words that must be
   there, no personal data (numbers, names, addresses, notes, pins, private files), no script
   errors; the photos and the video really load from storage; Help opens with no script.
4. Search (P4-I02): the start (F2-01) by tapping chips and the button, with no script;
   the lease chips follow "Lease"; More choices; the results (F2-02); the map (F2-03, a circle
   per cell); no match (F2-10) with the nearest searches.
4a. A laptop screen (1280 x 800): photos left, facts right, nothing sideways.
5. Lighthouse 13.5.0 (mobile, simulated slow 4G) on home A and on the results, 3 runs each: the
   median performance
   must be >= 80 [E]. The test photos are made by the media pipeline: about 20 KB for the
   phone copy and 250 KB for the big one (real phone photos: ~40-80 KB and ~250 KB [E]).
6. --shots: one image per screen (English | Kannada) in docs/screens/p4-seeker/.
Exits with 1 if anything fails.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import e2e_team_app as team
from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import Page, sync_playwright

ROOT = team.ROOT
PORT = 8012
ORIGIN = f"http://localhost:{PORT}"
SHOTS = ROOT / "docs" / "screens" / "p4-seeker"
EDGE = Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / (
    "Microsoft/Edge/Application/msedge.exe"
)
LIGHTHOUSE = "lighthouse@13.5.0"  # 2026-09-18; the newest release was under two weeks old
LIGHTHOUSE_MIN_PERFORMANCE = 0.80  # plan §15 P4-I01 [E]
w, Failures = team.w, team.Failures
# The photo strip scrolls sideways on purpose (scroll-snap): its photos past the first are
# clipped by the strip, like the street map's tiles, so only the strip itself counts.
CHECK_SCRIPT = team.CHECK_SCRIPT.replace(
    '.closest(".leaflet-container")', '.closest(".leaflet-container, .gallery")'
)
if ".gallery" not in CHECK_SCRIPT:
    raise SystemExit("scripts/e2e_team_app.py CHECK_SCRIPT changed: update e2e_seeker.py")
SCREEN_NAMES = {
    "F2-04": "A home's page (top): photos, money, date, area, trust, who lists, Call + WhatsApp",
    "F2-05": "The same page scrolled: who can live here, the home, water, parking, all costs",
    "F2-05-place": "The same page at the end: how to see it, the area (a circle), Report",
    "F2-04-broker": "A lease through a broker: the fee, Call broker, the 6-day-old answer amber",
    "F2-04-help": "A caretaker; the owner allowed no number and no photos: the main button is Help",
    "F2-gone": "A home not shown now (or a made-up address): the same page, 404",
    "help": "Help opens over the page (no script): our hours (our number when it is set)",
    "F2-01": "Search, the start: rent or lease, how big, up to how much; one button",
    "F2-01-more": "More choices: deposit up to (rent only), who will live there",
    "F2-02": "The results: the facts that decide on every card, the newest answer first",
    "F2-03": "The map: a circle with a count for each cell, never a pin; a list of areas",
    "F2-10": "No match: why, the nearest searches with counts, Tell me when",
}


class Server(team.Server):
    """The seeker page's live test server (apps/seeker/tests/e2e_serve.py)."""

    def __init__(self):
        command = [
            "docker", "compose", "run", "--rm", "-T", "-p", f"127.0.0.1:{PORT}:{PORT}",
            "-e", "SEEKER_E2E_SERVE=1",
            "web", "pytest", "apps/seeker/tests/e2e_serve.py", "-p", "no:cacheprovider",
            "-s", "-q", "--liveserver", f"0.0.0.0:{PORT}",
        ]  # fmt: skip
        # A fixed command (no user input); "docker" is found on PATH like in a terminal.
        self.process = subprocess.Popen(  # noqa: S603
            command,
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self.answers: queue.Queue = queue.Queue()
        self.log: list[str] = []
        threading.Thread(target=self._read, daemon=True).start()


class Pages:
    """Open a page, run the design checks in both languages, take the shots."""

    def __init__(self, page: Page, failures: Failures, shots: bool, folder: Path, private):
        self.page, self.failures, self.shots, self.folder = page, failures, shots, folder
        self.private = private
        self.seen: dict[str, dict[str, list[str]]] = {}

    def lang(self) -> str:
        return self.page.eval_on_selector(".screen", "s => s.lang")

    def switch(self):
        """The page's own switch: a link that reloads the page in the other language."""
        before = self.lang()
        with self.page.expect_navigation():
            self.page.click("[data-lang-switch]")
        self.page.wait_for_selector(".screen")
        self.failures.check(self.lang() != before, f"the switch changed the language ({before})")

    def scroll_to(self, selector: str | None):
        self.page.evaluate(
            """(sel) => { const c = document.querySelector('.content');
                if (!sel) { c.scrollTop = 0; return; }
                const el = document.querySelector(sel);
                c.scrollTop = el.offsetTop - c.offsetTop - 8; }""",
            selector,
        )
        self.page.wait_for_timeout(150)

    def check(self, name: str, *, scroll: str | None = None, expect: dict | None = None):
        """Both languages (the page starts in English): the design checks, 320 px, the words,
        no personal data; the shots."""
        results = {}
        for _ in range(2):
            self.page.wait_for_selector(".screen")
            lang = self.lang()
            self.scroll_to(scroll)
            problems = self.page.evaluate(CHECK_SCRIPT)
            self.page.set_viewport_size({"width": 320, "height": 720})
            wide = self.page.evaluate("document.documentElement.scrollWidth")
            self.page.set_viewport_size({"width": 360, "height": 720})
            if wide > 320:
                problems.append(f"SC-10: {wide} px wide at a 320 px screen (sideways scrolling)")
            body = self.page.content()
            for value in self.private:
                if value and value in body:
                    problems.append(f"personal data on the page: {value!r}")
            visible = self.page.inner_text("body")
            for key, values in (expect or {}).items():
                filled = {k: v(lang) if callable(v) else v for k, v in values.items()}
                words = w(key, lang, **filled)
                if words not in visible:
                    problems.append(f"missing words {key}: {words!r}")
            results[lang] = problems
            for problem in problems:
                self.failures.append(f"{name} [{lang}] {problem}")
                print(f"  {name} [{lang}]: {problem}")
            if self.shots:
                self.scroll_to(scroll)
                self.page.screenshot(path=str(self.folder / f"{name}-{lang}.png"))
            self.switch()
        self.seen[name] = results
        print(f"  {name}: checked in en + kn ({'pass' if not any(results.values()) else 'FAIL'})")

    def write_sheets(self):
        SHOTS.mkdir(parents=True, exist_ok=True)
        font = ImageFont.load_default(size=22)
        rows = []
        for name, results in self.seen.items():
            en = Image.open(self.folder / f"{name}-en.png")
            kn = Image.open(self.folder / f"{name}-kn.png")
            sheet = Image.new("RGB", (en.width + kn.width + 60, en.height + 70), (233, 236, 239))
            draw = ImageDraw.Draw(sheet)
            draw.text((20, 18), f"{name} · {SCREEN_NAMES[name]}", fill=(26, 28, 30), font=font)
            sheet.paste(en, (20, 60))
            sheet.paste(kn, (en.width + 40, 60))
            sheet.quantize(colors=256, method=Image.Quantize.MEDIANCUT).save(
                SHOTS / f"{name}.png", optimize=True
            )
            problems = [problem for found in results.values() for problem in found]
            ok = "✅ pass" if not problems else "❌ " + "; ".join(problems)
            rows.append(f"| [{name}]({name}.png) | {SCREEN_NAMES[name]} | {ok} |")
        wide = self.folder / "wide.png"
        if wide.exists():
            Image.open(wide).quantize(colors=256, method=Image.Quantize.MEDIANCUT).save(
                SHOTS / "laptop-1280.png", optimize=True
            )
            rows.append(
                "| [laptop-1280](laptop-1280.png) | The same page on a laptop (1280 x 800): "
                "photos left, facts right | ✅ no sideways scrolling |"
            )
        readme = [
            "# The seeker website, built (P4-I01 a home's page, P4-I02 search) — real screenshots",
            "",
            "> **Generated** by `scripts/e2e_seeker.py --shots`. Don't edit; run it again.",
            "",
            "- **What:** the real pages (`/find/`, `/homes/`, `/homes/map/`, `/homes/<id>/`) in "
            "Microsoft Edge at 360 x 720 (a phone), drawn by the server with no script. "
            "Each image: **English (left)**, **Kannada (right)**, switched with the page's own "
            "language link.",
            "- **Data:** fake test data in a temporary test database (made-up homes, numbers and "
            "pictures, processed by the real media pipeline; no real people).",
            "- **Fonts:** this laptop's (Segoe UI / Nirmala UI). Phones use their own (Roboto, "
            "Noto Sans Kannada).",
            "- **Checks:** the design checks of the approved designs (SC-1, 3, 6, 7, 9, 10, 11) "
            "on every screen in both languages, no sideways scrolling at 320 px, the words that "
            "must be there, and no personal data in the page.",
            "- **Compare with:** the approved designs F2-01 to F2-05 and F2-10 in "
            "`docs/screens/designs/F2-seeker-search-call/`.",
            "- **TEMPORARY:** Call / WhatsApp and Report open Help until P4-I04 (the phone code) "
            'and P4-I08 (the report flow) are built; "Tell me when one comes" opens Help until '
            "P4-I14.",
            "",
            "| Screen | What | Checks |",
            "|---|---|---|",
            *rows,
            "",
        ]
        (SHOTS / "README.md").write_text("\n".join(readme), encoding="utf-8", newline="\n")
        print(f"  wrote {len(rows)} sheets to {SHOTS.relative_to(ROOT).as_posix()}")


def day_month(day: date, lang: str = "en") -> str:
    return w("fmt.date", lang, day=day.day, month=w(f"fmt.month.{day.month}", lang))


def media_loads(page: Page, failures: Failures, context):
    """The cover photo shows, and the video's public copy answers from storage."""
    team.wait_until(page, "document.querySelector('.slide img').complete", 30)
    # With srcset, naturalWidth is the slot's width (density-corrected): > 0 = it loaded.
    width, chosen = page.eval_on_selector(
        ".slide img", "img => [img.naturalWidth, img.currentSrc.split('?')[0].split('/').pop()]"
    )
    failures.check(width > 0, f"the cover photo loads from storage ({chosen}, {width} px)")
    # The phone takes the smallest copy that is still sharp: the slot's width x the screen's
    # density (360 px - 2rem at 1.5x = 492 px) -> the 720 px copy, not the 1600 px one.
    need, copies = page.eval_on_selector(
        ".slide img",
        """img => [img.clientWidth * devicePixelRatio, img.srcset.split(',').map(c => {
            const [url, w] = c.trim().split(" ");
            return [url.split('?')[0].split('/').pop(), parseInt(w)];
        })]""",
    )
    sharp = sorted((w, name) for name, w in copies if w >= need)
    best = sharp[0][1] if sharp else max((w, name) for name, w in copies)[1]
    failures.check(
        chosen == best, f"the phone gets the smallest sharp copy ({chosen}; needs {need:.0f} px)"
    )
    src = page.eval_on_selector("video", "v => v.getAttribute('src')")
    answer = context.request.get(src)
    failures.check(
        answer.status == 200 and answer.headers.get("content-type") == "video/mp4",
        f"the video's copy answers ({answer.status} {answer.headers.get('content-type')})",
    )
    failures.check(
        "private" in answer.headers.get("cache-control", ""),
        f"the copy is kept by the phone only ({answer.headers.get('cache-control')})",
    )


def help_opens(page: Page, failures: Failures, pages: Pages):
    """TEMPORARY until P4-I04: the main button opens Help (CSS :target, no script); Close
    closes it. In both languages, with a shot of each."""
    for _ in range(2):
        lang = pages.lang()
        page.click("[data-main]")
        page.wait_for_timeout(200)
        shown = page.eval_on_selector("#help", "s => getComputedStyle(s).display")
        failures.check(shown == "flex", f"Help opens with no script [{lang}] ({shown})")
        if pages.shots:
            page.screenshot(path=str(pages.folder / f"help-{lang}.png"))
        page.click("#help .btn:last-child")
        page.wait_for_timeout(200)
        hidden = page.eval_on_selector("#help", "s => getComputedStyle(s).display")
        failures.check(hidden == "none", f"Close closes Help [{lang}] ({hidden})")
        pages.switch()
    pages.seen["help"] = {"en": [], "kn": []}


def laptop(page: Page, failures: Failures, url: str, folder: Path):
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(url)
    page.wait_for_selector(".screen")
    wide = page.evaluate("document.documentElement.scrollWidth")
    failures.check(wide <= 1280, f"a laptop screen: nothing sideways ({wide} px)")
    photos = page.eval_on_selector(".gallery-block", "e => e.getBoundingClientRect().right")
    facts = page.eval_on_selector(".money", "e => e.getBoundingClientRect().left")
    failures.check(
        photos <= facts, f"a laptop screen: photos left, facts right ({photos}, {facts})"
    )
    page.screenshot(path=str(folder / "wide.png"))
    page.set_viewport_size({"width": 360, "height": 720})


def lighthouse(url: str, folder: Path, failures: Failures, runs: int = 3, name: str = "") -> dict:
    """Lighthouse's own advice: scores vary from run to run, so take the median of 3."""
    npx = shutil.which("npx") or shutil.which("npx.cmd")
    if not npx or not EDGE.exists():
        failures.append("Lighthouse could not run (npx or Edge missing)")
        return {}
    reports = []
    for n in range(runs):
        out = folder / f"lighthouse-{name}{n}.json"
        command = [
            npx, "-y", LIGHTHOUSE, url, "--quiet", "--form-factor=mobile",
            "--only-categories=performance,accessibility,best-practices,seo",
            "--output=json", f"--output-path={out}", "--chrome-flags=--headless=new",
        ]  # fmt: skip
        # A fixed command (no user input); CHROME_PATH points Lighthouse at the installed Edge.
        env = {**os.environ, "CHROME_PATH": str(EDGE)}
        report, why = None, ""
        # On a busy Windows laptop a run sometimes measures nothing (NO_NAVSTART, NO_FCP) or
        # can't stop its browser and writes no report: such a run is tried again (3 tries).
        for _attempt in range(3):
            out.unlink(missing_ok=True)  # never read an earlier run's report
            result = subprocess.run(  # noqa: S603
                command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=600, check=False
            )
            if not out.exists():
                why = f"no report: {result.stderr[-300:]}"
            else:
                found = json.loads(out.read_text(encoding="utf-8"))
                if found["categories"]["performance"]["score"] is not None:
                    report = found
                    break
                why = found.get("runtimeError", {}).get("code", "no score")
            print(f"  Lighthouse run {n + 1} measured nothing ({why}); trying again")
            time.sleep(10)  # let the last browser finish closing (its temporary folder)
        if report is None:
            failures.append(f"Lighthouse measured nothing in 3 tries ({why})")
            return {}
        reports.append(report)
    reports.sort(key=lambda r: r["categories"]["performance"]["score"])
    report = reports[len(reports) // 2]
    keep = os.environ.get("LIGHTHOUSE_REPORT")  # a path: keep the median report there
    if keep:
        Path(keep).write_text(json.dumps(report), encoding="utf-8")
    scores = {k: v["score"] for k, v in report["categories"].items()}
    audits = report["audits"]
    metrics = {
        name: audits[name]["displayValue"].replace(chr(0xA0), " ")
        for name in ("first-contentful-paint", "largest-contentful-paint", "total-blocking-time",
                     "cumulative-layout-shift", "speed-index", "total-byte-weight")
    }  # fmt: skip
    every = [r["categories"]["performance"]["score"] for r in reports]
    print(f"  Lighthouse {report['lighthouseVersion']}: performance runs {every}")
    print(f"  median: {scores}; {metrics}")
    failures.check(
        scores.get("performance", 0) >= LIGHTHOUSE_MIN_PERFORMANCE,
        f"Lighthouse mobile performance >= 80 (median {scores.get('performance')})",
    )
    return {
        "version": report["lighthouseVersion"],
        "performance_runs": every,
        "median_scores": scores,
        "median_metrics": metrics,
    }


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Kannada on a Windows console
    shots = "--shots" in argv
    failures = Failures()
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as folder_name:
        folder = Path(folder_name)
        print("Starting the live test server (temporary DB + bucket)…")
        server = Server()
        try:
            ready = server.expect("ready")
            homes, private = ready["homes"], ready["private"]
            url = {key: f"{ORIGIN}/homes/{public_id}/" for key, public_id in homes.items()}
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel="msedge", headless=True)
                context = browser.new_context(
                    viewport={"width": 360, "height": 720},
                    device_scale_factor=1.5,
                    is_mobile=True,
                    has_touch=True,
                    locale="en-IN",
                    timezone_id="Asia/Kolkata",
                )
                page = context.new_page()
                page.on("pageerror", lambda error: errors.append((page.url, str(error))))
                page.on(
                    "console", lambda m: m.type == "error" and errors.append((page.url, m.text))
                )
                pages = Pages(page, failures, shots, folder, private)
                free_from = date.today() + timedelta(days=23)

                print("Home A: everything known, photos + video, Call + WhatsApp")
                page.goto(url["A"])
                media_loads(page, failures, context)
                pages.check(
                    "F2-04",
                    expect={
                        "listing.rent": {"amount": "22,000"},
                        "listing.move_in": {"amount": "1,55,500"},
                        "listing.by_owner": {},
                        "listing.call_owner": {},
                        "listing.whatsapp": {},
                        "trust.owner_call": {"when": lambda lang: w("fmt.days_ago", lang, n=2)},
                    },
                )
                free = w("availability.available_from", date=day_month(free_from))
                failures.check(free in page.inner_text("body"), f"the date in words: {free}")
                pages.check("F2-05", scroll=".sec", expect={"listing.section.costs": {}})
                pages.check("F2-05-place", scroll=".area", expect={"listing.report": {}})
                help_opens(page, failures, pages)

                print("Home B: a lease through a broker; the answer 6 days old")
                page.goto(url["B"])
                pages.check(
                    "F2-04-broker",
                    expect={
                        "listing.lease_only": {"amount": "5,00,000"},
                        "listing.by_broker": {"amount": "15,000"},
                        "listing.call_broker": {},
                        "trust.field_visit": {"when": lambda lang: w("fmt.days_ago", lang, n=6)},
                    },
                )
                failures.check(page.query_selector(".box.trust.warn") is not None, "B is amber")

                print("Home C: a caretaker; no number and no photos allowed")
                page.goto(url["C"])
                pages.check(
                    "F2-04-help",
                    expect={"listing.by_caretaker": {}, "listing.no_photos": {}, "help.title": {}},
                )
                body = page.inner_text("body")
                failures.check(w("listing.call_caretaker") not in body, "C has no Call button")

                print("Home D: the answer is 8 days old")
                answer = page.goto(url["D"])
                failures.check(answer.status == 404, f"D answers 404 ({answer.status})")
                pages.check("F2-gone", expect={"seeker.gone.title": {}, "seeker.gone.ask": {}})

                print("Search: the start, the results, the map, no match (P4-I02)")
                page.goto(f"{ORIGIN}/find/?lang=en")
                pages.check("F2-01", expect={"seeker.start.title": {}, "seeker.start.show": {}})
                # The real flow with no script: tap two chips, then the button.
                page.goto(f"{ORIGIN}/find/?lang=en")
                page.click("label[for=bhk-2bhk]")
                page.click("label[for=max-rent-25000]")
                with page.expect_navigation():
                    page.click("[data-main]")
                failures.check(
                    "/homes/?type=rent&bhk=2bhk&max=25000" in page.url,
                    f"the form's address: {page.url}",
                )
                pages.check(
                    "F2-02",
                    expect={
                        "seeker.results.title_one": {},
                        "listing.rent": {"amount": "22,000"},
                        "listing.move_in": {"amount": "1,55,500"},
                        "seeker.results.see": {},
                    },
                )
                page.goto(f"{ORIGIN}/find/?lang=en")
                page.click("label[for=type-lease]")
                failures.check(
                    page.is_visible("label[for=max-lease-1000000]")
                    and not page.is_visible("label[for=max-rent-25000]"),
                    "the budget chips follow Lease (lakh amounts, no rent amounts)",
                )
                page.goto(f"{ORIGIN}/find/more/?type=rent&bhk=2bhk&lang=en")
                pages.check(
                    "F2-01-more", expect={"seeker.start.deposit": {}, "seeker.start.who": {}}
                )
                page.goto(f"{ORIGIN}/homes/map/?type=rent&lang=en")
                circles = page.eval_on_selector_all("circle.spot", "c => c.length")
                failures.check(circles >= 1, f"the map draws a circle per cell ({circles})")
                pages.check("F2-03", expect={"seeker.map.note": {}, "map.credit": {}})
                page.goto(f"{ORIGIN}/homes/?type=rent&bhk=2bhk&max=15000&lang=en")
                pages.check(
                    "F2-10",
                    expect={
                        "seeker.empty.title": {},
                        "seeker.empty.alert": {},
                        "seeker.empty.option_up_to": {
                            "amount": "₹25,000",
                            "homes": lambda lang: w("seeker.map.count_one", lang),
                        },
                    },
                )

                print("A laptop screen")
                laptop(page, failures, url["A"], folder)
                # The "not shown now" page answers 404 on purpose: the browser logs that.
                errors = [e for e in errors if not (e[0].startswith(url["D"]) and "404" in e[1])]
                failures.check(not errors, f"no errors in the browser: {errors}")
                browser.close()

            print("Lighthouse (mobile, simulated slow 4G) on home A")
            scores = {"home A": lighthouse(url["A"] + "?lang=en", folder, failures)}
            print("Lighthouse (mobile, simulated slow 4G) on the results")
            scores["results"] = lighthouse(
                # No "&" in the address: npx.cmd runs through cmd.exe, where "&" splits commands.
                f"{ORIGIN}/homes/?type=rent",
                folder,
                failures,
                name="results-",
            )
            if shots:
                pages.write_sheets()
                if all(scores.values()):
                    (SHOTS / "lighthouse.json").write_text(
                        json.dumps(scores, indent=2) + "\n", encoding="utf-8", newline="\n"
                    )
        finally:
            code = server.stop()
            failures.check(code == 0, f"the test server stopped cleanly (exit {code})")
    print()
    print("RESULT:", "pass" if not failures else f"{len(failures)} failure(s)")
    for failure in failures:
        print(" -", failure)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
