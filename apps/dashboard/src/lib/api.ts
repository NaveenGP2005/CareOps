import type {
  AIInvestigationReport,
  AssetItem,
  IncidentDetail,
  RobotItem,
  TelemetryPoint,
} from "./types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ?? "http://localhost:8000";

export function getWsUrl(): string {
  const wsBase = API_BASE.replace(/^http/, "ws");
  return `${wsBase}/ws/live`;
}

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    cache: "no-store",
  });
  if (!resp.ok) {
    let message = `HTTP ${resp.status}`;
    try {
      const err = (await resp.json()) as { detail?: string; title?: string };
      message = err.detail || err.title || message;
    } catch {
      // keep status message
    }
    throw new Error(message);
  }
  return (await resp.json()) as T;
}

export async function getHealthLive(): Promise<{
  ai_mode: string;
  voice_enabled?: boolean;
  env?: string;
}> {
  return fetchJson("/api/v1/health/live");
}

export async function listAssets(): Promise<AssetItem[]> {
  const data = await fetchJson<{ assets: AssetItem[] }>("/api/v1/assets");
  return data.assets;
}

export async function getAssetTelemetry(
  assetCode: string,
  limit = 180
): Promise<TelemetryPoint[]> {
  const data = await fetchJson<{ series: TelemetryPoint[] }>(
    `/api/v1/assets/${encodeURIComponent(assetCode)}/telemetry?limit=${limit}`
  );
  return data.series;
}

export async function listIncidents(): Promise<IncidentDetail[]> {
  const data = await fetchJson<{ incidents: IncidentDetail[] }>("/api/v1/incidents?limit=20");
  return data.incidents;
}

export async function decideApproval(
  token: string,
  payload: {
    decision: "APPROVE" | "REJECT" | "ESCALATE";
    username: string;
    comment?: string;
  }
): Promise<Record<string, unknown>> {
  return fetchJson(`/api/v1/approvals/${encodeURIComponent(token)}/decide`, {
    method: "POST",
    body: JSON.stringify({ ...payload, decided_via: "DASHBOARD" }),
  });
}

export async function completeWorkOrder(
  workOrderCode: string,
  payload: { human_signoff_by: string; notes?: string }
): Promise<Record<string, unknown>> {
  return fetchJson(`/api/v1/maintenance/${encodeURIComponent(workOrderCode)}/complete`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getPostmortem(
  incidentId: string
): Promise<{ markdown: string; incident_number: string }> {
  return fetchJson(`/api/v1/incidents/${encodeURIComponent(incidentId)}/postmortem`);
}

export async function injectFault(payload: {
  profile: string;
  asset_id: string;
  advance_ticks?: number;
}): Promise<Record<string, unknown>> {
  return fetchJson("/api/v1/dev/faults/inject", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function resetFaults(): Promise<Record<string, unknown>> {
  return fetchJson("/api/v1/dev/faults/reset", { method: "POST" });
}

export async function runInvestigation(
  incidentId: string,
  payload: {
    pass_type: "INITIAL" | "POST_INSPECTION";
    force_deterministic?: boolean;
  }
): Promise<AIInvestigationReport> {
  return fetchJson(`/api/v1/incidents/${encodeURIComponent(incidentId)}/investigate`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listRobots(): Promise<RobotItem[]> {
  const data = await fetchJson<{ robots: RobotItem[] }>("/api/v1/robots");
  return data.robots;
}

export async function setRobotEstop(
  robotCode: string,
  active: boolean
): Promise<Record<string, unknown>> {
  return fetchJson(`/api/v1/robots/${encodeURIComponent(robotCode)}/e-stop`, {
    method: "POST",
    body: JSON.stringify({ active, actor_id: "dashboard_operator" }),
  });
}

