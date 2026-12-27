"""Cost-guarded optional AssemblyAI adapter (strictly NO LLM Gateway or Realtime WS)."""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.config import Settings
from apps.core.db.models import VoiceUsageDaily

logger = logging.getLogger("careops.voice.adapter")

ASSEMBLYAI_BASE_URL = "https://api.assemblyai.com"
_FORBIDDEN_SUBSTRINGS = ("/llm", "llm-gateway", "ws://", "wss://", "/realtime")


class VoiceDisabledError(RuntimeError):
    """Raised when `VOICE_ENABLED=false`."""


class VoiceQuotaExceededError(RuntimeError):
    """Raised when daily AssemblyAI STT seconds or TTS character limits are reached."""


class VoiceEndpointForbiddenError(RuntimeError):
    """Raised when an unauthorized endpoint (e.g., LLM Gateway / WebSocket) is requested."""


def assert_allowed_voice_url(url: str) -> None:
    lower = url.lower()
    for forbidden in _FORBIDDEN_SUBSTRINGS:
        if forbidden in lower:
            raise VoiceEndpointForbiddenError(
                f"Forbidden AssemblyAI endpoint rejected: {forbidden!r}"
            )
    if not lower.startswith("https://api.assemblyai.com/"):
        raise VoiceEndpointForbiddenError(f"Non-allowlisted AssemblyAI URL rejected: {url!r}")


def _raise_for_assemblyai_status(resp: httpx.Response, stage: str) -> None:
    if resp.status_code >= 400:
        logger.warning(
            "AssemblyAI %s failed (HTTP %s): %s",
            stage,
            resp.status_code,
            resp.text,
        )
        resp.raise_for_status()


def _build_speech_models(configured_model: str) -> list[str]:
    model = (configured_model or "").strip()
    if not model:
        return []
    return list(dict.fromkeys([model, "universal-2"]))


