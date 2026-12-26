"""Typed state, context bundle, and error definitions for the 4-node LangGraph investigator."""

from dataclasses import dataclass, field
from typing import Any, TypedDict
from uuid import UUID

from careops_schemas import AIInvestigationReport, InvestigationPassType


class LLMProviderError(RuntimeError):
    """Raised when an LLM provider fails (HTTP 429/503, timeout, missing key, or bad JSON)."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class SOPChunk:
    """Single Markdown SOP section retrieved deterministically via BM25."""

    sop_chunk_id: str
    source_file: str
    heading: str
    content: str
    score: float


@dataclass(frozen=True, slots=True)
class TelemetryStat:
    """Compact statistics over the last 20 readings for one sensor channel."""

    sensor_code: str
    metric: str
    unit: str
    count: int
    latest: float
    min_val: float
    max_val: float
    mean_val: float
    baseline_mean: float | None
    warn_threshold: float | None
    crit_threshold: float | None
    operating_state: str
    quality_flag: str


@dataclass(frozen=True, slots=True)
class ContextBundle:
    """Strictly read-only context assembled by Node 1 (budget < 1,200 estimated tokens)."""

    incident_id: UUID
    incident_number: str
    pass_type: InvestigationPassType
    severity: str
    state: str
    asset_code: str
    zone_code: str
    brick_class: str
    iso_group: str | None
    nabh_tag: str | None
    standby_asset_code: str | None
    db_role: str
    telemetry_stats: list[TelemetryStat] = field(default_factory=list)
    evidence_items: list[dict[str, Any]] = field(default_factory=list)
    recent_work_orders: list[dict[str, Any]] = field(default_factory=list)
    compatible_inventory: list[dict[str, Any]] = field(default_factory=list)
    inspection_report: dict[str, Any] | None = None
    sop_chunks: list[SOPChunk] = field(default_factory=list)
    known_evidence_ids: frozenset[str] = field(default_factory=frozenset)
    prompt_text: str = ""
    prompt_tokens_est: int = 0

    def get_metric_stat(self, metric: str) -> TelemetryStat | None:
        for stat in self.telemetry_stats:
            if stat.metric == metric:
                return stat
        return None


@dataclass(frozen=True, slots=True)
class GroundingValidationResult:
    """Deterministic Node 3 grounding verification result."""

    valid: bool
    errors: list[str] = field(default_factory=list)


class InvestigatorState(TypedDict, total=False):
    """State passed across the bounded 4-node LangGraph workflow."""

    incident_id: str
    pass_type: str
    force_deterministic: bool
    context: ContextBundle
    candidate_json: dict[str, Any] | None
    report: AIInvestigationReport | None
    validation_errors: list[str]
    retry_count: int
    provider_used: str
    fallback_reason: str | None

