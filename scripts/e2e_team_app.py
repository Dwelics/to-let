"""End-to-end test of the team's offline phone app (/team/, P3-I10) in Microsoft Edge at phone size.

Usage (repository root; Docker running; the venv from docs/screens/designs/README.md):
    .venv-design\\Scripts\\python scripts\\e2e_team_app.py           # the test
    .venv-design\\Scripts\\python scripts\\e2e_team_app.py --shots   # + screenshots for the docs

What it does:
1. Starts a live test server in a one-off web container (apps/capture/tests/e2e_serve.py): a
   temporary test database with the HSR areas and one Field team member, and a temporary
   bucket. The dev database `tolet` is never touched.
2. Drives Edge at 360 x 720 (touch, the phone location faked in HSR Sector 2, a fake microphone
   that "hears" a made-up sound file) through the whole F1 flow: sign in -> board photo -> pin
   -> number + call -> the 11 owner's answers -> photos (a blurry one is caught) -> a voice note
   ("Hold to speak", a too-short tap, Play/Stop) + a typed note -> check -> Send. Halfway
   through the photos the network is cut: the photos and the voice note wait, Send shows "No
   internet", the app is reopened offline (service worker + IndexedDB), and when the network
   is back the queue sends everything by itself.
   A second board shows the "ask the owner first" screen (F1-23) after the server withdraws
   the photo permission; its voice note is recorded, sent, deleted (gone from the server too)
   and recorded again; then it sends online (F1-21). A third board: the owner says No to
   photos, and the voice note still goes (our teammate's own words, P3-I14).
3. Checks what the server holds: the home, the owner's number (last 4 digits), every answer,
   the 4 spoken permissions, the call's availability answer, the board photo + 3 photos ready,
   the voice note (ready, private, never public, with sound, and its copy plays in the
   browser), "sent" state, and an audit without the number. And that the phone forgot the draft.
4. On every screen, in English and in Kannada: the design checks of the approved designs
   (docs/screens/designs/_src/kit.js checkScreen: SC-1, 3, 5, 6, 7, 9, 10, 11) and no sideways
   scrolling at 320 px wide.
5. --shots: one image per screen (English | Kannada) in docs/screens/p3-i10-team-app/.
Exits with 1 if anything fails.
"""

from __future__ import annotations

import io
import json
import math
import os
import queue
import secrets
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_copy_deck
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PORT = 8010
ORIGIN = f"http://localhost:{PORT}"
SHOTS = ROOT / "docs" / "screens" / "p3-i10-team-app"
KIT = ROOT / "docs" / "screens" / "designs" / "_src" / "kit.js"
HSR_SECTOR_2 = {"latitude": 12.9088805, "longitude": 77.6483163, "accuracy": 8}  # OSM label point
WORDS, _ = check_copy_deck.read_deck(check_copy_deck.DECK.read_text(encoding="utf-8"))
# The design kit marks icons with .ms (an icon font); the app draws them as SVG (.ic). Inside the
# street map (P3-I15) Leaflet keeps tiles beyond the edges, clipped by the map's box: only the map
# box itself counts for "sticks out" and "below the fold".
CHECK_SCRIPT = (
    "(() => {\n"
    + KIT.read_text(encoding="utf-8")
    .replace('b.querySelector(".ms")', 'b.querySelector(".ms, .ic")')
    .replace(
        'screen.querySelectorAll("*").forEach((n) => {',
        'screen.querySelectorAll("*").forEach((n) => {\n'
        '    if (n.parentElement && n.parentElement.closest(".leaflet-container")) return;',
    )
    + "\nreturn checkScreen(document.querySelector('.screen'));\n})()"
)
if "leaflet-container" not in CHECK_SCRIPT or ".ms, .ic" not in CHECK_SCRIPT:
    raise SystemExit("docs/screens/designs/_src/kit.js changed: update CHECK_SCRIPT")
TILES = "https://tile.openstreetmap.org/"
BROWSER_ERRORS: list[str] = []  # page errors and console errors, for the report and for debugging
# Tiles kept by the service worker (OSM's policy forbids offline use: must stay empty).
CACHED_TILES = """async (prefix) => {
  const found = [];
  for (const name of await caches.keys()) {
    for (const request of await (await caches.open(name)).keys()) {
      if (request.url.startsWith(prefix)) found.push(request.url);
    }
  }
  return found;
}"""
# What the phone still holds of a draft (IndexedDB), after Send.
ON_THE_PHONE = """ref => new Promise((ok) => {
  const open = indexedDB.open('tolet-team');
  open.onsuccess = () => {
    const tx = open.result.transaction(['drafts', 'files']);
    const draft = tx.objectStore('drafts').get(ref);
    const files = tx.objectStore('files').getAll();
    tx.oncomplete = () =>
      ok({draft: draft.result || null, files: files.result.filter((f) => f.ref === ref).length});
  };
})"""
# Headless Edge has no dialler: a tel: link would leave the next tap swallowed. Note the number
# the Call button dials instead (the app's own click handler still runs).
NO_DIALLER = """document.addEventListener('click', (event) => {
  const link = event.target.closest('a[href^="tel:"]');
  if (link) { window.__dialled = link.getAttribute('href'); event.preventDefault(); }
}, true);"""
SCREEN_NAMES = {
    "signin": "Team sign-in",
    "F1-01": "Homes you are adding",
    "F1-02": "At the board 1/3: the board photo",
    "F1-03": "At the board 2/3: the pin from the phone's location, on the street map",
    "F1-03-move": "At the board 2/3: moving the pin (the map moves under it)",
    "F1-04": "At the board 3/3: call the number on the board",
    "F1-05": "Owner's answers 1/11: who put up the board?",
    "F1-06": "Owner's answers 2/11: rent or lease, and the money",
    "F1-07": "Owner's answers 3/11: when is it free?",
    "F1-08": "Owner's answers 4/11: what kind of home?",
    "F1-09": "Owner's answers 5/11: who can live here?",
    "F1-10": "Owner's answers 6/11: food and pets",
    "F1-11": "Owner's answers 7/11: water and parking",
    "F1-12": "Owner's answers 8/11: other costs",
    "F1-13": "Owner's answers 9/11: rules for leaving",
    "F1-14": "Owner's answers 10/11: how people can see the home",
    "F1-15": "Owner's answers 11/11: the owner's permission",
    "F1-16": "Photos 1/3: may our team take photos inside?",
    "F1-17": "Photos 2/3: room by room",
    "F1-18": "Photos 2/3: a blurry photo is caught at once",
    "F1-19": "Photos 3/3: anything else? (a voice note, or type)",
    "F1-20": "Send 1/1: check and send",
    "F1-21": "Sent",
    "F1-22": "No internet: nothing is lost",
    "F1-23": "Ask the owner before photos",
    "F1-01-fix": "Homes you are adding: a home sent back, with the reviewer's words",
    "F1-20-fix": "Check and send: what the reviewer asked to fix (P3-I16)",
    "F1-17-fix": "Photos room by room of a home sent back: the photos from our side count (P3-I18)",
    "F1-17-room": "One room's photos: see each one, delete one, take another (P3-I18)",
}


