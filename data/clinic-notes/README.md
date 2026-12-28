# Clinic notes to build from

Made-up material, the way a deployment engineer gets it: emails, chat, call notes and transcripts. The files repeat themselves and hold things that are nobody's business in an agent.

- `cedar-grove/`: a new incoming scheduling agent. The notes contradict each other once (who may cancel on the day itself), so the copilot has to ask.
- `lakeside/`: the clinic of the seeded Clinic Scheduler. Every question raised in it is also answered in it.
- `lakeside-short/`: the same clinic with only two jobs, booking and moving, for a small graph of about 8 steps. **Try a sample** and the demo menu use these, with a prompt that asks for about 8 steps.

The clinics use the same mock records as the seeded agents, so their patients are in `backend/mocks/dataset.py`.
