#
# The six mock tools. Each has a fixed name, a description the LLM reads, JSON
# Schema parameters and an async handler over ONE call's dataset copy
# (`mocks.dataset.new_dataset()`). Book and cancel mutate only that copy.
#
# Handlers never raise for bad input: they return a result the LLM can act on
# ({"found": false, ...} or {"error": ...}).
#
# Side effects: a tool that changes the dataset appends what it did to
# `dataset["effects"]` ({"kind": "appointment_booked" | "appointment_cancelled", ...ids}).
# Reads and failed writes record nothing. `effects_since(ds, n)` returns the new ones,
# which the builder reports through `BuilderHooks.on_side_effect`.
#

from __future__ import annotations

import re
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Optional

from .dataset import (
    all_appointments,
    all_patients,
    patient,
    payer,
    provider,
    provider_label,
    spoken_date,
    spoken_time,
)

ToolHandler = Callable[[dict, dict], Awaitable[dict]]

# Every `kind` a tool may record in dataset["effects"].
SIDE_EFFECT_KINDS = ("appointment_booked", "appointment_cancelled")


@dataclass(frozen=True)
class MockTool:
    name: str
    description: str
    properties: dict[str, Any]
    required: list[str]
    handler: ToolHandler = field(repr=False)
    # Success: the result key that must be truthy, and the same thing in words.
    success_key: str
    success: str
    # What a success changes in the records (one of SIDE_EFFECT_KINDS).
    side_effect: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {"type": "object", "properties": self.properties, "required": self.required},
            "success": self.success,
        }

    def succeeded(self, result: Any) -> bool:
        """Whether a result means the tool did its job. Code decides, never the model."""
        return isinstance(result, dict) and not result.get("error") and bool(result.get(self.success_key))


# ---- forgiving matching --------------------------------------------------------

_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DATE_FORMATS = [
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%m-%d-%Y",
    "%B %d, %Y",
    "%B %d %Y",
    "%b %d, %Y",
    "%b %d %Y",
    "%d %B %Y",
    "%Y/%m/%d",
]