def wait_until(page: Page, expression: str, timeout: float = 30, arg=None):
    """Poll a condition in the page. (Playwright's wait_for_function evaluates a string with
    eval(), which the app's own Content-Security-Policy rightly blocks.)"""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if page.evaluate(expression, arg):
            return
        page.wait_for_timeout(200)
    raise TimeoutError(f"not true after {timeout} s: {expression}")


def w(key: str, lang: str = "en", **values) -> str:
    text = WORDS[key][0 if lang == "en" else 1]
    for name, value in values.items():
        text = text.replace("{" + name + "}", str(value))
    return text


class Failures(list):
    def check(self, condition: bool, message: str) -> bool:
        if not condition:
            self.append(message)
            print("  FAIL:", message)
        return condition


# ---- Test pictures (made here: no real homes or numbers) -------------------------------------


def make_pictures(folder: Path) -> dict[str, Path]:
    font = ImageFont.load_default(size=90)
    pictures = {}
    board = Image.new("RGB", (1600, 1200), (250, 250, 250))
    draw = ImageDraw.Draw(board)
    draw.rectangle([150, 250, 1450, 950], outline=(179, 38, 30), width=24)
    draw.text((420, 380), "TO-LET", fill=(179, 38, 30), font=font)
    draw.text((330, 600), "2 BHK 98765 43210", fill=(20, 20, 20), font=font)
    pictures["board"] = folder / "board.jpg"
    board.save(pictures["board"], quality=88)
    for index, room in enumerate(("hall", "bedroom", "kitchen", "bathroom")):
        image = Image.new("RGB", (1600, 1200), (200, 190, 170))
        draw = ImageDraw.Draw(image)
        rng = secrets.SystemRandom()
        for _ in range(400):  # edges everywhere: a sharp photo
            x, y = rng.randrange(1600), rng.randrange(1200)
            colour = (rng.randrange(60, 220), rng.randrange(60, 220), rng.randrange(60, 220))
            draw.rectangle(
                [x, y, x + rng.randrange(20, 160), y + rng.randrange(20, 160)], fill=colour
            )
        draw.text((80, 80 + index * 10), room.upper(), fill=(10, 10, 10), font=font)
        pictures[room] = folder / f"{room}.jpg"
        image.save(pictures[room], quality=88)
    blurry = Image.open(pictures["bedroom"]).filter(ImageFilter.GaussianBlur(18))
    pictures["blurry"] = folder / "blurry.jpg"
    blurry.save(pictures["blurry"], quality=88)
    return pictures


def make_tile() -> bytes:
    """A stand-in for OpenStreetMap's tiles (the test never loads their servers: their policy
    discourages automated use). TEST DATA ONLY: a made-up street pattern, 256 x 256."""
    tile = Image.new("RGB", (256, 256), (242, 239, 233))
    draw = ImageDraw.Draw(tile)
    draw.rectangle([150, 20, 236, 90], fill=(205, 235, 197))  # a park
    for offset in (0, 128):
        draw.rectangle([offset + 52, 0, offset + 60, 255], fill=(255, 255, 255))
        draw.rectangle([0, offset + 52, 255, offset + 60], fill=(255, 255, 255))
    for x in range(8, 256, 32):  # houses
        for y in range(70, 250, 64):
            draw.rectangle([x, y, x + 16, y + 20], fill=(217, 208, 201))
    buffer = io.BytesIO()
    tile.save(buffer, "PNG")
    return buffer.getvalue()


class TileServer:
    """Answers the map's tile requests inside the browser and notes each Referer."""

    def __init__(self):
        self.tile = make_tile()
        self.referers: list[str] = []

    def __call__(self, route):
        self.referers.append(route.request.all_headers().get("referer", ""))
        route.fulfill(
            status=200,
            content_type="image/png",
            body=self.tile,
            headers={"Cache-Control": "max-age=604800", "Access-Control-Allow-Origin": "*"},
        )


def make_voice(folder: Path) -> Path:
    """What the fake microphone 'hears' (Edge loops it): 6 s of sound bursts with pauses, a
    little like speech. TEST DATA ONLY: made-up tones, nobody's voice."""
    rate, frames = 48000, bytearray()
    for i in range(rate * 6):
        t = i / rate
        envelope = 1.0 if (t % 0.7) < 0.45 else 0.0  # a "word", then a pause
        pitch = 160 + 60 * math.sin(2 * math.pi * 0.8 * t)  # the voice rises and falls
        value = sum(math.sin(2 * math.pi * pitch * k * t) / k for k in (1, 2, 3, 5))
        frames += struct.pack("<h", int(7000 * envelope * value))
    path = folder / "voice.wav"
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(bytes(frames))
    return path


# ---- The live test server ---------------------------------------------------------------------


