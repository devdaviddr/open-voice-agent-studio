"""Pipecat adapters over the bundled provider services (voice/1.0.0 FR-4, T-3).

``WhisperSTTAdapter`` calls ``providers/stt-whisper`` ``POST /stt`` (audio bytes as the
request body, ``language`` as a query param) and ``KokoroTTSAdapter`` calls
``providers/tts-kokoro`` ``POST /tts`` (JSON ``{text, voice, speed, lang}`` in, WAV
PCM16 out). ``language``, voice id and speed flow from the pipecat settings objects
the builder produces (``VoicePipeline.service_settings``) and are re-read on every
call, so mid-session ``*UpdateSettingsFrame`` node overrides take effect without
tearing down media (T-4 groundwork). The model is deployed per provider
(``OVAS_WHISPER_MODEL`` env / the kokoro model files), so ``settings.model`` is kept
for observability but not sent — neither HTTP API takes a per-call model.

Audio formats: ``SegmentedSTTService`` runs VAD over the incoming stream and feeds
whole utterances (not chunks) to ``run_stt`` as PCM16 mono at ``send_sample_rate``
(16 kHz by default), resampled by the base class when they arrive at another rate; we
wrap them in a WAV container because the whisper endpoint decodes containers
(PyAV/faster-whisper). Kokoro returns 24 kHz mono WAV; we unwrap to raw PCM16 and
report the container's real sample rate on the emitted ``TTSAudioRawFrame``.

Provider failures are logged and surfaced as non-fatal ``ErrorFrame``s: one failed
turn must not tear down a live call (plan §6 risks).
"""

import io
import logging
import wave
from collections.abc import AsyncGenerator

import httpx
from pipecat.frames.frames import ErrorFrame, Frame, TranscriptionFrame, TTSAudioRawFrame
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.services.tts_service import TTSService
from pipecat.transcriptions.language import Language, resolve_language
from pipecat.utils.time import time_now_iso8601
from pipecat.utils.types import NotGiven, is_given

from ovas_runtime.config import get_settings

log = logging.getLogger("ovas.runtime.adapters")

# Fallback when the pipeline never told us its input rate (unit tests, direct calls).
DEFAULT_PCM_SAMPLE_RATE = 16_000

# whisper/faster-whisper takes ISO-639-1 base codes; regional variants resolve to them.
WHISPER_LANGUAGE_MAP: dict[Language, str] = {
    Language.EN: "en",
    Language.ES: "es",
    Language.FR: "fr",
    Language.DE: "de",
    Language.IT: "it",
    Language.PT: "pt",
    Language.HI: "hi",
    Language.JA: "ja",
    Language.ZH: "zh",
}

# kokoro-onnx phonemizes through espeak-ng: these are espeak-ng locale names, not
# plain ISO codes (mirrors pipecat's own in-process KokoroTTSService language map —
# we call the same engine over HTTP).
KOKORO_LANGUAGE_MAP: dict[Language, str] = {
    Language.EN: "en-us",
    Language.EN_US: "en-us",
    Language.EN_GB: "en-gb",
    Language.ES: "es",
    Language.FR: "fr-fr",
    Language.FR_BE: "fr-be",
    Language.FR_CA: "fr-fr",
    Language.FR_CH: "fr-ch",
    Language.FR_FR: "fr-fr",
    Language.HI: "hi",
    Language.IT: "it",
    Language.JA: "ja",
    Language.PT: "pt",
    Language.PT_BR: "pt-br",
    Language.CMN: "cmn",
    Language.YUE: "yue",
    Language.ZH: "cmn",
    Language.ZH_CN: "cmn",
    Language.ZH_HK: "cmn",
    Language.ZH_TW: "cmn",
}

KOKORO_DEFAULT_VOICE = "af_heart"


