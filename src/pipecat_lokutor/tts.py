#
# Copyright (c) 2024-2026, Lokutor AI
#
# SPDX-License-Identifier: BSD 2-Clause License
#

"""Lokutor text-to-speech service for Pipecat.

Streams speech from Lokutor's ``/ws/tts`` WebSocket. Each sentence is one
request (``{"text", "voice", "language"}``); the server answers it with binary
frames of 16-bit PCM, 44.1 kHz, mono, and then the text frame ``EOS``.

A socket answers its requests one at a time, in the order they were sent, so
the service keeps the contexts it has sent in a queue and gives each audio
frame the context at the head of the queue. On an interruption the socket is
replaced (``InterruptibleTTSService``), which stops the synthesis still running
for the interrupted reply.
"""

import json
import warnings
from collections import deque
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any, Optional

from loguru import logger
from pipecat.frames.frames import ErrorFrame, Frame, TTSAudioRawFrame
from pipecat.processors.frame_processor import FrameProcessorSetup
from pipecat.services.settings import TTSSettings
from pipecat.services.tts_service import InterruptibleTTSService
from pipecat.transcriptions.language import Language
from pipecat.utils.tracing.service_decorators import traced_tts
from pipecat.utils.types import NOT_GIVEN, NotGiven
from pydantic import BaseModel
from websockets.protocol import State

# The server's output format is fixed: 16-bit PCM, 44.1 kHz, mono.
LOKUTOR_TTS_SAMPLE_RATE = 44100

# Languages Lokutor's voices speak, as base codes (GET https://api.lokutor.com/languages).
LOKUTOR_LANGUAGES = frozenset(
    {"en", "es", "ca", "gl", "eu", "pt", "fr", "it", "de", "nl", "pl", "ro", "ru"}
)

# Spanish regions with their own speakers; other regional tags are sent as the base code.
LOKUTOR_SPANISH_REGIONS = frozenset(
    {"es-ES", "es-MX", "es-AR", "es-CO", "es-CL", "es-PE", "es-VE", "es-PR", "es-419"}
)

# Error codes the server follows with ``EOS`` for the same request. Any other
# error (validation, rate limit) ends the request without one.
_ERRORS_FOLLOWED_BY_EOS = frozenset({"tts.synthesis_failed"})


def language_to_lokutor_language(language) -> Optional[str]:
    """Map a Pipecat ``Language`` (or a raw code) to the code Lokutor expects.

    Regional variants are sent as the base code (``en-US`` -> ``en``), except
    the Spanish regions Lokutor has speakers for (``es-MX`` stays ``es-MX``).

    Args:
        language: A ``Language``, a language code, or None.

    Returns:
        The Lokutor code, or None when Lokutor does not speak the language.
    """
    if language is None:
        return None
    code = str(getattr(language, "value", language)).replace("_", "-")
    base = code.split("-")[0].lower()
    if base not in LOKUTOR_LANGUAGES:
        return None
    if base == "es":
        for region in LOKUTOR_SPANISH_REGIONS:
            if region.lower() == code.lower():
                return region
    return base


def lokutor_language_to_language(language) -> Optional[Language]:
    """Map a Lokutor code back to a Pipecat ``Language`` when one exists.

    Args:
        language: A Lokutor language code.

    Returns:
        The matching ``Language``, or None.
    """
    if not isinstance(language, str):
        return None
    code = language.replace("_", "-")
    base = code.split("-")[0].lower()
    if base not in LOKUTOR_LANGUAGES:
        return None
    for candidate in (code, base):
        try:
            return Language(candidate)
        except ValueError:
            continue
    return None


@dataclass
class LokutorTTSSettings(TTSSettings):
    """Settings for ``LokutorTTSService``.

    Parameters:
        temperature: How varied the delivery is, from 0.1 to 1.0. None uses
            the server's default (0.3).
    """

    temperature: float | None | NotGiven = field(default_factory=lambda: NOT_GIVEN)


