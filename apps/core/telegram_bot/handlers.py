"""Shared Telegram callback, voice-note, and outbox dispatch handlers."""

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apps.core.config import Settings, get_settings
from apps.core.db.audit import append_audit_event
from apps.core.db.models import (
    TERMINAL_INCIDENT_STATES_SQL,
    Asset,
    Incident,
    IncidentEvidence,
    InventoryItem,
    MaintenanceAssignmentRow,
    OutboxEvent,
    User,
    Zone,
)
from apps.core.incidents.errors import ApprovalError
from apps.core.incidents.maintenance import complete_work_order_service
from apps.core.policy.engine import hash_token, redeem_approval_token
from apps.core.telegram_bot.callbacks import ACTION_TO_DECISION, parse_any_callback_data
from apps.core.telegram_bot.client import (
    TelegramClient,
    format_incident_card,
    format_work_order_card,
)
from apps.core.voice.adapter import AssemblyAIVoiceAdapter
from careops_schemas import ApprovalDecision, DataOrigin

logger = logging.getLogger("careops.telegram.handlers")
_TERMINAL = tuple(s.strip(" '") for s in TERMINAL_INCIDENT_STATES_SQL.split(","))


async def _send_to_recipients(
    tg_client: TelegramClient,
    recipients: list[int | None],
    text: str,
    *,
    reply_markup: dict[str, Any] | None = None,
) -> None:
    """Deliver to each recipient independently so one invalid chat_id never blocks others."""
    targets = [int(cid) for cid in recipients if cid is not None]
    if not targets:
        return
    delivered = 0
    errors: list[str] = []
    for chat_id in targets:
        try:
            await tg_client.send_message(chat_id, text, reply_markup=reply_markup)
            delivered += 1
        except Exception as exc:
            logger.warning("Telegram delivery failed for chat_id=%s: %s", chat_id, exc)
            errors.append(f"chat_id={chat_id}: {exc}")
    if delivered == 0 and errors:
        raise RuntimeError("; ".join(errors))


def _truncate_words(text: str, max_chars: int = 320) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= max_chars:
        return cleaned
    cut = cleaned[: max_chars - 3].rsplit(" ", 1)[0].rstrip(" ,.;:-")
    return f"{cut}..." if cut else cleaned[: max_chars - 3] + "..."


async def _safe_answer_cb(
    tg_client: TelegramClient,
    cq_id: str,
    *,
    text: str,
    show_alert: bool = False,
) -> None:
    try:
        await tg_client.answer_callback_query(cq_id, text=text[:200], show_alert=show_alert)
    except Exception as exc:
        logger.warning("Failed to answer Telegram callback %s: %s", cq_id, exc)


