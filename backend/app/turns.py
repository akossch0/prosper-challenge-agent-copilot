#
# When the caller's turn is over (voice calls).
#
# Pipecat ends a turn once its model hears that the sentence is complete and the transcript is there.
# A last short word ("..., please.") can come back from ElevenLabs without any text. The word has
# already cut off the agent's reply, and Pipecat then waits 5 seconds before it closes such a turn:
# in three measured calls that was 4 of 20 replies. Here it closes after NO_WORDS_S, and the reply
# runs again (ReplyRecovery in bot.py). A caller who goes on speaking keeps the turn, as before.
#

from __future__ import annotations

import asyncio
from typing import Optional

from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy

# From the caller's last sound. A transcript took at most 0.4 s from there in the measured calls.
NO_WORDS_S = 1.0


class CallerTurnStop(TurnAnalyzerUserTurnStopStrategy):
    """Pipecat's own strategy, which also ends a complete turn that has no words."""

    def __init__(self, *, no_words_s: float = NO_WORDS_S, **kwargs):
        super().__init__(**kwargs)
        self._no_words_s = no_words_s
        self._no_words_task: Optional[asyncio.Task] = None

    async def _handle_vad_user_stopped_speaking(self, frame) -> None:
        await super()._handle_vad_user_stopped_speaking(frame)
        await self._stop_waiting()
        self._no_words_task = self.task_manager.create_task(
            self._end_without_words(max(0.0, self._no_words_s - frame.stop_secs)), f"{self}::no_words"
        )

    async def _end_without_words(self, wait: float) -> None:
        await asyncio.sleep(wait)
        self._no_words_task = None
        if self._turn_complete and not self._text:
            await self.trigger_user_turn_stopped()

    async def _handle_vad_user_started_speaking(self, frame) -> None:
        await self._stop_waiting()
        await super()._handle_vad_user_started_speaking(frame)

    async def reset(self) -> None:
        await self._stop_waiting()
        await super().reset()

    async def cleanup(self) -> None:
        await self._stop_waiting()
        await super().cleanup()

    async def _stop_waiting(self) -> None:
        task, self._no_words_task = self._no_words_task, None
        if task:
            await self.task_manager.cancel_task(task)
