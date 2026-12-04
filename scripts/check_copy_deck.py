"""Check docs/copy-deck-v1.md: plain words in English + Kannada for every user-facing string.

Usage (from the repository root; host Python, no Docker needed):
    python scripts/check_copy_deck.py

Checks (simplicity standard SC-2, SC-7; plan task P2-D12):
1. Every row `| `key` | English | Kannada | Notes |` has 4 cells, a well-formed unique key, and
   both texts filled in. The Kannada text uses Kannada script unless the notes say [latin-ok].
2. English and Kannada use the same {placeholders}.
3. No banned word (the table in docs/simplicity-standard-v1.md §5.2) in either language. Team
   screens (capture.*, review.*, verification.*, or notes saying "Team screens") may use the
   words that table allows for them. No snake_case codes, no unexplained capitals.
4. WhatsApp limits (Meta template docs, read 2026-11-05): quick-reply buttons <= 25 characters,
   footer <= 60, body <= 1024.
5. Coverage, read from the backend source with `ast` (no Django needed): every API error code
   raised in backend/apps has `error.<code>`; every value of the listed choice classes has its
   key; every photo quality flag has `quality.<flag>`. The backend uses Python 3.14 syntax, so
   on an older host Python this part runs inside the web image (Docker must be running).
6. Every key the screen designs use (docs/screens/designs/_src/*.js, t("...")) exists.
7. The team phone app (backend/apps/capture/static/team, P3-I10) and the review screen that
   shares its words (backend/apps/review/static/review, P3-I11): the words bundle
   copy.generated.js is up to date with the deck, and every key their code uses exists.
   `python scripts/check_copy_deck.py --write` rewrites the bundle after a deck change.
8. The seeker website (backend/apps/seeker, P4-I01, ADR-0009) is drawn on the server: its words
   come from backend/apps/core/copy.generated.json (read by apps/core/words.py). That file is up
   to date with the deck (`--write` rewrites it too), and every key the seeker code uses by name
   (t("...")) exists.
Prints what it checked; exits with 1 if anything is wrong.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

# Piped into the web image as `python -` (see backend_facts), this file has no __file__.
ROOT = Path(globals().get("__file__", ".")).resolve().parent.parent
DECK = ROOT / "docs" / "copy-deck-v1.md"
STANDARD = ROOT / "docs" / "simplicity-standard-v1.md"
BACKEND_APPS = ROOT / "backend" / "apps"
DESIGN_SOURCES = ROOT / "docs" / "screens" / "designs" / "_src"
TEAM_APP = ROOT / "backend" / "apps" / "capture" / "static" / "team"
TEAM_BUNDLE = TEAM_APP / "copy.generated.js"
# The simple review screen (P3-I11) uses the same bundle (it imports ../team/i18n.js).
REVIEW_APP = ROOT / "backend" / "apps" / "review" / "static" / "review"
# The seeker website (P4-I01, ADR-0009): server-drawn pages; their words as JSON for Python.
SERVER_BUNDLE = ROOT / "backend" / "apps" / "core" / "copy.generated.json"
SEEKER_APP = ROOT / "backend" / "apps" / "seeker"
# Other people's code in the app folder (its own `t(...)` calls are not ours): scripts/fetch_*.py.
TEAM_VENDORED = {"leaflet.js"}

KEY = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+)+$")
ROW = re.compile(r"^\| `([^`]+)` \|")
PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
KANNADA = re.compile(r"[ಀ-೿]")
DESIGN_KEY = re.compile(r"""\bt\(\s*["']([a-z0-9_.]+)["']""")
TEAM_PREFIXES = ("capture.", "review.", "verification.", "choice.source.")
# Codes the screens need although no backend line raises them by name: Django REST framework's
# own codes, and two the screen itself sets (no answer at all; an HTTP 5xx).
EXTRA_ERROR_CODES = {
    "throttled",
    "not_authenticated",
    "authentication_failed",
    "permission_denied",
    "not_found",
    "invalid",
    "network",
    "server",
}
# Choice class (as named in the backend) -> key prefix in the deck.
CHOICE_PREFIXES = {
    "ListingType": "choice.listing_type",
    "Bhk": "choice.bhk",
    "HomeType": "choice.home_type",
    "WaterSource": "choice.water_source",
    "ListerRole": "choice.lister_role",
    "Source": "choice.source",
    "Furnishing": "choice.furnishing",
    "TenantType": "choice.tenant_type",
    "FoodPreference": "choice.food_preference",
    "KeysWith": "choice.keys_with",
    "VisitTime": "visit",
    "Room": "choice.room",
    "MediaKind": "choice.media_kind",
    "PublicationState": "status",
    "AvailabilityState": "availability",
    "StateReason": "reason",
    "ConfirmationSource": "trust",
    "VerificationLevel": "verification",
    "FailureCode": "media_failure",
    "ConsentPurpose": "consent",
    "DocumentType": "choice.document_type",
}
# Capitals that are everyday words on Indian screens. "MB": how phones count mobile data (a
# video's size before it plays on mobile data, SC-10).
# STOP and YES are words people type to us on WhatsApp (YES <code>: ADR-0011 D-62).
ALLOWED_CAPITALS = {"BHK", "RK", "OTP", "SMS", "STOP", "YES", "HSR", "OK", "MB"}
# "OTP" is allowed only in brackets right after the plain words (standard §5.2).
ALLOWED_FORMS = ("(OTP)",)
WHATSAPP_BUTTON_MAX, WHATSAPP_FOOTER_MAX, WHATSAPP_BODY_MAX = 25, 60, 1024


def read_deck(text: str) -> tuple[dict[str, tuple[str, str, str]], list[str]]:
    """{key: (english, kannada, notes)} and the problems found while reading."""
    rows: dict[str, tuple[str, str, str]] = {}
    problems: list[str] = []
    for number, line in enumerate(text.splitlines(), 1):
        match = ROW.match(line)
        if not match:
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        key = match.group(1)
        if len(cells) != 4:
            problems.append(f"line {number} ({key}): {len(cells)} cells, expected 4")
            continue
        if not KEY.match(key):
            problems.append(f"line {number}: badly formed key {key!r}")
        if key in rows:
            problems.append(f"line {number}: key {key} appears twice")
        english, kannada, notes = (cell.replace("<br>", "\n") for cell in cells[1:])
        rows[key] = (english, kannada, notes)
    return rows, problems


def read_banned(text: str) -> list[tuple[str, bool]]:
    """[(term, allowed on team screens)] from the standard's banned-words table (§5.2)."""
    section = text.split("### 5.2 Banned words", 1)[1].split("\n### ", 1)[0]
    banned = []
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not line.startswith("|") or len(cells) != 3 or set(cells[0]) <= {"-"}:
            continue
        term, team = cells[0].strip("`").strip(), cells[2].lower()
        if term.lower().startswith("never say"):
            continue  # the header row
        banned.append((term, team.startswith("yes")))
    return banned


def contains(text: str, term: str) -> bool:
    if term.isascii():
        return re.search(rf"(?<![\w-]){re.escape(term)}(?![\w-])", text, re.IGNORECASE) is not None
    return term in text  # Kannada: vowel signs are not "word" characters for \b


def is_team(key: str, notes: str) -> bool:
    return key.startswith(TEAM_PREFIXES) or "team screens" in notes.lower()


def check_rows(rows: dict[str, tuple[str, str, str]], banned: list[tuple[str, bool]]) -> list[str]:
    problems = []
    for key, (english, kannada, notes) in rows.items():
        if not english or not kannada:
            problems.append(f"{key}: English or Kannada is empty")
            continue
        if "[latin-ok]" not in notes and not KANNADA.search(kannada):
            problems.append(f"{key}: the Kannada text has no Kannada letters")
        if set(PLACEHOLDER.findall(english)) != set(PLACEHOLDER.findall(kannada)):
            problems.append(
                f"{key}: placeholders differ: {sorted(set(PLACEHOLDER.findall(english)))} vs "
                f"{sorted(set(PLACEHOLDER.findall(kannada)))}"
            )
        team = is_team(key, notes)
        for language, text in (("English", english), ("Kannada", kannada)):
            plain = text
            for form in ALLOWED_FORMS:
                plain = plain.replace(form, "")
            plain = PLACEHOLDER.sub("", plain)
            for term, team_ok in banned:
                if contains(plain, term) and not (team and team_ok):
                    problems.append(f"{key}: {language} uses the banned word {term!r}")
            if re.search(r"\b[a-z]+_[a-z_]+\b", plain):
                problems.append(f"{key}: {language} contains a code-like word (snake_case)")
            for word in re.findall(r"\b[A-Z]{2,}\b", plain):
                if word not in ALLOWED_CAPITALS:
                    problems.append(f"{key}: {language} uses the capitals {word!r}")
    return problems


def characters(text: str) -> int:
    """WhatsApp counts characters; count UTF-16 units too, so an emoji can't sneak past."""
    return max(len(text), len(text.encode("utf-16-le")) // 2)


def check_whatsapp(rows: dict[str, tuple[str, str, str]]) -> list[str]:
    problems = []
    for key, (english, kannada, notes) in rows.items():
        if not key.startswith("whatsapp."):
            continue
        if notes.startswith("Button"):
            limit, what = WHATSAPP_BUTTON_MAX, "button"
        elif key.endswith(".footer"):
            limit, what = WHATSAPP_FOOTER_MAX, "footer"
        else:
            limit, what = WHATSAPP_BODY_MAX, "body"
        for language, text in (("English", english), ("Kannada", kannada)):
            if characters(text) > limit:
                problems.append(f"{key}: {language} {what} has {characters(text)} > {limit}")
    return problems


def python_files(apps: Path) -> list[Path]:
    return [
        path
        for path in apps.rglob("*.py")
        if "tests" not in path.parts and "migrations" not in path.parts
    ]


def raised_error_codes(apps: Path) -> set[str]:
    """`code="..."` arguments, and `code = "..."` / `default_code = "..."` (DRF exceptions)
    attributes of exception classes."""
    codes = set()
    for path in python_files(apps):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for keyword in node.keywords:
                    if keyword.arg == "code" and isinstance(keyword.value, ast.Constant):
                        codes.add(keyword.value.value)
            elif isinstance(node, ast.ClassDef):
                for item in node.body:
                    if (
                        isinstance(item, ast.Assign)
                        and [getattr(t, "id", None) for t in item.targets]
                        in (["code"], ["default_code"])
                        and isinstance(item.value, ast.Constant)
                    ):
                        codes.add(item.value.value)
    return {code for code in codes if isinstance(code, str)}


def choice_values(apps: Path) -> dict[str, list[str]]:
    """{choice class name: [stored values]} for every TextChoices class in backend/apps."""
    found: dict[str, list[str]] = {}
    for path in python_files(apps):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            bases = {getattr(base, "attr", getattr(base, "id", "")) for base in node.bases}
            if "TextChoices" not in bases:
                continue
            values = []
            for item in node.body:
                if not isinstance(item, ast.Assign):
                    continue
                value = item.value
                if isinstance(value, ast.Tuple) and value.elts:
                    value = value.elts[0]
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    values.append(value.value)
            if node.name in found and found[node.name] != values:
                raise SystemExit(f"two different TextChoices classes are named {node.name}")
            found[node.name] = values
    return found


def quality_flags(apps: Path) -> set[str]:
    tree = ast.parse((apps / "media" / "rules.py").read_text(encoding="utf-8"))
    flags = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and getattr(node.func, "attr", "") == "append"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ):
            flags.add(node.args[0].value)
    return flags


def facts_from(apps: Path) -> dict:
    return {
        "codes": sorted(raised_error_codes(apps)),
        "choices": choice_values(apps),
        "flags": sorted(quality_flags(apps)),
    }


def backend_facts() -> dict:
    """The codes, choices and flags in the backend source. It is Python 3.14 code
    (`except A, B:`), so an older host Python sends this file into the web image to read it."""
    if sys.version_info >= (3, 14):
        return facts_from(BACKEND_APPS)
    command = ["docker", "compose", "run", "--rm", "--no-deps", "-T", "web"]
    command += ["python", "-", "--backend-facts", "/app/apps"]
    # A fixed command with no user input; "docker" is found on PATH like in a terminal.
    result = subprocess.run(  # noqa: S603
        command,
        cwd=ROOT,
        input=Path(__file__).read_text(encoding="utf-8"),
        capture_output=True,
        encoding="utf-8",  # this file holds Kannada; Windows would default to cp1252
        timeout=300,
        check=True,
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


def check_coverage(rows: dict[str, tuple[str, str, str]]) -> tuple[list[str], dict[str, int]]:
    problems = []
    facts = backend_facts()
    codes = set(facts["codes"]) | EXTRA_ERROR_CODES
    problems += [
        f"API error code {c!r} has no key error.{c}"
        for c in sorted(codes)
        if f"error.{c}" not in rows
    ]
    choices = facts["choices"]
    for name, prefix in CHOICE_PREFIXES.items():
        if name not in choices:
            problems.append(f"choice class {name} not found in backend/apps (renamed?)")
            continue
        problems += [
            f"{name}.{v}: no key {prefix}.{v}" for v in choices[name] if f"{prefix}.{v}" not in rows
        ]
    flags = set(facts["flags"])
    problems += [
        f"quality flag {f!r}: no key quality.{f}"
        for f in sorted(flags)
        if f"quality.{f}" not in rows
    ]
    counts = {
        "error codes": len(codes),
        "choice classes": len(CHOICE_PREFIXES),
        "choice values": sum(len(choices.get(n, [])) for n in CHOICE_PREFIXES),
        "quality flags": len(flags),
    }
    return problems, counts


def check_design_keys(rows: dict[str, tuple[str, str, str]]) -> tuple[list[str], int]:
    used: set[str] = set()
    for path in sorted(DESIGN_SOURCES.glob("*.js")) if DESIGN_SOURCES.exists() else []:
        used |= set(DESIGN_KEY.findall(path.read_text(encoding="utf-8")))
    return [
        f"the designs use {k}, which is not in the deck" for k in sorted(used - rows.keys())
    ], len(used)


def team_bundle_text(rows: dict[str, tuple[str, str, str]]) -> str:
    """The team app's words: an ES module, one key per line (readable diffs)."""
    lines = [
        f"  {json.dumps(key)}: {json.dumps({'en': en, 'kn': kn}, ensure_ascii=False)}"
        for key, (en, kn, _notes) in sorted(rows.items())
    ]
    head = (
        "/* GENERATED by scripts/check_copy_deck.py --write from docs/copy-deck-v1.md.",
        " * Do not edit: change the deck, then write again (the deck check fails if stale). */",
        "export const COPY = {",
    )
    return "\n".join([*head, ",\n".join(lines) + ",", "};", ""])


def check_team_app(rows: dict[str, tuple[str, str, str]]) -> tuple[list[str], int]:
    """The bundle matches the deck; every t("key") in the app's code is in the deck."""
    if not TEAM_APP.exists():
        return [], 0
    problems = []
    current = TEAM_BUNDLE.read_text(encoding="utf-8") if TEAM_BUNDLE.exists() else ""
    if current != team_bundle_text(rows):
        problems.append(
            "the team app's words are out of date: run python scripts/check_copy_deck.py --write"
        )
    used: set[str] = set()
    for path in sorted(TEAM_APP.glob("*.js")):
        if path != TEAM_BUNDLE and path.name not in TEAM_VENDORED:
            used |= set(DESIGN_KEY.findall(path.read_text(encoding="utf-8")))
    problems += [
        f"the team app uses {k}, which is not in the deck" for k in sorted(used - rows.keys())
    ]
    review: set[str] = set()
    for path in sorted(REVIEW_APP.glob("*.js")) if REVIEW_APP.exists() else []:
        review |= set(DESIGN_KEY.findall(path.read_text(encoding="utf-8")))
    problems += [
        f"the review screen uses {k}, which is not in the deck"
        for k in sorted(review - rows.keys())
    ]
    return problems, len(used | review)


def server_bundle_text(rows: dict[str, tuple[str, str, str]]) -> str:
    """The server's words (apps/core/words.py): JSON, one key per line (readable diffs)."""
    lines = [
        f"  {json.dumps(key)}: {json.dumps({'en': en, 'kn': kn}, ensure_ascii=False)}"
        for key, (en, kn, _notes) in sorted(rows.items())
    ]
    return "{\n" + ",\n".join(lines) + "\n}\n"


def check_server_pages(rows: dict[str, tuple[str, str, str]]) -> tuple[list[str], int]:
    """The JSON matches the deck; every t("key") in the seeker code is in the deck."""
    problems = []
    current = SERVER_BUNDLE.read_text(encoding="utf-8") if SERVER_BUNDLE.exists() else ""
    if current != server_bundle_text(rows):
        problems.append(
            "the server's words are out of date: run python scripts/check_copy_deck.py --write"
        )
    used: set[str] = set()
    for path in sorted(SEEKER_APP.rglob("*.py")) if SEEKER_APP.exists() else []:
        if "tests" not in path.parts:
            used |= set(DESIGN_KEY.findall(path.read_text(encoding="utf-8")))
    problems += [
        f"the seeker pages use {k}, which is not in the deck" for k in sorted(used - rows.keys())
    ]
    return problems, len(used)


def write_team_bundle() -> int:
    rows, problems = read_deck(DECK.read_text(encoding="utf-8"))
    if problems:
        raise SystemExit("the copy deck has problems; fix them first: " + "; ".join(problems))
    TEAM_BUNDLE.write_text(team_bundle_text(rows), encoding="utf-8", newline="\n")
    print(f"wrote {TEAM_BUNDLE.relative_to(ROOT).as_posix()}: {len(rows)} keys")
    SERVER_BUNDLE.write_text(server_bundle_text(rows), encoding="utf-8", newline="\n")
    print(f"wrote {SERVER_BUNDLE.relative_to(ROOT).as_posix()}: {len(rows)} keys")
    return 0


def collect_problems() -> list[str]:
    rows, problems = read_deck(DECK.read_text(encoding="utf-8"))
    banned = read_banned(STANDARD.read_text(encoding="utf-8"))
    problems += check_rows(rows, banned)
    problems += check_whatsapp(rows)
    coverage, counts = check_coverage(rows)
    problems += coverage
    design, used = check_design_keys(rows)
    problems += design
    team, team_used = check_team_app(rows)
    problems += team
    server, seeker_used = check_server_pages(rows)
    problems += server
    print(
        f"copy-deck-v1.md: {len(rows)} keys in English + Kannada; {len(banned)} banned words; "
        f"covers {counts['error codes']} error codes, {counts['choice values']} values of "
        f"{counts['choice classes']} choice classes, {counts['quality flags']} quality flags; "
        f"designs use {used} keys; the team app and the review screen use {team_used} keys by "
        f"name; the seeker pages {seeker_used}"
    )
    return problems


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Kannada on a Windows console
    if sys.argv[1:2] == ["--backend-facts"]:  # inside the web image, see backend_facts()
        print(json.dumps(facts_from(Path(sys.argv[2]))))
        return 0
    if sys.argv[1:2] == ["--write"]:
        return write_team_bundle()
    problems = collect_problems()
    print("RESULT:", "consistent" if not problems else f"{len(problems)} problem(s)")
    for problem in problems:
        print(" -", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
