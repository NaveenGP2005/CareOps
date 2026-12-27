"""Live M3 security integration tests against Docker PostgreSQL 17 (mocked TG/AssemblyAI)."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import httpx
import pytest
from dotenv import dotenv_values
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from apps.core.config import Settings
from apps.core.db.audit import verify_audit_chain
from apps.core.db.models import (
    Approval,
    Asset,
    AuditEvent,
    DeadLetterEvent,
    Incident,
    IncidentEvidence,
    InspectionReportRow,
    InventoryItem,
    MaintenanceAssignmentRow,
    OutboxEvent,
    RobotTaskRow,
    User,
    VoiceUsageDaily,
)
from apps.core.outbox.expiry import expire_pending_approvals
from apps.core.outbox.worker import process_outbox_batch
from apps.core.policy.engine import build_deterministic_triage, mint_approval_token
from apps.core.telegram_bot.callbacks import build_callback_data
from apps.core.telegram_bot.client import TelegramClient
from apps.core.telegram_bot.handlers import handle_callback_query, handle_voice_message
from apps.core.voice.adapter import AssemblyAIVoiceAdapter
from careops_schemas import IncidentState

API_BASE = "http://127.0.0.1:8000"


def _resolve_db_url() -> str:
    env = dotenv_values(".env")
    raw = os.environ.get("DATABASE_URL") or env.get("DATABASE_URL")
    if not raw:
        pytest.fail("DATABASE_URL must be configured")
    parsed = urlparse(raw)
    if parsed.hostname == "careops-db":
        port = os.environ.get("POSTGRES_HOST_PORT") or env.get("POSTGRES_HOST_PORT") or "5433"
        userinfo = f"{parsed.username}:{parsed.password}@" if parsed.username else ""
        return urlunparse(parsed._replace(netloc=f"{userinfo}127.0.0.1:{port}"))
    return raw


@pytest.fixture
async def db_engine() -> AsyncEngine:
    engine = create_async_engine(_resolve_db_url(), pool_pre_ping=True)
    async with engine.connect() as conn:
        ver_num = (await conn.execute(text("SHOW server_version_num"))).scalar_one()
        assert str(ver_num).startswith("17"), (
            f"Expected Docker PostgreSQL 17, got server_version_num={ver_num}"
        )
    try:
        yield engine
    finally:
        await engine.dispose()


def _mock_tg_client(*, fail_status: int | None = None) -> TelegramClient:
    def handler(req: httpx.Request) -> httpx.Response:
        if fail_status is not None and "sendMessage" in req.url.path:
            return httpx.Response(fail_status, json={"ok": False, "description": "unavailable"})
        if "getFile" in req.url.path:
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "voice/note.ogg"}})
        if "/file/bot" in req.url.path:
            return httpx.Response(200, content=b"OggS-fake-audio-bytes")
        return httpx.Response(200, json={"ok": True, "result": True})

    return TelegramClient("test-token-redacted", transport=httpx.MockTransport(handler))


def _session(db_engine: AsyncEngine) -> AsyncSession:
    return AsyncSession(db_engine, expire_on_commit=False)


async def _eng_anita_tg_id(db_engine: AsyncEngine) -> int:
    """Resolve `eng_anita`'s active telegram_user_id (works with seeded or real bound ID)."""
    async with _session(db_engine) as session:
        tg_id = await session.scalar(
            select(User.telegram_user_id).where(User.username == "eng_anita")
        )
    assert tg_id is not None, "eng_anita must have a telegram_user_id"
    return int(tg_id)


