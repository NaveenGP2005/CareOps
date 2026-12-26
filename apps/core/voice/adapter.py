"""Cost-guarded optional AssemblyAI adapter (strictly NO LLM Gateway or Realtime WS)."""

from datetime import UTC, datetime

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.config import Settings
from apps.core.db.models import VoiceUsageDaily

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


class AssemblyAIVoiceAdapter:
    """Pre-recorded STT (`assemblyai-stt-3-7` → `universal-2`) and opt-in `TTS-1.1` adapter."""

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
            up_resp.raise_for_status()
            audio_url = up_resp.json()["upload_url"]

            model = self._settings.ASSEMBLYAI_STT_MODEL
            t_resp = await client.post(
                transcript_url,
                headers=headers,
                json={"audio_url": audio_url, "speech_model": model},
            )
            if t_resp.status_code >= 400 and model != "universal-2":
                t_resp = await client.post(
                    transcript_url,
                    headers=headers,
                    json={"audio_url": audio_url, "speech_model": "universal-2"},
                )
            t_resp.raise_for_status()
            data = t_resp.json()
            text = data.get("text")
            if text is None:
                tid = data["id"]
                poll_url = f"{transcript_url}/{tid}"
                assert_allowed_voice_url(poll_url)
                p_resp = await client.get(poll_url, headers=headers)
                p_resp.raise_for_status()
                text = p_resp.json().get("text", "")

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
            resp.raise_for_status()
            audio = resp.content

        usage.tts_chars_used += char_count
        usage.updated_at = datetime.now(UTC)
        await session.flush()
        return audio

