"""Reference stack T-1 (#152): Whisper loads and transcribes once before serving."""

import io
import wave

from fastapi.testclient import TestClient

from ovas_stt_whisper import main
from ovas_stt_whisper.engine import Transcript


class FakeEngine:
    def __init__(self) -> None:
        self.calls: list[bytes] = []

    def transcribe(self, audio: bytes, language: str | None) -> Transcript:
        self.calls.append(audio)
        return Transcript(text="", language=language or "en", duration_ms=500)


def test_startup_warms_the_model_before_serving(monkeypatch):  # reference-stack AC-3
    fake = FakeEngine()
    monkeypatch.setattr(main, "get_engine", lambda: fake)
    with TestClient(main.app) as client:
        assert len(fake.calls) == 1  # one transcription happened during startup
        with wave.open(io.BytesIO(fake.calls[0])) as w:  # it was a real WAV of silence
            assert w.getnchannels() == 1
            assert w.getframerate() == 16_000
            assert w.getnframes() > 0
        body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["warm"] is True


def test_a_failed_warmup_does_not_stop_the_service(monkeypatch):
    def broken():
        raise RuntimeError("model download failed")

    monkeypatch.setattr(main, "get_engine", broken)
    with TestClient(main.app) as client:
        res = client.get("/health")
    assert res.status_code == 200
    assert res.json()["warm"] is False