class AssemblyAIVoiceAdapter:
    """Pre-recorded STT (plural `speech_models`) and opt-in `TTS-1.1` adapter."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport

    def __repr__(self) -> str:
        return "AssemblyAIVoiceAdapter(api_key='[REDACTED]')"

    def _require_enabled_and_key(self) -> str:
        if not self._settings.VOICE_ENABLED:
            raise VoiceDisabledError("Voice adapter is disabled (VOICE_ENABLED=false).")
        if self._settings.ASSEMBLYAI_API_KEY is None:
            raise VoiceDisabledError("ASSEMBLYAI_API_KEY is not configured.")
        key = self._settings.ASSEMBLYAI_API_KEY.get_secret_value()
        if not key:
            raise VoiceDisabledError("ASSEMBLYAI_API_KEY is empty.")
        return key

    async def _get_or_create_usage(self, session: AsyncSession) -> VoiceUsageDaily:
        today = datetime.now(UTC).date()
        await session.execute(
            pg_insert(VoiceUsageDaily)
            .values(usage_date=today, stt_seconds_used=0, tts_chars_used=0)
            .on_conflict_do_nothing(index_elements=["usage_date"])
        )
        row = await session.scalar(
            select(VoiceUsageDaily)
            .where(VoiceUsageDaily.usage_date == today)
            .with_for_update()
        )
        assert row is not None
        return row

    async def transcribe_ogg(
        self,
        session: AsyncSession,
        audio_bytes: bytes,
        *,
        duration_sec: int,
        endpoint_override: str | None = None,
    ) -> str:
        """Transcribe pre-recorded `.ogg` audio if enabled and within daily seconds quota."""
        api_key = self._require_enabled_and_key()
        upload_url = endpoint_override or f"{ASSEMBLYAI_BASE_URL}/v2/upload"
        assert_allowed_voice_url(upload_url)

        usage = await self._get_or_create_usage(session)
        if usage.stt_seconds_used + duration_sec > self._settings.ASSEMBLYAI_MAX_DAILY_SEC:
            raise VoiceQuotaExceededError(
                f"Daily STT quota exceeded "
                f"({usage.stt_seconds_used}+{duration_sec} > "
                f"{self._settings.ASSEMBLYAI_MAX_DAILY_SEC}s)."
            )

        headers = {"authorization": api_key}
        transcript_url = f"{ASSEMBLYAI_BASE_URL}/v2/transcript"
        assert_allowed_voice_url(transcript_url)

        async with httpx.AsyncClient(transport=self._transport, timeout=30.0) as client:
            up_resp = await client.post(upload_url, headers=headers, content=audio_bytes)
            _raise_for_assemblyai_status(up_resp, "upload")
            audio_url = up_resp.json()["upload_url"]

            payload: dict[str, Any] = {"audio_url": audio_url}
            speech_models = _build_speech_models(self._settings.ASSEMBLYAI_STT_MODEL)
            if speech_models:
                payload["speech_models"] = speech_models

            t_resp = await client.post(
                transcript_url,
                headers=headers,
                json=payload,
            )
            if t_resp.status_code >= 400 and speech_models and speech_models != ["universal-2"]:
                logger.warning(
                    "AssemblyAI transcript failed with speech_models=%s (HTTP %s): %s; "
                    "retrying with ['universal-2']",
                    speech_models,
                    t_resp.status_code,
                    t_resp.text,
                )
                t_resp = await client.post(
                    transcript_url,
                    headers=headers,
                    json={"audio_url": audio_url, "speech_models": ["universal-2"]},
                )
            _raise_for_assemblyai_status(t_resp, "transcript")
            data = t_resp.json()
            status_val = str(data.get("status") or "").lower()
            text_val = data.get("text")

            if status_val == "error":
                err_msg = data.get("error") or "unknown AssemblyAI transcription error"
                logger.warning("AssemblyAI transcript status=error: %s", err_msg)
                raise RuntimeError(f"AssemblyAI transcription error: {err_msg}")

            if text_val is None or status_val in ("queued", "processing"):
                tid = data["id"]
                poll_url = f"{transcript_url}/{tid}"
                assert_allowed_voice_url(poll_url)
                for attempt in range(1, 21):
                    await asyncio.sleep(1.0)
                    p_resp = await client.get(poll_url, headers=headers)
                    _raise_for_assemblyai_status(p_resp, "transcript_poll")
                    p_data = p_resp.json()
                    p_status = str(p_data.get("status") or "").lower()
                    if p_status == "error":
                        err_msg = p_data.get("error") or "unknown AssemblyAI transcription error"
                        logger.warning("AssemblyAI poll status=error: %s", err_msg)
                        raise RuntimeError(f"AssemblyAI transcription error: {err_msg}")
                    if p_status == "completed" or p_data.get("text") is not None:
                        text_val = p_data.get("text")
                        break
                    logger.info(
                        "AssemblyAI transcript %s still %s (poll %d/20)",
                        tid,
                        p_status or "pending",
                        attempt,
                    )
                else:
                    raise TimeoutError(f"AssemblyAI transcript {tid} timed out while polling.")

            text = (str(text_val) if text_val is not None else "").strip()

        usage.stt_seconds_used += duration_sec
        usage.updated_at = datetime.now(UTC)
        await session.flush()
        return str(text)

    async def synthesize_summary_tts(
        self,
        session: AsyncSession,
        summary_text: str,
        *,
        endpoint_override: str | None = None,
    ) -> bytes:
        """Opt-in `TTS-1.1` synthesis strictly bounded by daily character quota."""
        api_key = self._require_enabled_and_key()
        tts_url = endpoint_override or f"{ASSEMBLYAI_BASE_URL}/v2/tts"
        assert_allowed_voice_url(tts_url)

        char_count = len(summary_text)
        usage = await self._get_or_create_usage(session)
        if usage.tts_chars_used + char_count > self._settings.ASSEMBLYAI_MAX_DAILY_TTS_CHARS:
            raise VoiceQuotaExceededError(
                f"Daily TTS quota exceeded "
                f"({usage.tts_chars_used}+{char_count} > "
                f"{self._settings.ASSEMBLYAI_MAX_DAILY_TTS_CHARS} chars)."
            )

        headers = {"authorization": api_key}
        async with httpx.AsyncClient(transport=self._transport, timeout=30.0) as client:
            resp = await client.post(
                tts_url,
                headers=headers,
                json={"text": summary_text, "model": "TTS-1.1"},
            )
            _raise_for_assemblyai_status(resp, "tts")
            audio = resp.content

        usage.tts_chars_used += char_count
        usage.updated_at = datetime.now(UTC)
        await session.flush()
        return audio