async def handle_callback_query(
    session: AsyncSession,
    tg_client: TelegramClient,
    callback_query: dict[str, Any],
    *,
    expected_incident_id: UUID | None = None,
) -> dict[str, Any]:
    """Handle Telegram inline button tap using the exact atomic approval redemption service."""
    cq_id = str(callback_query.get("id", ""))
    from_user = callback_query.get("from") or {}
    tg_user_id = from_user.get("id")
    raw_data = callback_query.get("data", "")
    message = callback_query.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    message_id = message.get("message_id")

    try:
        prefix, action_code, nonce = parse_any_callback_data(raw_data)
    except ValueError as exc:
        await append_audit_event(
            session,
            actor_type="USER",
            actor_id=f"tg:{tg_user_id}",
            entity_type="telegram_callback",
            entity_id="invalid",
            action="TELEGRAM_INVALID_CALLBACK",
            details_jsonb={"error": str(exc)},
        )
        await session.commit()
        await _safe_answer_cb(tg_client, cq_id, text=f"Invalid button: {exc}", show_alert=True)
        return {"ok": False, "status_code": 400, "detail": str(exc)}

    if tg_user_id is None:
        await _safe_answer_cb(
            tg_client, cq_id, text="Missing Telegram user ID.", show_alert=True
        )
        return {"ok": False, "status_code": 403, "detail": "Missing Telegram user ID."}

    # Check allowlist before invoking redemption.
    user = await session.scalar(select(User).where(User.telegram_user_id == int(tg_user_id)))
    if user is None or not user.is_active:
        await append_audit_event(
            session,
            actor_type="USER",
            actor_id=f"tg:{tg_user_id}",
            entity_type="approval" if prefix == "apv" else "maintenance_assignment",
            entity_id="unauthorized",
            action="TELEGRAM_UNAUTHORIZED_CALLBACK",
            details_jsonb={"prefix": prefix, "action_code": action_code},
        )
        await session.commit()
        await _safe_answer_cb(
            tg_client, cq_id, text="Unauthorized Telegram account.", show_alert=True
        )
        return {"ok": False, "status_code": 403, "detail": "Unauthorized Telegram user."}

    if prefix == "wo":
        if user.role not in ("TECHNICIAN", "DUTY_ENGINEER", "ADMIN"):
            await append_audit_event(
                session,
                actor_type="USER",
                actor_id=user.username,
                entity_type="maintenance_assignment",
                entity_id="unknown",
                action="WORK_ORDER_COMPLETION_RBAC_DENIED",
                details_jsonb={"user_role": user.role},
            )
            await session.commit()
            await _safe_answer_cb(
                tg_client, cq_id, text=f"Role {user.role} cannot complete WOs.", show_alert=True
            )
            return {"ok": False, "status_code": 403, "detail": "RBAC denied."}

        tok_hash = hash_token(nonce)
        wo = await session.scalar(
            select(MaintenanceAssignmentRow).where(
                MaintenanceAssignmentRow.completion_token_hash == tok_hash
            )
        )
        if wo is None:
            await append_audit_event(
                session,
                actor_type="USER",
                actor_id=user.username,
                entity_type="maintenance_assignment",
                entity_id="unknown",
                action="WORK_ORDER_TOKEN_REPLAY_OR_INVALID",
                details_jsonb={"decided_via": "TELEGRAM"},
            )
            await session.commit()
            await _safe_answer_cb(
                tg_client,
                cq_id,
                text="Work order already completed or token invalid.",
                show_alert=True,
            )
            return {
                "ok": False,
                "status_code": 409,
                "detail": "Work order already completed or token invalid.",
            }

        try:
            wo_res = await complete_work_order_service(
                session,
                work_order_code=wo.work_order_code,
                human_signoff_by=user.username,
                settings=get_settings(),
                notes="Completed via Telegram inline button.",
                decided_via="TELEGRAM",
                completion_token_hash=tok_hash,
            )
        except ApprovalError as exc:
            await _safe_answer_cb(
                tg_client, cq_id, text=f"Denied: {exc.detail}", show_alert=True
            )
            return {"ok": False, "status_code": exc.status_code, "detail": exc.detail}

        toast = f"{wo.work_order_code} completed -> Verifying 60s recovery"
        await _safe_answer_cb(tg_client, cq_id, text=toast)
        if chat_id is not None and message_id is not None:
            try:
                await tg_client.edit_message_reply_markup(int(chat_id), int(message_id))
            except Exception as exc:
                logger.warning("Failed to disable Telegram WO button: %s", exc)
        return {"ok": True, "status_code": 200, **wo_res}

    decision = ACTION_TO_DECISION[action_code]
    if decision == ApprovalDecision.INFO:
        await append_audit_event(
            session,
            actor_type="USER",
            actor_id=user.username,
            entity_type="telegram_callback",
            entity_id=user.username,
            action="TELEGRAM_FALSE_POSITIVE_FLAGGED",
            details_jsonb={"decided_via": "TELEGRAM"},
        )
        await session.commit()
        await _safe_answer_cb(tg_client, cq_id, text="Flagged as False Positive.")
        if chat_id is not None and message_id is not None:
            try:
                await tg_client.edit_message_reply_markup(int(chat_id), int(message_id))
            except Exception as exc:
                logger.warning("Failed to disable Telegram buttons: %s", exc)
        return {"ok": True, "status_code": 200, "decision": decision.value}

    try:
        result = await redeem_approval_token(
            session,
            raw_token=nonce,
            decision=decision,
            telegram_user_id=int(tg_user_id),
            incident_id=expected_incident_id,
            decided_via="TELEGRAM",
        )
    except ApprovalError as exc:
        await _safe_answer_cb(tg_client, cq_id, text=f"Denied: {exc.detail}", show_alert=True)
        return {"ok": False, "status_code": exc.status_code, "detail": exc.detail}
    except Exception as exc:
        logger.warning("Unexpected error handling Telegram callback: %s", exc)
        await _safe_answer_cb(
            tg_client, cq_id, text="Internal error processing decision.", show_alert=True
        )
        return {"ok": False, "status_code": 500, "detail": str(exc)}

    wo = result.get("work_order_code")
    toast = (
        f"{result['approval_status']} -> {wo}"
        if wo
        else f"{result['approval_status']} ({result.get('incident_state', '')})"
    )
    await _safe_answer_cb(tg_client, cq_id, text=toast)
    if chat_id is not None and message_id is not None:
        try:
            await tg_client.edit_message_reply_markup(int(chat_id), int(message_id))
        except Exception as exc:
            logger.warning("Failed to disable Telegram buttons: %s", exc)
    return {"ok": True, "status_code": 200, **result}


