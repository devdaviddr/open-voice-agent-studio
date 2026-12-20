"""Voice turn instrumentation tests (T-6, spec/voice/1.0.0 FR-6; verified by AC-5).

The event-half of AC-5: a finished voice turn stores ``turn_latency`` (user
speech-end → first agent audio + provider durations) and the ``speaking_*`` /
``user_speaking`` state events, with monotonic timeline fields. Same live
pipecat rig as T-4 (``Rig`` here = production composer + production
``TurnInstrumentation`` observer), with ``ChirpTTS`` as a TTS that actually
yields audio. Hermetic: pipecat fakes only, no transport, no provider (AC-10).
"""

from typing import Any

from ovas_core.testing import FakeLlm
from ovas_runtime.pipeline.testing import ChirpTTS

from .test_voice_engine import Rig, base_graph, make_spec

LATENCY_KEYS = {"speech_end_ts", "first_audio_ts", "stt_ms", "llm_ms", "tts_ms", "e2e_ms"}


def _flushed(rig: Rig, kind: str) -> list[dict[str, Any]]:
    return [e["payload"] for e in rig.flushed if e["type"] == kind]


async def test_t6_turn_latency_event_carries_the_breakdown() -> None:
    """AC-5: one turn_latency per spoken turn, payload per spec §7."""
    nodes, edges = base_graph()
    spec = make_spec(nodes, edges)
    async with Rig(spec, FakeLlm(replies=["I am well."]), tts=ChirpTTS(), instrument=True) as rig:
        await rig.wait_for(rig.saw_message("Hello there."))
        await rig.say("How are you?")
        await rig.wait_for(lambda: _flushed(rig, "turn_latency"))
        latencies = _flushed(rig, "turn_latency")
        assert len(latencies) == 1
        payload = latencies[0]
        assert set(payload) == LATENCY_KEYS
        # NFR-1's interval: speech-end -> first audio, measured on one clock.
        assert payload["speech_end_ts"] <= payload["first_audio_ts"]
        assert 0.0 <= payload["e2e_ms"] < 10_000.0
        # Provider durations from the seams we own: the engine's response window
        # and the TTS service's own TTFB metric (audio started, so it exists).
        assert payload["llm_ms"] is not None and payload["llm_ms"] >= 0.0
        assert payload["tts_ms"] is not None and payload["tts_ms"] >= 0.0
        # No VAD audio in a headless rig, so the STT service never starts its
        # speech-end TTFB clock; in a live call the adapter reports it (adapters
        # opt into metrics, T-6) and the same field carries it.
        assert payload["stt_ms"] is None


async def test_t6_speaking_and_user_speaking_events_frame_the_turn() -> None:
    """Agent speaking state is bounded by first audio..stop; user state by the turn."""
    nodes, edges = base_graph()
    spec = make_spec(nodes, edges)
    async with Rig(spec, FakeLlm(replies=["I am well."]), tts=ChirpTTS(), instrument=True) as rig:
        await rig.wait_for(rig.saw_message("Hello there."))
        await rig.say("How are you?")
        await rig.wait_for(lambda: _flushed(rig, "turn_latency"))

        states = [(e["type"], e["payload"]) for e in rig.flushed if e["type"] == "user_speaking"]
        assert [p["state"] for _, p in states] == ["started", "stopped"]
        assert all(p["ts"] > 0 for _, p in states)

        # Greeting + user turn: every speaking_started has its speaking_stopped.
        started = _flushed(rig, "speaking_started")
        stopped = _flushed(rig, "speaking_stopped")
        assert len(started) == len(stopped) == 2

        # Global order: each agent utterance starts before it stops, and the
        # turn_latency closes right after its speaking_stopped.
        types = [e["type"] for e in rig.flushed]
        i = types.index("turn_latency")
        assert types[i - 1] == "speaking_stopped"

        # ts fields are monotonic per event clock (all time.time(), same session).
        ts = [e["payload"]["ts"] for e in rig.flushed if "ts" in e.get("payload", {})]
        assert ts == sorted(ts)
        # The user's speech stop precedes the reply's first audio.
        assert states[1][1]["ts"] <= started[1]["ts"]


