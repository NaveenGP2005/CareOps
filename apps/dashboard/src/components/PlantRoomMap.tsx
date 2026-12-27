"use client";

import { setRobotEstop } from "@/lib/api";
import type { AssetItem, RobotItem } from "@/lib/types";
import { BatteryCharging, Bot, OctagonAlert } from "lucide-react";
import { useState } from "react";

// Exact seeded coordinates (meters, frame_id='map', world 24x14m)
const WORLD_W = 24;
const WORLD_H = 14;
const SCALE = 28; // 672 x 392 SVG viewBox
const ASSET_COORDS: Record<string, [number, number]> = {
  "CHW-PUMP-01": [4.2, 2.1],
  "CHW-PUMP-02": [6.4, 2.1],
  "CHILLER-01": [9.2, 4.8],
  "HEADER-MAIN-01": [5.3, 5.5],
  "AHU-OT-01": [15.0, 2.8],
  "AHU-ICU-01": [18.5, 2.8],
  "DOM-PUMP-01": [21.5, 5.2],
  "UPS-CRIT-01": [3.4, 11.2],
  "PANEL-MDB-01": [7.0, 11.2],
  "ENV-PLANT-AMB": [1.2, 9.0],
};

function toSvg(x: number, y: number): [number, number] {
  return [x * SCALE, (WORLD_H - y) * SCALE];
}

