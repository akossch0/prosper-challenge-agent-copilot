from harness.assertions import failed_check
from harness.provenance import check_provenance, said_by_caller


def _call(fields, caller_lines):
    turns = [{"role": "agent", "text": "Which day works?"}] + [{"role": "caller", "text": t} for t in caller_lines]
    events = [{"type": "transition", "from": "s", "to": "t", "function": "rec", "fields": fields, "seq": 9}]
    return {"turns": turns, "events": events}


def test_cheap_check_accepts_what_the_caller_said():
    assert said_by_caller("Dana Reyes", "My name is Dana Reyes.")
    assert said_by_caller("REF-118804", "It's R E F 1 1 8 8 0 4.")
    assert said_by_caller("Thursday", "Thursday works best.")
    assert not said_by_caller("Cough lasting about two weeks", "A new appointment, please.")


async def test_invented_value_fails_with_a_plain_line():
    async def judge(fields, turns, events):
        return {f["field"]: {"supported": False, "why": "the caller never gave a reason"} for f in fields}

    results = await check_provenance(
        _call(
            {"reason": "Cough lasting about two weeks", "full_name": "Dana Reyes"},
            ["Dana Reyes.", "A new appointment, please."],
        ),
        judge=judge,
    )
    by = {r.name: r for r in results}
    assert by["provenance:full_name"].passed and not by["provenance:reason"].passed
    assert (
        failed_check(results)
        == "the agent recorded reason as 'Cough lasting about two weeks', which the caller never said"
    )


async def test_judge_can_accept_a_summary_label_and_only_sees_unclear_values():
    seen = []

    async def judge(fields, turns, events):
        seen.extend(f["field"] for f in fields)
        return {"intent": {"supported": True, "why": "the caller asked to book"}}

    results = await check_provenance(
        _call({"intent": "book", "day": "Thursday"}, ["I'd like an appointment.", "Thursday."]), judge=judge
    )
    assert all(r.passed for r in results) and seen == ["intent"]


async def test_no_judge_passes_unclear_values_with_a_note():
    results = await check_provenance(_call({"reason": "made up"}, ["Hello."]), judge=None)
    assert results[0].passed and "not checked" in results[0].detail
