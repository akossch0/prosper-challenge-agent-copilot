import json

import pytest

from mocks.dataset import get_record, list_records, new_dataset
from mocks.tools import TOOL_NAMES, list_tools, norm_date, run_tool
from tests.helpers import TODAY


@pytest.fixture
def ds():
    return new_dataset(TODAY)


def test_dataset_shape(ds):
    assert ds["clinic"]["name"] == "Lakeside Family Clinic" and len(ds["clinic"]["npi"]) == 10
    assert len(ds["patients"]) == 6 and len(ds["payers"]) == 2 and len(ds["claims"]) == 5
    assert {c["status"] for c in ds["claims"]} == {"paid", "denied", "pending"}
    assert all(c["reference_number"] for c in ds["claims"])
    assert all(c.get("denial_code") for c in ds["claims"] if c["status"] == "denied")
    open_slots = [s for s in ds["slots"] if s["available"]]
    assert open_slots and all(TODAY.isoformat() < s["date"] for s in ds["slots"])
    json.dumps(ds)  # plain data


def test_new_dataset_is_a_private_copy():
    a, b = new_dataset(TODAY), new_dataset(TODAY)
    a["patients"][0]["full_name"] = "Changed"
    assert b["patients"][0]["full_name"] == "Dana Reyes"
    assert new_dataset(TODAY)["patients"][0]["full_name"] == "Dana Reyes"


def test_tool_registry():
    assert TOOL_NAMES == {
        "lookup_patient",
        "find_open_slots",
        "find_appointment",
        "book_appointment",
        "cancel_appointment",
        "lookup_claim",
    }
    for t in list_tools():
        assert t["parameters"]["type"] == "object"
        assert set(t["parameters"]["required"]) <= set(t["parameters"]["properties"])


@pytest.mark.parametrize("dob", ["1988-04-12", "04/12/1988", "April 12th, 1988", "april 12 1988"])
async def test_lookup_patient_forgiving(ds, dob):
    r = await run_tool("lookup_patient", ds, {"full_name": " dana reyes ", "date_of_birth": dob})
    assert r["found"] is True and r["patient"]["first_name"] == "Dana"


@pytest.mark.parametrize("name", ["Linda Álvarez", "Linda A\u0301lvarez", "LINDA ÁLVAREZ"])
async def test_a_name_transcribed_with_an_accent_is_found(ds, name):
    for tool in ("lookup_patient", "find_appointment"):
        r = await run_tool(tool, ds, {"full_name": name, "date_of_birth": "1954-07-08"})
        assert r["found"] is True


async def test_lookup_patient_no_match(ds):
    r = await run_tool("lookup_patient", ds, {"full_name": "Dana Reyes", "date_of_birth": "1989-04-12"})
    assert r == {"found": False, "message": "No patient matches that name and date of birth."}


async def test_find_open_slots_by_weekday(ds):
    r = await run_tool("find_open_slots", ds, {"preferred_day": "Thursdays"})
    assert r["count"] > 0 and all(s["day"] == "Thursday" for s in r["slots"])
    assert r["slots"] == sorted(r["slots"], key=lambda s: (s["date"], s["time"]))
    r = await run_tool("find_open_slots", ds, {"preferred_day": "Saturday"})
    assert "note" in r and r["count"] > 0
    r = await run_tool("find_open_slots", ds, {})
    assert r["count"] == 4


async def test_find_appointment(ds):
    r = await run_tool("find_appointment", ds, {"full_name": "Dana Reyes", "date_of_birth": "1988-04-12"})
    assert r["found"] is True and r["appointment"]["appointment_id"] == "appt-5001"
    r = await run_tool("find_appointment", ds, {"full_name": "Robert Kim", "date_of_birth": "1960-11-22"})
    assert r["found"] is False and r["patient_id"] == "pat-1004"


