"""Reference stack T-1 (#152): Kokoro loads and synthesises once before serving."""

import numpy as np
from fastapi.testclient import TestClient

from ovas_tts_kokoro import main
from ovas_tts_kokoro.engine import SAMPLE_RATE


class FakeEngine:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def voices(self) -> list[str]:
        return ["af_heart"]

    def synthesize(self, text: str, voice: str, speed: float, lang: str) -> np.ndarray:
        self.calls.append(text)
        return np.zeros(SAMPLE_RATE // 10, dtype=np.float32)


def test_startup_warms_the_model_before_serving(monkeypatch):  # reference-stack AC-3
    fake = FakeEngine()
    monkeypatch.setattr(main, "models_present", lambda: True)
    monkeypatch.setattr(main, "get_engine", lambda: fake)
    with TestClient(main.app) as client:
        assert len(fake.calls) == 1  # one short synthesis happened during startup
        body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["warm"] is True


def test_missing_models_skip_warmup_and_report_not_warm(monkeypatch):
    def boom():
        raise AssertionError("must not load the engine without model files")

    monkeypatch.setattr(main, "models_present", lambda: False)
    monkeypatch.setattr(main, "get_engine", boom)
    with TestClient(main.app) as client:
        body = client.get("/health").json()
    assert body["status"] == "models missing"
    assert body["warm"] is False


def test_a_failed_warmup_does_not_stop_the_service(monkeypatch):
    def broken():
        raise RuntimeError("onnx load failed")

    monkeypatch.setattr(main, "models_present", lambda: True)
    monkeypatch.setattr(main, "get_engine", broken)
    with TestClient(main.app) as client:
        res = client.get("/health")
    assert res.status_code == 200
    assert res.json()["warm"] is False
