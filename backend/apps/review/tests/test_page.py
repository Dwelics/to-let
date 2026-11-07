"""The page of the simple review screen at /review/ (task P3-I11). The screens are tested in a
real browser by scripts/e2e_review.py."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.django_db

STATIC = Path(__file__).resolve().parent.parent / "static" / "review"


class TestThePage:
    def test_the_shell_loads_our_own_files_under_a_strict_policy(self, client, settings):
        settings.S3_PUBLIC_ENDPOINT_URL = "https://media.example.in"

        response = client.get("/review/")

        assert response.status_code == 200
        policy = response["Content-Security-Policy"]
        assert "script-src 'self';" in policy
        assert "style-src 'self';" in policy
        # Photos and voice notes come as short-lived links to our storage; nothing else.
        assert "img-src 'self' https://media.example.in data:;" in policy
        assert "media-src 'self' https://media.example.in blob:;" in policy
        # Only our storage, for the spoken note (P3-I17); nothing anywhere else.
        assert "connect-src 'self' https://media.example.in;" in policy
        assert "frame-ancestors 'none'" in policy
        assert "unsafe-inline" not in policy
        assert "unsafe-eval" not in policy
        html = response.content.decode()
        assert '<script type="module" src="/static/review/app.js"></script>' in html
        assert not re.search(r"<script(?![^>]*\bsrc=)", html)
        assert not re.search(r"\sstyle=|\son[a-z]+=", html)
        assert "csrftoken" in response.cookies

    def test_the_page_holds_no_data(self, client, django_user_model):
        response = client.get("/review/")

        assert response["Cache-Control"] == "no-cache"
        assert "data-help-phone" in response.content.decode()

    def test_only_get(self, client):
        assert client.post("/review/").status_code == 405

    def test_the_screen_uses_no_inline_styles_or_handlers(self):
        """The policy forbids style="" and onclick=: the scripts must not write them."""
        for path in STATIC.glob("*.js"):
            text = path.read_text(encoding="utf-8")
            assert not re.search(r"""\sstyle=["']""", text), path.name
            assert not re.search(r"""\son[a-z]+=["']""", text), path.name
