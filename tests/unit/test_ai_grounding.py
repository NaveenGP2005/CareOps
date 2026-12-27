"""Unit tests for the 4-node LangGraph AI Investigator, grounding validator & SOP retriever."""

import json
from uuid import uuid4

import httpx
import pytest

from apps.core.ai_investigator.context_assembler import MAX_PROMPT_TOKENS, estimate_tokens
from apps.core.ai_investigator.fallback import build_rule_tree_report
from apps.core.ai_investigator.graph import run_investigation
from apps.core.ai_investigator.providers import LLMProviderChain
from apps.core.ai_investigator.retriever import retrieve_sop_chunks
from apps.core.ai_investigator.schemas import ContextBundle, LLMProviderError, TelemetryStat
from apps.core.ai_investigator.sufficiency_gate import apply_evidence_sufficiency_gate
from apps.core.ai_investigator.validator import validate_grounding
from apps.core.config import Settings
from careops_schemas import (
    InvestigationMode,
    InvestigationPassType,
    RecommendedNextStep,
    RemediationActionType,
)


def _sample_context(
    *,
    pass_type: InvestigationPassType = InvestigationPassType.INITIAL,
    vib: float = 1.18,
    btemp: float = 86.2,
    curr: float = 50.4,
    inspection: dict | None = None,
) -> ContextBundle:
    sops = retrieve_sop_chunks("CHW-PUMP-01 bearing thermal drift ISO 20816-3", top_k=3)
    ev_id = "ev-0001-alert"
    known = {
        ev_id,
        "SENS-CHW01-VIB-DE",
        "SENS-CHW01-BRG-TEMP",
        "SENS-CHW01-CURR",
        "WO-HIST-2026-0003",
        "BRG-SKF-6208-2RS",
        *(c.sop_chunk_id for c in sops),
    }
    if inspection is not None:
        known.add(str(inspection["id"]))
    return ContextBundle(
        incident_id=uuid4(),
        incident_number="INC-2026-TEST01",
        pass_type=pass_type,
        severity="SEV-2",
        state="AWAITING_APPROVAL",
        asset_code="CHW-PUMP-01",
        zone_code="ROOM_MECH_A",
        brick_class="brick:Chilled_Water_Pump",
        iso_group="ISO_20816_3_GROUP_2_RIGID",
        nabh_tag="FMS.7.b",
        standby_asset_code="CHW-PUMP-02",
        db_role="careops_ai_ro",
        telemetry_stats=[
            TelemetryStat(
                sensor_code="SENS-CHW01-VIB-DE",
                metric="vibration_rms_mms",
                unit="mm/s",
                count=20,
                latest=vib,
                min_val=max(0.8, vib - 0.1),
                max_val=vib + 0.1,
                mean_val=vib,
                baseline_mean=1.15,
                warn_threshold=2.8,
                crit_threshold=4.5,
                operating_state="RUNNING_STEADY",
                quality_flag="GOOD",
            ),
            TelemetryStat(
                sensor_code="SENS-CHW01-BRG-TEMP",
                metric="bearing_temp_c",
                unit="degC",
                count=20,
                latest=btemp,
                min_val=btemp - 1.0,
                max_val=btemp + 1.0,
                mean_val=btemp,
                baseline_mean=51.0,
                warn_threshold=70.0,
                crit_threshold=85.0,
                operating_state="RUNNING_STEADY",
                quality_flag="GOOD",
            ),
            TelemetryStat(
                sensor_code="SENS-CHW01-CURR",
                metric="motor_current_a",
                unit="A",
                count=20,
                latest=curr,
                min_val=curr - 0.5,
                max_val=curr + 0.5,
                mean_val=curr,
                baseline_mean=50.0,
                warn_threshold=56.0,
                crit_threshold=62.0,
                operating_state="RUNNING_STEADY",
                quality_flag="GOOD",
            ),
        ],
        evidence_items=[{"id": ev_id, "type": "ALERT_EVENT", "rule": "THERMAL_WARN", "val": btemp}],
        recent_work_orders=[{"code": "WO-HIST-2026-0003", "status": "OPEN"}],
        compatible_inventory=[{"sku": "BRG-SKF-6208-2RS", "avail": 4, "resv": 0}],
        inspection_report=inspection,
        sop_chunks=sops,
        known_evidence_ids=frozenset(known),
        prompt_text="compact prompt",
        prompt_tokens_est=estimate_tokens("compact prompt"),
    )


