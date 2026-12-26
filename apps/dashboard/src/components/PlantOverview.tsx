"use client";

import type { AssetItem } from "@/lib/types";
import { Activity, AlertTriangle, CheckCircle2 } from "lucide-react";

const ZONE_ORDER = ["ROOM_MECH_A", "ROOM_MECH_B", "ROOM_ELEC_C"];

function severityStyle(sev: string): string {
  if (sev === "SEV-1") return "border-red-500/70 bg-red-950/40 text-red-200";
  if (sev === "SEV-2") return "border-amber-500/70 bg-amber-950/40 text-amber-200";
  return "border-sky-500/70 bg-sky-950/40 text-sky-200";
}

function formatMetric(key: string, value: number, unit: string): string {
  const shortKey = key
    .replace("vibration_rms_mms", "Vib")
    .replace("bearing_temp_c", "Brg")
    .replace("motor_surface_temp_c", "Mtr")
    .replace("diff_pressure_bar", "dP")
    .replace("motor_current_a", "Curr")
    .replace("filter_dp_pa", "Filter dP")
    .replace("floor_leak_state", "Leak")
    .replace("chw_supply_temp_c", "CHWS")
    .replace("chw_return_temp_c", "CHWR")
    .replace("header_pressure_bar", "Hdr P")
    .replace("ambient_temp_c", "Amb")
    .replace("battery_temp_c", "Batt")
    .replace("busbar_temp_c", "Bus");
  if (key === "operating_state") return `State: ${value}`;
  if (key === "floor_leak_state") return value >= 1 ? "LEAK!" : "Dry";
  return `${shortKey}: ${value.toFixed(1)} ${unit}`;
}

export function PlantOverview({ assets }: { assets: AssetItem[] }) {
  const grouped = new Map<string, AssetItem[]>();
  for (const asset of assets) {
    const bucket = grouped.get(asset.zone_code) ?? [];
    bucket.push(asset);
    grouped.set(asset.zone_code, bucket);
  }

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="mb-4 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-emerald-400" />
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
            Plant-Room Overview (3 Zones · {assets.length} Assets)
          </h2>
        </div>
        <span className="rounded-full border border-slate-700 bg-slate-800 px-2.5 py-0.5 text-[11px] font-mono text-slate-300">
          SYNTHETIC_TWIN
        </span>
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        {ZONE_ORDER.map((zoneCode) => {
          const items = grouped.get(zoneCode) ?? [];
          const zoneName = items[0]?.zone_name ?? zoneCode;
          return (
            <div key={zoneCode} className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
              <div className="mb-2.5 flex items-baseline justify-between">
                <h3 className="text-xs font-bold tracking-wide text-slate-300">{zoneCode}</h3>
                <span className="text-[11px] text-slate-500">{zoneName}</span>
              </div>
              <div className="space-y-2">
                {items.map((asset) => {
                  const inc = asset.open_incident;
                  const metricEntries = Object.entries(asset.latest_metrics)
                    .filter(([k]) => k !== "operating_state")
                    .slice(0, 3);
                  return (
                    <div
                      key={asset.asset_code}
                      className={`rounded-md border p-2.5 transition ${
                        inc ? severityStyle(inc.severity) : "border-slate-800 bg-slate-900/80"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          {inc ? (
                            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                          ) : (
                            <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                          )}
                          <span className="font-mono text-xs font-semibold">{asset.asset_code}</span>
                        </div>
                        <span className="rounded bg-slate-800/80 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                          {inc ? `${inc.severity} · ${inc.state}` : asset.operating_state}
                        </span>
                      </div>
                      <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 font-mono text-[11px] text-slate-300">
                        {metricEntries.length > 0 ? (
                          metricEntries.map(([k, v]) => (
                            <span key={k}>{formatMetric(k, v.value, v.unit)}</span>
                          ))
                        ) : (
                          <span className="text-slate-500">Awaiting telemetry…</span>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

