"""Lightweight async Telegram Bot API client (never logs bot tokens)."""

from typing import Any

import httpx

from apps.core.telegram_bot.callbacks import build_callback_data, build_wo_callback_data


class TelegramClient:
    """Thin `httpx.AsyncClient` wrapper over the Telegram Bot API with token redaction."""

    def __init__(
        self,
        bot_token: str,
        *,
        base_url: str = "https://api.telegram.org",
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_sec: float = 10.0,
    ) -> None:
        if not bot_token:
            raise ValueError("bot_token must not be empty")
        self._bot_token = bot_token
        self._api_root = f"{base_url.rstrip('/')}/bot{bot_token}"
        self._file_root = f"{base_url.rstrip('/')}/file/bot{bot_token}"
        self._http = httpx.AsyncClient(transport=transport, timeout=timeout_sec)

    def __repr__(self) -> str:
        return "TelegramClient(bot_token='[REDACTED]')"

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _post(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        resp = await self._http.post(f"{self._api_root}/{method}", json=payload)
        if resp.status_code >= 400:
            # Never leak bot token URL in exception strings or dead_letter_events.
            desc = ""
            try:
                desc = str(resp.json().get("description", ""))
            except Exception:
                desc = resp.reason_phrase
            raise RuntimeError(
                f"Telegram API {method} failed (HTTP {resp.status_code}): {desc}"
            )
        return resp.json()

    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if reply_markup is not None:
            body["reply_markup"] = reply_markup
        return await self._post("sendMessage", body)

    async def answer_callback_query(
        self, callback_query_id: str, *, text: str | None = None, show_alert: bool = False
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"callback_query_id": callback_query_id, "show_alert": show_alert}
        if text is not None:
            body["text"] = text[:200]
        return await self._post("answerCallbackQuery", body)

    async def edit_message_reply_markup(
        self,
        chat_id: int,
        message_id: int,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "reply_markup": reply_markup if reply_markup is not None else {"inline_keyboard": []},
        }
        return await self._post("editMessageReplyMarkup", body)

    async def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout: int = 20,
        allowed_updates: list[str] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"timeout": timeout}
        if offset is not None:
            body["offset"] = offset
        if allowed_updates is not None:
            body["allowed_updates"] = allowed_updates
        return await self._post("getUpdates", body)

    async def delete_webhook(self, *, drop_pending_updates: bool = False) -> dict[str, Any]:
        return await self._post(
            "deleteWebhook", {"drop_pending_updates": drop_pending_updates}
        )

    async def get_file(self, file_id: str) -> dict[str, Any]:
        return await self._post("getFile", {"file_id": file_id})

    async def download_file(self, file_path: str) -> bytes:
        resp = await self._http.get(f"{self._file_root}/{file_path.lstrip('/')}")
        resp.raise_for_status()
        return resp.content

    async def send_voice(self, chat_id: int, audio_bytes: bytes, *, caption: str = "") -> dict:
        resp = await self._http.post(
            f"{self._api_root}/sendVoice",
            data={"chat_id": str(chat_id), "caption": caption[:1024]},
            files={"voice": ("summary.ogg", audio_bytes, "audio/ogg")},
        )
        resp.raise_for_status()
        return resp.json()


def format_incident_card(
    *,
    incident_number: str,
    asset_code: str,
    severity: str,
    metric_summary: str,
    triage_summary: str,
    spare_part_stock: str,
    approval_nonce: str,
) -> tuple[str, dict[str, Any]]:
    """Build concise incident notification card and <=64-byte opaque inline keyboard."""
    text = (
        f"[{severity}] {incident_number} — {asset_code}\n"
        f"Metrics: {metric_summary}\n"
        f"Triage: {triage_summary}\n"
        f"Spare Stock: {spare_part_stock}\n"
        "Data Origin: SYNTHETIC_TWIN"
    )
    keyboard = {
        "inline_keyboard": [
            [
                {
                    "text": "Approve Work Order",
                    "callback_data": build_callback_data("A", approval_nonce),
                },
                {
                    "text": "Re-Inspect",
                    "callback_data": build_callback_data("R", approval_nonce),
                },
            ],
            [
                {
                    "text": "False Positive",
                    "callback_data": build_callback_data("I", approval_nonce),
                },
                {
                    "text": "Escalate",
                    "callback_data": build_callback_data("E", approval_nonce),
                },
            ],
        ]
    }
    return text, keyboard


def format_work_order_card(
    *,
    work_order_code: str,
    incident_number: str,
    asset_code: str,
    action_type: str,
    remediation_steps: list[str],
    reserved_skus: list[str],
    completion_nonce: str,
) -> tuple[str, dict[str, Any]]:
    """Build concise Work Order card with opaque `wo:C:<nonce>` Mark Repair Complete button."""
    steps_text = (
        "\n".join(f"• {s}" for s in remediation_steps[:5])
        if remediation_steps
        else "• Follow standard plant-room LOTO procedure."
    )
    parts_text = ", ".join(reserved_skus) if reserved_skus else "None"
    text = (
        f"[WORK ORDER] {work_order_code} ({incident_number})\n"
        f"Asset: {asset_code}\n"
        f"Action: {action_type}\n"
        f"Reserved Parts: {parts_text}\n"
        f"Steps:\n{steps_text}\n"
        "Data Origin: SYNTHETIC_TWIN"
    )
    keyboard = {
        "inline_keyboard": [
            [
                {
                    "text": "Mark Repair Complete",
                    "callback_data": build_wo_callback_data(completion_nonce),
                }
            ]
        ]
    }
    return text, keyboard

