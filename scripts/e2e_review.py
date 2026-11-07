"""End-to-end test of the simple review screen (/review/, P3-I11) in Microsoft Edge at phone size.

Usage (repository root; Docker running; the venv from docs/screens/designs/README.md):
    .venv-design\\Scripts\\python scripts\\e2e_review.py           # the test
    .venv-design\\Scripts\\python scripts\\e2e_review.py --shots   # + screenshots for the docs

What it does:
1. Starts a live test server in a one-off web container (apps/review/tests/e2e_serve.py): a
   temporary test database with the HSR areas, a Field team member who "captured" 5 homes (real
   photos, a video, board photos and a voice note, processed by the media pipeline into a
   temporary bucket) and a reviewer. The dev database `tolet` is never touched.
2. Drives Edge at 360 x 720 through the F5 flow, one home at a time, the oldest first:
   A: warnings (the same photo elsewhere, a photo 1.1 km away), photos and the video, the board
      photo (logged), the voice note's play button (logged; the sound really plays), More ->
      record a paper check, then Show to seekers;
   B: the owner's answer is 9 days old -> F5-08 -> Call the owner (the number: an audited Show)
      -> "Is it still free?" Yes -> Show to seekers;
   C: a blurry photo -> Send back (a reason is needed; the network cut once: nothing lost);
   D: Reject (final); E: another home 5 m away -> More -> rented? No -> Remove (the reviewer's
   role allows only "the owner took it off") -> nothing left.
3. Checks what the server holds: every home's state and reason, the check, the fresh answer,
   and the audit (every action by the reviewer; the views of the board photo, the voice note
   and the number logged; no phone number in the audit).
4. On every screen, in English and in Kannada: the design checks of the approved designs
   (docs/screens/designs/_src/kit.js checkScreen: SC-1, 3, 6, 7, 9, 10, 11) and no sideways
   scrolling at 320 px wide.
5. --shots: one image per screen (English | Kannada) in docs/screens/p3-i11-review/.
Exits with 1 if anything fails.
"""

from __future__ import annotations

import queue
import secrets
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import e2e_team_app as team
from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import Page, sync_playwright

ROOT = team.ROOT
PORT = 8011
ORIGIN = f"http://localhost:{PORT}"
SHOTS = ROOT / "docs" / "screens" / "p3-i11-review"
w, wait_until, Failures = team.w, team.wait_until, team.Failures
SCREEN_NAMES = {
    "signin": "Team sign-in (the reviewer's role)",
    "F5-01": "Homes to check: how many wait, the oldest first",
    "F5-02": "One home: warnings first, big photos, the three decisions",
    "F5-03": "One home, scrolled: the facts, the voice note's play button, costs, More",
    "F5-07": "More: the rare actions, kept out of the way",
    "F5-10": "Record a check: what was checked, the result, the paper",
    "F5-06": "Done: straight to the next home",
    "F5-08": "The owner's answer is too old to show: call the owner",
    "F5-09": "Call the owner: the number (an audited Show), then 'Is it still free?'",
    "F5-04": "Send back to fix: a reason chip and a note",
    "F5-04-voice": "Send back to fix, with a spoken note kept (Play, Delete) and a typed one",
    "F5-05": "Reject: one reason, and it can't be undone",
    "F5-12": "Owner says it's rented: it can't be undone",
    "F5-11": "Remove: the reasons the reviewer's role allows",
    "F5-01-empty": "Homes to check: nothing waiting",
}