async def _create_test_incident_and_token(
    session: AsyncSession,
    asset_code: str,
    *,
    severity: str = "SEV-2",
    ttl_override_sec: int | None = None,
) -> tuple[Incident, Approval, str]:
    asset = await session.scalar(select(Asset).where(Asset.asset_code == asset_code))
    assert asset is not None
    # Clear any prior test incident on this isolated test asset.
    old_ids = (
        await session.scalars(select(Incident.id).where(Incident.asset_id == asset.id))
    ).all()
    if old_ids:
        await session.execute(
            delete(InspectionReportRow).where(InspectionReportRow.incident_id.in_(old_ids))
        )
        await session.execute(
            delete(RobotTaskRow).where(RobotTaskRow.incident_id.in_(old_ids))
        )
        await session.execute(
            delete(MaintenanceAssignmentRow).where(
                MaintenanceAssignmentRow.incident_id.in_(old_ids)
            )
        )
        await session.execute(delete(Approval).where(Approval.incident_id.in_(old_ids)))
        await session.execute(
            delete(IncidentEvidence).where(IncidentEvidence.incident_id.in_(old_ids))
        )
        await session.execute(delete(Incident).where(Incident.id.in_(old_ids)))
    await session.flush()

    inc = Incident(
        id=uuid4(),
        incident_number=f"INC-M3-{uuid4().hex[:6].upper()}",
        asset_id=asset.id,
        severity=severity,
        state=IncidentState.AWAITING_APPROVAL.value,
        version=3,
        opened_at=datetime.now(UTC),
    )
    triage = build_deterministic_triage(
        asset_code=asset_code, severity=severity, rule_ids=["MANUAL_TEST"]
    )
    inc.ai_summary_jsonb = triage
    session.add(inc)
    await session.flush()

    cfg = Settings(_env_file=None, APPROVAL_TTL_SEV2_SEC=1800)
    approval, raw_token = await mint_approval_token(
        session, incident=inc, triage=triage, settings=cfg
    )
    if ttl_override_sec is not None:
        approval.expires_at = datetime.now(UTC) + timedelta(seconds=ttl_override_sec)
        await session.flush()
    await session.commit()
    return inc, approval, raw_token


async def test_10_concurrent_approvals_yield_exactly_1_winner(db_engine: AsyncEngine) -> None:
    anita_tg_id = await _eng_anita_tg_id(db_engine)
    async with _session(db_engine) as session:
        inc, _apv, raw_token = await _create_test_incident_and_token(session, "UPS-CRIT-01")

    cb_data = build_callback_data("A", raw_token)
    assert len(cb_data.encode("utf-8")) <= 64

    async def tap(idx: int) -> dict:
        tg = _mock_tg_client()
        try:
            async with _session(db_engine) as s:
                return await handle_callback_query(
                    s,
                    tg,
                    {
                        "id": f"cq_{idx}",
                        "from": {"id": anita_tg_id},  # eng_anita (DUTY_ENGINEER)
                        "data": cb_data,
                        "message": {"chat": {"id": anita_tg_id}, "message_id": 100},
                    },
                    expected_incident_id=inc.id,
                )
        finally:
            await tg.aclose()

    results = await asyncio.gather(*(tap(i) for i in range(10)))
    winners = [r for r in results if r.get("ok") is True]
    losers = [r for r in results if r.get("ok") is False]
    assert len(winners) == 1
    assert len(losers) == 9
    assert all(r["status_code"] == 409 for r in losers)

    async with _session(db_engine) as session:
        wo_count = await session.scalar(
            select(func.count())
            .select_from(MaintenanceAssignmentRow)
            .where(MaintenanceAssignmentRow.incident_id == inc.id)
        )
        assert wo_count == 1
        ok, err = await verify_audit_chain(session)
        assert ok is True, err


