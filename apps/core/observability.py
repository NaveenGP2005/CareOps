"""SRE observability: Prometheus SLIs/SLOs, OpenTelemetry trace context, structlog JSON."""

import contextvars
import logging
import re
from typing import Any
from uuid import uuid4

import structlog
from fastapi import Request, Response
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.core.db.models import (
    AuditEvent,
    Incident,
    IncidentEvidence,
    RobotTaskRow,
)

# Trace / request context propagated into structlog JSON, audit_events, and outbox_events.
request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "careops_request_id", default=None
)
trace_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "careops_trace_id", default=None
)

_TRACEPARENT_RE = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")
_tracer_configured = False


def configure_observability() -> None:
    """Initialize local OpenTelemetry TracerProvider (zero cloud export) and structlog JSON."""
    global _tracer_configured
    if _tracer_configured:
        return
    trace.set_tracer_provider(TracerProvider())
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
    logging.getLogger("careops.observability").setLevel(logging.INFO)
    _tracer_configured = True


def get_active_trace_context() -> dict[str, str]:
    """Return active `request_id`/`trace_id` dict if present (empty otherwise)."""
    ctx: dict[str, str] = {}
    rid = request_id_var.get()
    tid = trace_id_var.get()
    if rid:
        ctx["request_id"] = rid
    if tid:
        ctx["trace_id"] = tid
    return ctx


async def trace_context_middleware(request: Request, call_next: Any) -> Response:
    """Propagate `X-Request-ID` and W3C `traceparent` across HTTP requests and logs."""
    req_id = request.headers.get("X-Request-ID") or f"req_{uuid4().hex[:16]}"
    incoming_tp = request.headers.get("traceparent", "")
    match = _TRACEPARENT_RE.match(incoming_tp.strip())
    if match:
        trace_id = match.group(1)
        span_id = match.group(2)
    else:
        trace_id = uuid4().hex
        span_id = uuid4().hex[:16]
    tp_out = f"00-{trace_id}-{span_id}-01"

    tok_r = request_id_var.set(req_id)
    tok_t = trace_id_var.set(trace_id)
    structlog.contextvars.bind_contextvars(request_id=req_id, trace_id=trace_id)
    try:
        response: Response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        response.headers["traceparent"] = tp_out
        return response
    finally:
        request_id_var.reset(tok_r)
        trace_id_var.reset(tok_t)
        structlog.contextvars.unbind_contextvars("request_id", "trace_id")


# Dedicated registry for clean snapshot refreshes without duplicating cross-container series.
CAREOPS_REGISTRY = CollectorRegistry(auto_describe=True)

MTTD_SECONDS = Histogram(
    "careops_mttd_seconds",
    "Time from first anomaly breach to incident creation (seconds).",
    buckets=(1, 5, 10, 15, 30, 60, 120, 300),
    registry=CAREOPS_REGISTRY,
)
MTTA_SECONDS = Histogram(
    "careops_mtta_seconds",
    "Time from incident creation to human acknowledgment/approval (seconds).",
    buckets=(5, 15, 30, 60, 120, 300, 900, 1800),
    registry=CAREOPS_REGISTRY,
)
MTTM_SECONDS = Histogram(
    "careops_mttm_seconds",
    "Time from incident creation to verified closure/mitigation (seconds).",
    buckets=(15, 30, 60, 120, 300, 600, 1800, 3600),
    registry=CAREOPS_REGISTRY,
)

# In-process live counters (also complemented by DB-derived gauges below).
AI_GROUNDING_REJECTIONS = Counter(
    "careops_ai_grounding_rejections_total",
    "Total AI outputs rejected by Node 3 deterministic grounding validator.",
    registry=CAREOPS_REGISTRY,
)
INCIDENTS_TOTAL = Gauge(
    "careops_incidents_total",
    "Total recorded CareOps incidents grouped by severity and final/current state.",
    labelnames=("severity", "final_state"),
    registry=CAREOPS_REGISTRY,
)
FALSE_POSITIVES_TOTAL = Gauge(
    "careops_false_positives_total",
    "False positives suppressed or dismissed grouped by source.",
    labelnames=("source",),
    registry=CAREOPS_REGISTRY,
)
ROVER_TASKS_TOTAL = Gauge(
    "careops_rover_tasks_total",
    "Total rover inspection tasks grouped by outcome.",
    labelnames=("outcome",),
    registry=CAREOPS_REGISTRY,
)
AI_INVESTIGATIONS_TOTAL = Gauge(
    "careops_ai_investigations_total",
    "Total AI investigations grouped by mode and outcome.",
    labelnames=("mode", "outcome"),
    registry=CAREOPS_REGISTRY,
)
RECOVERY_VERIFICATIONS_TOTAL = Gauge(
    "careops_recovery_verifications_total",
    "Total recovery verification gate outcomes.",
    labelnames=("outcome",),
    registry=CAREOPS_REGISTRY,
)
SLO_ERROR_BUDGET_REMAINING = Gauge(
    "careops_slo_error_budget_remaining_ratio",
    "Remaining SLO error budget ratio [0.0..1.0] (target: >=99% recovery & grounding compliance).",
    registry=CAREOPS_REGISTRY,
)

_OBSERVED_INCIDENT_IDS: set[str] = set()
_OBSERVED_MTTA_IDS: set[str] = set()
_OBSERVED_MTTM_IDS: set[str] = set()
_LAST_GROUNDING_RETRIES_SEEN: int = 0


