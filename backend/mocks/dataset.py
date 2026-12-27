#
# The fake clinic and payer dataset behind the mock tools, and the call-input
# records the UI and the harness use to fill an agent's {{inputs}}.
#
# Everything is plain dicts so a call gets a cheap deep copy (`new_dataset()`)
# that book/cancel can mutate without touching any other call.
#
# Dates are relative to an anchor day (default: today) so slots and appointments
# are always "in the next two weeks". Given the same anchor, the data is identical.
#

from __future__ import annotations

import copy
import json
import os
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

CLINIC = {
    "name": "Lakeside Family Clinic",
    "npi": "1234567893",
    "tax_id": None,  # deliberately unknown: a rep asking for it triggers the callback path
    "phone": "312-555-0148",
    "address": "410 Lakeshore Drive, Chicago, IL 60611",
}

PROVIDERS = [
    {"provider_id": "prov-chen", "name": "Dr. Sarah Chen", "title": "MD", "specialty": "family medicine"},
    {"provider_id": "prov-grant", "name": "Dr. Michael Grant", "title": "DO", "specialty": "internal medicine"},
    {"provider_id": "prov-park", "name": "Emily Park", "title": "NP", "specialty": "family nurse practitioner"},
]

PAYERS = [
    {"payer_id": "payer-northfield", "name": "Northfield Health Plan", "phone": "800-555-0190"},
    {"payer_id": "payer-bluecrest", "name": "Bluecrest Health", "phone": "800-555-0123"},
]

PATIENTS = [
    {
        "patient_id": "pat-1001",
        "full_name": "Dana Reyes",
        "date_of_birth": "1988-04-12",
        "phone": "312-555-0111",
        "payer_id": "payer-northfield",
        "member_id": "NFH482913307",
    },
    {
        "patient_id": "pat-1002",
        "full_name": "James Okafor",
        "date_of_birth": "1975-09-30",
        "phone": "312-555-0122",
        "payer_id": "payer-bluecrest",
        "member_id": "BCH77310452",
    },
    {
        "patient_id": "pat-1003",
        "full_name": "Priya Natarajan",
        "date_of_birth": "1992-01-05",
        "phone": "312-555-0133",
        "payer_id": "payer-northfield",
        "member_id": "NFH550128846",
    },
    {
        "patient_id": "pat-1004",
        "full_name": "Robert Kim",
        "date_of_birth": "1960-11-22",
        "phone": "312-555-0144",
        "payer_id": "payer-bluecrest",
        "member_id": "BCH20984417",
    },
    {
        "patient_id": "pat-1005",
        "full_name": "Linda Alvarez",
        "date_of_birth": "1954-07-08",
        "phone": "312-555-0155",
        "payer_id": "payer-northfield",
        "member_id": "NFH390071125",
    },
    {
        "patient_id": "pat-1006",
        "full_name": "Tom Becker",
        "date_of_birth": "2001-03-17",
        "phone": "312-555-0166",
        "payer_id": "payer-bluecrest",
        "member_id": "BCH66201938",
    },
]

# (claim number, patient, payer, provider, days before anchor of the service, billed, status block)
_CLAIMS = [
    (
        "NF2026-118804",
        "pat-1001",
        "payer-northfield",
        "prov-chen",
        41,
        "185.00",
        {"status": "paid", "paid_amount": "142.60", "paid_days_ago": 12},
    ),
    (
        "BC-7720-33914",
        "pat-1002",
        "payer-bluecrest",
        "prov-grant",
        35,
        "320.00",
        {
            "status": "denied",
            "denial_code": "CO-197",
            "denial_reason": "Precertification or authorization was absent",
            "next_steps": "Submit a retro-authorization request with the visit notes, then a corrected claim. Appeal deadline is 180 days from the denial.",
        },
    ),
    (
        "NF2026-120377",
        "pat-1003",
        "payer-northfield",
        "prov-park",
        18,
        "240.00",
        {
            "status": "pending",
            "pending_reason": "In medical review, waiting on itemized records",
            "expected_in_days": 14,
        },
    ),
    (
        "BC-7720-40288",
        "pat-1004",
        "payer-bluecrest",
        "prov-chen",
        52,
        "410.00",
        {"status": "paid", "paid_amount": "298.15", "paid_days_ago": 20},
    ),
    (
        "NF2026-121950",
        "pat-1005",
        "payer-northfield",
        "prov-grant",
        27,
        "275.00",
        {
            "status": "denied",
            "denial_code": "CO-16",
            "denial_reason": "Claim lacks information needed for adjudication: missing referring provider",
            "next_steps": "Send a corrected claim with the referring provider NPI in box 17.",
        },
    ),
]

