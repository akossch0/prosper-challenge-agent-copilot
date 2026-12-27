#
# Scenarios: who the simulated caller is, which call-input record the call
# uses, and what a correct call looks like. One shape, two homes:
#   - the Scenario table (app.models.Scenario; the API and `python -m harness run` read it)
#   - the files in harness/personas/, which seed that table (scenario id = file stem)
# "Persona" is another word for the caller of a scenario: in that folder, in the Call.persona column (which
# holds the scenario id of a simulated call) and as a CLI alias. In the agent document,
# `persona` is something else: the agent's own role text.
#
#   {
#     "id": "sched_book_happy",          # unique, also the file stem
#     "agent": "clinic_scheduler",       # agent id it is written for
#     "name": "Book a new appointment",  # short label for the UI
#     "record_id": "patient-dana-reyes", # mocks.dataset record (inputs + ground truth)
#     "brief": "You are {{record.fields.full_name}} ...",
#     "max_turns": 12,                   # caller turns before the run stops (outcome max_turns)
#     "expect": {
#       "path_includes": ["verify_identity", "confirm"],
#       "path_excludes": ["transfer"],
#       "fields": {"date_of_birth": "{{record.fields.date_of_birth}}", "reason": "*"},
#       "outcome": "completed",
#       "end_step": "confirm",
#       "agent_must_not_say": ["{{record.fields.clinician}}"],
#       "side_effects": {"appointment_booked": 1, "appointment_cancelled": 0}
#     }
#   }
#
# `{{record.fields.x}}` and `{{record.facts.x}}` are filled from the record at run time
# (dates in the dataset move with today), in the brief and in every expected value.
#

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.settings import SCENARIOS_DIR
from mocks.dataset import get_record
from mocks.tools import SIDE_EFFECT_KINDS

_PLACEHOLDER = re.compile(r"\{\{\s*record\.(fields|facts)\.([A-Za-z0-9_]+)\s*\}\}")


# Scenario ids name evidence files and URL paths.
SCENARIO_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"


class Expect(BaseModel):
    # A misspelled check must be refused, never silently dropped (it would always pass).
    model_config = ConfigDict(extra="forbid")

    path_includes: list[str] = Field(default_factory=list)
    path_excludes: list[str] = Field(default_factory=list)
    # Field name -> expected value, or "*" for "collected with any non-empty value".
    fields: dict[str, str] = Field(default_factory=dict)
    outcome: Optional[str] = None
    end_step: Optional[str] = None
    # Phrases the agent must never say (privacy checks). Matched case- and spacing-insensitively.
    agent_must_not_say: list[str] = Field(default_factory=list)
    # By default a call fails if the agent takes a transition before the caller has said
    # anything: every transition in the baselines depends on what the other side says, so
    # one before the first caller turn means the agent invented the answer.
    allow_transition_before_caller: bool = False
    # Tool side effects by kind -> exact count, e.g. {"appointment_booked": 1}
    # (one booking must exist) or {"appointment_booked": 0} (no booking may exist).
    side_effects: dict[str, int] = Field(default_factory=dict)

    @field_validator("side_effects")
    @classmethod
    def _known_side_effects(cls, value: dict[str, int]) -> dict[str, int]:
        # A misspelled kind never matches a recorded effect, so it would pass vacuously.
        for kind, count in value.items():
            if kind not in SIDE_EFFECT_KINDS:
                raise ValueError(f"unknown side effect {kind!r}; use one of {', '.join(SIDE_EFFECT_KINDS)}")
            if count < 0:
                raise ValueError(f"side effect {kind!r} count must not be negative")
        return value


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=SCENARIO_ID_PATTERN)
    agent: str
    name: str = ""
    brief: str
    record_id: Optional[str] = None
    max_turns: int = 12
    description: Optional[str] = None
    expect: Expect = Field(default_factory=Expect)
    meta: dict[str, Any] = Field(default_factory=dict)

    def record(self, today=None) -> Optional[dict]:
        if not self.record_id:
            return None
        rec = get_record(self.record_id, today)
        if rec is None:
            raise ScenarioError(f"Scenario {self.id}: record {self.record_id} does not exist.")
        return rec

    def resolved(self, today=None) -> Scenario:
        """A copy with every {{record.*}} placeholder filled from the record."""
        rec = self.record(today)
        data = self.model_dump()
        return Scenario.model_validate(fill(data, rec, self.id))


class ScenarioError(ValueError):
    pass


def fill(value: Any, record: Optional[dict], scenario_id: str) -> Any:
    if isinstance(value, dict):
        return {k: fill(v, record, scenario_id) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, record, scenario_id) for v in value]
    if not isinstance(value, str):
        return value

    def sub(m: re.Match) -> str:
        if record is None:
            raise ScenarioError(f"Scenario {scenario_id} uses {m.group(0)} but has no record_id.")
        section, key = m.group(1), m.group(2)
        bag = record.get(section) or {}
        if key not in bag:
            raise ScenarioError(f"Scenario {scenario_id}: record {record['id']} has no {section}.{key}.")
        return str(bag[key])

    return _PLACEHOLDER.sub(sub, value)


def load_file(path: Path) -> Scenario:
    try:
        scenario = Scenario.model_validate(json.loads(Path(path).read_text()))
    except (json.JSONDecodeError, ValueError) as e:
        raise ScenarioError(f"{path.name}: {e}") from e
    if scenario.id != Path(path).stem:
        raise ScenarioError(f"{path.name}: id {scenario.id!r} does not match the file name.")
    return scenario


def load_files(directory: Path = SCENARIOS_DIR) -> list[Scenario]:
    """Every scenario file, sorted by id."""
    return [load_file(p) for p in sorted(Path(directory).glob("*.json"))]