class Server:
    def __init__(self, user: str, password: str):
        command = [
            "docker", "compose", "run", "--rm", "-T", "-p", f"127.0.0.1:{PORT}:{PORT}",
            "-e", "TEAM_E2E_SERVE=1", "-e", f"TEAM_E2E_ORIGIN={ORIGIN}",
            "-e", f"TEAM_E2E_USER={user}", "-e", f"TEAM_E2E_PASSWORD={password}",
            "web", "pytest", "apps/capture/tests/e2e_serve.py", "-p", "no:cacheprovider",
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

    def _read(self):
        for line in self.process.stdout:
            self.log.append(line.rstrip())
            if line.startswith("E2E "):
                self.answers.put(json.loads(line[4:]))

    def expect(self, key: str, timeout: float = 240) -> dict:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                answer = self.answers.get(timeout=1)
            except queue.Empty:
                if self.process.poll() is not None:
                    break
                continue
            if key in answer:
                return answer
        raise SystemExit(f"the test server did not answer {key!r}:\n" + "\n".join(self.log[-40:]))

    def ask(self, command: str, key: str) -> dict:
        self.process.stdin.write(command + "\n")
        self.process.stdin.flush()
        return self.expect(key)[key]

    def stop(self) -> int:
        try:
            self.process.stdin.write("quit\n")
            self.process.stdin.close()
        except OSError:
            pass
        try:
            code = self.process.wait(timeout=180)
        except subprocess.TimeoutExpired:
            self.process.kill()
            code = -1
        tail = [line for line in self.log if line.strip()]
        if os.environ.get("E2E_SERVER_LOG"):  # E2E_SERVER_LOG=1: the server's errors, in full
            errors = [i for i, line in enumerate(tail) if "Error" in line or "Traceback" in line]
            for i in errors[:3]:
                print("  server error:")
                for line in tail[max(0, i - 2) : i + 40]:
                    print("    " + line)
        if code:
            print("  server log (last 60 lines):")
            for line in tail[-60:]:
                print("    " + line)
        else:
            print("  server:", " | ".join(tail[-3:]))
        return code


# ---- Screens: checks, both languages, screenshots ----------------------------------------------


class Screens:
    def __init__(self, page: Page, failures: Failures, shots: bool, folder: Path):
        self.page, self.failures, self.shots, self.folder = page, failures, shots, folder
        self.seen: dict[str, dict[str, list[str]]] = {}

    def wait(self, screen_id: str, timeout: float = 30000):
        self.page.wait_for_selector(f'.screen[data-screen="{screen_id}"]', timeout=timeout)

    def lang(self) -> str:
        return self.page.eval_on_selector(".screen", "s => s.lang")

    def toggle(self):
        before = self.lang()
        self.page.click("[data-lang-switch]")
        wait_until(self.page, f"document.querySelector('.screen').lang !== '{before}'")

    def check(self, screen_id: str, name: str | None = None):
        """The design checks on this screen in English and Kannada (+ 320 px), and the shots.
        `name`: a second state of the same screen (e.g. F1-20 of a home sent back)."""
        name = name or screen_id
        self.wait(screen_id)
        self.page.wait_for_timeout(150)
        results = {}
        for _ in range(2):
            lang = self.lang()
            problems = self.page.evaluate(CHECK_SCRIPT)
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
                self.page.screenshot(path=str(self.folder / f"{name}-{lang}.png"))
            self.toggle()
        self.seen[name] = results
        print(f"  {name}: checked in en + kn ({'pass' if not any(results.values()) else 'FAIL'})")

    def write_sheets(self):
        SHOTS.mkdir(parents=True, exist_ok=True)
        font = ImageFont.load_default(size=22)
        rows = []
        for screen_id, results in self.seen.items():
            en, kn = (
                Image.open(self.folder / f"{screen_id}-en.png"),
                Image.open(self.folder / f"{screen_id}-kn.png"),
            )
            sheet = Image.new("RGB", (en.width + kn.width + 60, en.height + 70), (233, 236, 239))
            draw = ImageDraw.Draw(sheet)
            draw.text(
                (20, 18), f"{screen_id} · {SCREEN_NAMES[screen_id]}", fill=(26, 28, 30), font=font
            )
            sheet.paste(en, (20, 60))
            sheet.paste(kn, (en.width + 40, 60))
            name = f"{screen_id}.png"
            sheet.quantize(colors=256, method=Image.Quantize.MEDIANCUT).save(
                SHOTS / name, optimize=True
            )
            problems = [problem for found in results.values() for problem in found]
            ok = "✅ pass" if not problems else "❌ " + "; ".join(problems)
            rows.append(f"| [{screen_id}]({name}) | {SCREEN_NAMES[screen_id]} | {ok} |")
        readme = [
            "# The team app, built (P3-I10) — real screenshots",
            "",
            "> **Generated** by `scripts/e2e_team_app.py --shots`. Don't edit; run it again.",
            "",
            "- **What:** the real `/team/` app in Microsoft Edge at 360 x 720, driven through the "
            "whole F1 flow by the end-to-end test. Each image: **English (left)**, **Kannada "
            "(right)**, the same state.",
            "- **Data:** fake test data in a temporary test database (no real people or numbers).",
            "- **Fonts:** this laptop's (Segoe UI / Nirmala UI). Phones use their own (Roboto, "
            "Noto Sans Kannada).",
            "- **Checks:** the design checks of the approved designs (SC-1, 3, 5, 6, 7, 9, 10, 11) "
            "on every screen in both languages, plus no sideways scrolling at 320 px.",
            "- **Compare with:** the approved designs in `docs/screens/designs/F1-field-capture/`.",
            "",
            "| Screen | What | Checks |",
            "|---|---|---|",
            *rows,
            "",
        ]
        (SHOTS / "README.md").write_text("\n".join(readme), encoding="utf-8", newline="\n")
        print(f"  wrote {len(rows)} sheets to {SHOTS.relative_to(ROOT).as_posix()}")


# ---- The flow ----------------------------------------------------------------------------------


def chip(field: str, value) -> str:
    return f"[data-field=\"{field}\"][data-value='{json.dumps(value)}']"


def take(page: Page, button: str, picture: Path):
    with page.expect_file_chooser() as chooser:
        page.click(button)
    chooser.value.set_files(str(picture))


def app_state(page: Page) -> dict:
    return page.evaluate("window.toletTeam.state()")


def drag_map(page: Page, dx: float, dy: float):
    """A finger drags the street map by (dx, dy) CSS pixels, in small steps like a real drag."""
    box = page.locator(".leaflet-container").bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    for step in range(1, 11):
        page.mouse.move(x + dx * step / 10, y + dy * step / 10)
        page.wait_for_timeout(16)
    page.mouse.up()
    page.wait_for_timeout(400)


def metres(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    rad = math.pi / 180
    h = (
        math.sin((lat2 - lat1) * rad / 2) ** 2
        + math.cos(lat1 * rad) * math.cos(lat2 * rad) * math.sin((lng2 - lng1) * rad / 2) ** 2
    )
    return 2 * 6371008.8 * math.asin(math.sqrt(h))


def pending(page: Page) -> dict:
    """Files the phone still has to send or delete, and the open board's voice note."""
    return page.evaluate("window.toletTeam.pending()")


def hold_mic(page: Page, seconds: float):
    """A finger on "Hold to speak" for `seconds`, then lifted (pointer events, like a phone)."""
    box = page.locator('[data-action="voice_hold"]').bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.wait_for_timeout(int(seconds * 1000))
    page.mouse.up()


VOICE_SENT = (
    "window.toletTeam.pending().then(p => p.count === 0 && p.voice.length === 1"
    " && p.voice[0].state === 'sent')"
)
# The server's copy of a voice note, played in a page of its own (the team app's policy plays
# only its own recordings): its length, and whether the browser really played it.
PLAYS = """url => new Promise((ok) => {
  const audio = new Audio();
  const give = (more) => ok({duration: audio.duration, ...more});
  // Played = the time moved past 0.2 s. A busy laptop may start the sound late: wait up to 8 s.
  const heard = (since) => {
    if (audio.currentTime > 0.2 || Date.now() - since > 8000) give({played: audio.currentTime});
    else setTimeout(() => heard(since), 100);
  };
  audio.addEventListener('loadedmetadata', () => {
    audio.play()
      .then(() => heard(Date.now()))
      .catch((error) => give({error: String(error)}));
  });
  audio.addEventListener('error', () => give({error: 'media error ' + audio.error?.code}));
  setTimeout(() => give({error: 'timeout'}), 15000);
  audio.src = url;
})"""


def record_note(page: Page, f: Failures, seconds: float, label: str) -> dict:
    """Hold the mic for `seconds`; returns the voice note the phone now keeps."""
    hold_mic(page, seconds)
    page.wait_for_selector(".voice-play", timeout=10000)
    kept = [n for n in pending(page)["voice"] if n["state"] != "removing"]
    f.check(len(kept) == 1, f"{label}: one voice note on the phone ({kept})")
    note = kept[0] if kept else {}
    print(f"  {label}: the phone keeps {note}")
    f.check(note.get("type") == "audio/webm", f"{label}: recorded as WebM ({note.get('type')})")
    f.check(seconds - 1 <= note.get("seconds", 0) <= seconds + 0.5, f"{label}: {note} long")
    saved = w("voice.saved", seconds=max(1, round(note.get("seconds", 0))))
    f.check(saved in page.inner_text(".content"), f"{label}: '{saved}' shows")
    return note


def check_voice_note(page: Page, f: Failures, note: dict | None, label: str, longest: float):
    """A voice note on the server: ready, private, never public, with sound; its copy plays."""
    if not f.check(note is not None, f"{label}: the server has the voice note"):
        return
    f.check(note["status"] == "ready", f"{label}: ready ({note['status']})")
    f.check(0.5 <= (note["duration"] or 0) <= longest, f"{label}: {note['duration']} s long")
    f.check(
        all(key.startswith("private/") for key in note["keys"])
        and any(key.endswith("/voice.m4a") for key in note["keys"]),
        f"{label}: private files only, the copy included ({note['keys']})",
    )
    f.check(note["public"] is False, f"{label}: never public")
    loudest = note["loudest_db"]
    f.check(loudest is not None and loudest > -40, f"{label}: it has sound ({loudest} dB)")
    player = page.context.new_page()
    try:
        played = player.evaluate(PLAYS, note["url"])
    finally:
        player.close()
    print(
        f"  {label}: {note['content_type']} -> {note['duration']} s, loudest "
        f"{note['loudest_db']} dB, files {note['keys']}, in the browser {played}"
    )
    f.check(
        "error" not in played
        and abs(played["duration"] - note["duration"]) < 0.5
        and played["played"] > 0.2,
        f"{label}: the copy plays in the browser ({played})",
    )


def capture_first_board(
    page: Page, s: Screens, f: Failures, pics: dict, server: Server, context, tiles: TileServer
) -> tuple[str, float]:
    print("Board 1: the whole flow, offline in the middle")
    s.check("F1-01")
    page.click('[data-action="new"]')
    s.wait("F1-02")
    s.check("F1-02")
    take(page, '[data-action="take"][data-kind="board_photo"]', pics["board"])
    page.wait_for_selector(".photo.shot img")
    page.click('[data-action="next"]')

    s.wait("F1-03")
    try:
        page.wait_for_selector(".leaflet-container", timeout=20000)  # the street map (P3-I15)
    except Exception:
        print("  no street map; app state:", app_state(page))
        print("  screen:", page.inner_text(".content").replace("\n", " | ")[:400])
        print(
            "  map boxes:",
            page.evaluate(
                """() => [...document.querySelectorAll('[data-map], .leaflet-host')].map((e) => {
                  const r = e.getBoundingClientRect();
                  return `${e.className} ${Math.round(r.width)}x${Math.round(r.height)}`;
                })"""
            ),
        )
        print("  browser errors:", BROWSER_ERRORS[-5:])
        raise
    wait_until(page, "document.querySelectorAll('.leaflet-tile-loaded').length > 0", 20)
    f.check(
        w("capture.pin.area", area="HSR Layout Sector 2") in page.inner_text(".content"),
        "F1-03 names the area from the phone",
    )
    f.check(
        bool(tiles.referers) and set(tiles.referers) == {f"{ORIGIN}/"},
        f"map tiles go with our address only as the Referer ({set(tiles.referers)})",
    )
    credit = page.locator("a.map-credit")
    f.check(
        credit.get_attribute("href") == "https://www.openstreetmap.org/copyright"
        and "© OpenStreetMap contributors" in credit.inner_text(),
        "the map shows OpenStreetMap's credit, linked to the licence",
    )
    s.check("F1-03")
    print("  a drag before 'Move the pin' changes nothing; after it, the map moves under the pin")
    drag_map(page, -60, 40)
    f.check(app_state(page)["movedBy"] is None, "the pin can't be moved by accident")
    page.click('[data-action="move_pin"]')
    s.wait("F1-03-move")
    drag_map(page, -80, 50)  # the map goes left and down: the pin ends east and north
    wait_until(page, "window.toletTeam.state().movedBy !== null", 10)
    moved = app_state(page)["movedBy"]
    f.check(40 <= moved <= 70, f"dragging the map 94 px moved the pin {moved:.1f} m")
    f.check(
        w("capture.pin.moved", n=round(moved)) in page.inner_text(".content"),
        "F1-03 says how far the pin was moved",
    )
    s.check("F1-03-move")
    page.click('[data-action="next"]')  # "Yes, the pin is right"

    s.wait("F1-04")
    page.click('[data-action="call"]')  # no number yet
    f.check(w("error.invalid_phone") in page.inner_text(".content"), "F1-04 asks for a real number")
    page.fill('[data-field="phone"]', "98765 43210")
    f.check(
        page.get_attribute('[data-action="call"]', "href") == "tel:+919876543210",
        "Call opens the dialler",
    )
    s.check("F1-04")
    page.click('[data-action="call"]')
    f.check(
        page.evaluate("window.__dialled") == "tel:+919876543210", "Call dials the owner's number"
    )

    s.wait("F1-05")
    page.click('[data-action="next"]')  # nothing chosen yet
    f.check(w("capture.choose_first") in page.inner_text(".content"), "F1-05 needs an answer")
    page.click(chip("role", "owner"))
    page.fill('[data-field="name"]', "Ramesh")
    s.check("F1-05")
    page.click('[data-action="next"]')

    s.wait("F1-06")
    page.fill('[data-field="rent"]', "22000")
    page.fill('[data-field="deposit"]', "132000")
    f.check(
        page.input_value('[data-field="deposit"]') == "1,32,000",
        "amounts get Indian grouping as you type",
    )
    f.check(
        w("capture.money.deposit_months", n=6) in page.inner_text(".content"),
        "the deposit in months of rent",
    )
    s.check("F1-06")
    page.click('[data-action="next"]')

    s.wait("F1-07")
    page.click(chip("free_state", "available_from"))
    dates = page.evaluate(
        "[...document.querySelectorAll('[data-field=\"free_date\"]')]"
        ".map(b => JSON.parse(b.dataset.value))"
    )
    page.click(chip("free_date", dates[0]))
    s.check("F1-07")
    page.click('[data-action="next"]')

    s.wait("F1-08")
    page.click(chip("bhk", "2bhk"))
    page.click(chip("home_type", "house_portion"))
    page.click(chip("floor", 1))
    s.check("F1-08")
    page.click('[data-action="next"]')

    s.wait("F1-09")
    page.click(chip("tenants", "family"))
    page.click(chip("tenants", "bachelor_women"))
    page.click(chip("max_people", 4))
    s.check("F1-09")
    page.click('[data-action="next"]')

    s.wait("F1-10")
    page.click(chip("food", "any"))
    page.click(chip("pets", None))
    s.check("F1-10")
    page.click('[data-action="next"]')

    s.wait("F1-11")
    page.click(chip("water", "municipal"))
    page.click(chip("water", "borewell"))
    page.click(chip("parking", "bike"))
    s.check("F1-11")
    page.click('[data-action="next"]')

    s.wait("F1-12")
    page.click(chip("cost:maintenance", "amount"))
    page.fill('input[data-field="cost:maintenance"]', "1500")
    page.click(chip("cost:painting", None))
    s.check("F1-12")
    page.click('[data-action="next"]')

    s.wait("F1-13")
    page.click(chip("notice", 2))
    page.click(chip("lock_in", 0))
    s.check("F1-13")
    page.click('[data-action="next"]')

    s.wait("F1-14")
    page.click(chip("keys", "neighbour"))
    page.click(chip("visit", "evening"))
    page.click(chip("visit", "weekends"))
    s.check("F1-14")
    page.click('[data-action="next"]')

    s.wait("F1-15")
    f.check(
        page.locator('.chip[aria-pressed="true"]').count() == 0,
        "F1-15: no permission is pre-ticked",
    )
    page.click('[data-action="next"]')
    f.check(
        w("capture.contact_ok.answer_each") in page.inner_text(".content"),
        "F1-15 needs Yes or No for each",
    )
    for purpose in ("contact_call", "contact_whatsapp", "owner_updates"):
        page.click(chip(f"consent:{purpose}", True))
    s.check("F1-15")
    page.click('[data-action="next"]')

    s.wait("F1-16")
    s.check("F1-16")
    page.click('[data-action="media"][data-value="true"]')

    s.wait("F1-17")
    page.wait_for_timeout(2500)  # the answers and permissions go while online
    print("  cutting the network")
    context.set_offline(True)
    page.wait_for_selector(".box.warn.banner", timeout=10000)
    f.check(w("capture.offline.title") in page.inner_text(".content"), "the No-internet line shows")
    take(page, '[data-action="take"][data-room="hall"]', pics["hall"])
    page.wait_for_selector(f"text={w('capture.photos.done', n=1)}")
    take(page, '[data-action="take"][data-room="bedroom"]', pics["blurry"])
    s.wait("F1-18")
    f.check(
        w("capture.camera.blurry") in page.inner_text(".content"),
        "a blurry photo is caught at once",
    )
    s.check("F1-18")
    take(page, '[data-action="retake"]', pics["bedroom"])
    s.wait("F1-17")
    take(page, '[data-action="take"][data-room="kitchen"]', pics["kitchen"])
    page.wait_for_selector(
        '[data-action="take"][data-kind="photo"][data-main][data-room="bathroom"]'
    )
    s.check("F1-17")
    page.click('.links [data-action="next"]')

    s.wait("F1-19")
    f.check(app_state(page)["canRecord"], "F1-19 offers Hold to speak (this phone can record)")
    print("  a voice note, still offline")
    hold_mic(page, 0.4)  # a tap, not a note
    page.wait_for_selector(f"text={w('voice.too_short')}")
    f.check(not pending(page)["voice"], "a tap keeps no voice note")
    record_note(page, f, 3.2, "board 1")
    page.fill('[data-field="note"]', "Water comes every 2 days.")
    s.check("F1-19")
    page.click(".voice-play")
    wait_until(page, "window.toletTeam.state().playing", 10)
    f.check(
        page.locator('.voice-play[aria-label^="' + w("voice.stop") + '"]').count() == 1,
        "Stop shows while it plays",
    )
    page.click(".voice-play")
    f.check(not app_state(page)["playing"], "a second tap stops it")
    page.click('[data-action="next"]')

    s.wait("F1-20")
    f.check(
        w("capture.check.all_set") in page.inner_text(".content"),
        "F1-20: everything needed is here",
    )
    f.check(
        f"{w('capture.check.voice_note')} · {w('capture.check.note')}"
        in page.inner_text(".content"),
        "F1-20: 1 voice note · Your note",
    )
    s.check("F1-20")
    ref = app_state(page)["ref"]
    page.click('[data-action="send"]')
    s.wait("F1-22", timeout=60000)
    f.check(
        w("capture.offline.waiting", n=3) in page.inner_text(".content"),
        "F1-22: 3 photos waiting to go",
    )
    s.check("F1-22")

    print("  reopening the app with no internet")
    page.reload()
    s.wait("F1-01")
    f.check(
        w("capture.sending") in page.inner_text(".content"),
        "offline, the reopened app still has the draft",
    )

    print("  network back: the queue sends everything by itself")
    context.set_offline(False)
    page.wait_for_selector(f"text={w('status.submitted')}", timeout=120000)
    f.check(app_state(page)["waiting"] == 0, "nothing is left waiting")
    f.check(pending(page)["count"] == 0, "the voice note went too")
    left = page.evaluate(ON_THE_PHONE, ref)
    f.check(
        left == {"draft": None, "files": 0},
        f"after Send the phone forgets the draft, the number and the photos ({left})",
    )
    return ref, moved


def check_first_board(report: dict, ref: str, f: Failures, page: Page, moved: float):
    print("The server's records of board 1")
    listing = next((x for x in report["listings"] if x["client_ref"] == ref), None)
    if not f.check(listing is not None, "the server has board 1"):
        return
    f.check(
        listing["publication_state"] == "submitted",
        f"sent to review ({listing['publication_state']})",
    )
    f.check(
        listing["locality"] == "hsr-layout-sector-2" and listing["pin_set"],
        "the pin and HSR Sector 2",
    )
    pin = listing["pin"] or [0, 0]
    away = metres(HSR_SECTOR_2["latitude"], HSR_SECTOR_2["longitude"], *pin)
    f.check(
        abs(away - moved) < 1
        and pin[0] > HSR_SECTOR_2["latitude"]
        and pin[1] > HSR_SECTOR_2["longitude"],
        f"the server has the pin moved by hand: {away:.1f} m north-east of the phone's location",
    )
    f.check(
        (listing["bhk"], listing["home_type"], listing["floor_number"])
        == ("2bhk", "house_portion", 1),
        "the home",
    )
    f.check(
        listing["lister_phone_last4"] == "3210" and listing["lister_role"] == "owner",
        "the owner's number and role",
    )
    f.check(listing["lister_name"] == "Ramesh", "the owner's name")
    fields = listing["fields"]
    expected = {
        "listing_type": "rent",
        "rent_amount": 22000,
        "deposit_amount": 132000,
        "maintenance_amount": 1500,
        "painting_charge_amount": None,
        "notice_period_months": 2,
        "lock_in_months": 0,
        "tenant_types": ["family", "bachelor_women"],
        "food_preference": "any",
        "pets_allowed": None,
        "max_occupants": 4,
        "viewing_keys_with": "neighbour",
        "viewing_times": ["evening", "weekends"],
        "field_note": "Water comes every 2 days.",
    }
    for name, value in expected.items():
        f.check(fields[name] == value, f"{name} = {value!r} (got {fields[name]!r})")
    f.check(listing["water_sources"] == ["municipal", "borewell"], "water")
    f.check((listing["has_bike_parking"], listing["has_car_parking"]) == (True, False), "parking")
    f.check(
        listing["consents"]
        == ["contact_call", "contact_whatsapp", "media_capture", "owner_updates"],
        f"the 4 spoken permissions ({listing['consents']})",
    )
    f.check(
        listing["consent_methods"] == ["verbal_phone"], "permissions recorded as told on the call"
    )
    f.check(
        listing["availability_events"] == [["owner_call", "available_from"]],
        "the call's answer, once",
    )
    f.check(
        listing["media"]
        == [
            ["board_photo", "", "ready"],
            ["photo", "bedroom", "ready"],
            ["photo", "hall", "ready"],
            ["photo", "kitchen", "ready"],
            ["voice_note", "", "ready"],
        ],
        "board photo + 3 room photos + the voice note ready, the blurry one never sent "
        f"({listing['media']})",
    )
    notes = listing["voice_notes"]
    check_voice_note(page, f, notes[0] if notes else None, "board 1's voice note", 4)
    f.check(
        "98765" not in report["audit_changes"] and "43210" not in report["audit_changes"],
        "the audit holds no number",
    )
    f.check("Water comes" not in report["audit_changes"], "the audit holds no note text")


def capture_second_board(page: Page, s: Screens, f: Failures, pics: dict, server: Server):
    print(
        "Board 2: the owner's photo permission is withdrawn on the server (F1-23), then sent online"
    )
    page.click('[data-action="new"]')
    s.wait("F1-02")
    take(page, '[data-action="take"][data-kind="board_photo"]', pics["board"])
    page.wait_for_selector(".photo.shot img")
    page.click('[data-action="next"]')
    s.wait("F1-03")
    page.wait_for_selector(".pinmap", timeout=20000)
    page.click('[data-action="next"]')
    page.fill('[data-field="phone"]', "91234 56789")
    page.click('[data-action="call"]')
    s.wait("F1-05")
    page.click(chip("role", "broker"))
    page.click('[data-action="next"]')
    s.wait("F1-06")
    page.click(chip("listing_type", "lease"))
    page.fill('[data-field="lease"]', "500000")
    page.click(chip("lease_months", 12))
    page.click('[data-action="next"]')
    s.wait("F1-07")
    page.click(chip("free_state", "available_now"))
    page.click('[data-action="next"]')
    s.wait("F1-08")
    page.click(chip("bhk", "1bhk"))
    page.click(chip("home_type", "apartment"))
    page.click(chip("floor", "3+"))
    page.fill('[data-field="floor_number"]', "4")
    page.click('[data-action="next"]')
    for screen in ("F1-09", "F1-10", "F1-11"):
        s.wait(screen)
        page.click('[data-action="next"]')
    s.wait("F1-12")
    f.check(
        page.locator('[data-field="cost:broker_fee"]').count() > 0,
        "a broker is asked the broker fee",
    )
    page.click('[data-action="next"]')
    for screen in ("F1-13", "F1-14"):
        s.wait(screen)
        page.click('[data-action="next"]')
    s.wait("F1-15")
    for purpose in ("contact_call", "contact_whatsapp", "owner_updates"):
        page.click(chip(f"consent:{purpose}", purpose != "owner_updates"))
    page.click('[data-action="next"]')
    s.wait("F1-16")
    page.click('[data-action="media"][data-value="true"]')
    s.wait("F1-17")
    take(page, '[data-action="take"][data-room="hall"]', pics["hall"])
    wait_until(
        page, "window.toletTeam.state().onServer && window.toletTeam.state().waiting === 0", 60
    )
    ref = app_state(page)["ref"]
    f.check(
        server.ask(f"withdraw_photos {ref}", "withdrawn") == 1,
        "the server withdrew the photo permission",
    )
    take(page, '[data-action="take"][data-room="bedroom"]', pics["bedroom"])
    s.wait("F1-23", timeout=60000)  # the server refused the photo: said at once
    s.check("F1-23")
    print("  the phone's Back button steps back inside the app")
    page.go_back()
    s.wait("F1-17")
    page.go_back()
    s.wait("F1-16")
    page.go_forward()  # Forward changes nothing: the screen stays
    page.wait_for_timeout(300)
    f.check(
        page.evaluate("document.querySelector('.screen').dataset.screen") == "F1-16",
        "Forward keeps the screen",
    )
    page.click('[data-action="back"]')  # the top bar's Back, in step with the phone's
    s.wait("F1-15")
    for _ in range(20):  # back to the list, one screen at a time, then open the home again
        current = page.evaluate("document.querySelector('.screen').dataset.screen")
        if current == "F1-01":
            break
        page.click('[data-action="back"]')
        wait_until(page, f"document.querySelector('.screen').dataset.screen !== '{current}'", 10)
    page.click(f'[data-action="open"][data-ref="{ref}"]')
    s.wait("F1-23")
    page.click('[data-action="change"][data-step="photos_ok"]')
    s.wait("F1-16")
    page.click('[data-action="media"][data-value="true"]')
    s.wait("F1-17")
    take(page, '[data-action="take"][data-room="kitchen"]', pics["kitchen"])
    wait_until(page, "window.toletTeam.state().waiting === 0", 60)
    page.click('.links [data-action="next"]')
    s.wait("F1-19")
    print("  a voice note, online: sent, deleted (on the server too), recorded again")
    record_note(page, f, 2.2, "board 2, first note")
    wait_until(page, VOICE_SENT, 60)
    f.check(pending(page)["voice"][0]["hasSound"], "a sent voice note still plays on the phone")
    first = server.ask("report", "report")
    listing = next((x for x in first["listings"] if x["client_ref"] == ref), {})
    f.check(len(listing.get("voice_notes", [])) == 1, "board 2: the first note reached the server")
    page.click('[data-action="voice_delete"]')
    wait_until(
        page, "window.toletTeam.pending().then(p => p.count === 0 && p.voice.length === 0)", 60
    )
    f.check(page.locator(".voice-play").count() == 0, "Delete takes the note off the screen")
    after = server.ask("report", "report")
    listing = next((x for x in after["listings"] if x["client_ref"] == ref), {})
    f.check(listing.get("voice_notes") == [], "board 2: the deleted note is gone from the server")
    record_note(page, f, 2.6, "board 2, second note")
    wait_until(page, VOICE_SENT, 60)
    page.click('[data-action="next"]')
    s.wait("F1-20")
    page.click('[data-action="send"]')
    s.wait("F1-21", timeout=60000)
    s.check("F1-21")
    return ref


def capture_third_board(page: Page, s: Screens, f: Failures, pics: dict, context) -> str:
    print("Board 3: the owner says No to photos; the voice note still goes (our teammate's words)")
    page.click('[data-action="new"]')
    s.wait("F1-02")
    take(page, '[data-action="take"][data-kind="board_photo"]', pics["board"])
    page.wait_for_selector(".photo.shot img")
    print("  F1-03 without internet: the map keeps the outline; no 'Move the pin' until it's back")
    context.set_offline(True)
    page.click('[data-action="next"]')
    s.wait("F1-03")
    page.wait_for_selector('.bottom [data-action="gps"]', timeout=20000)
    f.check(
        page.locator('[data-action="move_pin"]').count() == 0
        and page.locator(".leaflet-container").count() == 1,
        "offline: the map without 'Move the pin'; 'Find the location again' instead",
    )
    context.set_offline(False)
    page.wait_for_selector('[data-action="move_pin"]', timeout=10000)
    f.check(not app_state(page)["moving"], "back online: the pin is still only to confirm")
    page.click('[data-action="next"]')
    page.fill('[data-field="phone"]', "99887 76655")
    page.click('[data-action="call"]')
    s.wait("F1-05")
    page.click(chip("role", "owner"))
    page.click('[data-action="next"]')
    s.wait("F1-06")
    page.fill('[data-field="rent"]', "15000")
    page.click('[data-action="next"]')
    s.wait("F1-07")
    page.click(chip("free_state", "available_now"))
    page.click('[data-action="next"]')
    s.wait("F1-08")
    page.click(chip("bhk", "1rk"))
    page.click(chip("home_type", "independent_house"))
    page.click('[data-action="next"]')
    for screen in ("F1-09", "F1-10", "F1-11", "F1-12", "F1-13", "F1-14"):
        s.wait(screen)
        page.click('[data-action="next"]')
    s.wait("F1-15")
    for purpose in ("contact_call", "contact_whatsapp", "owner_updates"):
        page.click(chip(f"consent:{purpose}", True))
    page.click('[data-action="next"]')
    s.wait("F1-16")
    page.click('[data-action="media"][data-value="false"]')  # no photos inside
    s.wait("F1-19")
    record_note(page, f, 2.0, "board 3")
    try:
        wait_until(page, VOICE_SENT, 60)
    except TimeoutError:
        f.check(
            False, f"board 3: the voice note went without the photo permission ({pending(page)})"
        )
    return app_state(page)["ref"]


def sent_back_home(
    page: Page, s: Screens, f: Failures, server: Server, ref: str, user: str, pics: dict
):
    """P3-I16: a reviewer sends board 2 back with a note; the phone shows the reviewer's words
    on the list (F1-01) and on top of the check step (F1-20). P3-I17: the reviewer also spoke a
    note; "Hear what the reviewer said" plays it from our storage, and the listen is logged."""
    print("A home sent back by a reviewer (P3-I16, P3-I17)")
    state = server.ask(f"send_back {ref}", "sent_back")
    f.check(state == "needs_correction", f"the reviewer sent board 2 back ({state})")
    # The same words as e2e_serve.SEND_BACK_NOTE: its markup must show as plain words (no <b>).
    note = "Take the bedroom photo again, in daylight <b>not at night</b>."
    page.reload()
    s.wait("F1-01")
    wait_until(page, f"document.body.innerText.includes({json.dumps(note)})", 30)
    words = w("capture.fix.note", note=note)
    f.check(words in page.inner_text(".screen"), f"F1-01 shows: {words}")
    s.check("F1-01", name="F1-01-fix")
    page.click(f'[data-action="open_server"][data-ref="{ref}"]')
    s.wait("F1-20")
    text = page.inner_text(".screen")
    why = f"{w('status.needs_correction')}: {w('reason.media_problem')}"
    f.check(why in text, f"F1-20 says why: {why}")
    f.check(words in text, "F1-20 shows the reviewer's words")
    play = w("capture.fix.voice_play")
    f.check(play in text, f"F1-20 offers: {play}")
    s.check("F1-20", name="F1-20-fix")
    page.click('[data-action="fix_voice"]')
    try:
        wait_until(page, "(window.toletTeam.audio() || {time: 0}).time > 0.5", 20)
        f.check(True, "the reviewer's spoken note plays on the phone (half a second heard)")
    except TimeoutError:
        heard = page.evaluate("[window.toletTeam.audio(), window.toletTeam.state().fixVoice]")
        f.check(False, f"the reviewer's spoken note plays on the phone: {heard}")
    f.check(w("voice.stop") in page.inner_text(".screen"), "while it plays, the button says Stop")
    page.click('[data-action="fix_voice"]')
    f.check(page.evaluate("window.toletTeam.audio()") is None, "Stop stops it")
    listens = server.ask("report", "report")["listens"]
    f.check(listens == [user], f"the listen is logged, by the teammate ({listens})")
    fix_the_sent_back_home(page, s, f, server, ref, user, pics)


def board2(report: dict, ref: str) -> dict:
    return next((x for x in report["listings"] if x["client_ref"] == ref), {})


PICTURE_SHOWN = (
    "[...document.querySelectorAll('img.media-img')].some((i) => i.complete && i.naturalWidth > 0)"
)


def fix_the_sent_back_home(
    page: Page, s: Screens, f: Failures, server: Server, ref: str, user: str, pics: dict
):
    """P3-I18: the sent-back home reopened on the phone brings its photos, board photo and voice
    note from our side; the teammate sees the bedroom photo (a small picture through a logged
    link), deletes it, takes it again, hears their own voice note and sends the home again."""
    print("  P3-I18: the home's files came along from our side")
    text = page.inner_text(".screen")
    f.check(w("capture.check.all_set") in text, "F1-20: everything needed is here (files counted)")
    f.check(w("listing.photo_count", n=3) in text, "F1-20 counts the 3 photos from our side")
    f.check(w("capture.check.voice_note") in text, "F1-20: 1 voice note (from our side)")
    files = app_state(page)["files"]
    came = sorted((x["kind"], x["room"]) for x in files if x["fromServer"])
    f.check(
        came
        == [
            ("board_photo", ""),
            ("photo", "bedroom"),
            ("photo", "hall"),
            ("photo", "kitchen"),
            ("voice_note", ""),
        ],
        f"the phone lists our side's files, not the reviewer's note ({came})",
    )
    f.check(
        not any(x["picture"] for x in files), "no picture is asked for before a screen shows one"
    )
    before = server.ask("report", "report")
    f.check(before["own_views"] == [], f"no link given yet ({before['own_views']})")
    old_bedroom = [
        i for k, r, i in board2(before, ref)["media_ids"] if (k, r) == ("photo", "bedroom")
    ]

    page.click('[data-action="change"][data-step="photos"]')
    s.wait("F1-17")
    page.wait_for_selector(
        '[data-action="take"][data-kind="photo"][data-main][data-room="bathroom"]'
    )
    f.check(
        w("capture.photos.done", n=1) in page.inner_text(".content")
        and page.locator('[data-action="room"][data-room="bedroom"]').count() == 1,
        "F1-17: the bedroom is done (from our side) and its row opens its photos",
    )
    s.check("F1-17", name="F1-17-fix")
    page.click('[data-action="room"][data-room="bedroom"]')
    s.wait("F1-17-room")
    try:
        wait_until(page, PICTURE_SHOWN, 20)
        f.check(True, "the bedroom photo from our side shows as a small picture")
    except TimeoutError:
        f.check(False, f"the bedroom photo shows: {app_state(page)['files']} {BROWSER_ERRORS[-3:]}")
    s.check("F1-17-room")
    views = server.ask("report", "report")["own_views"]
    f.check(views == [[user, "photo", "thumb"]], f"one link, the small picture, logged ({views})")

    print("  delete the bedroom photo, take it again")
    take(page, '.bottom [data-action="take"][data-main]', pics["bedroom"])
    wait_until(page, "document.querySelectorAll('.media-row').length === 2", 15)
    page.click('.media-row:first-child [data-action="media_delete"]')  # ours (listed first)
    wait_until(page, "document.querySelectorAll('.media-row').length === 1", 15)
    wait_until(page, "window.toletTeam.pending().then((p) => p.count === 0)", 90)
    after = board2(server.ask("report", "report"), ref)
    new_bedroom = [i for k, r, i in after["media_ids"] if (k, r) == ("photo", "bedroom")]
    f.check(
        len(old_bedroom) == len(new_bedroom) == 1 and old_bedroom != new_bedroom,
        f"our side has the new bedroom photo only ({old_bedroom} -> {new_bedroom})",
    )
    removed = server.ask("report", "report")["removed"]
    f.check([user, "photo"] in removed, f"the deletion is logged, by the teammate ({removed})")

    page.click('[data-action="back"]')
    s.wait("F1-17")
    page.click('.links [data-action="next"]')
    s.wait("F1-20")  # back to the check (it was opened with Change)
    page.click('[data-action="back"]')
    s.wait("F1-19")
    print("  the teammate's own voice note, from our side, plays")
    page.wait_for_selector(".voice-play", timeout=20000)
    page.click(".voice-play")
    try:
        wait_until(page, "(window.toletTeam.audio() || {time: 0}).time > 0.5", 20)
        f.check(True, "the voice note from our side plays on the phone")
    except TimeoutError:
        f.check(
            False,
            f"the voice note from our side plays: {page.evaluate('window.toletTeam.audio()')}",
        )
    page.click(".voice-play")
    views = server.ask("report", "report")["own_views"]
    f.check(
        # The first row's photo was deleted since: the row stays, its file is "gone".
        views == [[user, "gone", "thumb"], [user, "voice_note", "voice"]],
        f"the voice note's link is logged too ({views})",
    )
    page.click('[data-action="next"]')
    s.wait("F1-20")
    page.click('[data-action="send"]')
    s.wait("F1-21", timeout=60000)
    final = board2(server.ask("report", "report"), ref)
    f.check(final.get("publication_state") == "submitted", "the fixed home is sent again")
    kinds = sorted((k, r) for k, r, _ in final.get("media_ids", []))
    f.check(
        kinds
        == [
            ("board_photo", ""),
            ("photo", "bedroom"),
            ("photo", "hall"),
            ("photo", "kitchen"),
            ("review_note", ""),
            ("voice_note", ""),
        ],
        f"one of each again, the old bedroom photo gone ({kinds})",
    )
    left = page.evaluate(ON_THE_PHONE, ref)
    f.check(left == {"draft": None, "files": 0}, f"after Send the phone forgets it again ({left})")


def main(argv: list[str]) -> int:
    shots = "--shots" in argv
    failures = Failures()
    user, password = "e2e-priya", secrets.token_urlsafe(16)
    with tempfile.TemporaryDirectory() as folder_name:
        folder = Path(folder_name)
        pictures = make_pictures(folder)
        voice = make_voice(folder)
        print("Starting the live test server (temporary DB + bucket)…")
        server = Server(user, password)
        try:
            server.expect("ready")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    channel="msedge",
                    headless=True,
                    args=[
                        # A fake microphone that "hears" our made-up sound file, and no prompt.
                        "--use-fake-device-for-media-stream",
                        "--use-fake-ui-for-media-stream",
                        f"--use-file-for-fake-audio-capture={voice}",
                        "--autoplay-policy=no-user-gesture-required",
                    ],
                )
                context = browser.new_context(
                    viewport={"width": 360, "height": 720},
                    device_scale_factor=1.5,
                    is_mobile=True,
                    has_touch=True,
                    locale="en-IN",
                    timezone_id="Asia/Kolkata",
                    geolocation=HSR_SECTOR_2,
                    permissions=["geolocation", "microphone"],
                    service_workers="allow",
                )
                context.add_init_script(NO_DIALLER)
                tiles = TileServer()
                context.route(TILES + "**", tiles)  # never OSM's real servers
                page = context.new_page()
                errors = BROWSER_ERRORS
                page.on("pageerror", lambda error: errors.append(f"{error} {error.stack or ''}"))
                page.on("console", lambda m: m.type == "error" and errors.append(m.text))
                screens = Screens(page, failures, shots, folder)

                print("Sign in")
                page.goto(f"{ORIGIN}/team/")
                screens.wait("signin")
                page.fill('[data-field="username"]', user)
                page.fill('[data-field="password"]', "wrong-password")
                page.click('[data-action="signin"]')
                page.wait_for_selector(f"text={w('error.wrong_password')}")
                screens.check("signin")
                page.fill('[data-field="password"]', password)
                page.click('[data-action="signin"]')
                screens.wait("F1-01")
                wait_until(page, "navigator.serviceWorker.controller !== null", 30)
                failures.check(True, "the service worker controls the page")

                ref1, moved = capture_first_board(
                    page, screens, failures, pictures, server, context, tiles
                )
                check_first_board(server.ask("report", "report"), ref1, failures, page, moved)
                ref2 = capture_second_board(page, screens, failures, pictures, server)
                ref3 = capture_third_board(page, screens, failures, pictures, context)
                report = server.ask("report", "report")
                second = next((x for x in report["listings"] if x["client_ref"] == ref2), {})
                third = next((x for x in report["listings"] if x["client_ref"] == ref3), {})
                failures.check(second.get("publication_state") == "submitted", "board 2 was sent")
                failures.check(
                    second.get("fields", {}).get("lease_amount") == 500000
                    and second.get("floor_number") == 4,
                    "board 2: lease ₹5,00,000 and floor 4",
                )
                failures.check(
                    second.get("consents") == ["contact_call", "contact_whatsapp", "media_capture"],
                    f"board 2: a No stays a No; photos asked again ({second.get('consents')})",
                )
                failures.check(
                    second.get("media")
                    == [
                        ["board_photo", "", "ready"],
                        ["photo", "bedroom", "ready"],
                        ["photo", "hall", "ready"],
                        ["photo", "kitchen", "ready"],
                        ["voice_note", "", "ready"],
                    ],
                    "board 2: the refused photo went after the new Yes; one voice note "
                    f"({second.get('media')})",
                )
                notes = second.get("voice_notes") or [None]
                check_voice_note(page, failures, notes[0], "board 2's second note", 3.5)
                failures.check(
                    "media_capture" not in third.get("consents", [])
                    and third.get("media")
                    == [["board_photo", "", "ready"], ["voice_note", "", "ready"]],
                    "board 3: no photo permission, and the voice note still went "
                    f"({third.get('consents')}, {third.get('media')})",
                )
                sent_back_home(page, screens, failures, server, ref2, user, pictures)
                kept = page.evaluate(CACHED_TILES, TILES)
                failures.check(
                    kept == [], f"no map tile kept for offline use (OSM's policy): {kept[:3]}"
                )
                for error in errors:
                    # Chrome logs every refused or offline request as "Failed to load
                    # resource"; those are the refusals this test causes on purpose.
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
        "RESULT: the whole F1 flow works, online and offline, voice notes included; "
        "every screen passes in English and Kannada"
    )
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv[1:]))