async def test_unauthorized_user_and_cross_incident_token_rejected(
    db_engine: AsyncEngine,
) -> None:
    async with _session(db_engine) as session:
        inc_a, _apv_a, token_a = await _create_test_incident_and_token(session, "PANEL-MDB-01")
        inc_b, _apv_b, _token_b = await _create_test_incident_and_token(session, "DOM-PUMP-01")

    tg = _mock_tg_client()
    try:
        # 1. Unauthorized telegram_user_id -> 403 + audited.
        async with _session(db_engine) as session:
            unauth = await handle_callback_query(
                session,
                tg,
                {
                    "id": "cq_unauth",
                    "from": {"id": 999888777},
                    "data": build_callback_data("A", token_a),
                    "message": {"chat": {"id": 999888777}, "message_id": 101},
                },
                expected_incident_id=inc_a.id,
            )
            assert unauth["ok"] is False
            assert unauth["status_code"] == 403
            audit_unauth = await session.scalar(
                select(AuditEvent)
                .where(
                    AuditEvent.actor_id == "tg:999888777",
                    AuditEvent.action == "TELEGRAM_UNAUTHORIZED_CALLBACK",
                )
                .limit(1)
            )
            assert audit_unauth is not None

        # 2. Token issued for Incident A CANNOT approve Incident B -> 403.
        anita_tg_id = await _eng_anita_tg_id(db_engine)
        async with _session(db_engine) as session:
            mismatch = await handle_callback_query(
                session,
                tg,
                {
                    "id": "cq_mismatch",
                    "from": {"id": anita_tg_id},
                    "data": build_callback_data("A", token_a),
                    "message": {"chat": {"id": anita_tg_id}, "message_id": 102},
                },
                expected_incident_id=inc_b.id,
            )
            assert mismatch["ok"] is False
            assert mismatch["status_code"] == 403
    finally:
        await tg.aclose()


async def test_expired_approval_and_expiry_sweeper(db_engine: AsyncEngine) -> None:
    anita_tg_id = await _eng_anita_tg_id(db_engine)
    async with _session(db_engine) as session:
        inc, apv, raw_token = await _create_test_incident_and_token(
            session, "AHU-ICU-01", ttl_override_sec=-60
        )

    # Expired token redemption rejected with 410.
    tg = _mock_tg_client()
    try:
        async with _session(db_engine) as session:
            res = await handle_callback_query(
                session,
                tg,
                {
                    "id": "cq_exp",
                    "from": {"id": anita_tg_id},
                    "data": build_callback_data("A", raw_token),
                    "message": {"chat": {"id": anita_tg_id}, "message_id": 103},
                },
                expected_incident_id=inc.id,
            )
            assert res["ok"] is False
            assert res["status_code"] == 410
    finally:
        await tg.aclose()

    # Expiry sweeper marks EXPIRED, escalates incident, and enqueues APPROVAL_ESCALATED.
    async with _session(db_engine) as session:
        escalated = await expire_pending_approvals(session)
        assert str(inc.id) in escalated

        refreshed_inc = await session.get(Incident, inc.id)
        refreshed_apv = await session.get(Approval, apv.id)
        assert refreshed_inc is not None and refreshed_inc.state == IncidentState.ESCALATED.value
        assert refreshed_apv is not None and refreshed_apv.status == "EXPIRED"

        esc_events = (
            await session.scalars(
                select(OutboxEvent).where(OutboxEvent.event_type == "APPROVAL_ESCALATED")
            )
        ).all()
        assert any(e.payload_jsonb.get("incident_id") == str(inc.id) for e in esc_events)


@pytest.mark.live_stack
async def test_telegram_503_outbox_dlq_does_not_block_dashboard_approval(
    db_engine: AsyncEngine,
) -> None:
    async with _session(db_engine) as session:
        inc, apv, raw_token = await _create_test_incident_and_token(session, "HEADER-MAIN-01")
        outbox_id = uuid4()
        session.add(
            OutboxEvent(
                id=outbox_id,
                event_type="TEST_TG_503",
                payload_jsonb={"incident_id": str(inc.id), "approval_id": str(apv.id)},
                status="PENDING",
                attempts=0,
                created_at=datetime(2020, 1, 1, tzinfo=UTC),
            )
        )
        await session.commit()

    async def failing_503(_ev: OutboxEvent) -> None:
        raise httpx.HTTPStatusError(
            "Service Unavailable",
            request=httpx.Request("POST", "https://api.telegram.org/botx/sendMessage"),
            response=httpx.Response(503),
        )

    # Drive 3 retry cycles until dead-lettered (max_attempts=3).
    for _ in range(3):
        async with _session(db_engine) as session:
            ev = await session.get(OutboxEvent, outbox_id)
            assert ev is not None
            ev.next_retry_at = datetime.now(UTC) - timedelta(seconds=1)
            await session.commit()
        async with _session(db_engine) as session:
            await process_outbox_batch(session, failing_503, batch_size=50, max_attempts=3)

    async with _session(db_engine) as session:
        ev = await session.get(OutboxEvent, outbox_id)
        assert ev is not None and ev.status == "FAILED"
        dlq = await session.scalar(
            select(DeadLetterEvent).where(DeadLetterEvent.raw_payload.contains(str(outbox_id)))
        )
        assert dlq is not None
        await session.execute(delete(DeadLetterEvent).where(DeadLetterEvent.id == dlq.id))
        await session.execute(delete(OutboxEvent).where(OutboxEvent.id == outbox_id))
        await session.commit()

    # Dashboard/API approval STILL succeeds despite Telegram 503 outage!
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            f"{API_BASE}/api/v1/approvals/{raw_token}/decide",
            json={"decision": "APPROVE", "username": "eng_anita", "incident_id": str(inc.id)},
        )
        assert resp.status_code == 200
        assert resp.json()["incident_state"] == IncidentState.MAINTENANCE_IN_PROGRESS.value


