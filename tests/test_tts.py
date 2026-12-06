"""Tests for LokutorTTSService against a local fake of Lokutor's /ws/tts.

The fake answers requests one at a time, in order, as the real endpoint does:
binary PCM frames, then the text frame ``EOS``. Each request's audio is filled
with one byte value (1 for the first request on a socket, 2 for the second, ...)
so a test can tell which request a frame came from.
"""

from __future__ import annotations

import asyncio
import json
import warnings
from unittest.mock import AsyncMock

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    ErrorFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    TTSUpdateSettingsFrame,
)
from pipecat.tests.utils import SleepFrame, run_test
from pipecat.transcriptions.language import Language
from websockets.asyncio.server import serve

from pipecat_lokutor import LokutorTTSService

FRAME = 882  # bytes: 10 ms of 16-bit audio at 44.1 kHz


class FakeLokutor:
    """A /ws/tts stand-in. ``frames`` audio frames per request, ``gap`` seconds apart."""

    def __init__(self, frames: int = 3, gap: float = 0.0):
        self.frames = frames
        self.gap = gap
        self.connections: list[dict] = []

    async def handler(self, ws):
        conn = {
            "path": ws.request.path,
            "key": ws.request.headers.get("X-API-Key"),
            "requests": [],
        }
        self.connections.append(conn)
        try:
            async for message in ws:
                request = json.loads(message)
                conn["requests"].append(request)
                marker = len(conn["requests"])
                text = request["text"]
                if text == "fail validation":
                    # A validation error ends the request without EOS.
                    await ws.send(
                        json.dumps(
                            {
                                "type": "error",
                                "data": {
                                    "code": "validation.invalid_voice",
                                    "message": "Voice is not recognised.",
                                },
                            }
                        )
                    )
                    continue
                if text == "fail synthesis":
                    # A synthesis failure is followed by EOS.
                    await ws.send(
                        json.dumps(
                            {
                                "type": "error",
                                "data": {
                                    "code": "tts.synthesis_failed",
                                    "message": "Text-to-speech synthesis failed.",
                                },
                            }
                        )
                    )
                    await ws.send("EOS")
                    continue
                for _ in range(self.frames):
                    await ws.send(bytes([marker]) * FRAME)
                    if self.gap:
                        await asyncio.sleep(self.gap)
                await ws.send("EOS")
        except Exception:
            pass

    async def __aenter__(self):
        self._server = await serve(self.handler, "127.0.0.1", 0).__aenter__()
        port = self._server.sockets[0].getsockname()[1]
        self.url = f"ws://127.0.0.1:{port}/ws/tts"
        return self

    async def __aexit__(self, *exc):
        await self._server.__aexit__(*exc)


def _tts(url: str, **kwargs) -> LokutorTTSService:
    # 44.1 kHz output, so frames reach the test unresampled.
    return LokutorTTSService(api_key="secret", base_url=url, sample_rate=44100, **kwargs)


def _markers(frames) -> list[int]:
    """The request marker of each audio frame, in order."""
    return [f.audio[0] for f in frames if isinstance(f, TTSAudioRawFrame)]


def _count(frames, kind) -> int:
    return sum(isinstance(f, kind) for f in frames)


def test_request_carries_voice_and_language_and_key_in_header():
    async def main():
        async with FakeLokutor() as server:
            tts = _tts(server.url)
            await run_test(tts, frames_to_send=[TTSSpeakFrame("Hello."), SleepFrame(sleep=0.3)])
            return server

    server = asyncio.run(main())
    conn = server.connections[0]
    assert conn["key"] == "secret"
    assert "secret" not in conn["path"]
    assert conn["requests"] == [{"text": "Hello.", "voice": "F1", "language": "en"}]


def test_settings_voice_language_and_temperature():
    async def main():
        async with FakeLokutor() as server:
            tts = _tts(
                server.url,
                settings=LokutorTTSService.Settings(
                    voice="clone_abc", language=Language.ES_MX, temperature=0.6
                ),
            )
            await run_test(tts, frames_to_send=[TTSSpeakFrame("Hola."), SleepFrame(sleep=0.3)])
            return server

    server = asyncio.run(main())
    assert server.connections[0]["requests"] == [
        {"text": "Hola.", "voice": "clone_abc", "language": "es-MX", "temperature": 0.6}
    ]


def test_turn_of_two_sentences_is_one_context_in_order():
    async def main():
        async with FakeLokutor(frames=4) as server:
            tts = _tts(server.url)
            down, up = await run_test(
                tts,
                frames_to_send=[
                    LLMFullResponseStartFrame(),
                    LLMTextFrame("First sentence. "),
                    LLMTextFrame("Second sentence."),
                    LLMFullResponseEndFrame(),
                    SleepFrame(sleep=0.5),
                ],
            )
            return server, down, up

    server, down, up = asyncio.run(main())
    assert [r["text"] for r in server.connections[0]["requests"]] == [
        "First sentence.",
        "Second sentence.",
    ]
    assert _markers(down) == [1] * 4 + [2] * 4
    assert _count(down, TTSStartedFrame) == 1
    assert _count(down, TTSStoppedFrame) == 1
    assert _count(up, ErrorFrame) == 0
    # One audio context for the turn, closed once its last request finished.
    assert len({f.context_id for f in down if isinstance(f, TTSAudioRawFrame)}) == 1