async def handle_voice_message(
    session: AsyncSession,
    tg_client: TelegramClient,
    voice_adapter: AssemblyAIVoiceAdapter,
    message: dict[str, Any],
    *,
    incident_id: UUID | None = None,
) -> dict[str, Any]:
    """Download Telegram `.ogg` voice note, transcribe via AssemblyAI, attach VOICE_NOTE."""
    voice = message.get("voice") or {}
    file_id = voice.get("file_id")
    duration_sec = int(voice.get("duration") or 1)
    from_user = message.get("from") or {}
    tg_user_id = from_user.get("id")

    if not file_id:
        return {"ok": False, "detail": "No voice file_id present."}

    file_meta = await tg_client.get_file(str(file_id))
    file_path = (file_meta.get("result") or {}).get("file_path")
    if not file_path:
        return {"ok": False, "detail": "Telegram getFile returned no file_path."}

    audio_bytes = await tg_client.download_file(str(file_path))
    transcript = await voice_adapter.transcribe_ogg(
        session, audio_bytes, duration_sec=duration_sec
    )

    target_incident_id = incident_id
    if target_incident_id is None:
        open_inc = await session.scalar(
            select(Incident)
            .where(Incident.state.not_in(_TERMINAL))
            .order_by(Incident.opened_at.desc())
            .limit(1)
        )
        if open_inc is not None:
            target_incident_id = open_inc.id

    if target_incident_id is None:
        await session.commit()
        return {"ok": True, "attached": False, "transcript": transcript}

    ev = IncidentEvidence(
        id=uuid4(),
        incident_id=target_incident_id,
        evidence_type="VOICE_NOTE",
        data_origin=DataOrigin.SYNTHETIC_TWIN.value,
        source_ref_id=str(file_id),
        payload_jsonb={
            "transcript": transcript,
            "duration_sec": duration_sec,
            "telegram_user_id": tg_user_id,
        },
        captured_at=datetime.now(UTC),
    )
    session.add(ev)
    await session.flush()
    await append_audit_event(
        session,
        actor_type="USER",
        actor_id=f"tg:{tg_user_id}",
        entity_type="incident_evidence",
        entity_id=str(ev.id),
        action="VOICE_NOTE_ATTACHED",
        details_jsonb={
            "incident_id": str(target_incident_id),
            "duration_sec": duration_sec,
        },
    )
    await session.commit()
    return {
        "ok": True,
        "attached": True,
        "evidence_id": str(ev.id),
        "incident_id": str(target_incident_id),
        "transcript": transcript,
    }