def _valid_llm_payload(ctx: ContextBundle, *, bad_id: str | None = None) -> dict:
    evidence_ids = [bad_id] if bad_id else ["SENS-CHW01-BRG-TEMP", "ev-0001-alert"]
    return {
        "incident_id": str(ctx.incident_id),
        "pass_type": ctx.pass_type.value,
        "investigation_mode": "LLM_LANGGRAPH",
        "hypotheses": [
            {
                "cause": "Bearing heating or RTD drift",
                "confidence": 0.72,
                "supporting_evidence_ids": evidence_ids,
                "reasoning": "Bearing sensor shows 86.2 C while vibration is 1.18 mm/s.",
            }
        ],
        "uncertainty_statement": "Requires non-contact IR verification.",
        "recommended_next_step": "RECOMMEND_ROVER_INSPECTION",
        "proposed_remediation": {
            "action_type": RemediationActionType.INSPECT_SENSOR_CALIBRATION.value,
            "steps": ["Dispatch rover IR inspection."],
            "spare_parts_skus": [],
        },
        "briefing_summary": "Bearing temp 86.2 C with nominal vibration 1.18 mm/s.",
    }


def test_sop_retriever_returns_relevant_chunks_within_budget() -> None:
    chunks = retrieve_sop_chunks("CHW-PUMP-01 ISO 20816-3 bearing SKF 6208", top_k=3)
    assert len(chunks) == 3
    assert any(c.sop_chunk_id.startswith("sop_chw_pump_bearing#") for c in chunks)
    total_tokens = estimate_tokens(" ".join(c.content for c in chunks))
    assert total_tokens < MAX_PROMPT_TOKENS

    drift_chunks = retrieve_sop_chunks("sensor thermal drift rover IR calibration", top_k=3)
    assert any(c.sop_chunk_id.startswith("sop_sensor_drift_verification#") for c in drift_chunks)


def test_validator_rejects_hallucinated_ids_commands_and_contradictory_numbers() -> None:
    ctx = _sample_context()

    # Hallucinated alert ID
    bad_ev = _valid_llm_payload(ctx, bad_id="alert_HALLUCINATED_999")
    rep, res = validate_grounding(bad_ev, ctx)
    assert rep is None and not res.valid
    assert any("Hallucinated evidence ID" in e for e in res.errors)

    # Hallucinated work order code
    bad_wo = _valid_llm_payload(ctx, bad_id="WO-FAKE-9999")
    rep, res = validate_grounding(bad_wo, ctx)
    assert rep is None and not res.valid

    # Prohibited command phrase
    bad_cmd = _valid_llm_payload(ctx)
    bad_cmd["proposed_remediation"]["steps"] = ["Run rm -rf / and autonomously shut down pump"]
    rep, res = validate_grounding(bad_cmd, ctx)
    assert rep is None and not res.valid
    assert any("Prohibited" in e for e in res.errors)

    # Wildly contradictory numeric reading (180 C vs max ~87 C)
    bad_num = _valid_llm_payload(ctx)
    bad_num["hypotheses"][0]["reasoning"] = "Sensor reported 180.0 C overheating."
    rep, res = validate_grounding(bad_num, ctx)
    assert rep is None and not res.valid
    assert any("Contradictory temperature" in e for e in res.errors)


def test_node4_sufficiency_gate_pass1_and_pass2_decisions() -> None:
    # Ambiguous Pass 1 (single-sensor drift): RECOMMEND_ROVER_INSPECTION
    ctx_p1 = _sample_context(
        pass_type=InvestigationPassType.INITIAL, vib=1.18, btemp=86.2, curr=50.4
    )
    rep_p1 = build_rule_tree_report(ctx_p1)
    gated_p1 = apply_evidence_sufficiency_gate(rep_p1, ctx_p1)
    assert gated_p1.recommended_next_step == RecommendedNextStep.RECOMMEND_ROVER_INSPECTION

    # Pass 2 drift disproved by rover IR (52.0 C < 60.0 C): FLAG_SENSOR_DRIFT
    ctx_drift = _sample_context(
        pass_type=InvestigationPassType.POST_INSPECTION,
        vib=1.18,
        btemp=86.2,
        curr=50.4,
        inspection={
            "id": "insp-drift-01",
            "thermal_max_c": 52.0,
            "thermal_delta_c": 21.8,
            "acoustic_score": 0.14,
            "leak_detected": False,
        },
    )
    rep_drift = build_rule_tree_report(ctx_drift)
    gated_drift = apply_evidence_sufficiency_gate(rep_drift, ctx_drift)
    assert gated_drift.recommended_next_step == RecommendedNextStep.FLAG_SENSOR_DRIFT

    # Pass 2 confirmed bearing hotspot (77.4 C IR + 0.89 acoustic): REQUEST_HUMAN_APPROVAL
    ctx_real = _sample_context(
        pass_type=InvestigationPassType.POST_INSPECTION,
        vib=3.64,
        btemp=76.5,
        curr=56.2,
        inspection={
            "id": "insp-real-01",
            "thermal_max_c": 77.4,
            "thermal_delta_c": 47.2,
            "acoustic_score": 0.89,
            "leak_detected": False,
        },
    )
    rep_real = build_rule_tree_report(ctx_real)
    gated_real = apply_evidence_sufficiency_gate(rep_real, ctx_real)
    assert gated_real.recommended_next_step == RecommendedNextStep.REQUEST_HUMAN_APPROVAL


