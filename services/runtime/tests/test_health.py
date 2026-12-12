import tomllib
from pathlib import Path

from fastapi.testclient import TestClient

from ovas_runtime import __version__
from ovas_runtime.main import app


def test_health():
    assert TestClient(app).get("/health").json() == {"status": "ok", "version": __version__}


def test_health_version_matches_pyproject():  # chore #139: /health reported 0.6.0 after 0.7.1
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    expected = tomllib.loads(pyproject.read_text())["project"]["version"]
    assert TestClient(app).get("/health").json()["version"] == expected
