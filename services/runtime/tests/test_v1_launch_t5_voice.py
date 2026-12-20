"""v1-launch T-5 (#177): the vet template's question scenario runs in voice, in CI.

The scenario's own scripted lines go through the real voice pipeline on phone_band audio, against
the vet clinic template, on the same fakes as the CI voice e2e (no models, no provider network).
CI runs this file in the offline voice step, beside the T-10 e2e.
"""

from collections.abc import Callable
from typing import Any

import pytest
from pipecat.frames.frames import TranscriptionFrame
from pipecat.utils.time import time_now_iso8601

from ovas_core.templates import TEMPLATES, VET_CLINIC_VOICE_SCENARIOS
from ovas_core.testing import FakeLlm
from ovas_runtime import eval_voice
from ovas_runtime.pipeline.testing import FakeSTT

from .test_eval_voice import rig, run_voice  # noqa: F401  (rig is a fixture)

[QUESTION] = [
    s
    for s in VET_CLINIC_VOICE_SCENARIOS
    if {"kind": "exact", "on": "variable", "name": "call_type", "equals": "question"} in s["checks"]
]


class LinesSTT(FakeSTT):
    """Fake STT that hears each scripted line in turn, once the caller has played it.

    VAD can split one spoken line into two segments on a slow machine, and the second can arrive
    after the agent has already replied. So line N is only heard once the caller has played N
    lines (`spoken`); any further segment yields nothing, like silence (#209).
    """

    def __init__(self, lines: list[str], spoken: Callable[[], int]) -> None:
        super().__init__()
        self.lines = list(lines)
        self.spoken = spoken
        self.heard = 0

    async def run_stt(self, audio: bytes):  # type: ignore[no-untyped-def]
        if not audio or self.heard >= min(self.spoken(), len(self.lines)):
            return
        self.heard += 1
        yield TranscriptionFrame(
            text=self.lines[self.heard - 1], user_id="caller", timestamp=time_now_iso8601()
        )


def played_lines(monkeypatch: pytest.MonkeyPatch) -> Callable[[], int]:
    """Counts the lines the eval's caller has played into the call."""
    count = {"n": 0}
    push = eval_voice.CallerTrack.push

    def counted(self: eval_voice.CallerTrack, pcm48: bytes) -> None:
        count["n"] += 1
        push(self, pcm48)

    monkeypatch.setattr(eval_voice.CallerTrack, "push", counted)
    return lambda: count["n"]


async def test_a_late_segment_of_a_line_is_not_heard_as_the_next_line():  # evals FR-10, #209
    spoken = {"n": 1}
    stt = LinesSTT(["first", "second"], lambda: spoken["n"])
    heard = [f.text async for f in stt.run_stt(b"a")]
    late = [f.text async for f in stt.run_stt(b"b")]  # same line, after the agent replied
    spoken["n"] = 2
    second = [f.text async for f in stt.run_stt(b"c")]
    assert (heard, late, second) == (["first"], [], ["second"])


def fills(values: dict[str, Any]):
    return lambda props: {k: values.get(k, "") for k in props}


async def test_the_question_scenario_runs_in_voice_to_the_answered_end(rig, monkeypatch):  # noqa: F811
    sink, use = rig
    turns: list[str] = QUESTION["caller"]["turns"]
    llm = FakeLlm(
        replies=["We're open from 9am to 1pm on Saturday."],
        choices=[1, 1],
        extract=fills({"call_type": "question"}),
    )
    stt = LinesSTT(turns, played_lines(monkeypatch))
    use(stt, llm, TEMPLATES["vet_clinic"].build())
    body = {"turns": turns, "voice": {"preset": QUESTION["audio_presets"][0]}}
    data = (await run_voice(body)).json()
    assert data["error"] is None, data
    assert [line["heard"] for line in data["heard"]] == turns
    nodes = [p["node_id"] for p in sink.of("node_enter")]
    assert nodes[-2:] == ["question", "answered"]
    assert sink.end_calls and sink.end_calls[-1].get("outcome") == "answered"
