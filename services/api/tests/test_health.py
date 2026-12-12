import tomllib
from pathlib import Path

from ovas_api.config import get_settings

PYPROJECT_VERSION = tomllib.loads(
    (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
)["project"]["version"]


async def test_health_reports_db_ok_and_unreachable_services(client, monkeypatch):  # M0 AC-3
    settings = get_settings()
    monkeypatch.setattr(settings, "runtime_url", "http://127.0.0.1:9")
    monkeypatch.setattr(settings, "tts_url", "http://127.0.0.1:9")
    monkeypatch.setattr(settings, "stt_url", "http://127.0.0.1:9")
    body = (await client.get("/health")).json()
    assert body["api"]["status"] == "ok"
    assert body["db"]["status"] == "ok"
    assert body["runtime"]["status"] == "unreachable"
    assert body["tts"]["status"] == "unreachable"
    assert body["stt"]["status"] == "unreachable"


async def test_health_version_matches_pyproject(
    client,
):  # chore #139: /health reported 0.6.0 after 0.7.1
    assert (await client.get("/health")).json()["api"]["version"] == PYPROJECT_VERSION
