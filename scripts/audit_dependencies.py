"""Known-vulnerability check of everything the backend image ships (plan §16: pip-audit level).

Usage (from the repository root; host Python, Docker running, internet):
    python scripts/audit_dependencies.py

What it checks, against the public OSV database (api.osv.dev; free, no account, no key):
1. Every Python package installed in the web image (runtime + test tools), exact versions.
2. Every Debian source package in the web image (ffmpeg, GDAL, OpenSSL, ...).
3. The vendored Leaflet of the team app (its version from scripts/fetch_leaflet.py).
4. The host's tool venvs (.venv = pre-commit, .venv-design = browser tests) when they exist:
   reported, but they never ship, so they don't fail the check.

Only package names and version numbers leave the laptop. Fails (exit 1) when a shipped Python or
npm package has a known vulnerability, or when Debian has released a fix the image doesn't have
yet (rebuild: `docker compose build --pull web`). Debian entries without a released fix are
counted by package and Debian's urgency, not failed: Debian itself rates them (most
"unimportant"); the `linux` entries are kernel headers only (containers run the host's kernel).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OSV = "https://api.osv.dev/v1"
AGENT = {"User-Agent": "tolet-dependency-audit/1"}


def web(*command: str) -> str:
    """Run a fixed command in a one-off web container (the image, no services)."""
    full = ["docker", "compose", "run", "--rm", "--no-deps", "-T", "web", *command]
    # Fixed commands with no user input; "docker" is found on PATH like in a terminal.
    return subprocess.run(  # noqa: S603
        full, cwd=ROOT, capture_output=True, text=True, timeout=300, check=True
    ).stdout


def pip_list(python: list[str] | Path) -> list[tuple[str, str]]:
    if isinstance(python, Path):
        out = subprocess.run(  # noqa: S603
            [str(python), "-m", "pip", "list", "--format=json"],
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        ).stdout
    else:
        out = web(*python)
    return [(p["name"], p["version"]) for p in json.loads(out.strip().splitlines()[-1])]


def osv(path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    headers = {**AGENT, "Content-Type": "application/json"} if body is not None else AGENT
    for attempt in range(4):  # OSV sometimes answers 502/503 for a moment
        request = urllib.request.Request(f"{OSV}/{path}", data=data, headers=headers)  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:  # noqa: S310
                return json.load(answer)
        except urllib.error.HTTPError as error:
            if error.code < 500 or attempt == 3:
                raise
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


def collect() -> list[tuple[str, str, str, str, bool]]:
    """(ecosystem, name, version, where, shipped)"""
    packages = [
        ("PyPI", n, v, "web image", True)
        for n, v in pip_list(["python", "-m", "pip", "list", "--format=json"])
    ]
    release = re.search(r'VERSION_ID="(\d+)"', web("cat", "/etc/os-release")).group(1)
    seen = set()
    rows = web("dpkg-query", "-W", "-f=${source:Package}\t${source:Version}\n")
    for line in rows.splitlines():
        name, version = line.split("\t")
        if (name, version) not in seen:
            seen.add((name, version))
            packages.append((f"Debian:{release}", name, version, "web image (Debian)", True))
    leaflet = re.search(
        r'^VERSION = "([^"]+)"', (ROOT / "scripts/fetch_leaflet.py").read_text(), re.M
    )
    packages.append(("npm", "leaflet", leaflet.group(1), "team app (vendored)", True))
    for venv in (".venv", ".venv-design"):
        python = ROOT / venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        if python.exists():
            packages += [
                ("PyPI", n, v, f"host {venv} (tooling)", False) for n, v in pip_list(python)
            ]
    return packages


def fixed_versions(vuln: dict, ecosystem: str, name: str) -> tuple[list[str], str | None]:
    fixed, urgency = [], None
    for affected in vuln.get("affected", []):
        package = affected.get("package", {})
        if package.get("ecosystem") != ecosystem or package.get("name", "").lower() != name.lower():
            continue
        for span in affected.get("ranges", []):
            fixed += [event["fixed"] for event in span.get("events", []) if "fixed" in event]
        urgency = (affected.get("ecosystem_specific") or {}).get("urgency") or urgency
    return fixed, urgency


def main() -> int:
    packages = collect()
    queries = [{"package": {"ecosystem": e, "name": n}, "version": v} for e, n, v, _, _ in packages]
    results = []
    for start in range(0, len(queries), 500):
        results += osv("querybatch", {"queries": queries[start : start + 500]})["results"]
    shipped_python = sum(1 for p in packages if p[0] == "PyPI" and p[4])
    debian = sum(1 for p in packages if p[0].startswith("Debian"))
    tooling = sum(1 for p in packages if not p[4])
    print(
        f"Checked {len(packages)} packages: {shipped_python} Python in the image, {debian} Debian "
        f"source packages, Leaflet, {tooling} in host tool venvs"
    )

    problems, warnings, unfixed = [], [], defaultdict(list)
    for (ecosystem, name, version, where, shipped), result in zip(packages, results, strict=True):
        ids = sorted({v["id"] for v in result.get("vulns", [])})
        reported: set[str] = set()  # one line per issue: GHSA-… and PYSEC-… often name the same
        for vid in ids:
            if vid in reported:
                continue
            vuln = osv(f"vulns/{vid}")
            reported |= {vid, *vuln.get("aliases", [])}
            fixed, urgency = fixed_versions(vuln, ecosystem, name)
            if ecosystem.startswith("Debian"):
                if fixed:
                    problems.append(f"{name} {version}: Debian fixed {vid} in {fixed} - rebuild")
                else:
                    unfixed[name].append(urgency or "?")
                continue
            severity = (vuln.get("database_specific") or {}).get("severity") or "?"
            line = (
                f"{name} {version} ({where}): {vid} {severity} fixed in {fixed or '-'}: "
                + (vuln.get("summary") or "")[:100]
            )
            (problems if shipped else warnings).append(line)

    for line in warnings:
        print("  tooling, not shipped:", line)
    print(
        f"Debian entries without a released fix: {sum(len(u) for u in unfixed.values())} "
        f"in {len(unfixed)} packages (Debian's urgency in brackets)"
    )
    for name, urgencies in sorted(unfixed.items(), key=lambda item: -len(item[1]))[:12]:
        counts = {u: urgencies.count(u) for u in sorted(set(urgencies))}
        print(f"  {name}: {len(urgencies)} {counts}")
    for line in problems:
        print("  PROBLEM:", line)
    print("RESULT:", f"{len(problems)} problem(s)" if problems else "no known vulnerability to fix")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
