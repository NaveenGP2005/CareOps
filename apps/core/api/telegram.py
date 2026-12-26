"""Telegram Webhook endpoint verifying `X-Telegram-Bot-Api-Secret-Token`."""

import hmac
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, status

from apps.core.config import get_settings
from apps.core.db.session import get_rw_session
from apps.core.telegram_bot.client import TelegramClient
from apps.core.telegram_bot.handlers import handle_callback_query, handle_voice_message
from apps.core.voice.adapter import AssemblyAIVoiceAdapter

router = APIRouter(prefix="/api/v1/telegram", tags=["telegram"])


@router.post("/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict[str, Any]:
    settings = get_settings()
    configured_secret = (
        settings.TELEGRAM_WEBHOOK_SECRET.get_secret_value()
        if settings.TELEGRAM_WEBHOOK_SECRET is not None
        else ""
    )
    if not configured_secret or not x_telegram_bot_api_secret_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing or unconfigured Telegram webhook secret token.",
        )
    if not hmac.compare_digest(x_telegram_bot_api_secret_token, configured_secret):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Telegram webhook secret token.",
        )

    if not settings.TELEGRAM_ENABLED or settings.TELEGRAM_BOT_TOKEN is None:
        return {"ok": True, "status": "telegram_disabled"}

    payload = await request.json()
    tg_client = TelegramClient(settings.TELEGRAM_BOT_TOKEN.get_secret_value())
    try:
        async with get_rw_session() as session:
            if "callback_query" in payload:
                return await handle_callback_query(
                    session, tg_client, payload["callback_query"]
                )
            if "message" in payload and "voice" in payload["message"]:
                voice_adapter = AssemblyAIVoiceAdapter(settings)
                return await handle_voice_message(
                    session, tg_client, voice_adapter, payload["message"]
                )
        return {"ok": True, "status": "ignored"}
    finally:
        await tg_client.aclose()

