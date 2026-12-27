#
# Voice smoke test: one real WebRTC call against a running backend (`make run` / `make dev`).
#
#   python -m harness voice-smoke --agent clinic_scheduler [--record-id ...] [--wav caller.wav]
#
# A run uses ElevenLabs credits (speech recognition and speech output), so it is on demand only.
#
# What it does (aiortc as the browser):
#   1. POST /start {"transport": "webrtc", "body": {agent_id, record_id?}} -> sessionId
#   2. Opens an RTCPeerConnection with an audio track (a WAV file, or silence) and a data
#      channel, POSTs the offer to /sessions/<id>/api/offer, applies the answer.
#   3. Sends RTVI client-ready on the data channel, plus the "ping" keep-alive the
#      SmallWebRTC transport expects.
#   4. Passes when it saw an RTVI server message with data.type == "prosper.call_started"
#      and received at least one AUDIBLE frame on the bot's audio track (RMS above a floor;
#      the WebRTC output sends silence while nothing is being said), within the timeout.
#

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Optional

import httpx
from loguru import logger

# RMS (int16 scale) above which a frame counts as speech rather than the silence the
# output track sends while its audio queue is empty.
AUDIBLE_RMS = 200.0


def is_audible(samples, threshold: float = AUDIBLE_RMS) -> bool:
    """True when int16 PCM samples (any shape, numpy or a sequence) are louder than `threshold`."""
    import numpy as np

    arr = np.asarray(samples, dtype=np.float64).ravel()
    if arr.size == 0:
        return False
    return float(np.sqrt(np.mean(arr * arr))) > threshold


async def voice_smoke(
    *,
    base_url: str = "http://localhost:7860",
    agent_id: str,
    record_id: Optional[str] = None,
    version: Optional[int] = None,
    wav: Optional[str] = None,
    timeout_s: float = 45.0,
) -> dict:
    """Returns {passed, call_started, bot_audio_frames, bot_audible_frames, messages}."""
    from aiortc import RTCPeerConnection, RTCSessionDescription
    from aiortc.contrib.media import MediaPlayer
    from aiortc.mediastreams import AudioStreamTrack

    body: dict = {"agent_id": agent_id}
    if record_id:
        body["record_id"] = record_id
    if version is not None:
        body["version"] = version

    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        r = await http.post("/start", json={"transport": "webrtc", "body": body})
        r.raise_for_status()
        session_id = r.json()["sessionId"]

        pc = RTCPeerConnection()
        messages: list[dict] = []
        call_started = asyncio.Event()
        got_audio = asyncio.Event()
        audio_frames = 0
        audible_frames = 0

        player = MediaPlayer(wav) if wav else None
        pc.addTrack(player.audio if player else AudioStreamTrack())  # AudioStreamTrack() is silence
        channel = pc.createDataChannel("rtvi")

        @channel.on("open")
        def _on_open():
            channel.send(
                json.dumps(
                    {
                        "label": "rtvi-ai",
                        "type": "client-ready",
                        "id": uuid.uuid4().hex[:8],
                        "data": {"version": "2.0.0", "about": {"library": "prosper-harness-voice-smoke"}},
                    }
                )
            )

        @channel.on("message")
        def _on_message(raw):
            try:
                msg = json.loads(raw)
            except (TypeError, ValueError):
                return
            messages.append(msg)
            data = msg.get("data") if isinstance(msg, dict) else None
            if msg.get("type") == "server-message" and isinstance(data, dict):
                if data.get("type") == "prosper.call_started":
                    call_started.set()
                if data.get("type") == "prosper.error":
                    logger.error(f"Bot refused the call: {data.get('code')}: {data.get('message')}")

        @pc.on("track")
        def _on_track(track):
            if track.kind != "audio":
                return

            async def drain():
                nonlocal audio_frames, audible_frames
                while True:
                    try:
                        frame = await track.recv()
                    except Exception:
                        return
                    audio_frames += 1
                    try:
                        audible = is_audible(frame.to_ndarray())
                    except Exception:
                        audible = False
                    if audible:
                        audible_frames += 1
                        got_audio.set()

            asyncio.ensure_future(drain())

        async def keepalive():
            while True:
                await asyncio.sleep(1)
                if channel.readyState == "open":
                    channel.send(f"ping: {int(time.time() * 1000)}")

        offer = await pc.createOffer()
        await pc.setLocalDescription(offer)  # aiortc gathers ICE candidates here
        r = await http.post(
            f"/sessions/{session_id}/api/offer",
            json={"sdp": pc.localDescription.sdp, "type": pc.localDescription.type},
        )
        r.raise_for_status()
        answer = r.json()
        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type=answer["type"]))

        ka = asyncio.ensure_future(keepalive())
        try:
            await asyncio.wait_for(asyncio.gather(call_started.wait(), got_audio.wait()), timeout=timeout_s)
        except TimeoutError:
            pass
        finally:
            ka.cancel()
            await pc.close()
            if player and getattr(player, "audio", None):
                player.audio.stop()

    passed = call_started.is_set() and got_audio.is_set()
    prosper = [m["data"] for m in messages if m.get("type") == "server-message" and isinstance(m.get("data"), dict)]
    return {
        "passed": passed,
        "session_id": session_id,
        "call_started": call_started.is_set(),
        "bot_audio_frames": audio_frames,
        "bot_audible_frames": audible_frames,
        "prosper_messages": prosper,
    }