class Server(team.Server):
    """The review screen's live test server (apps/review/tests/e2e_serve.py)."""

    def __init__(self, user: str, password: str):
        command = [
            "docker", "compose", "run", "--rm", "-T", "-p", f"127.0.0.1:{PORT}:{PORT}",
            "-e", "REVIEW_E2E_SERVE=1", "-e", f"REVIEW_E2E_ORIGIN={ORIGIN}",
            "-e", f"REVIEW_E2E_USER={user}", "-e", f"REVIEW_E2E_PASSWORD={password}",
            "web", "pytest", "apps/review/tests/e2e_serve.py", "-p", "no:cacheprovider",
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


class Screens(team.Screens):
    def check(self, screen_id: str, name: str | None = None, prepare=None):
        """The design checks in English and Kannada (+ 320 px), and the shots. `name`: the
        design this state shows (F5-03 is F5-02 scrolled); `prepare` runs after each redraw."""
        name = name or screen_id
        self.wait(screen_id)
        self.page.wait_for_timeout(150)
        results = {}
        for _ in range(2):
            if prepare:
                prepare()
            lang = self.lang()
            problems = self.page.evaluate(team.CHECK_SCRIPT)
            self.page.set_viewport_size({"width": 320, "height": 720})
            wide = self.page.evaluate("document.documentElement.scrollWidth")
            self.page.set_viewport_size({"width": 360, "height": 720})
            if wide > 320:
                problems.append(f"SC-10: {wide} px wide at a 320 px screen (sideways scrolling)")
            results[lang] = problems
            for problem in problems:
                self.failures.append(f"{name} [{lang}] {problem}")
                print(f"  SC {name} [{lang}]: {problem}")
            if self.shots:
                if prepare:
                    prepare()
                self.page.screenshot(path=str(self.folder / f"{name}-{lang}.png"))
            self.toggle()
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
        readme = [
            "# The simple review screen, built (P3-I11) — real screenshots",
            "",
            "> **Generated** by `scripts/e2e_review.py --shots`. Don't edit; run it again.",
            "",
            "- **What:** the real `/review/` screen in Microsoft Edge at 360 x 720, driven through "
            "five homes by the end-to-end test. Each image: **English (left)**, **Kannada "
            "(right)**, the same state.",
            "- **Data:** fake test data in a temporary test database (made-up homes, numbers and "
            "pictures; no real people).",
            "- **Fonts:** this laptop's (Segoe UI / Nirmala UI). Phones use their own (Roboto, "
            "Noto Sans Kannada).",
            "- **Checks:** the design checks of the approved designs (SC-1, 3, 6, 7, 9, 10, 11) "
            "on every screen in both languages, plus no sideways scrolling at 320 px.",
            "- **Compare with:** the approved designs in `docs/screens/designs/F5-simple-review/` "
            "(F5-09 … F5-12 are new: the call, a check, remove and rented; ADR-0006 §8).",
            "",
            "| Screen | What | Checks |",
            "|---|---|---|",
            *rows,
            "",
        ]
        (SHOTS / "README.md").write_text("\n".join(readme), encoding="utf-8", newline="\n")
        print(f"  wrote {len(rows)} sheets to {SHOTS.relative_to(ROOT).as_posix()}")


# ---- Helpers -------------------------------------------------------------------------------------


def state(page: Page) -> dict:
    return page.evaluate("window.toletReview.state()")


def text(page: Page) -> str:
    return page.inner_text(".screen")


def tap(page: Page, action: str, **data):
    selector = f'[data-action="{action}"]' + "".join(f'[data-{k}="{v}"]' for k, v in data.items())
    page.click(selector)


def wait_view(page: Page, view: str, timeout: float = 20):
    wait_until(page, f"window.toletReview.state().view === '{view}'", timeout)


def scroll_to_facts(page: Page):
    """F5-03 = F5-02 scrolled to the price: the facts, the voice note, the costs."""
    page.eval_on_selector(".content .fact-big", "e => e.scrollIntoView({block: 'start'})")


def big_picture_loaded(page: Page) -> bool:
    return page.evaluate(
        "(() => { const i = document.querySelector('.photo.big img');"
        " return Boolean(i && i.complete && i.naturalWidth > 0); })()"
    )


# ---- The flow, one home at a time ---------------------------------------------------------------


def home_a(page: Page, s: Screens, f: Failures, homes: dict):
    print("Home A: warnings, photos, the board photo, the voice note, a check, Show to seekers")
    tap(page, "start")
    wait_view(page, "home")
    f.check(state(page)["home"] == homes["A"], "Start checking opens the longest-waiting home")
    body = text(page)
    f.check(w("review.home.position", n=1, total=5) in body, "Home 1 of 5")
    f.check(w("review.warn.same_photo") in body, "warning: the same photo is on another home")
    far = w("review.warn.far_photo", distance=w("fmt.km", n="1.1"))
    f.check(far in body, f"warning: {far}")
    wait_until(page, "document.querySelector('.photo.big img') !== null")
    page.wait_for_timeout(500)
    f.check(big_picture_loaded(page), "the big photo loads from storage (the CSP allows it)")
    s.check("F5-02")
    tiles = page.query_selector_all('[data-action="pick"]')
    f.check(len(tiles) == 5, f"4 photos and the video as tiles ({len(tiles)})")
    tiles[1].click()
    f.check(
        state(page)["picked"] == tiles[1].get_attribute("data-id"), "a tile shows its photo big"
    )
    page.click('.tile[aria-label^="' + w("choice.media_kind.clip") + '"]')
    f.check(page.query_selector(".photo.big video") is not None, "the video tile plays the video")
    tap(page, "board")
    wait_until(page, "window.toletReview.state().boardOpen === true")
    src = page.get_attribute(".photo.big img", "src") or ""
    f.check("/private/derived/" in src, "the board photo comes as a logged, private link")
    page.wait_for_timeout(500)
    f.check(big_picture_loaded(page), "the board photo shows")

    print("  the voice note's play button")
    s.check("F5-02", name="F5-03", prepare=lambda: scroll_to_facts(page))
    note = w("review.home.note", seconds=4)
    f.check(note in text(page), f"the voice note's button: {note}")
    typed = "The owner's son shows the home <b>after 6 pm</b>."
    f.check(
        typed in text(page)
        and not page.evaluate(
            "[...document.querySelectorAll('.screen b')].some(b => b.textContent === 'after 6 pm')"
        ),
        "the teammate's typed note shows as plain words (its markup is not run)",
    )
    page.click('[data-action="voice"]')
    try:
        wait_until(page, "(window.toletReview.audio()?.time || 0) > 0.5", 15)
        f.check(True, "the voice note plays (half a second heard)")
    except TimeoutError:
        f.check(False, f"the voice note plays: {page.evaluate('window.toletReview.audio()')}")
    f.check(w("voice.stop") in text(page), "while it plays, the button says Stop")
    page.click('[data-action="voice"]')
    f.check(state(page)["playing"] is False, "Stop stops it")

    print("  More -> Record a check")
    tap(page, "more")
    wait_view(page, "more")
    s.check("F5-07")
    tap(page, "check")
    wait_view(page, "check")
    tap(page, "check_now")
    f.check(w("capture.choose_first") in text(page), "a check needs its answers first")
    tap(page, "form", field="level", value="l2_document_checked")
    tap(page, "form", field="result", value="passed")
    f.check(w("review.check.paper") in text(page), "a paper that was right: which paper?")
    s.check("F5-10")
    tap(page, "form", field="document_type", value="e_khata")
    tap(page, "check_now")
    wait_view(page, "home")
    f.check(w("review.check.saved") in text(page), "back on the home: Check saved.")

    tap(page, "approve")
    wait_view(page, "done")
    body = text(page)
    f.check(w("review.done.title") in body, "Done! Seekers can see it now.")
    f.check(w("review.done.left", n=4) in body, "4 more waiting")
    s.check("F5-06")


def home_b(page: Page, s: Screens, f: Failures, homes: dict):
    print("Home B: the answer is 9 days old -> call the owner -> still free -> Show")
    tap(page, "next")
    wait_view(page, "home")
    f.check(state(page)["home"] == homes["B"], "Next home = the next longest-waiting")
    f.check(w("review.warn.old_answer", n=9) in text(page), "warning first: 9 days old")
    tap(page, "approve")
    wait_view(page, "too_old")
    s.check("F5-08")
    tap(page, "call")
    wait_view(page, "call")
    body = text(page)
    f.check("+91 90000 00012" in body, "the owner's number, after the audited Show")
    link = page.get_attribute('a[href^="tel:"]', "href")
    f.check(link == "tel:+919000000012", f"Call now opens the dialler with it ({link})")
    s.check("F5-09")
    page.click('a[href^="tel:"]')
    f.check(page.evaluate("window.__dialled") == "tel:+919000000012", "the dialler was asked")
    tap(page, "still_free")
    wait_view(page, "home")
    body = text(page)
    f.check(w("review.call.saved") in body, "the owner's fresh answer is saved")
    f.check(w("review.warn.old_answer", n=9) not in body, "the old-answer warning is gone")
    f.check(not state(page)["hasPhone"], "the number is not kept after the call screen")
    tap(page, "approve")
    wait_view(page, "done")
    f.check(w("review.done.left", n=3) in text(page), "shown: 3 more waiting")


def home_c(page: Page, s: Screens, f: Failures, homes: dict, context):
    print("Home C: a blurry photo -> Send back (the network cut once)")
    tap(page, "next")
    wait_view(page, "home")
    blurry = w("quality.blurry", room=w("choice.room.bedroom"))
    f.check(blurry in text(page), f"warning: {blurry}")
    tap(page, "send_back")
    wait_view(page, "fix")
    tap(page, "send_back_now")
    f.check(w("capture.choose_first") in text(page), "Send back needs a reason first")
    s.check("F5-04")
    tap(page, "reason", value="media_problem")
    page.fill('[data-field="note"]', "Take the bedroom photo again, it is blurry.")
    spoken_note(page, s, f)
    context.set_offline(True)
    tap(page, "send_back_now")
    page.wait_for_selector(f"text={w('error.network')}")
    f.check(state(page)["view"] == "fix", "no internet: the form stays, with what was typed")
    f.check(
        page.input_value('[data-field="note"]') == "Take the bedroom photo again, it is blurry.",
        "the note is still there",
    )
    f.check(state(page)["recording"] is not None, "and the spoken note is kept too")
    context.set_offline(False)
    tap(page, "send_back_now")
    wait_view(page, "done")
    body = text(page)
    f.check(w("review.done.sent_back") in body, "Sent back to the team to fix.")
    f.check(w("review.done.left", n=2) in body, "2 more waiting")


def spoken_note(page: Page, s: Screens, f: Failures):
    """P3-I17: F5-04's "Hold to speak" (a fake microphone 'hears' a made-up sound file); the
    note is kept on the screen, plays back, and goes with Send back."""
    hold = page.locator('[data-action="voice_hold"]')
    f.check(hold.count() == 1 and w("voice.hold") in text(page), "F5-04 offers Hold to speak")
    team.hold_mic(page, 3)
    page.wait_for_selector('[data-action="my_voice"]', timeout=10000)
    kept = state(page)["recording"] or {}
    f.check(2 <= kept.get("seconds", 0) <= 3.6, f"the spoken note is kept on the screen ({kept})")
    saved = w("voice.saved", seconds=max(1, round(kept.get("seconds", 0))))
    f.check(saved in text(page), f"'{saved}' shows, with Play and Delete")
    f.check(
        page.input_value('[data-field="note"]') == "Take the bedroom photo again, it is blurry.",
        "the typed note stays when the spoken one is kept",
    )
    s.check("F5-04", name="F5-04-voice")
    page.click('[data-action="my_voice"]')
    try:
        team.wait_until(page, "(window.toletReview.audio() || {time: 0}).time > 0.3", 15)
        f.check(True, "the reviewer hears their spoken note before sending it")
    except TimeoutError:
        f.check(False, f"the spoken note plays back: {page.evaluate('window.toletReview.audio()')}")
    page.click('[data-action="my_voice"]')
    f.check(page.evaluate("window.toletReview.audio()") is None, "Stop stops it")


def home_d(page: Page, s: Screens, f: Failures):
    print("Home D: Reject")
    tap(page, "next")
    wait_view(page, "home")
    tap(page, "reject")
    wait_view(page, "reject")
    tap(page, "reason", value="bait_or_fake")
    s.check("F5-05")
    tap(page, "reject_now")
    wait_view(page, "done")
    f.check(w("review.done.rejected") in text(page), "Rejected. Seekers will not see it.")


def home_e(page: Page, s: Screens, f: Failures):
    print("Home E: another home 5 m away -> rented? No -> Remove")
    tap(page, "next")
    wait_view(page, "home")
    same = w("review.warn.same_place", bhk="1 BHK")
    f.check(same in text(page), f"warning: {same}")
    tap(page, "more")
    wait_view(page, "more")
    page.go_back()  # the phone's own Back button
    wait_view(page, "home")
    f.check(True, "the phone's Back goes from More back to the home")
    tap(page, "more")
    wait_view(page, "more")
    tap(page, "rented")
    wait_view(page, "rented")
    s.check("F5-12")
    tap(page, "back")
    wait_view(page, "home")
    tap(page, "more")
    wait_view(page, "more")
    tap(page, "remove")
    wait_view(page, "remove")
    reasons = [
        x.get_attribute("data-value") for x in page.query_selector_all('[data-action="reason"]')
    ]
    f.check(reasons == ["owner_withdrew"], f"a reviewer may remove only for the owner ({reasons})")
    tap(page, "reason", value="owner_withdrew")
    s.check("F5-11")
    tap(page, "remove_now")
    wait_view(page, "done")
    body = text(page)
    f.check(w("review.done.closed") in body, "Done. This home is off To-Let now.")
    f.check(w("review.done.none_left") in body, "No more homes waiting.")
    tap(page, "list")
    wait_view(page, "queue")
    f.check(w("review.queue.empty") in text(page), "the list says nothing is waiting")
    s.check("F5-01-empty")


def check_server(report: dict, f: Failures, user: str):
    homes = report["homes"]
    expected = {
        "A": ("published", "", "l2_document_checked"),
        "B": ("published", "", "none"),
        "C": ("needs_correction", "media_problem", "none"),
        "D": ("rejected", "bait_or_fake", "none"),
        "E": ("removed", "owner_withdrew", "none"),
        "F": ("published", "", "none"),
    }
    for key, (publication, reason, level) in expected.items():
        got = homes.get(key, {})
        f.check(
            (got.get("state"), got.get("reason"), got.get("level")) == (publication, reason, level),
            f"home {key} on the server: {publication} {reason} {level} ({got})",
        )
    f.check(homes["B"]["confirmed_by"] == "ops_call", "home B: the fresh answer is our team's call")
    audit = report["audit"]
    mine = [row for row in audit if row["actor"] == user]
    count = {action: sum(1 for row in mine if row["action"] == action) for action in team_actions()}
    f.check(count["listing.start_review"] == 5, f"5 reviews started by the reviewer ({count})")
    f.check(count["listing.verify"] == 1, "one check recorded")
    f.check(count["listing.confirm_availability"] == 1, "one fresh answer recorded")
    f.check(count["pii.view"] == 1, "the owner's number shown once, and logged")
    f.check(count["media.view_board"] >= 1, "the board photo's view logged")
    f.check(count["media.view_voice"] >= 1, "the voice note's play logged")
    sent_back = [row for row in mine if row["action"] == "listing.request_correction"]
    f.check(
        sent_back and sent_back[0]["note"] == "Take the bedroom photo again, it is blurry.",
        "the note for the team is with the Send back",
    )
    spoken = report["spoken"]
    f.check(len(spoken) == 1, f"one spoken note on the server, sent once ({spoken})")
    note = spoken[0] if spoken else {}
    f.check(
        (note.get("home"), note.get("by"), note.get("status")) == ("C", user, "ready"),
        f"the spoken note: home C, by the reviewer, ready ({note})",
    )
    f.check(note.get("public") is False, "the spoken note is never public")
    f.check(2 <= (note.get("duration") or 0) <= 3.6, f"about 3 s long ({note.get('duration')})")
    loudest = note.get("loudest_db")
    f.check(loudest is not None and loudest > -40, f"it has sound ({loudest} dB; 0 = the loudest)")
    f.check(
        sent_back and sent_back[0]["changes"].get("voice_note") == note.get("id"),
        "the Send back names that spoken note",
    )
    phone_rows = [row for row in mine if row["action"] == "pii.view"]
    f.check(
        phone_rows and phone_rows[0]["changes"].get("fields") == ["phone"],
        "the Show of the number logs the field name only",
    )
    f.check(
        report["phones_in_audit"] == [],
        f"no phone number in the audit ({report['phones_in_audit']})",
    )
    others = {row["actor"] for row in audit if row["action"] != "listing.submit"} - {user}
    f.check(not others, f"every logged action was the reviewer's ({others})")


def team_actions() -> list[str]:
    return [
        "listing.start_review",
        "listing.verify",
        "listing.confirm_availability",
        "pii.view",
        "media.view_board",
        "media.view_voice",
    ]


def main(argv: list[str]) -> int:
    shots = "--shots" in argv
    failures = Failures()
    user, password = "e2e-asha", secrets.token_urlsafe(16)
    with tempfile.TemporaryDirectory() as folder_name:
        folder = Path(folder_name)
        print("Starting the live test server (temporary DB + bucket, 6 made-up homes)…")
        server = Server(user, password)
        try:
            homes = server.expect("ready", timeout=480)["homes"]
            with sync_playwright() as playwright:
                # Chrome's normal autoplay rule (sound only after a tap on the site), as on a
                # phone: the voice note must play after the tap + the logged call.
                browser = playwright.chromium.launch(
                    channel="msedge",
                    headless=True,
                    args=[
                        # A fake microphone that "hears" a made-up sound file (P3-I17), no prompt.
                        "--use-fake-device-for-media-stream",
                        "--use-fake-ui-for-media-stream",
                        f"--use-file-for-fake-audio-capture={team.make_voice(folder)}",
                    ],
                )
                context = browser.new_context(
                    viewport={"width": 360, "height": 720},
                    device_scale_factor=1.5,
                    is_mobile=True,
                    has_touch=True,
                    locale="en-IN",
                    timezone_id="Asia/Kolkata",
                    permissions=["microphone"],
                )
                context.add_init_script(team.NO_DIALLER)
                page = context.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda error: errors.append(f"{error} {error.stack or ''}"))
                page.on("console", lambda m: m.type == "error" and errors.append(m.text))
                network: list[str] = []  # for the report when something goes wrong
                page.on(
                    "response", lambda r: network.append(f"{r.status} {r.request.method} {r.url}")
                )
                page.on(
                    "requestfailed",
                    lambda r: network.append(f"FAILED {r.method} {r.url} {r.failure}"),
                )
                screens = Screens(page, failures, shots, folder)

                try:
                    run_flow(page, screens, failures, homes, context, server, (user, password))
                except Exception:
                    shown = " / ".join(text(page)[:600].splitlines())
                    print("  the screen now:", state(page), "|", shown)
                    for error in errors:
                        print("  browser:", error)
                    for line in network[-15:]:
                        print("  network:", line)
                    raise
                for error in errors:
                    # Chrome logs every refused or offline request as "Failed to load
                    # resource"; the offline step causes one on purpose.
                    if "Failed to load resource" in error:
                        continue
                    failures.append(f"browser error: {error}")
                if shots:
                    screens.write_sheets()
                browser.close()
        finally:
            code = server.stop()
        failures.check(code == 0, f"the test server stopped cleanly (exit {code})")
    print()
    if failures:
        print(f"RESULT: {len(failures)} problem(s)")
        for failure in failures:
            print(" -", failure)
        return 1
    print(
        "RESULT: the F5 review flow works (show, call + still free, send back offline-safe, "
        "reject, remove), every view logged; every screen passes in English and Kannada"
    )
    return 0


def run_flow(page: Page, s: Screens, f: Failures, homes: dict, context, server, login):
    user, password = login
    print("Sign in")
    page.goto(f"{ORIGIN}/review/")
    s.wait("signin")
    page.fill('[data-field="username"]', user)
    page.fill('[data-field="password"]', "wrong-password")
    page.click('[data-action="signin"]')
    page.wait_for_selector(f"text={w('error.wrong_password')}")
    s.check("signin")
    page.fill('[data-field="password"]', password)
    page.click('[data-action="signin"]')
    s.wait("F5-01")
    body = text(page)
    f.check(w("review.queue.count", n=5) in body, "5 homes are waiting")
    f.check(
        w("review.queue.added_by", staff="Priya", when=w("fmt.just_now")) in body,
        "each row says who added it and when",
    )
    s.check("F5-01")

    home_a(page, s, f, homes)
    home_b(page, s, f, homes)
    home_c(page, s, f, homes, context)
    home_d(page, s, f)
    home_e(page, s, f)
    check_server(server.ask("report", "report"), f, user)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv[1:]))
