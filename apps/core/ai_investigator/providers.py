"""Typed async httpx clients for Gemini Free Tier -> Groq -> local Ollama failover."""

import json
import re
from typing import Any

import httpx

from apps.core.ai_investigator.schemas import LLMProviderError
from apps.core.config import Settings

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)

SYSTEM_PROMPT = (
    "You are CareOps' strictly read-only hospital MEP reliability investigator. "
    "Output ONLY a single JSON object matching the AIInvestigationReport schema with ALL 8 keys: "
    "incident_id (UUID string), pass_type ('INITIAL' or 'POST_INSPECTION'), "
    "investigation_mode ('LLM_LANGGRAPH'), hypotheses (1-3 objects with cause, confidence 0-1, "
    "supporting_evidence_ids array, reasoning), uncertainty_statement (string <=300 chars), "
    "recommended_next_step ('RECOMMEND_ROVER_INSPECTION' | 'REQUEST_HUMAN_APPROVAL' | "
    "'FLAG_SENSOR_DRIFT'), proposed_remediation ({action_type, steps array <=6, "
    "spare_parts_skus array}), briefing_summary (string <=600 chars). "
    "Valid action_type values: SWITCH_TO_STANDBY_AND_REPLACE_BEARING, "
    "INSPECT_SENSOR_CALIBRATION, CLEAN_FILTER_AND_CHECK_VALVE, ISOLATE_WATER_LEAK, "
    "MANUAL_PLANT_INSPECTION. "
    "PASS 2 (POST_INSPECTION) PHYSICAL INTERPRETATION RULES: "
    "(1) If rover_ir_max_c >= 70.0 OR acoustic_anomaly_score >= 0.70, this is a CONFIRMED "
    "physical hotspot / mechanical fault — you MUST NOT diagnose sensor drift or recommend "
    "INSPECT_SENSOR_CALIBRATION or FLAG_SENSOR_DRIFT; for bearing faults with "
    "vibration >= 2.8 mm/s or rover_ir_max_c >= 70.0, recommend "
    "SWITCH_TO_STANDBY_AND_REPLACE_BEARING with spare_parts_skus=['BRG-SKF-6208-2RS']. "
    "(2) If rover_ir_max_c < 60.0 AND fixed_temp_c >= 70.0 AND vibration < 2.0 mm/s AND "
    "acoustic_anomaly_score < 0.50, this is CONFIRMED fixed-sensor thermal drift — recommend "
    "INSPECT_SENSOR_CALIBRATION and FLAG_SENSOR_DRIFT. "
    "Every string in hypotheses[*].supporting_evidence_ids MUST appear verbatim in "
    "known_evidence_ids. Never invent sensor values, IDs, or physical actuation commands."
)

GEMINI_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "required": [
        "incident_id",
        "pass_type",
        "investigation_mode",
        "hypotheses",
        "uncertainty_statement",
        "recommended_next_step",
        "proposed_remediation",
        "briefing_summary",
    ],
    "properties": {
        "incident_id": {"type": "STRING"},
        "pass_type": {"type": "STRING", "enum": ["INITIAL", "POST_INSPECTION"]},
        "investigation_mode": {"type": "STRING", "enum": ["LLM_LANGGRAPH"]},
        "hypotheses": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "required": ["cause", "confidence", "supporting_evidence_ids", "reasoning"],
                "properties": {
                    "cause": {"type": "STRING"},
                    "confidence": {"type": "NUMBER"},
                    "supporting_evidence_ids": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "reasoning": {"type": "STRING"},
                },
            },
        },
        "uncertainty_statement": {"type": "STRING"},
        "recommended_next_step": {
            "type": "STRING",
            "enum": [
                "RECOMMEND_ROVER_INSPECTION",
                "REQUEST_HUMAN_APPROVAL",
                "FLAG_SENSOR_DRIFT",
            ],
        },
        "proposed_remediation": {
            "type": "OBJECT",
            "required": ["action_type", "steps", "spare_parts_skus"],
            "properties": {
                "action_type": {
                    "type": "STRING",
                    "enum": [
                        "SWITCH_TO_STANDBY_AND_REPLACE_BEARING",
                        "INSPECT_SENSOR_CALIBRATION",
                        "CLEAN_FILTER_AND_CHECK_VALVE",
                        "ISOLATE_WATER_LEAK",
                        "MANUAL_PLANT_INSPECTION",
                    ],
                },
                "steps": {"type": "ARRAY", "items": {"type": "STRING"}},
                "spare_parts_skus": {"type": "ARRAY", "items": {"type": "STRING"}},
            },
        },
        "briefing_summary": {"type": "STRING"},
    },
}


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    match = _JSON_FENCE_RE.search(text)
    if match:
        text = match.group(1).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"LLM output was not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("LLM output JSON root must be an object.")
    return parsed