async def test_mocked_voice_note_attaches_evidence_and_tracks_quota(
    db_engine: AsyncEngine,
) -> None:
    def aai_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v2/upload":
            return httpx.Response(200, json={"upload_url": "https://api.assemblyai.com/v2/f/1"})
        if req.url.path == "/v2/transcript":
            return httpx.Response(
                200, json={"id": "tr_1", "text": "Confirmed knocking sound near DE bearing."}
            )
        return httpx.Response(404)

    settings = Settings(
        _env_file=None,
        VOICE_ENABLED=True,
        ASSEMBLYAI_API_KEY="mock-key",
        ASSEMBLYAI_MAX_DAILY_SEC=600,
    )
    adapter = AssemblyAIVoiceAdapter(settings, transport=httpx.MockTransport(aai_handler))
    tg = _mock_tg_client()
    try:
        async with _session(db_engine) as session:
            inc, _apv, _tok = await _create_test_incident_and_token(session, "CHILLER-01")
            before_row = await session.get(VoiceUsageDaily, datetime.now(UTC).date())
            before_sec = before_row.stt_seconds_used if before_row else 0

            out = await handle_voice_message(
                session,
                tg,
                adapter,
                {
                    "from": {"id": 900000003},
                    "voice": {"file_id": f"vf_{uuid4().hex[:8]}", "duration": 12},
                },
                incident_id=inc.id,
            )
            assert out["ok"] is True
            assert out["attached"] is True
            assert "knocking sound" in out["transcript"]

            after_row = await session.get(VoiceUsageDaily, datetime.now(UTC).date())
            assert after_row is not None
            assert after_row.stt_seconds_used == before_sec + 12

            ev = await session.scalar(
                select(IncidentEvidence).where(
                    IncidentEvidence.incident_id == inc.id,
                    IncidentEvidence.evidence_type == "VOICE_NOTE",
                )
            )
            assert ev is not None
    finally:
        await tg.aclose()

    # Reset seeded inventory back to baseline and verify audit hash chain end-to-end.
    async with _session(db_engine) as session:
        await session.execute(
            InventoryItem.__table__.update()
            .where(InventoryItem.sku == "BRG-SKF-6208-2RS")
            .values(qty_available=4, qty_reserved=0)
        )
        await session.commit()
        ok, err = await verify_audit_chain(session)
        assert ok is True, err