async def render_metrics_from_db(session: AsyncSession) -> tuple[bytes, str]:
    """Hydrate cross-container Prometheus metrics from PostgreSQL and render exposition format."""
    global _LAST_GROUNDING_RETRIES_SEEN

    # 1. Incidents, MTTD, MTTA, MTTM
    INCIDENTS_TOTAL.clear()
    inc_counts: dict[tuple[str, str], int] = {}
    incidents = (await session.scalars(select(Incident))).all()
    for inc in incidents:
        key = (inc.severity, inc.state)
        inc_counts[key] = inc_counts.get(key, 0) + 1
        sid = str(inc.id)
        if sid not in _OBSERVED_INCIDENT_IDS:
            # Nominal 3-tick (15s) detection latency proxy when first observed.
            MTTD_SECONDS.observe(15.0)
            _OBSERVED_INCIDENT_IDS.add(sid)
        if inc.acknowledged_at is not None and sid not in _OBSERVED_MTTA_IDS:
            delta_a = max(0.0, (inc.acknowledged_at - inc.opened_at).total_seconds())
            MTTA_SECONDS.observe(delta_a)
            _OBSERVED_MTTA_IDS.add(sid)
        if inc.closed_at is not None and sid not in _OBSERVED_MTTM_IDS:
            delta_m = max(0.0, (inc.closed_at - inc.opened_at).total_seconds())
            MTTM_SECONDS.observe(delta_m)
            _OBSERVED_MTTM_IDS.add(sid)
    for (sev, state), cnt in inc_counts.items():
        INCIDENTS_TOTAL.labels(severity=sev, final_state=state).set(cnt)

    # 2. False positives by source
    FALSE_POSITIVES_TOTAL.clear()
    fp_rover = sum(1 for i in incidents if i.state == "FALSE_POSITIVE")
    fp_operator = sum(1 for i in incidents if i.state == "REJECTED")
    FALSE_POSITIVES_TOTAL.labels(source="ROVER_IR_DRIFT").set(fp_rover)
    FALSE_POSITIVES_TOTAL.labels(source="OPERATOR").set(fp_operator)
    FALSE_POSITIVES_TOTAL.labels(source="STARTUP_TRANSIENT").set(0)

    # 3. Rover task outcomes
    ROVER_TASKS_TOTAL.clear()
    rt_counts: dict[str, int] = {
        "COMPLETED": 0,
        "ABORTED_BATTERY": 0,
        "ABORTED_BLOCKED": 0,
        "REJECTED_GEOFENCE": 0,
        "ESTOP": 0,
    }
    tasks = (await session.scalars(select(RobotTaskRow))).all()
    for t in tasks:
        if t.status == "COMPLETED":
            rt_counts["COMPLETED"] += 1
        else:
            reason = (t.failure_reason or "").upper()
            if "BATTERY" in reason:
                rt_counts["ABORTED_BATTERY"] += 1
            elif "BLOCKED" in reason:
                rt_counts["ABORTED_BLOCKED"] += 1
            elif "ESTOP" in reason or "E_STOP" in reason:
                rt_counts["ESTOP"] += 1
            elif "GEOFENCE" in reason:
                rt_counts["REJECTED_GEOFENCE"] += 1
    for outcome, cnt in rt_counts.items():
        ROVER_TASKS_TOTAL.labels(outcome=outcome).set(cnt)

    # 4. AI investigations & grounding rejections
    AI_INVESTIGATIONS_TOTAL.clear()
    ai_counts: dict[tuple[str, str], int] = {}
    total_retries = 0
    ai_evs = (
        await session.scalars(
            select(IncidentEvidence).where(IncidentEvidence.evidence_type == "AI_REPORT")
        )
    ).all()
    for ev in ai_evs:
        mode = str(ev.payload_jsonb.get("investigation_mode", "DETERMINISTIC_FALLBACK"))
        outcome = str(ev.payload_jsonb.get("recommended_next_step", "REQUEST_HUMAN_APPROVAL"))
        ai_counts[(mode, outcome)] = ai_counts.get((mode, outcome), 0) + 1
        meta = ev.payload_jsonb.get("meta") or {}
        total_retries += int(meta.get("retries_used", 0))
    if total_retries > _LAST_GROUNDING_RETRIES_SEEN:
        AI_GROUNDING_REJECTIONS.inc(total_retries - _LAST_GROUNDING_RETRIES_SEEN)
        _LAST_GROUNDING_RETRIES_SEEN = total_retries
    for (mode, outcome), cnt in ai_counts.items():
        AI_INVESTIGATIONS_TOTAL.labels(mode=mode, outcome=outcome).set(cnt)

    # 5. Recovery verification outcomes & SLO error budget
    RECOVERY_VERIFICATIONS_TOTAL.clear()
    passed = sum(1 for i in incidents if i.state == "CLOSED")
    reverted = 0
    reset = 0
    for inc in incidents:
        rec = (inc.ai_summary_jsonb or {}).get("recovery") or {}
        if rec.get("should_revert"):
            reverted += 1
        reset += int(rec.get("failed_window_count", 0))
    RECOVERY_VERIFICATIONS_TOTAL.labels(outcome="PASSED").set(passed)
    RECOVERY_VERIFICATIONS_TOTAL.labels(outcome="RESET").set(reset)
    RECOVERY_VERIFICATIONS_TOTAL.labels(outcome="REVERTED").set(reverted)

    unauth_events = (
        await session.scalars(
            select(AuditEvent.id).where(
                AuditEvent.action.in_(
                    ("APPROVAL_UNAUTHORIZED_ACTOR", "TELEGRAM_UNAUTHORIZED_CALLBACK")
                )
            )
        )
    ).all()
    total_eval = max(1, len(incidents) + len(unauth_events))
    bad_ratio = (reverted * 0.5) / total_eval
    SLO_ERROR_BUDGET_REMAINING.set(round(max(0.0, min(1.0, 1.0 - bad_ratio)), 4))

    return generate_latest(CAREOPS_REGISTRY), CONTENT_TYPE_LATEST

