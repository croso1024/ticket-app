import re
from pathlib import Path

import pytest

from app.core.config import ConfigError, Settings

REPO_ROOT = Path(__file__).parents[3]
DATABASE_URL = "postgresql://user:db-password@localhost:5432/ticket"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)


def test_defaults(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    settings = Settings.load()
    assert settings.allowed_origins == frozenset()
    assert settings.checkpoint_kill_at is None


def test_empty_values_are_treated_as_unset(monkeypatch):
    # Docker Compose 的 ${NAME:-} 會傳入空字串
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("DB_POOL_SIZE", "")
    monkeypatch.setenv("CHECKPOINT_KILL_AT", "")
    assert Settings.load() == Settings(database_url=DATABASE_URL)


def test_allowed_origins_are_separated_by_comma(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:8080, https://Tickets.example.com,")
    assert Settings.load().allowed_origins == {
        "http://localhost:8080",
        "https://tickets.example.com",
    }


def test_default_ports_are_removed_from_allowed_origins(monkeypatch):
    # GATEWAY_PORT=80 時，瀏覽器送出的是 http://localhost
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv(
        "ALLOWED_ORIGINS",
        "http://localhost:80,https://a.example.com:443,http://b.example.com:443,http://c:8080",
    )
    assert Settings.load().allowed_origins == {
        "http://localhost",
        "https://a.example.com",
        "http://b.example.com:443",
        "http://c:8080",
    }


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DATABASE_URL", "mysql://user:db-password@localhost/ticket"),
        ("DATABASE_URL", "postgresql://user:db-password@localhost"),
        ("DB_POOL_SIZE", "0"),
        ("ALLOWED_ORIGINS", "http://localhost:8080/"),
        ("ALLOWED_ORIGINS", "*"),
        ("CHECKPOINT_KILL_AT", "no.such.checkpoint"),
    ],
)
def test_invalid_value_is_rejected_without_leaking_it(monkeypatch, name, value):
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError) as raised:
        Settings.load()
    [problem] = raised.value.problems
    assert problem.startswith(name)
    assert "db-password" not in problem


def test_missing_required_value_is_reported():
    with pytest.raises(ConfigError, match="DATABASE_URL"):
        Settings.load()


def test_every_compose_variable_is_documented():
    compose = (REPO_ROOT / "compose.yaml").read_text(encoding="utf-8")
    example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    # 預設值由其他變數組成的項目（ALLOWED_ORIGINS）只取得名稱，不比對預設值
    names = set(re.findall(r"\$\{([A-Z_]+)", compose))
    defaults = dict(re.findall(r"\$\{([A-Z_]+):-([^${}]*)\}", compose))
    documented = dict(re.findall(r"^(?:# )?([A-Z_]+)=(.*)$", example, flags=re.MULTILINE))
    assert names
    assert names - documented.keys() == set()
    assert {name: documented[name] for name in defaults} == defaults