async def test_book_then_slot_is_gone(ds):
    slot = (await run_tool("find_open_slots", ds, {}))["slots"][0]
    r = await run_tool("book_appointment", ds, {"patient_id": "pat-1004", "slot_id": slot["slot_id"], "reason": "flu"})
    assert r["booked"] is True and r["appointment"]["date"] == slot["date"]
    again = await run_tool("book_appointment", ds, {"patient_id": "pat-1001", "slot_id": slot["slot_id"]})
    assert again["booked"] is False
    after = await run_tool("find_open_slots", ds, {})
    assert slot["slot_id"] not in [s["slot_id"] for s in after["slots"]]
    found = await run_tool("find_appointment", ds, {"full_name": "Robert Kim", "date_of_birth": "1960-11-22"})
    assert found["found"] is True
    assert (await run_tool("book_appointment", ds, {"patient_id": "nobody", "slot_id": slot["slot_id"]}))[
        "booked"
    ] is False


async def test_cancel(ds):
    r = await run_tool("cancel_appointment", ds, {"appointment_id": "appt-5002", "reason": "conflict"})
    assert r["cancelled"] is True and r["appointment"]["status"] == "cancelled"
    found = await run_tool("find_appointment", ds, {"full_name": "James Okafor", "date_of_birth": "1975-09-30"})
    assert found["found"] is False
    assert (await run_tool("cancel_appointment", ds, {"appointment_id": "nope"}))["cancelled"] is False


@pytest.mark.parametrize("number", ["BC-7720-33914", "bc 7720 33914", "BC772033914"])
async def test_lookup_claim_forgiving(ds, number):
    r = await run_tool("lookup_claim", ds, {"claim_number": number})
    assert r["found"] is True and r["claim"]["status"] == "denied" and r["claim"]["denial_code"] == "CO-197"


async def test_unknown_tool_and_bad_args(ds):
    assert "error" in await run_tool("nope", ds, {})
    assert (await run_tool("lookup_claim", ds, {}))["error"] == "missing_values"
    assert (await run_tool("lookup_claim", ds, {"claim_number": "NOPE-1"}))["found"] is False


def test_norm_date():
    assert norm_date("1988-4-12") == "1988-04-12"
    assert norm_date("garbage") is None


def test_records_cover_all_baselines():
    recs = list_records(TODAY)
    kinds = {r["kind"] for r in recs}
    assert kinds == {"patient", "claim", "appointment"}
    for r in recs:
        assert set(r) >= {"id", "kind", "label", "fields"}
        assert all(isinstance(v, str) and v for v in r["fields"].values())
    assert len({r["id"] for r in recs}) == len(recs)
    claim = get_record("claim-bc-7720-33914", TODAY)
    assert claim["fields"]["practice_npi"] == "1234567893"
    assert claim["facts"]["status"] == "denied"
    appt = get_record("appointment-appt-5001", TODAY)
    assert appt["fields"]["patient_name"] == "Dana Reyes"
    assert appt["fields"]["alt_slot_1"] != appt["fields"]["alt_slot_2"]
    assert get_record("nope", TODAY) is None


async def test_tools_refuse_blank_required_values():
    from mocks.dataset import new_dataset
    from mocks.tools import TOOLS, run_tool

    ds = new_dataset(TODAY)
    r = await run_tool("lookup_patient", ds, {"full_name": "Dana Reyes", "date_of_birth": ""})
    assert r["error"] == "missing_values" and r["missing"] == ["date_of_birth"] and "Ask" in r["message"]
    r = await run_tool("lookup_patient", ds, {"full_name": "  ", "date_of_birth": None})
    assert r["missing"] == ["full_name", "date_of_birth"]
    assert (await run_tool("lookup_claim", ds, {}))["error"] == "missing_values"
    for name, tool in TOOLS.items():  # every tool refuses when a required value is blank
        if tool.required:
            assert (await run_tool(name, ds, {}))["error"] == "missing_values", name
    assert ds.get("effects", []) == []
    assert (await run_tool("lookup_patient", ds, {"full_name": "Dana Reyes", "date_of_birth": "1988-04-12"}))["found"]