class LokutorTTSService(InterruptibleTTSService):
    """Lokutor text-to-speech over WebSocket (``wss://api.lokutor.com/ws/tts``).

    Every request carries the voice and the language. The voice is a slot,
    ``F1``-``F5`` or ``M1``-``M5`` (each language has its own speaker in each
    slot), or one of your cloned voices (``clone_...``). Text can carry
    Lokutor's expression tags, such as ``[laugh]`` or ``[sigh]``, which are
    sent unchanged.

    Example::

        tts = LokutorTTSService(
            api_key=os.getenv("LOKUTOR_API_KEY"),
            settings=LokutorTTSService.Settings(voice="F1", language=Language.ES),
        )
    """

    Settings = LokutorTTSSettings
    _settings: LokutorTTSSettings

    class InputParams(BaseModel):
        """Deprecated: use ``LokutorTTSService.Settings`` instead.

        Parameters:
            language: Language of the text. Use ``Settings(language=...)``.
            speed: Ignored; it has no effect on Lokutor's current model.
            steps: Ignored; it has no effect on Lokutor's current model.
            visemes: Ignored; this service does not use viseme data.
        """

        language: Optional[Language] = None
        speed: Optional[float] = None
        steps: Optional[int] = None
        visemes: Optional[bool] = None

    def __init__(
        self,
        *,
        api_key: str,
        voice_id: Optional[str] = None,
        base_url: str = "wss://api.lokutor.com/ws/tts",
        sample_rate: Optional[int] = None,
        params: Optional[InputParams] = None,
        settings: Optional[LokutorTTSSettings] = None,
        **kwargs,
    ):
        """Initialize the Lokutor TTS service.

        Args:
            api_key: Lokutor API key, sent in the ``X-API-Key`` header.
            voice_id: Deprecated, use ``Settings(voice=...)``.
            base_url: WebSocket URL of the TTS endpoint.
            sample_rate: Output sample rate. None uses the pipeline's; Lokutor's
                44.1 kHz audio is resampled to it.
            params: Deprecated, use ``settings``.
            settings: Runtime-updatable settings: ``voice`` (default ``F1``),
                ``language`` (default English) and ``temperature``.
            **kwargs: Passed on to ``InterruptibleTTSService``.
        """
        default_settings = self.Settings(
            model="versa-2.0",
            voice="F1",
            language=Language.EN,
            temperature=None,
        )

        if voice_id is not None:
            _warn_deprecated("voice_id", "Settings(voice=...)")
            default_settings.voice = voice_id

        if params is not None:
            _warn_deprecated("params", "Settings(language=...)")
            if settings is None and params.language is not None:
                default_settings.language = params.language

        if settings is not None:
            default_settings.apply_update(settings)

        super().__init__(
            push_start_frame=True,
            push_stop_frames=True,
            sample_rate=sample_rate,
            settings=default_settings,
            **kwargs,
        )

        self._api_key = api_key
        self._base_url = base_url
        self._receive_task = None
        # Contexts of the requests sent on this socket and not yet finished,
        # oldest first. The server answers them in this order.
        self._pending: deque[str] = deque()
        # Contexts whose turn has ended: closed once their last request finishes.
        self._flushed: set[str] = set()

    def can_generate_metrics(self) -> bool:
        """Whether this service generates metrics.

        Returns:
            True.
        """
        return True

    def language_to_service_language(self, language: Language) -> Optional[str]:
        """Convert a Pipecat language to Lokutor's code.

        Args:
            language: The language to convert.

        Returns:
            The Lokutor code, or None when Lokutor does not speak it.
        """
        code = language_to_lokutor_language(language)
        if code is None:
            logger.warning(f"{self}: Lokutor does not speak {language}; requests will be refused")
        return code

    async def setup(self, setup: FrameProcessorSetup):
        """Set up the service and open the socket.

        Args:
            setup: The processor setup.
        """
        await super().setup(setup)
        await self._connect()

    async def flush_audio(self, context_id: Optional[str] = None):
        """Close a context once its last request has been answered.

        Called when a turn has no more text to send.

        Args:
            context_id: The context whose turn ended.
        """
        if not context_id:
            return
        if context_id in self._pending:
            self._flushed.add(context_id)
        elif self.audio_context_available(context_id):
            await self.remove_audio_context(context_id)

    async def _connect(self):
        await super()._connect()
        await self._connect_websocket()
        if self._websocket and (not self._receive_task or self._receive_task.done()):
            self._receive_task = self.create_task(self._receive_task_handler(self._report_error))

    async def _disconnect(self):
        await super()._disconnect()
        if self._receive_task:
            await self.cancel_task(self._receive_task)
            self._receive_task = None
        await self._disconnect_websocket()

    async def _connect_websocket(self):
        try:
            if self._websocket and self._websocket.state is State.OPEN:
                return
            logger.debug(f"{self}: connecting to Lokutor")
            self._pending.clear()
            self._flushed.clear()
            # The key goes in a header, never in the URL, so it stays out of
            # exception messages and access logs.
            self._websocket = await self._websocket_connect(
                self._base_url, additional_headers={"X-API-Key": self._api_key}
            )
            await self._call_event_handler("on_connected")
        except Exception as e:
            self._websocket = None
            await self.push_error(error_msg=f"Lokutor TTS connection error: {e}", exception=e)
            await self._call_event_handler("on_connection_error", f"{e}")

    async def _disconnect_websocket(self):
        try:
            await self.stop_all_metrics()
            if self._websocket:
                logger.debug(f"{self}: disconnecting from Lokutor")
                await self._websocket.close()
        except Exception as e:
            logger.warning(f"{self}: error closing the socket: {e}")
        finally:
            self._websocket = None
            self._pending.clear()
            self._flushed.clear()
            await self._call_event_handler("on_disconnected")

    def _get_websocket(self):
        if self._websocket:
            return self._websocket
        raise ConnectionError("Lokutor TTS socket is not connected")

    def _build_request(self, text: str) -> dict[str, Any]:
        request: dict[str, Any] = {"text": text}
        if self._settings.voice:
            request["voice"] = self._settings.voice
        language = self._settings.language
        if language:
            request["language"] = str(getattr(language, "value", language))
        if self._settings.temperature is not None:
            request["temperature"] = self._settings.temperature
        return request

    async def _receive_messages(self):
        async for message in self._get_websocket():
            if isinstance(message, bytes):
                await self._handle_audio(message)
            elif message == "EOS":
                await self._finish_request()
            else:
                await self._handle_text_message(message)

    async def _handle_audio(self, audio: bytes):
        context_id = self._pending[0] if self._pending else None
        if context_id is None:
            logger.debug(f"{self}: audio with no request waiting for it, dropped")
            return
        frame = TTSAudioRawFrame(audio, LOKUTOR_TTS_SAMPLE_RATE, 1, context_id=context_id)
        await self.append_to_audio_context(context_id, frame)

    async def _finish_request(self):
        """The request at the head of the queue is complete."""
        if not self._pending:
            return
        context_id = self._pending.popleft()
        if context_id in self._pending:
            # More sentences of the same context are still on their way.
            return
        # A context outside a turn (plain text frames) has no flush coming.
        if context_id in self._flushed or context_id != self._turn_context_id:
            self._flushed.discard(context_id)
            if self.audio_context_available(context_id):
                await self.remove_audio_context(context_id)

    async def _handle_text_message(self, message: str):
        try:
            data = json.loads(message)
        except json.JSONDecodeError:
            logger.debug(f"{self}: ignoring a text frame that is not JSON")
            return
        if not isinstance(data, dict) or data.get("type") != "error":
            # Viseme frames, and anything newer, are not used here.
            return
        error = data.get("data")
        if isinstance(error, dict):
            code = error.get("code")
            text = error.get("message") or "unknown error"
        else:
            code, text = None, str(error)
        await self.push_error(error_msg=f"Lokutor TTS error ({code}): {text}")
        if code not in _ERRORS_FOLLOWED_BY_EOS:
            await self._finish_request()

    @traced_tts
    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        """Send one sentence to Lokutor; its audio arrives on the receive task.

        Args:
            text: The text to speak.
            context_id: The audio context the speech belongs to.

        Yields:
            None, or an ErrorFrame if the request could not be sent.
        """
        try:
            if not self._websocket or self._websocket.state is not State.OPEN:
                await self._connect()
            websocket = self._get_websocket()
            self._pending.append(context_id)
            try:
                await websocket.send(json.dumps(self._build_request(text)))
            except Exception:
                if self._pending and self._pending[-1] == context_id:
                    self._pending.pop()
                raise
            await self.start_tts_usage_metrics(text)
            yield None
        except Exception as e:
            yield ErrorFrame(error=f"Lokutor TTS error: {e}")


def _warn_deprecated(param: str, replacement: str):
    warnings.warn(
        f"`LokutorTTSService({param}=...)` is deprecated since pipecat-lokutor 0.4.0. "
        f"Use `settings=LokutorTTSService.{replacement}` instead.",
        DeprecationWarning,
        stacklevel=3,
    )
