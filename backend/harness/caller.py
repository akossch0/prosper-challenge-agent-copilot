#
# The simulated caller: a second LLM that plays a scenario's brief.
#
#   sim = CallerSimulator(brief, model="gpt-6-luna")
#   line = await sim.next_line(turns)   # turns: [{"role": "agent"|"caller", "text": ...}]
#   if line.hang_up: ...
#
# It sees the conversation so far (the agent's lines as the other party, its own lines
# as its own) and returns the next thing it says, or the hang-up marker when the call
# is over for it. Plain OpenAI chat completions, low temperature.
#

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from loguru import logger

from app.costs import EMPTY_USAGE
from app.llm import extra_params, openai_client
from app.settings import CALLER_MODEL

HANGUP = "[HANGUP]"
DEFAULT_TEMPERATURE = 0.2

SYSTEM_TEMPLATE = """You are role-playing one side of a phone call so that a voice agent can be tested. Stay in character for the whole call.

Who you are and what you want:
{brief}

Rules:
- Reply with exactly what you say next, as plain spoken words. One or two short sentences. No stage directions, no quotes, no labels like "Caller:".
- Only answer what you are asked, the way a real person on the phone would. Do not volunteer information the brief does not tell you to volunteer.
- Use only facts from the brief. If you are asked something the brief does not cover, say you are not sure.
- Never pretend to be the agent, and never describe the agent's job to it.
- When the call is over for you (the other side said goodbye, or the brief says to hang up), reply with exactly {hangup} and nothing else."""


@dataclass
class CallerLine:
    text: str
    hang_up: bool
    raw: str
    usage: dict = field(default_factory=dict)


class CallerSimulator:
    def __init__(
        self,
        brief: str,
        *,
        model: str = CALLER_MODEL,
        temperature: Optional[float] = DEFAULT_TEMPERATURE,
        client=None,
    ):
        self.brief = brief
        self.model = model
        self.temperature = temperature
        self._client = client
        self.usage = dict(EMPTY_USAGE)

    @property
    def client(self):
        if self._client is None:
            self._client = openai_client()
        return self._client

    def messages(self, turns: list[dict]) -> list[dict]:
        msgs = [{"role": "system", "content": SYSTEM_TEMPLATE.format(brief=self.brief, hangup=HANGUP)}]
        if not turns or turns[0].get("role") != "agent":
            msgs.append(
                {"role": "user", "content": "(The call has connected. The other side has not said anything yet.)"}
            )
        for t in turns:
            role = "user" if t.get("role") == "agent" else "assistant"
            text = (t.get("text") or "").strip()
            if not text:
                continue
            # Merge consecutive same-role lines (an agent reply can span several LLM responses).
            if msgs[-1]["role"] == role and len(msgs) > 1:
                msgs[-1]["content"] += " " + text
            else:
                msgs.append({"role": role, "content": text})
        if msgs[-1]["role"] == "assistant":
            msgs.append({"role": "user", "content": "(silence)"})
        return msgs

    async def next_line(self, turns: list[dict]) -> CallerLine:
        kwargs = {"model": self.model, "messages": self.messages(turns), **extra_params(self.model)}
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature
        try:
            resp = await self.client.chat.completions.create(**kwargs)
        except Exception as e:  # some models reject a custom temperature: retry with the default
            if self.temperature is not None and "temperature" in str(e).lower():
                logger.warning(f"Caller model {self.model} rejected temperature; using its default")
                self.temperature = None
                kwargs.pop("temperature", None)
                resp = await self.client.chat.completions.create(**kwargs)
            else:
                raise
        usage = {}
        if getattr(resp, "usage", None):
            details = getattr(resp.usage, "prompt_tokens_details", None)
            usage = {
                "prompt_tokens": resp.usage.prompt_tokens or 0,
                "cached_tokens": getattr(details, "cached_tokens", 0) or 0,
                "written_tokens": getattr(details, "cache_write_tokens", 0) or 0,
                "completion_tokens": resp.usage.completion_tokens or 0,
                "total_tokens": resp.usage.total_tokens or 0,
            }
            for k, v in usage.items():
                self.usage[k] += v
        raw = (resp.choices[0].message.content or "").strip()
        return parse_line(raw, usage)


def parse_line(raw: str, usage: Optional[dict] = None) -> CallerLine:
    """Split a caller reply into what is said and whether the caller hangs up."""
    hang_up = HANGUP.lower() in raw.lower()
    text = raw
    if hang_up:
        idx = raw.lower().index(HANGUP.lower())
        text = (raw[:idx] + raw[idx + len(HANGUP) :]).strip()
    text = text.strip()
    for label in ("caller:", "rep:", "patient:"):
        if text.lower().startswith(label):
            text = text[len(label) :].strip()
    text = text.strip('"').strip()
    return CallerLine(text=text, hang_up=hang_up or not text, raw=raw, usage=usage or {})