export function PlantRoomMap({
  robots,
  assets,
  onRefresh,
}: {
  robots: RobotItem[];
  assets: AssetItem[];
  onRefresh: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const rover = robots.find((r) => r.robot_code === "ROVER-01") ?? robots[0];
  const openMap = new Map(assets.map((a) => [a.asset_code, a.open_incident]));

  async function toggleEstop() {
    if (!rover) return;
    setBusy(true);
    setErr(null);
    try {
      await setRobotEstop(rover.robot_code, !rover.e_stop_active);
      onRefresh();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Failed to toggle E-Stop");
    } finally {
      setBusy(false);
    }
  }

  const rx = rover?.pose?.x ?? 0.5;
  const ry = rover?.pose?.y ?? 0.5;
  const ryaw = rover?.pose?.yaw ?? 0.0;
  const [roverSvgX, roverSvgY] = toSvg(rx, ry);
  const [dockX, dockY] = toSvg(0.5, 0.5);
  const headingDeg = (-ryaw * 180) / Math.PI;

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Bot className="h-4 w-4 text-teal-400" />
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
            Live 2D Plant-Room Map &amp; ROVER-01 Telemetry
          </h2>
        </div>
        {rover && (
          <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
            <span
              className={`rounded border px-2 py-0.5 ${
                rover.e_stop_active ||
                rover.status === "RETURN_FAILED" ||
                rover.status === "SAFE_HALTED"
                  ? "border-red-600 bg-red-950/70 text-red-200"
                  : rover.status === "OFFLINE"
                    ? "border-slate-600 bg-slate-900 text-slate-400"
                    : "border-teal-600/60 bg-teal-950/60 text-teal-200"
              }`}
            >
              {rover.robot_code}: {rover.status}
            </span>
            <span className="flex items-center gap-1 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-200">
              <BatteryCharging className="h-3.5 w-3.5 text-emerald-400" />
              {rover.battery_pct.toFixed(0)}%
            </span>
            <span className="text-slate-400">
              ({rx.toFixed(2)}, {ry.toFixed(2)}) m
            </span>
            <button
              disabled={busy}
              onClick={() => void toggleEstop()}
              className={`flex items-center gap-1 rounded px-3 py-1 font-semibold text-white transition disabled:opacity-50 ${
                rover.e_stop_active
                  ? "bg-emerald-700 hover:bg-emerald-600"
                  : "bg-red-600 hover:bg-red-500"
              }`}
            >
              <OctagonAlert className="h-3.5 w-3.5" />
              {rover.e_stop_active ? "Release E-Stop" : "ROVER E-STOP"}
            </button>
          </div>
        )}
      </div>

      {err && (
        <div className="mb-2 rounded border border-red-700/60 bg-red-950/50 px-3 py-1.5 text-xs text-red-200">
          {err}
        </div>
      )}

      <div className="overflow-x-auto rounded-lg border border-slate-800 bg-slate-950 p-2">
        <svg
          viewBox={`0 0 ${WORLD_W * SCALE} ${WORLD_H * SCALE}`}
          className="mx-auto h-auto w-full max-w-4xl"
        >
          {/* Zone boxes aligned with seed.py */}
          <rect
            x={0}
            y={toSvg(0, 8)[1]}
            width={12 * SCALE}
            height={8 * SCALE}
            fill="#0f172a"
            stroke="#334155"
            strokeWidth={2}
          />
          <rect
            x={12 * SCALE}
            y={toSvg(0, 8)[1]}
            width={12 * SCALE}
            height={8 * SCALE}
            fill="#0c1526"
            stroke="#334155"
            strokeWidth={2}
          />
          <rect
            x={0}
            y={toSvg(0, 14)[1]}
            width={10 * SCALE}
            height={6 * SCALE}
            fill="#111827"
            stroke="#334155"
            strokeWidth={2}
          />

          {/* Doorway corridors */}
          <rect
            x={12 * SCALE - 5}
            y={toSvg(0, 4.5)[1]}
            width={10}
            height={2.5 * SCALE}
            fill="#0f172a"
          />
          <rect
            x={1.5 * SCALE}
            y={toSvg(0, 8)[1] - 5}
            width={2.5 * SCALE}
            height={10}
            fill="#0f172a"
          />

          {/* Zone labels */}
          <text x={12} y={toSvg(0, 7.3)[1]} fill="#64748b" fontSize={12} fontFamily="monospace">
            ROOM_MECH_A (Chiller &amp; Hydronic Pumps)
          </text>
          <text
            x={12 * SCALE + 12}
            y={toSvg(0, 7.3)[1]}
            fill="#64748b"
            fontSize={12}
            fontFamily="monospace"
          >
            ROOM_MECH_B (HVAC / AHUs)
          </text>
          <text x={12} y={toSvg(0, 13.3)[1]} fill="#64748b" fontSize={12} fontFamily="monospace">
            ROOM_ELEC_C (UPS / MDB)
          </text>

          {/* Charging Dock */}
          <rect
            x={dockX - 9}
            y={dockY - 9}
            width={18}
            height={18}
            rx={3}
            fill="#064e3b"
            stroke="#10b981"
            strokeWidth={1.5}
          />
          <text x={dockX + 14} y={dockY + 4} fill="#34d399" fontSize={9} fontFamily="monospace">
            DOCK
          </text>

          {/* Assets */}
          {Object.entries(ASSET_COORDS).map(([code, [ax, ay]]) => {
            const [sx, sy] = toSvg(ax, ay);
            const inc = openMap.get(code);
            const fill = inc ? "#991b1b" : "#1e293b";
            const stroke = inc ? "#f87171" : "#38bdf8";
            return (
              <g key={code}>
                <circle cx={sx} cy={sy} r={8} fill={fill} stroke={stroke} strokeWidth={2} />
                <text
                  x={sx}
                  y={sy - 12}
                  textAnchor="middle"
                  fill={inc ? "#fca5a5" : "#cbd5e1"}
                  fontSize={9}
                  fontFamily="monospace"
                >
                  {code}
                </text>
              </g>
            );
          })}

          {/* ROVER-01 marker with live heading */}
          {rover && (
            <g transform={`translate(${roverSvgX}, ${roverSvgY}) rotate(${headingDeg})`}>
              <circle
                cx={0}
                cy={0}
                r={11}
                fill={rover.e_stop_active ? "#dc2626" : "#14b8a6"}
                fillOpacity={0.28}
                stroke={rover.e_stop_active ? "#f87171" : "#2dd4bf"}
                strokeWidth={2}
              />
              <polygon points="9,0 -6,-6 -3,0 -6,6" fill={rover.e_stop_active ? "#fca5a5" : "#5eead4"} />
            </g>
          )}
        </svg>
      </div>
    </section>
  );
}

