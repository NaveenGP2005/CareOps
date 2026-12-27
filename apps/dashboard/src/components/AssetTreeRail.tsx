"use client";

import type { AssetItem } from "@/lib/types";

const ZONE_ORDER = ["ROOM_MECH_A", "ROOM_MECH_B", "ROOM_ELEC_C"];

const ZONE_SHORT_NAMES: Record<string, string> = {
  ROOM_MECH_A: "Chiller & Hydronic",
  ROOM_MECH_B: "HVAC & Domestic",
  ROOM_ELEC_C: "Electrical & UPS",
};

function formatCompactMetric(key: string, value: number, unit: string): string {
  const shortKey = key
    .replace("vibration_rms_mms", "Vib")
    .replace("bearing_temp_c", "Brg")
    .replace("motor_surface_temp_c", "Mtr")
    .replace("diff_pressure_bar", "dP")
    .replace("motor_current_a", "Cur")
    .replace("filter_dp_pa", "F-dP")
    .replace("floor_leak_state", "Leak")
    .replace("chw_supply_temp_c", "CHWS")
    .replace("chw_return_temp_c", "CHWR")
    .replace("header_pressure_bar", "Hdr")
    .replace("ambient_temp_c", "Amb")
    .replace("battery_temp_c", "Bat")
    .replace("busbar_temp_c", "Bus")
    .replace("relative_humidity_pct", "RH");
  if (key === "floor_leak_state") {
    return value >= 1 ? "Leak: YES" : "Leak: DRY";
  }
  const decimals = key === "vibration_rms_mms" ? 2 : 1;
  return `${shortKey} ${value.toFixed(decimals)}${unit}`;
}

export function AssetTreeRail({
  assets,
  selectedAsset,
  onSelectAsset,
}: {
  assets: AssetItem[];
  selectedAsset: string;
  onSelectAsset: (assetCode: string) => void;
}) {
  const grouped = new Map<string, AssetItem[]>();
  for (const asset of assets) {
    const bucket = grouped.get(asset.zone_code) ?? [];
    bucket.push(asset);
    grouped.set(asset.zone_code, bucket);
  }

  const faultCount = assets.filter((a) => a.open_incident !== null).length;

  return (
    <aside className="flex w-full shrink-0 flex-col border-b border-[#24242B] bg-[#101013] lg:h-full lg:w-[276px] lg:border-b-0 lg:border-r">
      {/* Rail header */}
      <div className="flex h-9 shrink-0 items-center justify-between border-b border-[#24242B] px-3">
        <span className="text-[10px] font-semibold uppercase tracking-[0.14em] text-[#71717A]">
          Plant Assets
        </span>
        <span className="font-mono text-[10px] tabular-nums text-[#A1A1AA]">
          {assets.length} total
          {faultCount > 0 && (
            <span className="ml-1.5 text-[#EF4444]">· {faultCount} fault</span>
          )}
        </span>
      </div>

      {/* Scrollable zone tree */}
      <div className="flex-1 overflow-y-auto py-1">
        {assets.length === 0 ? (
          <div className="px-3 py-6 font-mono text-[11px] text-[#71717A]">
            Connecting to plant telemetry…
          </div>
        ) : (
          ZONE_ORDER.map((zoneCode) => {
            const items = grouped.get(zoneCode) ?? [];
            const zoneFaults = items.filter((i) => i.open_incident).length;
            return (
              <div key={zoneCode} className="mb-2">
                <div className="flex items-center justify-between px-3 py-1.5">
                  <div className="flex items-center gap-1.5">
                    <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.12em] text-[#71717A]">
                      {zoneCode}
                    </span>
                    <span className="text-[10px] text-[#52525B]">
                      {ZONE_SHORT_NAMES[zoneCode] ?? ""}
                    </span>
                  </div>
                  <span
                    className={`font-mono text-[10px] tabular-nums ${
                      zoneFaults > 0 ? "text-[#EF4444]" : "text-[#52525B]"
                    }`}
                  >
                    {items.length}
                  </span>
                </div>

                <div className="space-y-px px-1.5">
                  {items.map((asset) => {
                    const inc = asset.open_incident;
                    const isSelected = asset.asset_code === selectedAsset;
                    const barColor = inc
                      ? inc.severity === "SEV-1"
                        ? "bg-[#EF4444]"
                        : "bg-[#F59E0B]"
                      : isSelected
                        ? "bg-[#38BDF8]"
                        : "bg-[#27272A]";

                    const metricEntries = Object.entries(asset.latest_metrics)
                      .filter(([k]) => k !== "operating_state")
                      .slice(0, 2);

                    return (
                      <button
                        type="button"
                        key={asset.asset_code}
                        onClick={() => onSelectAsset(asset.asset_code)}
                        className={`group relative flex w-full items-stretch rounded text-left transition-colors ${
                          isSelected
                            ? "bg-[#17171C]"
                            : "bg-transparent hover:bg-[#17171C]/60"
                        }`}
                      >
                        <span
                          className={`w-[2px] shrink-0 rounded-l ${barColor}`}
                          aria-hidden="true"
                        />
                        <div className="min-w-0 flex-1 px-2.5 py-2">
                          <div className="flex items-center justify-between gap-2">
                            <span
                              className={`truncate font-mono text-[11px] font-semibold ${
                                inc
                                  ? inc.severity === "SEV-1"
                                    ? "text-[#EF4444]"
                                    : "text-[#F59E0B]"
                                  : isSelected
                                    ? "text-[#F4F4F5]"
                                    : "text-[#E4E4E7]"
                              }`}
                            >
                              {asset.asset_code}
                            </span>
                            <span
                              className={`shrink-0 rounded px-1 font-mono text-[9px] font-medium leading-4 ${
                                inc
                                  ? inc.severity === "SEV-1"
                                    ? "bg-[#EF4444]/15 text-[#EF4444]"
                                    : "bg-[#F59E0B]/15 text-[#F59E0B]"
                                  : "text-[#71717A]"
                              }`}
                            >
                              {inc ? inc.severity : asset.operating_state.replace("RUNNING_", "")}
                            </span>
                          </div>

                          <div className="mt-1 flex flex-wrap gap-x-2.5 gap-y-0.5 font-mono text-[10px] tabular-nums text-[#A1A1AA]">
                            {metricEntries.length > 0 ? (
                              metricEntries.map(([k, v]) => (
                                <span key={k} className="truncate">
                                  {formatCompactMetric(k, v.value, v.unit)}
                                </span>
                              ))
                            ) : (
                              <span className="text-[#52525B]">Awaiting reading</span>
                            )}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
}