async def dispatch_outbox_to_telegram(
    session_factory: async_sessionmaker[AsyncSession],
    tg_client: TelegramClient,
    event: OutboxEvent,
    settings: Settings,
) -> None:
    """Deliver one outbox event to active Telegram-linked users."""
    async with session_factory() as session:
        if event.event_type == "APPROVAL_REQUESTED":
            inc_id_str = event.payload_jsonb.get("incident_id")
            token = event.payload_jsonb.get("token", "")
            req_role = event.payload_jsonb.get("required_role", "DUTY_ENGINEER")
            inc = await session.get(Incident, UUID(inc_id_str)) if inc_id_str else None
            if inc is None:
                return
            asset = await session.get(Asset, inc.asset_id)
            zone = await session.get(Zone, asset.zone_id) if asset else None
            inv = None
            if zone is not None:
                inv = await session.scalar(
                    select(InventoryItem).where(
                        InventoryItem.hospital_id == zone.hospital_id,
                        InventoryItem.sku == "BRG-SKF-6208-2RS",
                    )
                )
            stock = (
                f"{inv.sku}: {inv.qty_available} avail / {inv.qty_reserved} resv"
                if inv is not None
                else "N/A"
            )
            summary = (inc.ai_summary_jsonb or {}).get("briefing_summary", "Review required.")
            card_text, keyboard = format_incident_card(
                incident_number=inc.incident_number,
                asset_code=asset.asset_code if asset else "UNKNOWN",
                severity=inc.severity,
                metric_summary=f"state={inc.state}",
                triage_summary=_truncate_words(str(summary), 320),
                spare_part_stock=stock,
                approval_nonce=token,
            )
            recipients = (
                await session.scalars(
                    select(User.telegram_user_id).where(
                        User.telegram_user_id.is_not(None),
                        User.is_active.is_(True),
                        User.role.in_(("ADMIN", req_role)),
                    )
                )
            ).all()
            await _send_to_recipients(
                tg_client, list(recipients), card_text, reply_markup=keyboard
            )
        elif event.event_type == "WORK_ORDER_ASSIGNED":
            p = event.payload_jsonb
            token = str(p.get("token", ""))
            if not token:
                return
            card_text, keyboard = format_work_order_card(
                work_order_code=str(p.get("work_order_code", "WO-UNKNOWN")),
                incident_number=str(p.get("incident_number", "")),
                asset_code=str(p.get("asset_code", "UNKNOWN")),
                action_type=str(p.get("action_type", "")),
                remediation_steps=list(p.get("remediation_steps") or []),
                reserved_skus=list(p.get("reserved_skus") or []),
                completion_nonce=token,
            )
            recipients = (
                await session.scalars(
                    select(User.telegram_user_id).where(
                        User.telegram_user_id.is_not(None),
                        User.is_active.is_(True),
                        User.role.in_(("ADMIN", "DUTY_ENGINEER", "TECHNICIAN")),
                    )
                )
            ).all()
            await _send_to_recipients(
                tg_client, list(recipients), card_text, reply_markup=keyboard
            )
        elif event.event_type in ("APPROVAL_ESCALATED", "INCIDENT_CLOSED_POSTMORTEM"):
            msg = (
                f"[{event.event_type}] {event.payload_jsonb.get('incident_number', '')} "
                f"({event.payload_jsonb.get('severity', '')})"
            )
            roles = ("ADMIN",) if event.event_type == "APPROVAL_ESCALATED" else (
                "ADMIN",
                "DUTY_ENGINEER",
            )
            recipients = (
                await session.scalars(
                    select(User.telegram_user_id).where(
                        User.telegram_user_id.is_not(None),
                        User.is_active.is_(True),
                        User.role.in_(roles),
                    )
                )
            ).all()
            await _send_to_recipients(tg_client, list(recipients), msg)

