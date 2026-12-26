"""Bounded 4-node LangGraph AI Investigator (strictly read-only, zero DB writes)."""

from typing import Any
from uuid import UUID

import httpx
from langgraph.graph import END, START, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.ai_investigator.context_assembler import assemble_context
from apps.core.ai_investigator.fallback import build_rule_tree_report
from apps.core.ai_investigator.providers import LLMProviderChain
from apps.core.ai_investigator.schemas import InvestigatorState, LLMProviderError
from apps.core.ai_investigator.sufficiency_gate import apply_evidence_sufficiency_gate
from apps.core.ai_investigator.validator import validate_grounding
from apps.core.config import Settings
from careops_schemas import AIInvestigationReport, InvestigationMode, InvestigationPassType

MAX_GROUNDING_RETRIES = 2


def build_investigator_graph(
    *,
    settings: Settings,
    provider_chain: LLMProviderChain | None = None,
    ro_session: AsyncSession | None = None,
) -> Any:
    """Compile the bounded 4-node LangGraph state graph."""
    chain = provider_chain or LLMProviderChain(settings)

    async def node_assemble_context(state: InvestigatorState) -> dict[str, Any]:
        bundle = await assemble_context(
            incident_id=UUID(state["incident_id"]),
            pass_type=InvestigationPassType(state["pass_type"]),
            ro_session=ro_session,
        )
        return {
            "context": bundle,
            "retry_count": 0,
            "validation_errors": [],
            "fallback_reason": None,
        }

    def route_after_context(state: InvestigatorState) -> str:
        if state.get("force_deterministic") or settings.AI_MODE == "OFF":
            return "fallback"
        return "diagnose"

    async def node_diagnose(state: InvestigatorState) -> dict[str, Any]:
        ctx = state["context"]
        feedback = state.get("validation_errors") or None
        try:
            raw_json, provider_used = await chain.generate_report(
                user_prompt=ctx.prompt_text,
                validation_feedback=feedback,
            )
            raw_json["investigation_mode"] = InvestigationMode.LLM_LANGGRAPH.value
            return {
                "candidate_json": raw_json,
                "provider_used": provider_used,
            }
        except LLMProviderError as exc:
            return {
                "candidate_json": None,
                "provider_used": exc.provider,
                "fallback_reason": str(exc),
            }

    async def node_validate_grounding(state: InvestigatorState) -> dict[str, Any]:
        if state.get("fallback_reason"):
            return {"report": None}
        report, res = validate_grounding(state.get("candidate_json"), state["context"])
        if res.valid and report is not None:
            return {"report": report, "validation_errors": []}
        return {
            "report": None,
            "validation_errors": res.errors,
            "retry_count": state.get("retry_count", 0) + 1,
        }

    def route_after_validation(state: InvestigatorState) -> str:
        if state.get("report") is not None:
            return "sufficiency_gate"
        if state.get("fallback_reason"):
            return "fallback"
        if state.get("retry_count", 0) <= MAX_GROUNDING_RETRIES:
            return "diagnose"
        return "fallback"

    async def node_fallback(state: InvestigatorState) -> dict[str, Any]:
        reason = state.get("fallback_reason")
        if reason is None:
            if settings.AI_MODE == "OFF":
                reason = "AI_MODE=OFF"
            elif state.get("force_deterministic"):
                reason = "force_deterministic=true"
            elif state.get("validation_errors"):
                reason = f"grounding_validation_failed ({state['validation_errors'][0][:80]})"
        report = build_rule_tree_report(state["context"], fallback_reason=reason)
        return {
            "report": report,
            "provider_used": "deterministic_rule_tree",
            "fallback_reason": reason,
        }

    async def node_sufficiency_gate(state: InvestigatorState) -> dict[str, Any]:
        report = state["report"]
        assert report is not None
        gated = apply_evidence_sufficiency_gate(report, state["context"])
        return {"report": gated}

    graph = StateGraph(InvestigatorState)
    graph.add_node("assemble_context", node_assemble_context)
    graph.add_node("diagnose", node_diagnose)
    graph.add_node("validate_grounding", node_validate_grounding)
    graph.add_node("fallback", node_fallback)
    graph.add_node("sufficiency_gate", node_sufficiency_gate)

    graph.add_edge(START, "assemble_context")
    graph.add_conditional_edges(
        "assemble_context",
        route_after_context,
        {"diagnose": "diagnose", "fallback": "fallback"},
    )
    graph.add_edge("diagnose", "validate_grounding")
    graph.add_conditional_edges(
        "validate_grounding",
        route_after_validation,
        {
            "sufficiency_gate": "sufficiency_gate",
            "diagnose": "diagnose",
            "fallback": "fallback",
        },
    )
    graph.add_edge("fallback", "sufficiency_gate")
    graph.add_edge("sufficiency_gate", END)

    return graph.compile()


async def run_investigation(
    *,
    incident_id: UUID,
    pass_type: InvestigationPassType,
    settings: Settings,
    force_deterministic: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
    ro_session: AsyncSession | None = None,
) -> tuple[AIInvestigationReport, dict[str, Any]]:
    """Execute the 4-node read-only investigation and return `(report, diagnostic_meta)`."""
    chain = LLMProviderChain(settings, transport=transport)
    compiled = build_investigator_graph(
        settings=settings,
        provider_chain=chain,
        ro_session=ro_session,
    )
    final_state: InvestigatorState = await compiled.ainvoke(
        {
            "incident_id": str(incident_id),
            "pass_type": pass_type.value,
            "force_deterministic": force_deterministic,
        }
    )
    report: AIInvestigationReport = final_state["report"]  # type: ignore[assignment]
    ctx = final_state["context"]
    meta = {
        "db_role": ctx.db_role,
        "prompt_tokens_est": ctx.prompt_tokens_est,
        "provider_used": final_state.get("provider_used", "deterministic_rule_tree"),
        "retries_used": final_state.get("retry_count", 0),
        "validation_errors": final_state.get("validation_errors", []),
        "fallback_reason": final_state.get("fallback_reason"),
        "sop_chunk_ids": [c.sop_chunk_id for c in ctx.sop_chunks],
        "known_evidence_count": len(ctx.known_evidence_ids),
    }
    return report, meta

