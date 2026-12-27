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


async def test_assemblyai_uses_plural_speech_models_and_uploads_bytes_first() -> None:
    import json
    from unittest.mock import AsyncMock

    captured: list[tuple[str, dict | bytes]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v2/upload":
            captured.append((req.url.path, req.content))
            return httpx.Response(
                200,
                json={"upload_url": "https://cdn.assemblyai.com/upload/test-id"},
            )
        if req.url.path == "/v2/transcript":
            body = json.loads(req.content.decode("utf-8"))
            captured.append((req.url.path, body))
            return httpx.Response(200, json={"id": "tx-1", "text": "pump vibration checked"})
        return httpx.Response(404)

    class _FakeUsage:
        stt_seconds_used = 0
        tts_chars_used = 0
        updated_at = None

    adapter = AssemblyAIVoiceAdapter(
        Settings(
            _env_file=None,
            VOICE_ENABLED=True,
            ASSEMBLYAI_API_KEY="secret-test-key",
            ASSEMBLYAI_STT_MODEL="assemblyai-stt-3-7",
            ASSEMBLYAI_MAX_DAILY_SEC=600,
        ),
        transport=httpx.MockTransport(handler),
    )
    adapter._get_or_create_usage = AsyncMock(return_value=_FakeUsage())  # type: ignore[method-assign]
    fake_session = MagicMock()
    fake_session.flush = AsyncMock()

    text = await adapter.transcribe_ogg(fake_session, b"raw-ogg-bytes", duration_sec=4)
    assert text == "pump vibration checked"
    assert captured[0] == ("/v2/upload", b"raw-ogg-bytes")
    assert captured[1][0] == "/v2/transcript"
    tx_body = captured[1][1]
    assert isinstance(tx_body, dict)
    assert tx_body["audio_url"] == "https://cdn.assemblyai.com/upload/test-id"
    assert "speech_model" not in tx_body
    assert tx_body["speech_models"] == ["assemblyai-stt-3-7", "universal-2"]


async def test_assemblyai_omits_speech_models_when_blank_and_logs_error_without_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import json
    import logging
    from unittest.mock import AsyncMock

    captured_payloads: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v2/upload":
            return httpx.Response(
                200,
                json={"upload_url": "https://cdn.assemblyai.com/upload/blank"},
            )
        if req.url.path == "/v2/transcript":
            captured_payloads.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(200, json={"id": "tx-2", "text": "ok"})
        return httpx.Response(404)

    class _FakeUsage:
        stt_seconds_used = 0
        tts_chars_used = 0
        updated_at = None

    adapter = AssemblyAIVoiceAdapter(
        Settings(
            _env_file=None,
            VOICE_ENABLED=True,
            ASSEMBLYAI_API_KEY="SUPER_SECRET_DO_NOT_LOG",
            ASSEMBLYAI_STT_MODEL="",
            ASSEMBLYAI_MAX_DAILY_SEC=600,
        ),
        transport=httpx.MockTransport(handler),
    )
    adapter._get_or_create_usage = AsyncMock(return_value=_FakeUsage())  # type: ignore[method-assign]
    fake_session = MagicMock()
    fake_session.flush = AsyncMock()

    assert await adapter.transcribe_ogg(fake_session, b"ogg", duration_sec=2) == "ok"
    assert "speech_model" not in captured_payloads[0]
    assert "speech_models" not in captured_payloads[0]

    def fail_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v2/upload":
            return httpx.Response(
                200,
                json={"upload_url": "https://cdn.assemblyai.com/upload/err"},
            )
        return httpx.Response(400, text='{"error":"invalid speech_models"}')

    failing = AssemblyAIVoiceAdapter(
        Settings(
            _env_file=None,
            VOICE_ENABLED=True,
            ASSEMBLYAI_API_KEY="SUPER_SECRET_DO_NOT_LOG",
            ASSEMBLYAI_STT_MODEL="bad-model",
            ASSEMBLYAI_MAX_DAILY_SEC=600,
        ),
        transport=httpx.MockTransport(fail_handler),
    )
    failing._get_or_create_usage = AsyncMock(return_value=_FakeUsage())  # type: ignore[method-assign]
    with (
        caplog.at_level(logging.WARNING, logger="careops.voice.adapter"),
        pytest.raises(httpx.HTTPStatusError),
    ):
        await failing.transcribe_ogg(fake_session, b"ogg", duration_sec=2)

    combined = "\n".join(rec.message for rec in caplog.records)
    assert "400" in combined
    assert "invalid speech_models" in combined
    assert "SUPER_SECRET_DO_NOT_LOG" not in combined


async def test_voice_handler_sends_telegram_reply_on_success_and_skip(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from uuid import uuid4

    from apps.core.telegram_bot.handlers import handle_voice_message

    sent_messages: list[tuple[int, str]] = []

    class _FakeTg:
        async def get_file(self, _file_id: str) -> dict:
            return {"result": {"file_path": "voice/test.ogg"}}

        async def download_file(self, _file_path: str) -> bytes:
            return b"ogg-audio"

        async def send_message(self, chat_id: int, text: str, **_kwargs) -> dict:
            sent_messages.append((chat_id, text))
            return {"ok": True}

    fake_inc = SimpleNamespace(id=uuid4(), incident_number="INC-2026-V01")
    fake_session = MagicMock()
    fake_session.scalar = AsyncMock(side_effect=[SimpleNamespace(is_active=True), fake_inc])
    fake_session.flush = AsyncMock()
    fake_session.commit = AsyncMock()

    adapter_ok = AssemblyAIVoiceAdapter(
        Settings(
            _env_file=None,
            VOICE_ENABLED=True,
            ASSEMBLYAI_API_KEY="mock-key",
        )
    )
    adapter_ok.transcribe_ogg = AsyncMock(return_value="Bearing sounds rough near DE end.")  # type: ignore[method-assign]

    with (
        caplog.at_level(logging.INFO, logger="careops.telegram.handlers"),
        pytest.MonkeyPatch.context() as mp,
    ):
        import apps.core.telegram_bot.handlers as tg_handlers

        mp.setattr(tg_handlers, "append_audit_event", AsyncMock())
        res = await handle_voice_message(
            fake_session,
            _FakeTg(),  # type: ignore[arg-type]
            adapter_ok,
            {
                "from": {"id": 755864852},
                "chat": {"id": 755864852},
                "voice": {"file_id": "vf_1", "duration": 6},
            },
        )

    assert res["ok"] is True
    assert res["attached"] is True
    assert sent_messages
    assert sent_messages[-1][0] == 755864852
    assert "Voice note logged on INC-2026-V01" in sent_messages[-1][1]
    assert "Bearing sounds rough" in sent_messages[-1][1]
    info_logs = "\n".join(r.message for r in caplog.records)
    assert "Voice message received" in info_logs
    assert "AssemblyAI transcription completed" in info_logs
    assert "Voice note attached" in info_logs

    # Disabled voice still logs INFO skip reason and replies to user.
    adapter_off = AssemblyAIVoiceAdapter(Settings(_env_file=None, VOICE_ENABLED=False))
    sent_messages.clear()
    with caplog.at_level(logging.INFO, logger="careops.telegram.handlers"):
        skipped = await handle_voice_message(
            MagicMock(),
            _FakeTg(),  # type: ignore[arg-type]
            adapter_off,
            {
                "from": {"id": 755864852},
                "chat": {"id": 755864852},
                "voice": {"file_id": "vf_2", "duration": 3},
            },
        )
    assert skipped["skipped"] is True
    assert sent_messages and "disabled" in sent_messages[-1][1].lower()


async def test_assemblyai_polls_until_completed_never_returns_none() -> None:
    from unittest.mock import AsyncMock

    polls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal polls
        if req.url.path == "/v2/upload":
            return httpx.Response(
                200,
                json={"upload_url": "https://cdn.assemblyai.com/upload/poll-test"},
            )
        if req.url.path == "/v2/transcript":
            return httpx.Response(200, json={"id": "tx-poll", "status": "queued", "text": None})
        if req.url.path == "/v2/transcript/tx-poll":
            polls += 1
            if polls == 1:
                return httpx.Response(
                    200, json={"id": "tx-poll", "status": "processing", "text": None}
                )
            return httpx.Response(
                200,
                json={"id": "tx-poll", "status": "completed", "text": "Bearing housing is hot."},
            )
        return httpx.Response(404)

    class _FakeUsage:
        stt_seconds_used = 0
        tts_chars_used = 0
        updated_at = None

    adapter = AssemblyAIVoiceAdapter(
        Settings(
            _env_file=None,
            VOICE_ENABLED=True,
            ASSEMBLYAI_API_KEY="mock-key",
            ASSEMBLYAI_MAX_DAILY_SEC=600,
        ),
        transport=httpx.MockTransport(handler),
    )
    adapter._get_or_create_usage = AsyncMock(return_value=_FakeUsage())  # type: ignore[method-assign]
    fake_session = MagicMock()
    fake_session.flush = AsyncMock()

    with pytest.MonkeyPatch.context() as mp:
        import apps.core.voice.adapter as voice_mod

        mp.setattr(voice_mod.asyncio, "sleep", AsyncMock())
        text = await adapter.transcribe_ogg(fake_session, b"ogg", duration_sec=3)

    assert polls == 2
    assert text == "Bearing housing is hot."


async def test_voice_to_confirm_intent_routing_and_negation_guard() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from uuid import uuid4

    import apps.core.telegram_bot.handlers as tg_handlers
    from apps.core.telegram_bot.handlers import detect_voice_intent, handle_voice_message

    assert detect_voice_intent("approve work order", "AWAITING_APPROVAL") == "APPROVE"
    assert detect_voice_intent("do not approve yet", "AWAITING_APPROVAL") is None
    assert detect_voice_intent("don't confirm work order", "AWAITING_APPROVAL") is None
    assert detect_voice_intent("repair is complete", "MAINTENANCE_IN_PROGRESS") == "COMPLETE"
    assert detect_voice_intent("false positive sensor drift", "AWAITING_APPROVAL") == "REJECT_FP"

    apv_nonce = "ApvNonce1234567890"
    wo_nonce = "WoNonce1234567890ab"
    sent: list[tuple[int, str, dict | None]] = []

    class _FakeTg:
        async def get_file(self, _file_id: str) -> dict:
            return {"result": {"file_path": "voice/cmd.ogg"}}

        async def download_file(self, _file_path: str) -> bytes:
            return b"ogg-audio"

        async def send_message(self, chat_id: int, text: str, reply_markup=None, **_kwargs) -> dict:
            sent.append((chat_id, text, reply_markup))
            return {"ok": True}

    adapter = AssemblyAIVoiceAdapter(
        Settings(_env_file=None, VOICE_ENABLED=True, ASSEMBLYAI_API_KEY="mock-key")
    )

    # 1. Spoken "approve work order" attaches apv:A:<nonce> without mutating state
    inc_apv = SimpleNamespace(id=uuid4(), incident_number="INC-2026-A1", state="AWAITING_APPROVAL")
    s1 = MagicMock()
    s1.scalar = AsyncMock(
        side_effect=[
            SimpleNamespace(is_active=True),
            inc_apv,
            SimpleNamespace(id=uuid4()),
            SimpleNamespace(payload_jsonb={"token": apv_nonce}),
        ]
    )
    s1.flush = AsyncMock()
    s1.commit = AsyncMock()
    adapter.transcribe_ogg = AsyncMock(return_value="approve work order")  # type: ignore[method-assign]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tg_handlers, "append_audit_event", AsyncMock())
        r1 = await handle_voice_message(
            s1,
            _FakeTg(),  # type: ignore[arg-type]
            adapter,
            {
                "from": {"id": 755864852},
                "chat": {"id": 755864852},
                "voice": {"file_id": "vf_apv", "duration": 3},
            },
        )
    assert r1["detected_intent"] == "APPROVE"
    assert inc_apv.state == "AWAITING_APPROVAL"
    assert sent[-1][2] is not None
    assert sent[-1][2]["inline_keyboard"][0][0]["callback_data"] == f"apv:A:{apv_nonce}"
    assert "Safety gate: tap below to cryptographically confirm:" in sent[-1][1]

    # 2. Negated "do not approve yet" attaches NO button
    sent.clear()
    s2 = MagicMock()
    s2.scalar = AsyncMock(side_effect=[SimpleNamespace(is_active=True), inc_apv])
    s2.flush = AsyncMock()
    s2.commit = AsyncMock()
    adapter.transcribe_ogg = AsyncMock(return_value="do not approve yet")  # type: ignore[method-assign]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tg_handlers, "append_audit_event", AsyncMock())
        r2 = await handle_voice_message(
            s2,
            _FakeTg(),  # type: ignore[arg-type]
            adapter,
            {
                "from": {"id": 755864852},
                "chat": {"id": 755864852},
                "voice": {"file_id": "vf_neg", "duration": 3},
            },
        )
    assert r2["detected_intent"] is None
    assert sent[-1][2] is None

    # 3. Spoken "repair is complete" during MAINTENANCE_IN_PROGRESS attaches wo:C:<nonce>
    sent.clear()
    inc_wo = SimpleNamespace(
        id=uuid4(), incident_number="INC-2026-W1", state="MAINTENANCE_IN_PROGRESS"
    )
    s3 = MagicMock()
    s3.scalar = AsyncMock(
        side_effect=[
            SimpleNamespace(is_active=True),
            inc_wo,
            SimpleNamespace(work_order_code="WO-2026-0099"),
            SimpleNamespace(payload_jsonb={"token": wo_nonce}),
        ]
    )
    s3.flush = AsyncMock()
    s3.commit = AsyncMock()
    adapter.transcribe_ogg = AsyncMock(return_value="repair is complete")  # type: ignore[method-assign]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tg_handlers, "append_audit_event", AsyncMock())
        r3 = await handle_voice_message(
            s3,
            _FakeTg(),  # type: ignore[arg-type]
            adapter,
            {
                "from": {"id": 755864852},
                "chat": {"id": 755864852},
                "voice": {"file_id": "vf_wo", "duration": 3},
            },
        )
    assert r3["detected_intent"] == "COMPLETE"
    assert inc_wo.state == "MAINTENANCE_IN_PROGRESS"
    assert sent[-1][2] is not None
    assert sent[-1][2]["inline_keyboard"][0][0]["callback_data"] == f"wo:C:{wo_nonce}"