async def test_t6_two_turns_close_in_order() -> None:
    """Each turn opens at its speech end and closes at its own first audio."""
    nodes, edges = base_graph()
    spec = make_spec(nodes, edges)
    llm = FakeLlm(replies=["First.", "Second."])
    async with Rig(spec, llm, tts=ChirpTTS(), instrument=True) as rig:
        await rig.wait_for(rig.saw_message("Hello there."))
        await rig.say("one")
        await rig.wait_for(lambda: len(_flushed(rig, "turn_latency")) == 1)
        await rig.say("two")
        await rig.wait_for(lambda: len(_flushed(rig, "turn_latency")) == 2)
        first, second = _flushed(rig, "turn_latency")
        assert first["speech_end_ts"] <= first["first_audio_ts"] < second["speech_end_ts"]
        assert second["speech_end_ts"] <= second["first_audio_ts"]


async def test_t6_audioless_reply_records_no_turn_latency() -> None:
    """No first audio means no latency number — never a fabricated 0."""
    nodes, edges = base_graph()
    spec = make_spec(nodes, edges)
    async with Rig(spec, FakeLlm(replies=["I am well."]), instrument=True) as rig:
        await rig.wait_for(rig.saw_message("Hello there."))
        await rig.say("How are you?")
        # The turn completes (text-mode engine half runs), just produces no audio.
        await rig.wait_for(rig.saw_message("I am well."))
        assert not _flushed(rig, "turn_latency")
        assert not _flushed(rig, "speaking_started")
        # The user's turn is still tracked — their speech happened.
        assert [p["state"] for p in _flushed(rig, "user_speaking")] == ["started", "stopped"]


async def test_t6_edge_variable_and_tool_events_flush_as_they_happen() -> None:
    """Demo stage T-6 AC-12 (FR-15): these events do not wait for a turn boundary."""
    from ovas_runtime.api_client import ApiClient
    from ovas_runtime.pipeline.session import VoiceEvents

    batches: list[list[dict[str, Any]]] = []

    async def record(_sid: str, events: list[dict[str, Any]]) -> None:
        batches.append(events)

    api = ApiClient()
    api.events = record  # type: ignore[method-assign]
    ev = VoiceEvents("s1", api)
    for kind in ("edge", "variable_set", "variable_rejected", "tool_call", "tool_result"):
        batches.clear()
        await ev.emit(kind, {"x": 1})
        assert [e["type"] for b in batches for e in b] == [kind]
    batches.clear()
    await ev.emit("speaking_started", {"ts": 1.0})  # not a flush point
    assert batches == []


async def test_t6_failed_flush_on_edge_requeues_events() -> None:
    """Demo stage T-6 AC-12: a failed flush keeps the events for the next one."""
    from ovas_runtime.api_client import ApiClient
    from ovas_runtime.pipeline.session import VoiceEvents

    sent: list[list[dict[str, Any]]] = []
    fail = True

    async def record(_sid: str, events: list[dict[str, Any]]) -> None:
        if fail:
            raise RuntimeError("api down")
        sent.append(events)

    api = ApiClient()
    api.events = record  # type: ignore[method-assign]
    ev = VoiceEvents("s1", api)
    await ev.emit("edge", {"edge_id": "e1"})
    assert sent == []
    fail = False
    await ev.emit("variable_set", {"name": "pet"})
    assert [e["type"] for e in sent[0]] == ["edge", "variable_set"]


async def test_idle_time_does_not_count_the_agent_speaking_or_the_caller_mid_sentence() -> None:
    """A call is idle only when nobody is talking (the stage showed a call ended at turn 3 of 8)."""
    from ovas_runtime.api_client import ApiClient
    from ovas_runtime.pipeline.session import VoiceEvents

    ev = VoiceEvents("s1", ApiClient())
    ev.last_user_activity = 100.0
    assert ev.quiet_for(now=140.0) == 40.0  # nothing said for 40 s: idle

    await ev.emit("speaking_started", {"ts": 1.0})
    assert ev.quiet_for(now=500.0) == 0.0  # the agent is mid-reply, however long it takes

    await ev.emit("speaking_stopped", {"ts": 2.0})
    ev.last_user_activity = 600.0
    assert ev.quiet_for(now=610.0) == 10.0  # the silence counts from the end of the reply

    await ev.emit("user_speaking", {"state": "started", "ts": 3.0})
    assert ev.quiet_for(now=1000.0) == 0.0  # the caller is mid-sentence, not yet transcribed
    await ev.emit("user_speaking", {"state": "stopped", "ts": 4.0})
    assert ev.quiet_for(now=ev.last_user_activity + 5.0) == 5.0
