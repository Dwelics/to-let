"""/healthz (liveness) and /readyz (readiness)."""

import pytest
from django.db import OperationalError

from apps.core import views


def test_healthz_returns_ok_without_touching_the_database(client):
    # pytest-django blocks database access in tests without the django_db mark,
    # so this passing proves liveness never depends on the database.
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert "no-store" in response.headers["Cache-Control"]


def test_healthz_only_allows_get(client):
    assert client.post("/healthz").status_code == 405


@pytest.mark.django_db
@pytest.mark.integration
def test_readyz_ok_when_database_and_storage_answer(client, media_bucket):
    response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok", "storage": "ok"}}


@pytest.mark.django_db
def test_readyz_503_when_storage_is_down(client, monkeypatch):
    def storage_down(*args, **kwargs):
        raise ConnectionError("storage unreachable")

    monkeypatch.setattr(views.storage, "check_bucket", storage_down)

    response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "checks": {"database": "ok", "storage": "error"}}


@pytest.mark.integration
def test_readyz_503_when_database_is_down(client, monkeypatch, media_bucket):
    class BrokenConnection:
        def cursor(self):
            raise OperationalError("database unreachable")

    monkeypatch.setattr(views, "connection", BrokenConnection())

    response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "checks": {"database": "error", "storage": "ok"}}
    # The public response never leaks the error text.
    assert b"unreachable" not in response.content
