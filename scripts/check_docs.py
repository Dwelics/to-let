"""Check that the project docs agree with themselves and with the code.

Usage (from the repository root, with Docker running):
    python scripts/check_docs.py

Checks (context.md §13 "Testing and verification procedures"):
1. docs/plan.md: sections 1-24; unique task IDs with allowed statuses; the §15 progress
   tracker lists exactly the DONE tasks; decisions D-01... and RR-001... have no gaps; every
   table row has as many cells as its header.
2. docs/data-model-v1.md §4 lists exactly the fields of every model's PRIVACY map, with the same
   privacy class (the maps are read from Django inside the web image).
3. docs/context.md names the same next task as plan.md §24.
4. docs/session-logs.md: session numbers run 001, 002, ... and the file ends with the latest.
5. docs/copy-deck-v1.md: plain words in English + Kannada for every API error code and choice
   value, no banned words, WhatsApp limits (scripts/check_copy_deck.py, P2-D12).
Prints what it checked; exits with 1 if anything disagrees.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_copy_deck

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
ALLOWED_STATUSES = {"NOT STARTED", "IN PROGRESS", "BLOCKED", "DONE", "DEFERRED", "CANCELLED"}
TASK_ID = r"P\d-[A-Z]+\d+"
# "Every table has id, created_at and updated_at (INTERNAL, staff only) unless noted."
IMPLICIT_INTERNAL_FIELDS = {"id", "created_at", "updated_at"}
PRIVACY_MAPS_COMMAND = (
    "import json; from django.apps import apps; print(json.dumps({m._meta.label: "
    "{k: str(v) for k, v in m.PRIVACY.items()} for c in apps.get_app_configs() "
    "if c.name.startswith('apps.') for m in c.get_models() if not m._meta.proxy}))"
)


def read(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


def numbered(prefix: str, numbers: list[int], width: int) -> list[str]:
    """Problems if the numbers are not 1, 2, 3, ... in order."""
    expected = list(range(1, len(numbers) + 1))
    if numbers == expected:
        return []
    return [f"{prefix} numbers are not 1..n in order: {[f'{n:0{width}d}' for n in numbers]}"]


def check_plan(plan: str) -> list[str]:
    problems: list[str] = []
    sections = [int(n) for n in re.findall(r"^## (\d+)\. ", plan, re.MULTILINE)]
    if sections != list(range(1, 25)):
        problems.append(f"plan sections should be 1..24, found {sections}")

    s15 = plan.split("\n## 15. ", 1)[1].split("\n## 16. ", 1)[0]
    tracker = s15.split("### Progress tracker", 1)[1].split("**In progress:**", 1)[0]
    tracker_ids = set(re.findall(rf"^\| [\d-]+ \| ({TASK_ID}) \|", tracker, re.MULTILINE))
    tasks: list[str] = []
    statuses: Counter[str] = Counter()
    done: set[str] = set()
    for line in s15.splitlines():
        match = re.match(rf"^\| \*{{0,2}}({TASK_ID})\*{{0,2}} \|", line)
        if not match:
            continue
        task = match.group(1)
        status = re.match(r"`([A-Z ]+)`", line.strip().strip("|").split("|")[-1].strip())
        if not status or status.group(1) not in ALLOWED_STATUSES:
            problems.append(f"{task}: the status cell does not start with an allowed status")
            continue
        tasks.append(task)
        statuses[status.group(1)] += 1
        if status.group(1) == "DONE":
            done.add(task)
    duplicates = sorted(task for task, count in Counter(tasks).items() if count > 1)
    if duplicates:
        problems.append(f"duplicate task IDs: {duplicates}")
    if tracker_ids != done:
        problems.append(
            f"progress tracker {sorted(tracker_ids)} does not match the DONE tasks {sorted(done)}"
        )

    decisions = sorted({int(n) for n in re.findall(r"^\| D-(\d\d) \|", plan, re.MULTILINE)})
    problems += numbered("Decision (D-)", decisions, 2)
    reviews = [int(n) for n in re.findall(r"^### RR-(\d{3}) ", plan, re.MULTILINE)]
    problems += numbered("Research Review (RR-)", reviews, 3)
    problems += check_tables("plan.md", plan)
    print(
        f"plan.md: {len(sections)} sections; {len(tasks)} tasks, {len(set(tasks))} unique; "
        f"{dict(statuses)}; tracker {len(tracker_ids)} = DONE {len(done)}; "
        f"D-01..D-{decisions[-1]:02d}; RR-001..RR-{reviews[-1]:03d}"
    )
    return problems


def check_tables(name: str, text: str) -> list[str]:
    problems: list[str] = []
    in_code, header_cells = False, None
    for number, line in enumerate(text.splitlines(), 1):
        if line.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not line.startswith("|"):
            header_cells = None
            continue
        cells = len(line.strip().strip("|").split("|"))
        if header_cells is None:
            header_cells = cells
        elif cells != header_cells:
            problems.append(
                f"{name} line {number}: {cells} cells, but its table header has {header_cells}"
            )
    return problems


def privacy_maps() -> dict[str, dict[str, str]]:
    command = ["docker", "compose", "run", "--rm", "--no-deps", "web"]
    command += ["python", "manage.py", "shell", "-c", PRIVACY_MAPS_COMMAND]
    # A fixed command with no user input; "docker" is found on PATH like in a terminal.
    result = subprocess.run(  # noqa: S603
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=True,
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


def check_data_model(doc: str, maps: dict[str, dict[str, str]]) -> list[str]:
    problems: list[str] = []
    section4 = doc.split("\n## 4.", 1)[1].split("\n## 5.", 1)[0]
    checked: list[str] = []
    for block in re.split(r"\n### 4\.\d+ ", section4)[1:]:
        label = re.match(r"`([\w.]+)`", block).group(1)
        documented: dict[str, str] = {}
        for line in block.splitlines():
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) >= 3 and cells[0].startswith("`"):
                for field in re.findall(r"`(\w+)`", cells[0]):
                    documented[field] = cells[2].lower()
        code = maps.get(label)
        if code is None:
            problems.append(f"data-model-v1.md describes {label}, but no such model exists")
            continue
        checked.append(label)
        for field, privacy_class in code.items():
            if field in documented:
                if documented[field] != privacy_class:
                    problems.append(
                        f"{label}.{field}: the doc says {documented[field]}, "
                        f"the code says {privacy_class}"
                    )
            elif not (field in IMPLICIT_INTERNAL_FIELDS and privacy_class == "internal"):
                problems.append(f"{label}.{field} is missing from data-model-v1.md section 4")
        problems += [
            f"{label}.{field} is in data-model-v1.md but not in the model"
            for field in sorted(documented.keys() - code.keys())
        ]
    problems += [
        f"{label} has no table in data-model-v1.md section 4"
        for label in sorted(maps.keys() - set(checked))
    ]
    print(f"data-model-v1.md: {len(checked)} models compared with their PRIVACY maps")
    return problems


def check_next_task(plan: str, context: str) -> list[str]:
    plan_next = re.search(rf"\*\*Next session: ({TASK_ID})", plan)
    context_next = re.search(
        rf"## \d+\. Next recommended task\s+\*\*({TASK_ID})", context, re.MULTILINE
    )
    if not plan_next or not context_next:
        return ["could not find the next task in plan.md section 24 or context.md"]
    print(f"next task: plan.md section 24 {plan_next.group(1)}, context.md {context_next.group(1)}")
    if plan_next.group(1) != context_next.group(1):
        return ["plan.md section 24 and context.md name different next tasks"]
    return []


def check_session_log(log: str) -> list[str]:
    sessions = [int(n) for n in re.findall(r"^## Session (\d{3}) ", log, re.MULTILINE)]
    print(f"session-logs.md: sessions {sessions[0]:03d}..{sessions[-1]:03d}")
    return numbered("Session", sessions, 3)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # problems may contain Kannada
    plan, context = read("plan.md"), read("context.md")
    problems = check_plan(plan)
    problems += check_data_model(read("data-model-v1.md"), privacy_maps())
    problems += check_next_task(plan, context)
    problems += check_session_log(read("session-logs.md"))
    problems += check_copy_deck.collect_problems()
    print("RESULT:", "consistent" if not problems else f"{len(problems)} problem(s)")
    for problem in problems:
        print(" -", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
