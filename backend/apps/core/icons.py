"""Icons for pages the server draws (the seeker website, P4-I01): the same Material Symbols as
the team app and the review screen (simplicity standard §4), read from the team app's generated
static/team/icons.js (scripts/fetch_team_icons.py), so there is one icon set to update.

Each icon is drawn inline as an SVG (no icon font, no extra request on a cheap phone), with the
class `ic` the design checks look for, and hidden from screen readers: the words beside it say
what it means (SC-6).
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString

ICONS_JS = Path(__file__).resolve().parent.parent / "capture" / "static" / "team" / "icons.js"
LINE = re.compile(r'^\s*("[a-z0-9_.]+"): (\[.*\]),$')


@cache
def icon_paths() -> dict[str, list[str]]:
    """{name: [svg path data]}: one generated line per icon (`"name": ["M…", …],`)."""
    found = {}
    for line in ICONS_JS.read_text(encoding="utf-8").splitlines():
        match = LINE.match(line)
        if match:
            found[json.loads(match.group(1))] = json.loads(match.group(2))
    return found


def svg(name: str, extra_class: str = "") -> SafeString:
    """An inline icon. An unknown name is a bug: KeyError (add it to fetch_team_icons.py)."""
    paths = format_html_join("", '<path d="{}"/>', ((d,) for d in icon_paths()[name]))
    css = f"ic {extra_class}".strip()
    return format_html(
        '<svg class="{}" viewBox="0 -960 960 960" aria-hidden="true" focusable="false">{}</svg>',
        css,
        paths,
    )