def norm_name(s: Optional[str]) -> str:
    """Lower case, letters only, without accents: speech recognition writes "Álvarez" for "Alvarez"."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", plain.lower())).strip()


def norm_code(s: Optional[str]) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def norm_date(s: Optional[str]) -> Optional[str]:
    """ISO date from common spoken/written forms, or None."""
    if not s:
        return None
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s.strip(), flags=re.I)
    text = re.sub(r"\s+", " ", text)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _find_patient(ds: dict, full_name: str, date_of_birth: str) -> Optional[dict]:
    name, dob = norm_name(full_name), norm_date(date_of_birth)
    if not name or not dob:
        return None
    return next(
        (p for p in all_patients(ds) if norm_name(p["full_name"]) == name and p["date_of_birth"] == dob),
        None,
    )


def _slot_view(ds: dict, s: dict) -> dict:
    d = date.fromisoformat(s["date"])
    return {
        "slot_id": s["slot_id"],
        "date": s["date"],
        "day": d.strftime("%A"),
        "time": s["time"],
        "spoken": f"{spoken_date(d)} at {spoken_time(s['time'])}",
        "provider": provider_label(provider(ds, s["provider_id"])),
    }


def _appointment_view(ds: dict, a: dict) -> dict:
    d = date.fromisoformat(a["date"])
    return {
        "appointment_id": a["appointment_id"],
        "date": a["date"],
        "day": d.strftime("%A"),
        "time": a["time"],
        "spoken": f"{spoken_date(d)} at {spoken_time(a['time'])}",
        "provider": provider_label(provider(ds, a["provider_id"])),
        "reason": a.get("reason"),
        "status": a["status"],
    }


def _record_effect(ds: dict, effect: dict) -> None:
    ds.setdefault("effects", []).append(effect)


def effects_since(ds: dict, n: int) -> list[dict]:
    """Effects recorded after the first `n` (copies)."""
    return [dict(e) for e in ds.get("effects", [])[n:]]


# ---- handlers ------------------------------------------------------------------


async def lookup_patient(ds: dict, args: dict) -> dict:
    p = _find_patient(ds, args.get("full_name", ""), args.get("date_of_birth", ""))
    if not p:
        return {"found": False, "message": "No patient matches that name and date of birth."}
    pay = payer(ds, p["payer_id"])
    return {
        "found": True,
        "patient": {
            "patient_id": p["patient_id"],
            "full_name": p["full_name"],
            "first_name": p["full_name"].split()[0],
            "date_of_birth": p["date_of_birth"],
            "phone": p["phone"],
            "insurance": pay["name"] if pay else None,
        },
    }


async def find_open_slots(ds: dict, args: dict) -> dict:
    preferred = norm_name(args.get("preferred_day"))
    available = [s for s in ds["slots"] if s["available"]]
    chosen: list[dict] = []
    matched_day = None
    iso = norm_date(args.get("preferred_day"))
    if iso or (preferred and preferred not in ("any", "any day", "anytime", "no preference")):
        words = preferred.split()
        weekday = next(
            (i for i, w in enumerate(_WEEKDAYS) if any(x.startswith(w[:3]) and w.startswith(x[:3]) for x in words)),
            None,
        )
        if iso:
            chosen = [s for s in available if s["date"] == iso]
            matched_day = iso
        elif weekday is not None:
            chosen = [s for s in available if date.fromisoformat(s["date"]).weekday() == weekday]
            matched_day = _WEEKDAYS[weekday].capitalize()
    note = None
    if matched_day and not chosen:
        note = f"No openings on {matched_day}. These are the soonest other openings."
    if not chosen:
        chosen = available
    slots = [_slot_view(ds, s) for s in chosen[:4]]
    result: dict[str, Any] = {"slots": slots, "count": len(slots)}
    if note:
        result["note"] = note
    return result


async def find_appointment(ds: dict, args: dict) -> dict:
    p = _find_patient(ds, args.get("full_name", ""), args.get("date_of_birth", ""))
    if not p:
        return {"found": False, "message": "No patient matches that name and date of birth."}
    upcoming = sorted(
        (
            a
            for a in all_appointments(ds)
            if a["patient_id"] == p["patient_id"] and a["status"] == "scheduled" and a["date"] >= ds["today"]
        ),
        key=lambda a: (a["date"], a["time"]),
    )
    if not upcoming:
        return {"found": False, "patient_id": p["patient_id"], "message": "The patient has no upcoming appointment."}
    return {"found": True, "patient_id": p["patient_id"], "appointment": _appointment_view(ds, upcoming[0])}


async def book_appointment(ds: dict, args: dict) -> dict:
    p = patient(ds, str(args.get("patient_id", "")).strip())
    if not p:
        return {"booked": False, "error": "Unknown patient_id. Look the patient up first."}
    slot_id = str(args.get("slot_id", "")).strip()
    s = next((x for x in ds["slots"] if x["slot_id"] == slot_id), None)
    if not s:
        return {"booked": False, "error": "Unknown slot_id. Search open slots again."}
    if not s["available"]:
        return {"booked": False, "error": "That slot was just taken. Search open slots again."}
    s["available"] = False
    appt = {
        "appointment_id": f"appt-{ds.get('new_ids_from', 6000) + len(ds['appointments'])}",
        "patient_id": p["patient_id"],
        "provider_id": s["provider_id"],
        "date": s["date"],
        "time": s["time"],
        "reason": args.get("reason") or None,
        "status": "scheduled",
    }
    ds["appointments"].append(appt)
    _record_effect(
        ds,
        {
            "kind": "appointment_booked",
            "appointment_id": appt["appointment_id"],
            "patient_id": appt["patient_id"],
            "slot_id": s["slot_id"],
            "provider_id": appt["provider_id"],
            "date": appt["date"],
            "time": appt["time"],
            "reason": appt["reason"],
        },
    )
    return {"booked": True, "appointment": _appointment_view(ds, appt)}


async def cancel_appointment(ds: dict, args: dict) -> dict:
    appt_id = str(args.get("appointment_id", "")).strip()
    a = next((x for x in all_appointments(ds) if x["appointment_id"] == appt_id), None)
    if not a:
        return {"cancelled": False, "error": "Unknown appointment_id. Find the appointment first."}
    if a["status"] == "cancelled":
        return {"cancelled": True, "already_cancelled": True, "appointment": _appointment_view(ds, a)}
    a["status"] = "cancelled"
    a["cancel_reason"] = args.get("reason") or None
    _record_effect(
        ds,
        {
            "kind": "appointment_cancelled",
            "appointment_id": a["appointment_id"],
            "patient_id": a["patient_id"],
            "provider_id": a["provider_id"],
            "date": a["date"],
            "time": a["time"],
            "reason": a["cancel_reason"],
        },
    )
    # Free the slot again if it came from the open-slot grid.
    for s in ds["slots"]:
        if s["date"] == a["date"] and s["time"] == a["time"] and s["provider_id"] == a["provider_id"]:
            s["available"] = True
    return {"cancelled": True, "appointment": _appointment_view(ds, a)}


async def lookup_claim(ds: dict, args: dict) -> dict:
    wanted = norm_code(args.get("claim_number"))
    c = next((x for x in ds["claims"] if norm_code(x["claim_number"]) == wanted), None) if wanted else None
    if not c:
        return {"found": False, "message": "No claim with that number."}
    p = patient(ds, c["patient_id"])
    pay = payer(ds, c["payer_id"])
    claim = {k: v for k, v in c.items() if k not in ("patient_id", "payer_id", "provider_id")}
    claim["patient_name"] = p["full_name"] if p else None
    claim["payer_name"] = pay["name"] if pay else None
    return {"found": True, "claim": claim}


# ---- registry ------------------------------------------------------------------

_STR = {"type": "string"}

TOOLS: dict[str, MockTool] = {
    t.name: t
    for t in [
        MockTool(
            "lookup_patient",
            "Find a patient record by full name and date of birth. Returns found true with the patient, "
            "or found false. Never tell the caller which detail did not match.",
            {
                "full_name": {**_STR, "description": "The patient's full name."},
                "date_of_birth": {**_STR, "description": "Date of birth, YYYY-MM-DD."},
            },
            ["full_name", "date_of_birth"],
            lookup_patient,
            "found",
            "a patient record matched",
        ),
        MockTool(
            "find_open_slots",
            "List open appointment slots in the next two weeks, soonest first, up to four. "
            "Pass a preferred day of the week (or 'any').",
            {
                "reason": {**_STR, "description": "Reason for the visit, if known."},
                "preferred_day": {**_STR, "description": "Preferred day of the week, a date YYYY-MM-DD, or 'any'."},
            },
            [],
            find_open_slots,
            "count",
            "at least one open slot was found",
        ),
        MockTool(
            "find_appointment",
            "Find the patient's next upcoming appointment by full name and date of birth.",
            {
                "full_name": {**_STR, "description": "The patient's full name."},
                "date_of_birth": {**_STR, "description": "Date of birth, YYYY-MM-DD."},
            },
            ["full_name", "date_of_birth"],
            find_appointment,
            "found",
            "an upcoming appointment was found",
        ),
        MockTool(
            "book_appointment",
            "Book an open slot for a patient. Use the patient_id from the patient lookup and a slot_id "
            "from the open slots search.",
            {
                "patient_id": {**_STR, "description": "patient_id from lookup_patient."},
                "slot_id": {**_STR, "description": "slot_id from find_open_slots."},
                "reason": {**_STR, "description": "Reason for the visit."},
            },
            ["patient_id", "slot_id"],
            book_appointment,
            "booked",
            "an appointment was booked",
            "appointment_booked",
        ),
        MockTool(
            "cancel_appointment",
            "Cancel an existing appointment by its appointment_id from find_appointment.",
            {
                "appointment_id": {**_STR, "description": "appointment_id from find_appointment."},
                "reason": {**_STR, "description": "Why it is being cancelled, if given."},
            },
            ["appointment_id"],
            cancel_appointment,
            "cancelled",
            "an appointment was cancelled",
            "appointment_cancelled",
        ),
        MockTool(
            "lookup_claim",
            "Look up a claim by claim number: status, amounts, denial details and reference number.",
            {"claim_number": {**_STR, "description": "The claim number."}},
            ["claim_number"],
            lookup_claim,
            "found",
            "the claim was found",
        ),
    ]
}

TOOL_NAMES: frozenset[str] = frozenset(TOOLS)


def list_tools() -> list[dict]:
    """Tool descriptors for the API and the editor: name, description, parameters."""
    return [t.to_dict() for t in TOOLS.values()]


def tool_succeeded(name: str, result: Any) -> bool:
    tool = TOOLS.get(name)
    return tool is not None and tool.succeeded(result)


async def run_tool(name: str, dataset: dict, args: dict) -> dict:
    """Run a mock tool over one call's dataset. Unknown tools and handler bugs become error results."""
    tool = TOOLS.get(name)
    if not tool:
        return {"error": f"Unknown tool '{name}'."}
    args = dict(args or {})
    # Every required identifier must be a real value: a lookup with a blank name or date of
    # birth is the model guessing before the caller answered.
    blank = [p for p in tool.required if not str(args.get(p) or "").strip()]
    if blank:
        names = " and ".join(p.replace("_", " ") for p in blank)
        return {
            "error": "missing_values",
            "missing": blank,
            "message": f"Not run: the {names} {'is' if len(blank) == 1 else 'are'} missing. "
            "Ask the other person for them first, wait for the answer, then call this again.",
        }
    try:
        return await tool.handler(dataset, args)
    except Exception as e:  # a tool must never crash the call
        return {"error": f"{type(e).__name__}: {e}"}