# Existing upcoming appointments: (id, patient, provider, days after anchor, hh:mm, reason)
_APPOINTMENTS = [
    ("appt-5001", "pat-1001", "prov-chen", 3, "10:00", "follow up on blood pressure"),
    ("appt-5002", "pat-1002", "prov-grant", 5, "14:30", "knee pain"),
    ("appt-5003", "pat-1003", "prov-park", 2, "09:00", "annual physical"),
    ("appt-5004", "pat-1005", "prov-chen", 8, "11:00", "medication review"),
    ("appt-5005", "pat-1006", "prov-grant", 6, "15:30", "sports physical"),
    # Robert Kim (pat-1004) has no upcoming appointment on purpose.
]

# About a hundred more patients for the call dataset, kept apart: nothing that lists the
# patients, picks a record or shows a slot changes because of them. Only the lookups find them. Their
# appointments are at times the open slots never have.
MORE_PATIENTS: list[dict] = json.loads((Path(__file__).parent / "patients.json").read_text())

SLOT_TIMES = ["09:00", "10:00", "11:00", "13:30", "14:30", "15:30"]
SLOT_DAYS = 14
SLOT_MINUTES = 30


def _anchor(today: Optional[date]) -> date:
    pinned = os.getenv("PROSPER_TODAY")  # the screenshot tests: the same dates every day
    return today or (date.fromisoformat(pinned) if pinned else date.today())


def _iso(d: date) -> str:
    return d.isoformat()


def spoken_date(d: date) -> str:
    """'Tuesday, December 22' style, easy to read aloud."""
    return f"{d.strftime('%A')}, {d.strftime('%B')} {d.day}"


def spoken_time(hhmm: str) -> str:
    t = datetime.combine(date.today(), time.fromisoformat(hhmm))
    hour = t.hour % 12 or 12
    suffix = "AM" if t.hour < 12 else "PM"
    return f"{hour} {suffix}" if t.minute == 0 else f"{hour}:{t.minute:02d} {suffix}"


def _business_days(start: date, days: int) -> list[date]:
    return [start + timedelta(days=i) for i in range(1, days + 1) if (start + timedelta(days=i)).weekday() < 5]


def _slot_id(d: date, hhmm: str, provider_id: str) -> str:
    return f"slot-{d.isoformat()}-{hhmm.replace(':', '')}-{provider_id.removeprefix('prov-')}"