def _wrap_wav_mono_pcm16(pcm: bytes, sample_rate: int) -> bytes:
    """Wrap raw PCM16 mono bytes in a WAV container at `sample_rate`."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buf.getvalue()


def _unwrap_wav(wav: bytes) -> tuple[bytes, int, int]:
    """Return (pcm16 bytes, sample_rate, channels) from a 16-bit WAV blob."""
    with wave.open(io.BytesIO(wav), "rb") as reader:
        if reader.getsampwidth() != 2:
            raise ValueError(f"expected 16-bit PCM WAV, got {reader.getsampwidth() * 8}-bit")
        return reader.readframes(reader.getnframes()), reader.getframerate(), reader.getnchannels()


def _setting_str(value: Language | str | None | NotGiven) -> str | None:
    """Stringify a stored settings language (enum or str), None/NOT_GIVEN -> None."""
    if value is None or not is_given(value):
        return None
    if isinstance(value, Language):
        return value.value
    return str(value)


class WhisperSTTAdapter(SegmentedSTTService):
    """STT provider over the bundled whisper service (POST /stt), FR-4/AC-4.

    ``SegmentedSTTService``, not the streaming ``STTService`` base (#117): whisper
    transcribes whole utterances, so the base buffers audio between VAD
    started/stopped frames — one ``run_stt`` per user turn, never per 20 ms chunk.
    """

    def __init__(
        self,
        *,
        base_url: str | None = None,
        client: httpx.AsyncClient | None = None,
        timeout: float = 30.0,
        settings: STTSettings | None = None,
        **kwargs: object,
    ) -> None:
        """Create the adapter.

        Args:
            base_url: Provider root; defaults to settings.stt_url (OVAS_STT_URL).
            client: Shared httpx client (tests inject MockTransport); one is created
                lazily per adapter when omitted.
            timeout: Request timeout in seconds.
            settings: STTSettings(model, language) from the pipeline builder; the
                language flows into the ``language`` query param on every request
                (AC-9), unset means whisper auto-detect.
            **kwargs: Passed to ``SegmentedSTTService``.
        """
        store = (settings or STTSettings()).copy()
        if not is_given(store.model):
            # Pinned at deploy time by OVAS_WHISPER_MODEL; the HTTP API has no model param.
            store.model = None
        if not is_given(store.language):
            store.language = None  # whisper auto-detects when no language is given
        super().__init__(settings=store, **kwargs)  # type: ignore[arg-type]
        self._base_url = (base_url or get_settings().stt_url).rstrip("/")
        self._client = client
        self._owns_client = client is None
        self._timeout = timeout

    def language_to_service_language(self, language: Language) -> str | None:
        return resolve_language(language, WHISPER_LANGUAGE_MAP, use_base_code=True)

    @property
    def wants_wav_segments(self) -> bool:
        # The bundled whisper is a local backend: run_stt receives raw PCM16 and
        # wraps it itself (_wrap_wav_mono_pcm16), so the base class must not also
        # put the segment in a WAV container (double header = garbage).
        return False

    def can_generate_metrics(self) -> bool:
        # T-6 (FR-6): opt into pipecat's provider metrics so the base STTService
        # reports TTFB (VAD speech-end -> finalized transcript) as a MetricsFrame;
        # the TurnInstrumentation puts it in the turn_latency payload as stt_ms.
        return True

    async def cleanup(self) -> None:
        await super().cleanup()
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        """Transcribe PCM16 mono audio via the whisper service (AC-9 language passthrough)."""
        rate = self.send_sample_rate or DEFAULT_PCM_SAMPLE_RATE
        params: dict[str, str] = {}
        language = _setting_str(self._settings.language)
        if language:
            params["language"] = language
        try:
            response = await self._http().post(
                f"{self._base_url}/stt",
                params=params,
                content=_wrap_wav_mono_pcm16(audio, rate),
                headers={"content-type": "audio/wav"},
            )
            response.raise_for_status()
            transcript = response.json()
            if not isinstance(transcript, dict):
                raise ValueError(
                    f"expected a JSON object from /stt, got {type(transcript).__name__}"
                )
        except (httpx.HTTPError, ValueError, wave.Error) as e:
            log.error("whisper STT request to %s/stt failed: %s", self._base_url, e)
            yield ErrorFrame(error=f"whisper STT request failed: {e}", exception=e, processor=self)
            return
        text = str(transcript.get("text") or "").strip()
        if not text:
            return
        yield TranscriptionFrame(
            text=text,
            user_id=self._user_id,
            timestamp=time_now_iso8601(),
        )


class KokoroTTSAdapter(TTSService):
    """TTS provider over the bundled kokoro service (POST /tts), FR-4/AC-9."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        client: httpx.AsyncClient | None = None,
        timeout: float = 30.0,
        settings: TTSSettings | None = None,
        **kwargs: object,
    ) -> None:
        """Create the adapter.

        Args:
            base_url: Provider root; defaults to settings.tts_url (OVAS_TTS_URL).
            client: Shared httpx client (tests inject MockTransport); one is created
                lazily per adapter when omitted.
            timeout: Request timeout in seconds.
            settings: TTSSettings(model, voice, language, extra={'speed': float}) from
                the pipeline builder; voice, speed and language flow into every
                request payload (FR-4, AC-9).
            **kwargs: Passed to ``TTSService``.
        """
        store = (settings or TTSSettings()).copy()
        if not is_given(store.model):
            # Deployed kokoro-82m-onnx; the HTTP API has no model param.
            store.model = "kokoro"
        if not is_given(store.voice):
            store.voice = KOKORO_DEFAULT_VOICE
        if not is_given(store.language):
            store.language = "en-us"
        # T-6 (FR-6): the base class must own the audio-context lifecycle so it can
        # bound the agent's speech (TTSStartedFrame -> TTSStoppedFrame, which the
        # transport also needs for its bot-speaking tracker) and run the TTFB/TTFA
        # provider metrics that feed the turn_latency payload.
        super().__init__(
            settings=store,
            push_start_frame=True,
            push_stop_frames=True,
            **kwargs,  # type: ignore[arg-type]
        )
        self._base_url = (base_url or get_settings().tts_url).rstrip("/")
        self._client = client
        self._owns_client = client is None
        self._timeout = timeout

    def language_to_service_language(self, language: Language) -> str | None:
        return resolve_language(language, KOKORO_LANGUAGE_MAP, use_base_code=True)

    def can_generate_metrics(self) -> bool:
        # T-6 (FR-6): TTFB (request -> first byte) and TTFA (request -> audible
        # audio) MetricsFrames from the base TTSService; tts_ms in turn_latency.
        return True

    async def cleanup(self) -> None:
        await super().cleanup()
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    def _speed(self) -> float:
        raw = self._settings.extra.get("speed", 1.0)
        try:
            speed = float(raw)
        except (TypeError, ValueError):
            log.warning("invalid TTS speed %r; using 1.0", raw)
            return 1.0
        return min(max(speed, 0.5), 2.0)  # kokoro API validates 0.5 <= speed <= 2.0

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        """Synthesize text via kokoro; WAV response is unwrapped to a PCM16 audio frame."""
        payload = {
            "text": text,
            "voice": _setting_str(self._settings.voice) or KOKORO_DEFAULT_VOICE,
            "speed": self._speed(),
            "lang": _setting_str(self._settings.language) or "en-us",
        }
        try:
            response = await self._http().post(f"{self._base_url}/tts", json=payload)
            response.raise_for_status()
            audio, sample_rate, channels = _unwrap_wav(response.content)
        except (httpx.HTTPError, ValueError, wave.Error) as e:
            log.error("kokoro TTS request to %s/tts failed: %s", self._base_url, e)
            yield ErrorFrame(error=f"kokoro TTS request failed: {e}", exception=e, processor=self)
            return
        yield TTSAudioRawFrame(
            audio=audio,
            sample_rate=sample_rate,
            num_channels=channels,
            context_id=context_id,
        )
