"""The eval scenario shape (evals FR-2), shared by the scenario routes and agent templates.

Kept outside `ovas_api.routes` so a template bundle can carry scenarios (v1-launch T-2) without the
agents route importing the scenarios route, which itself imports the agents route.
"""

import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ovas_api.models import Scenario

AudioPreset = Literal["clean", "noisy", "phone_band", "hesitant"]


class ScriptedCaller(BaseModel):
    """The caller says these lines in order (evals FR-2)."""

    kind: Literal["scripted"]
    turns: list[Annotated[str, Field(min_length=1, max_length=1000)]] = Field(min_length=1)

    @model_validator(mode="after")
    def _no_blank_turns(self) -> "ScriptedCaller":
        if any(not turn.strip() for turn in self.turns):
            raise ValueError("A scripted turn cannot be blank.")
        return self


class PersonaCaller(BaseModel):
    """The workspace LLM improvises toward a goal (evals FR-2)."""

    kind: Literal["persona"]
    goal: str = Field(min_length=1, max_length=500)
    description: str = Field(default="", max_length=2000)
    max_turns: int = Field(default=8, ge=1, le=30)


Caller = Annotated[ScriptedCaller | PersonaCaller, Field(discriminator="kind")]


class ExactOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["exact"] = "exact"
    on: Literal["outcome"]
    equals: str


class ExactVariable(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["exact"] = "exact"
    on: Literal["variable"]
    name: str = Field(min_length=1, max_length=100)
    equals: Any = None
    present: bool | None = None


class ExactTool(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["exact"] = "exact"
    on: Literal["tool"]
    name: str = Field(min_length=1, max_length=100)
    called: bool


class ExactNode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["exact"] = "exact"
    on: Literal["node"]
    node_id: str = Field(min_length=1, max_length=100)
    visited: bool


class JudgedCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["judged"]
    text: str = Field(min_length=1, max_length=1000)


Check = ExactOutcome | ExactVariable | ExactTool | ExactNode | JudgedCheck


class ScenarioIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    mode: Literal["text", "voice"] = "text"
    caller: Caller
    checks: list[Check] = Field(default_factory=list)
    audio_presets: list[AudioPreset] = Field(default_factory=list)
    caller_voice_id: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def _match_mode_to_caller(self) -> "ScenarioIn":
        if self.mode == "voice":
            if self.caller.kind != "scripted":
                raise ValueError("Voice scenarios use scripted turns.")
            if not self.audio_presets:
                raise ValueError("Voice scenarios need at least one audio preset.")
        else:
            self.audio_presets = []  # presets only mean anything for a voice run
        return self


def new_scenario(workspace_id: uuid.UUID, agent_id: uuid.UUID, body: ScenarioIn) -> Scenario:
    """A scenario row for an agent, from a validated body."""
    return Scenario(
        workspace_id=workspace_id,
        agent_id=agent_id,
        name=body.name,
        mode=body.mode,
        caller=body.caller.model_dump(mode="json"),
        checks=[check.model_dump(mode="json", exclude_none=True) for check in body.checks],
        audio_presets=list(body.audio_presets),
        caller_voice_id=body.caller_voice_id,
    )