def _rolled_to_weekday(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


@lru_cache(maxsize=8)
def _build(today: date) -> dict[str, Any]:
    appointments = []
    taken: set[tuple[str, str, str]] = set()
    for appt_id, patient_id, provider_id, offset, hhmm, reason in _APPOINTMENTS:
        d = _rolled_to_weekday(today + timedelta(days=offset))
        appointments.append(
            {
                "appointment_id": appt_id,
                "patient_id": patient_id,
                "provider_id": provider_id,
                "date": _iso(d),
                "time": hhmm,
                "reason": reason,
                "status": "scheduled",
            }
        )
        taken.add((_iso(d), hhmm, provider_id))

    more_patients, more_appointments = [], []
    for p in MORE_PATIENTS:
        more_patients.append({k: v for k, v in p.items() if k != "appointment"})
        if a := p.get("appointment"):
            more_appointments.append(
                {
                    "appointment_id": a["appointment_id"],
                    "patient_id": p["patient_id"],
                    "provider_id": a["provider_id"],
                    "date": _iso(_rolled_to_weekday(today + timedelta(days=a["in_days"]))),
                    "time": a["time"],
                    "reason": a["reason"],
                    "status": "scheduled",
                }
            )

    # Open slots: every business day in the next two weeks, the providers rotating
    # through the day so each slot has one provider. A few slots are pre-booked.
    slots = []
    for i, d in enumerate(_business_days(today, SLOT_DAYS)):
        for j, hhmm in enumerate(SLOT_TIMES):
            provider = PROVIDERS[(i + j) % len(PROVIDERS)]
            key = (_iso(d), hhmm, provider["provider_id"])
            busy = key in taken or (i + j) % 4 == 0
            slots.append(
                {
                    "slot_id": _slot_id(d, hhmm, provider["provider_id"]),
                    "date": _iso(d),
                    "time": hhmm,
                    "provider_id": provider["provider_id"],
                    "available": not busy,
                }
            )

    claims = []
    for number, patient_id, payer_id, provider_id, dos_ago, billed, status in _CLAIMS:
        claim = {
            "claim_number": number,
            "patient_id": patient_id,
            "payer_id": payer_id,
            "provider_id": provider_id,
            "date_of_service": _iso(today - timedelta(days=dos_ago)),
            "billed_amount": billed,
            "status": status["status"],
            "reference_number": f"REF-{number.replace('-', '')[-6:]}-{dos_ago:02d}",
        }
        if status["status"] == "paid":
            claim["paid_amount"] = status["paid_amount"]
            claim["paid_date"] = _iso(today - timedelta(days=status["paid_days_ago"]))
        elif status["status"] == "denied":
            claim["denial_code"] = status["denial_code"]
            claim["denial_reason"] = status["denial_reason"]
            claim["next_steps"] = status["next_steps"]
        else:
            claim["pending_reason"] = status["pending_reason"]
            claim["expected_date"] = _iso(today + timedelta(days=status["expected_in_days"]))
        claims.append(claim)

    return {
        "today": _iso(today),
        "clinic": dict(CLINIC),
        "providers": [dict(p) for p in PROVIDERS],
        "payers": [dict(p) for p in PAYERS],
        "patients": [dict(p) for p in PATIENTS],
        "appointments": appointments,
        "more_patients": more_patients,
        "more_appointments": more_appointments,
        "slots": slots,
        "claims": claims,
        # What the tools did in this call (book, cancel), appended by mocks.tools. Reads add nothing.
        "effects": [],
    }


def new_dataset(today: Optional[date] = None) -> dict[str, Any]:
    """A fresh, private copy of the dataset for one call. Mutations stay in that call."""
    return copy.deepcopy(_build(_anchor(today)))


# ---- lookups (work on any dataset copy) -------------------------------------


def _by(items: list[dict], key: str, value: Any) -> Optional[dict]:
    return next((x for x in items if x.get(key) == value), None)


def all_patients(ds: dict) -> list[dict]:
    return [*ds["patients"], *ds.get("more_patients", [])]


def all_appointments(ds: dict) -> list[dict]:
    return [*ds["appointments"], *ds.get("more_appointments", [])]


def patient(ds: dict, patient_id: str) -> Optional[dict]:
    return _by(all_patients(ds), "patient_id", patient_id)


def provider(ds: dict, provider_id: str) -> Optional[dict]:
    return _by(ds["providers"], "provider_id", provider_id)


def payer(ds: dict, payer_id: str) -> Optional[dict]:
    return _by(ds["payers"], "payer_id", payer_id)


def provider_label(p: Optional[dict]) -> str:
    if not p:
        return "a clinician"
    return p["name"] if p["name"].startswith("Dr.") else f"{p['name']}, {p['title']}"


# ---- call-input records --------------------------------------------------------


def _record(id_: str, kind: str, label: str, fields: dict, facts: Optional[dict] = None) -> dict:
    rec = {"id": id_, "kind": kind, "label": label, "fields": fields}
    if facts is not None:
        rec["facts"] = facts
    return rec


def list_records(today: Optional[date] = None) -> list[dict]:
    """Records the UI and the harness use to fill call inputs.

    Shape: {id, kind: patient|claim|appointment, label, fields: {input_name: value}, facts?}.
    `fields` keys match the baselines' declared input names. `facts` is the ground
    truth the other party knows (a claim's status, a patient's record) for scenarios
    and assertions; it is never fed to the agent.
    """
    ds = _build(_anchor(today))
    clinic = ds["clinic"]
    records: list[dict] = []

    for p in ds["patients"]:
        slug = p["full_name"].lower().replace(" ", "-")
        records.append(
            _record(
                f"patient-{slug}",
                "patient",
                f"{p['full_name']} (patient, born {p['date_of_birth']})",
                {
                    "full_name": p["full_name"],
                    "patient_name": p["full_name"],
                    "date_of_birth": p["date_of_birth"],
                },
                facts={"patient_id": p["patient_id"], "phone": p["phone"], "member_id": p["member_id"]},
            )
        )

    for c in ds["claims"]:
        p = patient(ds, c["patient_id"])
        pay = payer(ds, c["payer_id"])
        facts = {k: v for k, v in c.items() if k not in ("patient_id", "payer_id", "provider_id")}
        records.append(
            _record(
                f"claim-{c['claim_number'].lower()}",
                "claim",
                f"Claim {c['claim_number']}, {p['full_name']}, {pay['name']} ({c['status']})",
                {
                    "practice_name": clinic["name"],
                    "practice_npi": clinic["npi"],
                    "payer_name": pay["name"],
                    "patient_name": p["full_name"],
                    "date_of_birth": p["date_of_birth"],
                    "member_id": p["member_id"],
                    "claim_number": c["claim_number"],
                    "date_of_service": c["date_of_service"],
                    "billed_amount": c["billed_amount"],
                },
                facts=facts,
            )
        )

    open_slots = [s for s in ds["slots"] if s["available"]]
    for a in ds["appointments"]:
        p = patient(ds, a["patient_id"])
        d = date.fromisoformat(a["date"])
        # Two alternatives later than the appointment, on different days, for the reminder's offer.
        alts: list[dict] = []
        for s in open_slots:
            if s["date"] > a["date"] and all(s["date"] != x["date"] for x in alts):
                alts.append(s)
            if len(alts) == 2:
                break
        alt_labels = [f"{spoken_date(date.fromisoformat(s['date']))} at {spoken_time(s['time'])}" for s in alts]
        while len(alt_labels) < 2:
            alt_labels.append("a time the front desk will offer")
        records.append(
            _record(
                f"appointment-{a['appointment_id']}",
                "appointment",
                f"{p['full_name']}, {spoken_date(d)} at {spoken_time(a['time'])}",
                {
                    "patient_name": p["full_name"],
                    "date_of_birth": p["date_of_birth"],
                    "appointment_date": spoken_date(d),
                    "appointment_time": spoken_time(a["time"]),
                    "clinician": provider_label(provider(ds, a["provider_id"])),
                    "clinic_phone": clinic["phone"],
                    "alt_slot_1": alt_labels[0],
                    "alt_slot_2": alt_labels[1],
                },
                facts={
                    "appointment_id": a["appointment_id"],
                    "patient_id": a["patient_id"],
                    "date": a["date"],
                    "time": a["time"],
                    "reason": a["reason"],
                },
            )
        )
    return copy.deepcopy(records)


def get_record(record_id: str, today: Optional[date] = None) -> Optional[dict]:
    return next((r for r in list_records(today) if r["id"] == record_id), None)