async def test_telegram_polling_callback_approves_and_answers_toast(
    db_engine: AsyncEngine,
) -> None:
    from apps.core.outbox.notifier import poll_telegram_updates

    anita_tg_id = await _eng_anita_tg_id(db_engine)
    async with _session(db_engine) as session:
        inc, _apv, raw_token = await _create_test_incident_and_token(session, "UPS-CRIT-01")

    cb_data = build_callback_data("A", raw_token)
    seen_methods: list[str] = []
    answer_payloads: list[dict] = []
    get_updates_payloads: list[dict] = []
    stop_event = asyncio.Event()
    delivered = False

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal delivered
        import json as _json

        method = req.url.path.rsplit("/", 1)[-1]
        seen_methods.append(method)
        body = _json.loads(req.content.decode("utf-8")) if req.content else {}
        if method == "getUpdates":
            get_updates_payloads.append(body)
            if not delivered:
                delivered = True
                return httpx.Response(
                    200,
                    json={
                        "ok": True,
                        "result": [
                            {
                                "update_id": 42,
                                "callback_query": {
                                    "id": "cq_poll_1",
                                    "from": {"id": anita_tg_id},
                                    "data": cb_data,
                                    "message": {"chat": {"id": anita_tg_id}, "message_id": 77},
                                },
                            }
                        ],
                    },
                )
            stop_event.set()
            return httpx.Response(200, json={"ok": True, "result": []})
        if method == "answerCallbackQuery":
            answer_payloads.append(body)
        return httpx.Response(200, json={"ok": True, "result": True})

    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    tg = TelegramClient("test-token-redacted", transport=httpx.MockTransport(handler))
    cfg = Settings(_env_file=None, TELEGRAM_ENABLED=True, TELEGRAM_MODE="POLLING")
    try:
        await poll_telegram_updates(factory, tg, cfg, stop_event)
    finally:
        await tg.aclose()

    assert "deleteWebhook" in seen_methods
    assert get_updates_payloads[0]["allowed_updates"] == ["message", "callback_query"]
    assert any("APPROVED -> WO-" in str(p.get("text", "")) for p in answer_payloads)
    assert "editMessageReplyMarkup" in seen_methods

    async with _session(db_engine) as session:
        refreshed = await session.get(Incident, inc.id)
        assert refreshed is not None
        assert refreshed.state == IncidentState.MAINTENANCE_IN_PROGRESS.value


async def test_dashboard_demo_token_available_after_outbox_sent(
    db_engine: AsyncEngine,
) -> None:
    from apps.core.api.incidents import _serialize_incident_detail
    from apps.core.policy.engine import redeem_approval_token
    from careops_schemas import ApprovalDecision

    async with _session(db_engine) as session:
        inc, apv, raw_token = await _create_test_incident_and_token(session, "PANEL-MDB-01")
        ob = await session.scalar(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "APPROVAL_REQUESTED",
                OutboxEvent.payload_jsonb["approval_id"].astext == str(apv.id),
            )
        )
        assert ob is not None
        ob.status = "SENT"
        await session.commit()

    async with _session(db_engine) as session:
        inc_row = await session.get(Incident, inc.id)
        assert inc_row is not None
        detail = await _serialize_incident_detail(session, inc_row, include_demo_token=True)
        assert detail["pending_approval"] is not None
        assert detail["pending_approval"]["demo_token"] == raw_token

        res = await redeem_approval_token(
            session,
            raw_token=detail["pending_approval"]["demo_token"],
            decision=ApprovalDecision.APPROVE,
            username="eng_anita",
            incident_id=inc.id,
        )
        assert res["incident_state"] == IncidentState.MAINTENANCE_IN_PROGRESS.value


