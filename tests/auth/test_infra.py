"""第 08 轮阶段 1：配置、应用入口和数据库健康检查。"""
import os
from pathlib import Path
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


ROOT = Path(__file__).resolve().parents[2]


def test_session_defaults_to_eight_hours():
    settings = Settings(
        session_secret="test-only-session-secret-not-a-production-secret",
        environment="test",
    )
    assert settings.session_max_age == 8 * 60 * 60
    assert settings.session_cookie == "new_douban_session"


def test_settings_reject_missing_secret(monkeypatch):
    monkeypatch.delenv("DOUBAN_SESSION_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="DOUBAN_SESSION_SECRET"):
        Settings.from_env()


def test_settings_reject_short_secret(monkeypatch):
    monkeypatch.setenv("DOUBAN_SESSION_SECRET", "too-short")
    with pytest.raises(RuntimeError, match="至少需要 32"):
        Settings.from_env()


def test_settings_require_secure_cookie_in_production(monkeypatch):
    monkeypatch.setenv("DOUBAN_SESSION_SECRET", "x" * 64)
    monkeypatch.setenv("DOUBAN_ENV", "production")
    monkeypatch.setenv("DOUBAN_SESSION_SECURE", "false")
    with pytest.raises(RuntimeError, match="production"):
        Settings.from_env()


def test_settings_allow_secure_cookie_in_production(monkeypatch):
    monkeypatch.setenv("DOUBAN_SESSION_SECRET", "x" * 64)
    monkeypatch.setenv("DOUBAN_ENV", "production")
    monkeypatch.setenv("DOUBAN_SESSION_SECURE", "true")
    settings = Settings.from_env()
    assert settings.session_secure is True
    assert "x" * 64 not in repr(settings)


def test_app_import_fails_without_session_secret():
    env = os.environ.copy()
    env.pop("DOUBAN_SESSION_SECRET", None)
    proc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-c", "import app.main"],
        cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf8",
    )
    assert proc.returncode != 0
    assert "DOUBAN_SESSION_SECRET" in proc.stdout + proc.stderr


def test_health_is_public_and_checks_real_database(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_does_not_expose_database_error(test_settings):
    def broken_factory():
        raise RuntimeError("database password secret-should-not-appear")

    app = create_app(settings=test_settings, connection_factory=broken_factory)
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert "secret-should-not-appear" not in response.text


def test_health_route_is_in_openapi(client):
    schema = client.get("/openapi.json").json()
    assert "/health" in schema["paths"]
