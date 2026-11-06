import pytest
from django.core.exceptions import ImproperlyConfigured

from config.env import env_bool, env_int, env_list, env_str

VAR = "TOLET_TEST_VARIABLE"


def test_env_str_returns_the_value(monkeypatch):
    monkeypatch.setenv(VAR, "hello")
    assert env_str(VAR) == "hello"


def test_env_str_missing_required_variable_names_it(monkeypatch):
    monkeypatch.delenv(VAR, raising=False)
    with pytest.raises(ImproperlyConfigured, match=VAR):
        env_str(VAR)


def test_env_str_uses_the_default_when_missing(monkeypatch):
    monkeypatch.delenv(VAR, raising=False)
    assert env_str(VAR, "fallback") == "fallback"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1", True),
        ("true", True),
        ("YES", True),
        (" on ", True),
        ("0", False),
        ("false", False),
        ("No", False),
        ("off", False),
    ],
)
def test_env_bool_understands_common_words(monkeypatch, raw, expected):
    monkeypatch.setenv(VAR, raw)
    assert env_bool(VAR, default=not expected) is expected


def test_env_bool_rejects_unknown_words(monkeypatch):
    monkeypatch.setenv(VAR, "maybe")
    with pytest.raises(ImproperlyConfigured, match=VAR):
        env_bool(VAR, default=False)


def test_env_bool_empty_means_default(monkeypatch):
    monkeypatch.setenv(VAR, "")
    assert env_bool(VAR, default=True) is True


def test_env_int_parses_and_rejects(monkeypatch):
    monkeypatch.setenv(VAR, "42")
    assert env_int(VAR, default=0) == 42
    monkeypatch.setenv(VAR, "forty-two")
    with pytest.raises(ImproperlyConfigured, match=VAR):
        env_int(VAR, default=0)


def test_env_list_trims_and_drops_empty_items(monkeypatch):
    monkeypatch.setenv(VAR, " a, b ,,c ")
    assert env_list(VAR) == ["a", "b", "c"]


def test_env_list_default_is_copied(monkeypatch):
    monkeypatch.delenv(VAR, raising=False)
    default = ["x"]
    result = env_list(VAR, default=default)
    result.append("y")
    assert default == ["x"]