async def test_telegram_wo_completion_callback_and_replay_protection(
    db_engine: AsyncEngine,
) -> None:
    from apps.core.policy.engine import redeem_approval_token
    from apps.core.telegram_bot.callbacks import build_wo_callback_data
    from careops_schemas import ApprovalDecision

    anita_tg_id = await _eng_anita_tg_id(db_engine)
    async with _session(db_engine) as session:
        inc, _apv, raw_token = await _create_test_incident_and_token(session, "UPS-CRIT-01")
        apv_res = await redeem_approval_token(
            session,
            raw_token=raw_token,
            decision=ApprovalDecision.APPROVE,
            username="eng_anita",
            incident_id=inc.id,
        )
        wo_code = apv_res["work_order_code"]
        ob = await session.scalar(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "WORK_ORDER_ASSIGNED",
                OutboxEvent.payload_jsonb["work_order_code"].astext == wo_code,
            )
        )
        assert ob is not None
        wo_nonce = ob.payload_jsonb["token"]

    cb_data = build_wo_callback_data(wo_nonce)
    assert len(cb_data.encode("utf-8")) <= 64

    answer_toasts: list[str] = []
    edited_markup = False

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal edited_markup
        import json as _json

        method = req.url.path.rsplit("/", 1)[-1]
        body = _json.loads(req.content.decode("utf-8")) if req.content else {}
        if method == "answerCallbackQuery":
            answer_toasts.append(str(body.get("text", "")))
        elif method == "editMessageReplyMarkup":
            edited_markup = True
        return httpx.Response(200, json={"ok": True, "result": True})

    tg = TelegramClient("test-token-redacted", transport=httpx.MockTransport(handler))
    try:
        # 1. Unauthorized Telegram user rejected (403) + audited
        async with _session(db_engine) as s:
            unauth = await handle_callback_query(
                s,
                tg,
                {
                    "id": "cq_wo_unauth",
                    "from": {"id": 999777666},
                    "data": cb_data,
                    "message": {"chat": {"id": 999777666}, "message_id": 50},
                },
            )
            assert unauth["ok"] is False and unauth["status_code"] == 403

        # 2. Authorized user completes Work Order -> VERIFYING_RECOVERY + toast + button disabled
        async with _session(db_engine) as s:
            ok = await handle_callback_query(
                s,
                tg,
                {
                    "id": "cq_wo_ok",
                    "from": {"id": anita_tg_id},
                    "data": cb_data,
                    "message": {"chat": {"id": anita_tg_id}, "message_id": 51},
                },
            )
            assert ok["ok"] is True
            assert ok["incident_state"] == IncidentState.VERIFYING_RECOVERY.value
            assert edited_markup is True
            assert any(f"{wo_code} completed" in t for t in answer_toasts)

        # 3. Replay of the same wo:C token is rejected (409)
        async with _session(db_engine) as s:
            replay = await handle_callback_query(
                s,
                tg,
                {
                    "id": "cq_wo_replay",
                    "from": {"id": anita_tg_id},
                    "data": cb_data,
                    "message": {"chat": {"id": anita_tg_id}, "message_id": 51},
                },
            )
            assert replay["ok"] is False and replay["status_code"] == 409
    finally:
        await tg.aclose()


async def test_dashboard_wo_completion_invalidates_telegram_token(
    db_engine: AsyncEngine,
) -> None:
    from apps.core.incidents.maintenance import complete_work_order_service
    from apps.core.policy.engine import redeem_approval_token
    from apps.core.telegram_bot.callbacks import build_wo_callback_data
    from careops_schemas import ApprovalDecision

    anita_tg_id = await _eng_anita_tg_id(db_engine)
    async with _session(db_engine) as session:
        inc, _apv, raw_token = await _create_test_incident_and_token(session, "PANEL-MDB-01")
        apv_res = await redeem_approval_token(
            session,
            raw_token=raw_token,
            decision=ApprovalDecision.APPROVE,
            username="eng_anita",
            incident_id=inc.id,
        )
        wo_code = apv_res["work_order_code"]
        ob = await session.scalar(
            select(OutboxEvent).where(
                OutboxEvent.event_type == "WORK_ORDER_ASSIGNED",
                OutboxEvent.payload_jsonb["work_order_code"].astext == wo_code,
            )
        )
        assert ob is not None
        wo_nonce = ob.payload_jsonb["token"]

        await complete_work_order_service(
            session,
            work_order_code=wo_code,
            human_signoff_by="eng_anita",
            settings=Settings(_env_file=None),
            decided_via="DASHBOARD",
        )

    tg = _mock_tg_client()
    try:
        async with _session(db_engine) as session:
            stale = await handle_callback_query(
                session,
                tg,
                {
                    "id": "cq_wo_stale",
                    "from": {"id": anita_tg_id},
                    "data": build_wo_callback_data(wo_nonce),
                    "message": {"chat": {"id": anita_tg_id}, "message_id": 60},
                },
            )
            assert stale["ok"] is False and stale["status_code"] == 409
    finally:
        await tg.aclose()

