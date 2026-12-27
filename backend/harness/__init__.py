#
# The agent harness: simulated text calls against scenarios, with assertions and
# evidence files. CLI: `python -m harness run|list|voice-smoke` (__main__.py).
#
#   scenarios.py    the scenario shape and the seed files
#   runner.py       one simulated call (app/text_session.py with an LLM caller, caller.py)
#   assertions.py   what the call must look like; provenance.py: collected values were said
#   run.py          run scenarios, judge them, write evidence (evidence.py)
#   batch.py        scenarios x versions in the background, for the API
#   voice_smoke.py  one real WebRTC call against a running backend
#
