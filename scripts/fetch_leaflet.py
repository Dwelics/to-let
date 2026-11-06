"""Download Leaflet (the street map on F1-03, task P3-I15) into the team app, checked.

Usage (from the repository root; host Python, internet needed):
    python scripts/fetch_leaflet.py

Leaflet 1.9.4 (BSD-2-Clause, https://leafletjs.com), npm's "latest" release, published
2023-05-18. The tarball comes from the npm registry and must match the sha512 integrity the
registry publishes for it (pinned below); then only three files are taken out of it, unchanged:
dist/leaflet.js, dist/leaflet.css and the LICENSE. They go to
backend/apps/capture/static/team/ (no build step; the service worker keeps them for offline use).
"""

from __future__ import annotations

import base64
import hashlib
import io
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "backend" / "apps" / "capture" / "static" / "team"
VERSION = "1.9.4"
TARBALL = f"https://registry.npmjs.org/leaflet/-/leaflet-{VERSION}.tgz"
# The registry's own "dist.integrity" for leaflet@1.9.4 (read 2026-11-06).
INTEGRITY = (
    "sha512-nxS1ynzJOmOlHp+iL3FyWqK89GtNL8U8rvlMOsQdTTssxZwCXh8N2"
    "NB3GDQOL+YR3XnWyZAxwQixURb+FA74PA=="
)
FILES = {
    "package/dist/leaflet.js": "leaflet.js",
    "package/dist/leaflet.css": "leaflet.css",
    "package/LICENSE": "leaflet-LICENSE.txt",
}
MAX_BYTES = 10 * 1024 * 1024


def download() -> bytes:
    # A fixed https address of the npm registry (no user input).
    with urllib.request.urlopen(TARBALL, timeout=60) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise SystemExit("the tarball is larger than expected: stopped")
    digest = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()
    if digest != INTEGRITY:
        raise SystemExit(f"integrity mismatch: got {digest}, expected {INTEGRITY}")
    return data


def main() -> int:
    data = download()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for member, name in FILES.items():
            entry = archive.getmember(member)  # by exact name: nothing else is read
            if not entry.isfile():
                raise SystemExit(f"{member} is not a plain file")
            content = archive.extractfile(entry).read()
            (OUT / name).write_bytes(content)
            sha256 = hashlib.sha256(content).hexdigest()
            print(
                f"wrote {(OUT / name).relative_to(ROOT).as_posix()}: {len(content)} bytes, "
                f"sha256 {sha256}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