async def test_adversarial_hallucinating_llm_retries_twice_then_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _sample_context()
    call_count = 0

    async def fake_assemble(*, incident_id, pass_type, ro_session=None):  # noqa: ARG001
        return ctx

    monkeypatch.setattr(
        "apps.core.ai_investigator.graph.assemble_context", fake_assemble
    )

    def adversarial_handler(req: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        bad = _valid_llm_payload(ctx, bad_id=f"alert_FAKE_{call_count}")
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": json.dumps(bad)}]}}]},
        )

    settings = Settings(
        _env_file=None,
        AI_MODE="CLOUD_WITH_FALLBACK",
        GEMINI_API_KEY="mock-gemini-key",
    )
    report, meta = await run_investigation(
        incident_id=ctx.incident_id,
        pass_type=InvestigationPassType.INITIAL,
        settings=settings,
        transport=httpx.MockTransport(adversarial_handler),
    )

    assert call_count == 3  # 1 initial + 2 retries
    assert report.investigation_mode == InvestigationMode.DETERMINISTIC_FALLBACK
    assert meta["retries_used"] == 3
    assert report.recommended_next_step == RecommendedNextStep.RECOMMEND_ROVER_INSPECTION
    # Confirm fallback cites ONLY real IDs from context.
    for hyp in report.hypotheses:
        assert set(hyp.supporting_evidence_ids).issubset(ctx.known_evidence_ids)


async def test_provider_chain_handles_429_and_503_and_off_mode() -> None:
    def fail_429(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "rate limited"})

    cfg_cloud = Settings(
        _env_file=None,
        AI_MODE="CLOUD_WITH_FALLBACK",
        GEMINI_API_KEY="mock-key",
    )
    chain = LLMProviderChain(cfg_cloud, transport=httpx.MockTransport(fail_429))
    with pytest.raises(LLMProviderError):
        await chain.generate_report(user_prompt="test")

    cfg_off = Settings(_env_file=None, AI_MODE="OFF", GEMINI_API_KEY="mock-key")
    off_chain = LLMProviderChain(cfg_off, transport=httpx.MockTransport(fail_429))
    with pytest.raises(LLMProviderError, match="AI_MODE is OFF"):
        await off_chain.generate_report(user_prompt="test")


def test_validator_injects_missing_backend_owned_metadata_fields() -> None:
    ctx = _sample_context(pass_type=InvestigationPassType.INITIAL)
    partial = _valid_llm_payload(ctx)
    partial.pop("incident_id")
    partial.pop("pass_type")
    partial.pop("investigation_mode")

    report, res = validate_grounding(partial, ctx)
    assert res.valid is True, res.errors
    assert report is not None
    assert report.incident_id == ctx.incident_id
    assert report.pass_type == InvestigationPassType.INITIAL
    assert report.investigation_mode == InvestigationMode.LLM_LANGGRAPH


@pytest.mark.parametrize("confidence", [0.85, 0.95])
def test_pass1_high_confidence_without_inspection_still_recommends_rover(
    confidence: float,
) -> None:
    # Even with multi-sensor degradation and high LLM self-reported confidence,
    # Pass 1 with no physical inspection report MUST recommend rover verification.
    ctx_p1 = _sample_context(
        pass_type=InvestigationPassType.INITIAL,
        vib=4.20,
        btemp=84.5,
        curr=59.2,
        inspection=None,
    )
    payload = _valid_llm_payload(ctx_p1)
    payload["hypotheses"][0]["confidence"] = confidence
    payload["recommended_next_step"] = RecommendedNextStep.REQUEST_HUMAN_APPROVAL.value

    rep, res = validate_grounding(payload, ctx_p1)
    assert res.valid is True, res.errors
    assert rep is not None
    gated = apply_evidence_sufficiency_gate(rep, ctx_p1)
    assert gated.recommended_next_step == RecommendedNextStep.RECOMMEND_ROVER_INSPECTION


def test_pass2_rejects_sensor_calibration_when_rover_confirms_hotspot() -> None:
    ctx_real = _sample_context(
        pass_type=InvestigationPassType.POST_INSPECTION,
        vib=3.85,
        btemp=78.0,
        curr=56.5,
        inspection={
            "id": "insp-hot-01",
            "thermal_max_c": 76.6,
            "thermal_delta_c": 46.6,
            "acoustic_score": 0.91,
            "leak_detected": False,
        },
    )
    bad = _valid_llm_payload(ctx_real)
    bad["recommended_next_step"] = RecommendedNextStep.REQUEST_HUMAN_APPROVAL.value
    bad["proposed_remediation"]["action_type"] = (
        RemediationActionType.INSPECT_SENSOR_CALIBRATION.value
    )
    rep, res = validate_grounding(bad, ctx_real)
    assert rep is None
    assert res.valid is False
    assert any("physical_evidence_contradiction" in e for e in res.errors)

