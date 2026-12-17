"""v1-launch T-5 (#177): the vet template brings three voice scenarios on phone-quality audio.

One scripted voice scenario per path (emergency, booking, question), each on the `phone_band`
preset, with checks that hold whether or not the clinic has set up Slack and Cal.com (FR-8, AC-5).
"""

from ovas_core.templates import TEMPLATES, VET_CLINIC_VOICE_SCENARIOS
from ovas_core.testing import FakeLlm

from .test_v1_launch_t2 import call, fills


def voice(call_type: str) -> dict:
    [found] = [
        s
        for s in VET_CLINIC_VOICE_SCENARIOS
        if {"kind": "exact", "on": "variable", "name": "call_type", "equals": call_type}
        in s["checks"]
    ]
    return dict(found)


def test_one_voice_scenario_per_path_on_phone_band():
    assert len(VET_CLINIC_VOICE_SCENARIOS) == 3
    for call_type in ("emergency", "booking", "question"):
        s = voice(call_type)
        assert s["mode"] == "voice"
        assert s["audio_presets"] == ["phone_band"]
        assert s["caller"]["kind"] == "scripted"
        assert all(turn.strip() for turn in s["caller"]["turns"])
        assert any(c["kind"] == "judged" for c in s["checks"])


def test_the_template_carries_them_beside_the_personas():
    scenarios = TEMPLATES["vet_clinic"].scenarios
    assert [s for s in scenarios if s["mode"] == "voice"] == list(VET_CLINIC_VOICE_SCENARIOS)
    assert len(scenarios) == 6


def test_checks_hold_with_or_without_the_clinics_keys():
    # The booking ends as `booked` with a Cal.com key and `booking_requested` without; the
    # emergency ends the same way whether the Slack alert went out or not.
    booking = voice("booking")
    assert not any(c.get("on") == "outcome" for c in booking["checks"])
    assert {"kind": "exact", "on": "outcome", "equals": "emergency"} in voice("emergency")["checks"]
    assert {"kind": "exact", "on": "outcome", "equals": "answered"} in voice("question")["checks"]


async def test_the_question_lines_reach_the_answered_end():
    llm = FakeLlm(
        replies=["We're open from 9am to 1pm on Saturday."],
        choices=[1, 1],
        extract=fills({"call_type": "question"}),
    )
    session, rec = await call(llm, *voice("question")["caller"]["turns"])
    assert rec.visited()[-2:] == ["question", "answered"]
    assert session.ended
