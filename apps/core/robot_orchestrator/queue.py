"""Priority queue ordering concurrent inspection requests (`SEV-1` preempts `SEV-3`)."""

import heapq
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from careops_schemas import Severity

SEVERITY_PRIORITY: dict[str, int] = {
    Severity.SEV_1.value: 10,
    Severity.SEV_2.value: 5,
    Severity.SEV_3.value: 2,
}


def priority_for_severity(severity: Severity | str) -> int:
    key = severity.value if isinstance(severity, Severity) else str(severity)
    return SEVERITY_PRIORITY.get(key, 2)


@dataclass(order=True)
class QueuedInspection:
    sort_key: tuple[int, float]
    incident_id: UUID = field(compare=False)
    asset_code: str = field(compare=False)
    severity: str = field(compare=False)
    priority: int = field(compare=False)
    enqueued_at: datetime = field(compare=False)


class InspectionPriorityQueue:
    """In-memory min-heap wrapper serving highest priority first, FIFO on ties."""

    def __init__(self) -> None:
        self._heap: list[QueuedInspection] = []

    def push(
        self,
        *,
        incident_id: UUID,
        asset_code: str,
        severity: Severity | str,
        enqueued_at: datetime | None = None,
    ) -> QueuedInspection:
        ts = enqueued_at or datetime.now(UTC)
        prio = priority_for_severity(severity)
        sev_str = severity.value if isinstance(severity, Severity) else str(severity)
        item = QueuedInspection(
            sort_key=(-prio, ts.timestamp()),
            incident_id=incident_id,
            asset_code=asset_code,
            severity=sev_str,
            priority=prio,
            enqueued_at=ts,
        )
        heapq.heappush(self._heap, item)
        return item

    def pop_next(self) -> QueuedInspection | None:
        if not self._heap:
            return None
        return heapq.heappop(self._heap)

    def __len__(self) -> int:
        return len(self._heap)

