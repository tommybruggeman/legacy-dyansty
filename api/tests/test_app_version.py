from fastapi.testclient import TestClient

from api import app_version, main


def test_app_version_needs_no_sign_in(monkeypatch):
    monkeypatch.delenv("APP_MIN_BUILD", raising=False)
    body = TestClient(main.app).get("/app/version").json()
    assert body == {"min_build": app_version.MIN_BUILD, "store_url": app_version.STORE_URL}


def test_env_raises_the_minimum(monkeypatch):
    monkeypatch.setenv("APP_MIN_BUILD", "130")
    assert app_version.min_build() == 130
    monkeypatch.setenv("APP_MIN_BUILD", "oops")
    assert app_version.min_build() == app_version.MIN_BUILD
