"""v1-launch T-5 (#177): the vet template's question scenario runs in voice, in CI.

The scenario's own scripted lines go through the real voice pipeline on phone_band audio, against
the vet clinic template, on the same fakes as the CI voice e2e (no models, no provider network).
CI runs this file in the offline voice step, beside the T-10 e2e.
"""

from collections.abc import Callable
from typing import Any

from pipecat.frames.frames import TranscriptionFrame
from pipecat.utils.time import time_now_iso8601

from ovas_core.templates import TEMPLATES, VET_CLINIC_VOICE_SCENARIOS
from ovas_core.testing import FakeLlm
from ovas_runtime.pipeline.testing import FakeSTT

from .test_eval_voice import rig, run_voice  # noqa: F401  (rig is a fixture)

[QUESTION] = [
    s
    for s in VET_CLINIC_VOICE_SCENARIOS
    if {"kind": "exact", "on": "variable", "name": "call_type", "equals": "question"} in s["checks"]
]


class LinesSTT(FakeSTT):
    """Fake STT that hears each scripted line in turn, once real audio for it arrives.

    VAD can split one spoken line into two segments on a slow machine, so the next line is only
    heard after the agent has replied since the last one; a second segment of the same line
    yields nothing, like silence.
    """

    def __init__(self, lines: list[str], replies: Callable[[], int]) -> None:
        super().__init__()
        self.lines = list(lines)
        self.replies = replies
        self.replies_at_last_line: int | None = None

    async def run_stt(self, audio: bytes):  # type: ignore[no-untyped-def]
        if not audio or not self.lines:
            return
        now = self.replies()
        if self.replies_at_last_line is not None and now <= self.replies_at_last_line:
            return
        self.replies_at_last_line = now
        yield TranscriptionFrame(
            text=self.lines.pop(0), user_id="caller", timestamp=time_now_iso8601()
        )


def fills(values: dict[str, Any]):
    return lambda props: {k: values.get(k, "") for k in props}


async def test_the_question_scenario_runs_in_voice_to_the_answered_end(rig):  # noqa: F811
    sink, use = rig
    turns: list[str] = QUESTION["caller"]["turns"]
    llm = FakeLlm(
        replies=["We're open from 9am to 1pm on Saturday."],
        choices=[1, 1],
        extract=fills({"call_type": "question"}),
    )
    stt = LinesSTT(turns, lambda: len(sink.of("assistant_message")))
    use(stt, llm, TEMPLATES["vet_clinic"].build())
    body = {"turns": turns, "voice": {"preset": QUESTION["audio_presets"][0]}}
    data = (await run_voice(body)).json()
    assert data["error"] is None, data
    assert [line["heard"] for line in data["heard"]] == turns
    nodes = [p["node_id"] for p in sink.of("node_enter")]
    assert nodes[-2:] == ["question", "answered"]
    assert sink.end_calls and sink.end_calls[-1].get("outcome") == "answered"