def test_synthesis_failure_does_not_cut_the_next_request():
    # The server sends EOS after a synthesis failure: it must close the failed
    # request, not the one after it.
    async def main():
        async with FakeLokutor(frames=3) as server:
            tts = _tts(server.url)
            down, up = await run_test(
                tts,
                frames_to_send=[
                    TTSSpeakFrame("fail synthesis"),
                    TTSSpeakFrame("This one works."),
                    SleepFrame(sleep=0.5),
                ],
            )
            return down, up

    down, up = asyncio.run(main())
    assert _markers(down) == [2, 2, 2]
    errors = [f.error for f in up if isinstance(f, ErrorFrame)]
    assert any("tts.synthesis_failed" in e for e in errors)


def test_validation_error_ends_its_request():
    # No EOS follows a validation error: the next request's audio must still
    # be attributed to the next request.
    async def main():
        async with FakeLokutor(frames=3) as server:
            tts = _tts(server.url)
            down, up = await run_test(
                tts,
                frames_to_send=[
                    TTSSpeakFrame("fail validation"),
                    TTSSpeakFrame("This one works."),
                    SleepFrame(sleep=0.5),
                ],
            )
            return down, up

    down, up = asyncio.run(main())
    assert _markers(down) == [2, 2, 2]
    errors = [f.error for f in up if isinstance(f, ErrorFrame)]
    assert any("validation.invalid_voice" in e for e in errors)


def test_interruption_drops_the_rest_of_the_interrupted_reply():
    # A long reply streams slowly; after the interruption the next reply must
    # be heard, not what was left of the interrupted one.
    async def main():
        async with FakeLokutor(frames=100, gap=0.02) as server:
            tts = _tts(server.url)
            down, _ = await run_test(
                tts,
                frames_to_send=[
                    LLMFullResponseStartFrame(),
                    LLMTextFrame("A long answer."),
                    LLMFullResponseEndFrame(),
                    SleepFrame(sleep=0.2),
                    BotStartedSpeakingFrame(),
                    SleepFrame(sleep=0.1),
                    InterruptionFrame(),
                    SleepFrame(sleep=0.1),
                    LLMFullResponseStartFrame(),
                    LLMTextFrame("Okay."),
                    LLMFullResponseEndFrame(),
                    SleepFrame(sleep=2.5),
                ],
            )
            return server, down

    server, down = asyncio.run(main())
    cut = next(i for i, f in enumerate(down) if isinstance(f, InterruptionFrame))
    after = _markers(down[cut:])
    # The interrupted request was the first on its socket (marker 1); the new
    # reply is the first on a new socket, so its audio is marker 1 too, and
    # complete.
    assert len(server.connections) == 2
    assert server.connections[1]["requests"][0]["text"] == "Okay."
    assert after == [1] * 100


def test_settings_update_applies_to_the_next_request():
    async def main():
        async with FakeLokutor() as server:
            tts = _tts(server.url)
            await run_test(
                tts,
                frames_to_send=[
                    TTSSpeakFrame("One."),
                    SleepFrame(sleep=0.3),
                    TTSUpdateSettingsFrame(
                        delta=LokutorTTSService.Settings(voice="M2", language=Language.CA)
                    ),
                    TTSSpeakFrame("Dos."),
                    SleepFrame(sleep=0.3),
                ],
            )
            return server

    server = asyncio.run(main())
    assert len(server.connections) == 1
    assert server.connections[0]["requests"] == [
        {"text": "One.", "voice": "F1", "language": "en"},
        {"text": "Dos.", "voice": "M2", "language": "ca"},
    ]


def test_deprecated_voice_id_and_params_still_work():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        tts = LokutorTTSService(
            api_key="k",
            voice_id="M1",
            params=LokutorTTSService.InputParams(language=Language.ES, speed=1.0, steps=5),
        )
    assert tts._settings.voice == "M1"
    assert tts._settings.language == "es"
    assert sum(issubclass(w.category, DeprecationWarning) for w in caught) == 2


def test_audio_is_tagged_at_44_1_khz_for_resampling():
    tts = LokutorTTSService(api_key="k")
    tts._pending.append("ctx")
    tts.append_to_audio_context = AsyncMock()

    asyncio.run(tts._handle_audio(b"\x00\x00" * 441))

    context_id, frame = tts.append_to_audio_context.await_args.args
    assert context_id == "ctx"
    assert frame.sample_rate == 44100


def test_context_closes_after_its_last_request_once_flushed():
    tts = LokutorTTSService(api_key="k")
    tts.audio_context_available = lambda context_id: True
    tts.remove_audio_context = AsyncMock()
    tts._turn_context_id = "turn"

    async def main():
        tts._pending.extend(["turn", "turn"])
        await tts.flush_audio("turn")  # the turn ends with two requests still out
        await tts._finish_request()
        assert tts.remove_audio_context.await_count == 0
        await tts._finish_request()
        tts.remove_audio_context.assert_awaited_once_with("turn")

        # Flushed with nothing outstanding: closed at once.
        tts.remove_audio_context.reset_mock()
        await tts.flush_audio("turn")
        tts.remove_audio_context.assert_awaited_once_with("turn")

    asyncio.run(main())