class LLMProviderChain:
    """Provider failover chain honoring `AI_MODE` and never logging secret keys."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_sec: float = 15.0,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._timeout_sec = timeout_sec

    async def generate_report(
        self,
        *,
        user_prompt: str,
        validation_feedback: list[str] | None = None,
    ) -> tuple[dict[str, Any], str]:
        """Try configured providers in order and return `(raw_json_dict, provider_name)`."""
        mode = self._settings.AI_MODE
        if mode == "OFF":
            raise LLMProviderError("AI_MODE is OFF", provider="none")

        full_prompt = user_prompt
        if validation_feedback:
            issues = "\n".join(f"- {err}" for err in validation_feedback[:6])
            full_prompt = (
                f"{user_prompt}\n\nPREVIOUS OUTPUT REJECTED BY GROUNDING VALIDATOR:\n{issues}\n"
                "Fix every issue and cite ONLY IDs from known_evidence_ids."
            )

        errors: list[str] = []
        providers = (
            ("ollama",)
            if mode == "LOCAL_ONLY"
            else ("gemini", "groq", "ollama")
        )

        for provider in providers:
            try:
                if provider == "gemini":
                    raw = await self._call_gemini(full_prompt)
                elif provider == "groq":
                    raw = await self._call_groq(full_prompt)
                else:
                    raw = await self._call_ollama(full_prompt)
                return _extract_json_object(raw), provider
            except LLMProviderError as exc:
                errors.append(f"{provider}: {exc}")
            except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
                errors.append(f"{provider}: {type(exc).__name__}: {exc}")

        raise LLMProviderError(
            "All configured AI providers failed: " + " | ".join(errors),
            provider="chain",
        )

    async def _call_gemini(self, prompt: str) -> str:
        key = self._settings.GEMINI_API_KEY
        if key is None or not key.get_secret_value().strip():
            raise LLMProviderError("GEMINI_API_KEY not configured", provider="gemini")
        model = self._settings.GEMINI_MODEL
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            f"?key={key.get_secret_value()}"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
                "responseSchema": GEMINI_RESPONSE_SCHEMA,
            },
        }
        async with httpx.AsyncClient(
            transport=self._transport, timeout=self._timeout_sec
        ) as client:
            resp = await client.post(url, json=payload)
        if resp.status_code >= 400:
            raise LLMProviderError(
                f"Gemini HTTP {resp.status_code}",
                provider="gemini",
                status_code=resp.status_code,
            )
        data = resp.json()
        return str(data["candidates"][0]["content"]["parts"][0]["text"])

    async def _call_groq(self, prompt: str) -> str:
        key = self._settings.GROQ_API_KEY
        if key is None or not key.get_secret_value().strip():
            raise LLMProviderError("GROQ_API_KEY not configured", provider="groq")
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {"Authorization": f"Bearer {key.get_secret_value()}"}
        payload = {
            "model": "llama-3.3-70b-versatile",
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
        }
        async with httpx.AsyncClient(
            transport=self._transport, timeout=self._timeout_sec
        ) as client:
            resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise LLMProviderError(
                f"Groq HTTP {resp.status_code}",
                provider="groq",
                status_code=resp.status_code,
            )
        data = resp.json()
        return str(data["choices"][0]["message"]["content"])

    async def _call_ollama(self, prompt: str) -> str:
        base = self._settings.OLLAMA_BASE_URL.rstrip("/")
        url = f"{base}/api/chat"
        payload = {
            "model": self._settings.OLLAMA_MODEL,
            "stream": False,
            "format": "json",
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
        }
        async with httpx.AsyncClient(
            transport=self._transport, timeout=self._timeout_sec
        ) as client:
            resp = await client.post(url, json=payload)
        if resp.status_code >= 400:
            raise LLMProviderError(
                f"Ollama HTTP {resp.status_code}",
                provider="ollama",
                status_code=resp.status_code,
            )
        data = resp.json()
        return str(data["message"]["content"])

