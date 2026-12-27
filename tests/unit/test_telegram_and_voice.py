"""Unit tests for Telegram callback safety, webhook secret, and AssemblyAI voice guards."""

import secrets
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from apps.core.config import Settings, get_settings
from apps.core.main import create_app
from apps.core.telegram_bot.callbacks import (
    MAX_CALLBACK_DATA_BYTES,
    build_callback_data,
    parse_callback_data,
)
from apps.core.telegram_bot.client import TelegramClient, format_incident_card
from apps.core.voice.adapter import (
    AssemblyAIVoiceAdapter,
    VoiceDisabledError,
    VoiceEndpointForbiddenError,
    VoiceQuotaExceededError,
    assert_allowed_voice_url,
)


def test_callback_data_strictly_within_64_utf8_bytes() -> None:
    nonce = secrets.token_urlsafe(18)  # 24 chars -> 30 bytes total
    for code in ("A", "R", "E", "I"):
        cb = build_callback_data(code, nonce)
        assert len(cb.encode("utf-8")) <= MAX_CALLBACK_DATA_BYTES
        parsed_code, parsed_nonce = parse_callback_data(cb)
        assert parsed_code == code
        assert parsed_nonce == nonce

    _, keyboard = format_incident_card(
        incident_number="INC-2026-0001",
        asset_code="CHW-PUMP-01",
        severity="SEV-2",
        metric_summary="vib=3.6 mm/s",
        triage_summary="Bearing wear suspected",
        spare_part_stock="BRG-SKF-6208-2RS: 4 avail",
        approval_nonce=nonce,
    )
    for row in keyboard["inline_keyboard"]:
        for btn in row:
            assert len(btn["callback_data"].encode("utf-8")) <= 64
            assert "CHW-PUMP-01" not in btn["callback_data"]
            assert "INC-2026" not in btn["callback_data"]


@pytest.mark.parametrize(
    "bad_raw",
    [
        "apv:X:abcdefgh12345678",
        "bad:A:abcdefgh12345678",
        "apv:A:short",
        "apv:A:" + ("x" * 60),  # > 64 bytes
        "apv:A:has:colon:inside",
    ],
)
def test_callback_data_rejects_invalid_or_oversized(bad_raw: str) -> None:
    with pytest.raises(ValueError):
        parse_callback_data(bad_raw)


def test_telegram_webhook_rejects_missing_or_invalid_secret() -> None:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        TELEGRAM_ENABLED=True,
        TELEGRAM_WEBHOOK_SECRET="super-secret-value",
        TELEGRAM_BOT_TOKEN="dummy-token",
    )
    client = TestClient(app)

    # Missing header -> 403
    r_missing = client.post("/api/v1/telegram/webhook", json={"update_id": 1})
    assert r_missing.status_code == 403

    # Wrong header -> 403
    r_wrong = client.post(
        "/api/v1/telegram/webhook",
        json={"update_id": 1},
        headers={"X-Telegram-Bot-Api-Secret-Token": "wrong-secret"},
    )
    assert r_wrong.status_code == 403


def test_secret_redaction_in_repr() -> None:
    tg = TelegramClient("123456:SECRET_TOKEN_XYZ")
    assert "SECRET_TOKEN_XYZ" not in repr(tg)

    adapter = AssemblyAIVoiceAdapter(
        Settings(_env_file=None, VOICE_ENABLED=True, ASSEMBLYAI_API_KEY="AAI_SECRET_999")
    )
    assert "AAI_SECRET_999" not in repr(adapter)


async def test_voice_disabled_short_circuits_with_zero_http_calls() -> None:
    called = False

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={})

    adapter = AssemblyAIVoiceAdapter(
        Settings(_env_file=None, VOICE_ENABLED=False, ASSEMBLYAI_API_KEY="k"),
        transport=httpx.MockTransport(handler),
    )
    fake_session = MagicMock()
    with pytest.raises(VoiceDisabledError):
        await adapter.transcribe_ogg(fake_session, b"ogg", duration_sec=5)
    with pytest.raises(VoiceDisabledError):
        await adapter.synthesize_summary_tts(fake_session, "hello")
    assert called is False


@pytest.mark.parametrize(
    "forbidden_url",
    [
        "https://api.assemblyai.com/llm-gateway/v1/chat",
        "https://api.assemblyai.com/v2/llm/ask",
        "wss://api.assemblyai.com/v2/realtime/ws",
        "https://evil.example.com/v2/upload",
    ],
)
def test_voice_adapter_blocks_llm_gateway_and_websockets(forbidden_url: str) -> None:
    with pytest.raises(VoiceEndpointForbiddenError):
        assert_allowed_voice_url(forbidden_url)


async def test_voice_adapter_blocks_when_daily_quota_exceeded() -> None:
    calls = 0

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={})

    adapter = AssemblyAIVoiceAdapter(
        Settings(
            _env_file=None,
            VOICE_ENABLED=True,
            ASSEMBLYAI_API_KEY="k",
            ASSEMBLYAI_MAX_DAILY_SEC=60,
            ASSEMBLYAI_MAX_DAILY_TTS_CHARS=100,
        ),
        transport=httpx.MockTransport(handler),
    )

    class _FakeUsage:
        stt_seconds_used = 55
        tts_chars_used = 95

    async def _fake_get_usage(_session):
        return _FakeUsage()

    adapter._get_or_create_usage = _fake_get_usage  # type: ignore[method-assign]
    with pytest.raises(VoiceQuotaExceededError):
        await adapter.transcribe_ogg(MagicMock(), b"ogg", duration_sec=10)
    with pytest.raises(VoiceQuotaExceededError):
        await adapter.synthesize_summary_tts(MagicMock(), "123456")
    assert calls == 0


def test_telegram_triage_word_boundary_truncation() -> None:
    from apps.core.telegram_bot.handlers import _truncate_words

    sample = (
        "Confirmed bearing degradation on CHW-PUMP-01. Switch cooling load to standby "
        "CHW-PUMP-02 and replace SKF 6208-2RS drive-end bearing after LOTO isolation."
    )
    out = _truncate_words(sample, 95)
    assert out.endswith("...")
    assert len(out) <= 95
    assert not out.endswith("re...")


def test_wo_completion_callback_data_and_httpx_log_silenced() -> None:
    import logging

    from apps.core.main import create_app
    from apps.core.telegram_bot.callbacks import (
        MAX_CALLBACK_DATA_BYTES,
        build_wo_callback_data,
        parse_any_callback_data,
    )

    nonce = "AbCdEfGh1234567890_-abcd"
    cb = build_wo_callback_data(nonce)
    assert len(cb.encode("utf-8")) <= MAX_CALLBACK_DATA_BYTES
    assert parse_any_callback_data(cb) == ("wo", "C", nonce)

    for bad in ("wo:X:" + nonce, "wo:C:short", "wo:C:" + "x" * 62):
        with pytest.raises(ValueError):
            parse_any_callback_data(bad)

    create_app()
    assert logging.getLogger("httpx").level >= logging.WARNING

