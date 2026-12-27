# Clinic notes to build from

Made-up material, the way a deployment engineer gets it: emails, chat, call notes and transcripts. The files repeat themselves and hold things that are nobody's business in an agent.

- `cedar-grove/`: a new incoming scheduling agent. The notes contradict each other once (who may cancel on the day itself), so the copilot has to ask.
- `lakeside/`: the clinic of the seeded Clinic Scheduler. Every question raised in it is also answered in it. The demo menu copies these texts.

The clinics use the same mock records as the seeded agents, so their patients are in `backend/mocks/dataset.py`.
