"use client";

import type { RobotItem } from "@/lib/types";
import { OctagonAlert, SlidersHorizontal } from "lucide-react";

export const RBAC_USERS = [
  { username: "eng_anita", label: "eng_anita · DUTY_ENG" },
  { username: "admin_ops", label: "admin_ops · ADMIN" },
  { username: "tech_ravi", label: "tech_ravi · TECH" },
];

function roverBadgeStyle(rover: RobotItem): string {
  if (
    rover.e_stop_active ||
    rover.status === "RETURN_FAILED" ||
    rover.status === "SAFE_HALTED"
  ) {
    return "border-[#EF4444]/60 bg-[#EF4444]/10 text-[#EF4444]";
  }
  if (rover.status === "OFFLINE") {
    return "border-[#24242B] bg-[#17171C] text-[#71717A]";
  }
  if (
    rover.status === "NAVIGATING" ||
    rover.status === "INSPECTING" ||
    rover.status === "RETURNING"
  ) {
    return "border-[#38BDF8]/50 bg-[#38BDF8]/10 text-[#38BDF8]";
  }
  if (rover.status === "DOCKED" || rover.status === "IDLE") {
    return "border-[#10B981]/50 bg-[#10B981]/10 text-[#10B981]";
  }
  return "border-[#F59E0B]/50 bg-[#F59E0B]/10 text-[#F59E0B]";
}

export function CommandStrip({
  wsConnected,
  aiMode,
  rover,
  estopBusy,
  onToggleEstop,
  selectedActor,
  onSelectActor,
  onOpenFaultDrawer,
}: {
  wsConnected: boolean;
  aiMode: string;
  rover: RobotItem | undefined;
  estopBusy: boolean;
  onToggleEstop: () => void;
  selectedActor: string;
  onSelectActor: (username: string) => void;
  onOpenFaultDrawer: () => void;
}) {
  const rx = rover?.pose?.x ?? 0.5;
  const ry = rover?.pose?.y ?? 0.5;
  const estopActive = Boolean(rover?.e_stop_active);

  return (
    <header className="flex h-12 shrink-0 items-center justify-between gap-2 overflow-x-auto border-b border-[#24242B] bg-[#101013] px-3">
      {/* Left: Brand + live link + AI mode + provenance */}
      <div className="flex shrink-0 items-center gap-2.5">
        <div className="flex items-center gap-2">
          <svg
            width="20"
            height="20"
            viewBox="0 0 20 20"
            fill="none"
            aria-hidden="true"
            className="shrink-0"
          >
            <rect
              x="1"
              y="1"
              width="18"
              height="18"
              rx="3"
              stroke="#363640"
              strokeWidth="1.25"
            />
            <path
              d="M5 10h2.5l1.5-3.5 2 7 1.5-3.5H15"
              stroke="#10B981"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          <span className="whitespace-nowrap font-mono text-xs font-semibold tracking-wider text-[#F4F4F5]">
            CAREOPS <span className="text-[#71717A]">{"//"}</span> MEP SRE
          </span>
        </div>

        <span className="h-4 w-px bg-[#24242B]" aria-hidden="true" />

        <span
          className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded border px-2 py-0.5 font-mono text-[10px] font-medium tracking-wide tabular-nums ${
            wsConnected
              ? "border-[#10B981]/40 bg-[#10B981]/10 text-[#10B981]"
              : "border-[#F59E0B]/40 bg-[#F59E0B]/10 text-[#F59E0B]"
          }`}
        >
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              wsConnected ? "animate-live-dot bg-[#10B981]" : "bg-[#F59E0B]"
            }`}
          />
          {wsConnected ? "WS LIVE" : "POLLING"}
        </span>

        <span
          className="hidden whitespace-nowrap rounded border border-[#24242B] bg-[#17171C] px-2 py-0.5 font-mono text-[10px] text-[#A1A1AA] sm:inline-flex"
          title={`Backend AI reasoning mode: ${aiMode}`}
        >
          AI:{aiMode}
        </span>

        <span className="hidden whitespace-nowrap rounded border border-[#24242B] bg-[#09090B] px-1.5 py-0.5 font-mono text-[10px] text-[#71717A] xl:inline-flex">
          SYNTHETIC_TWIN
        </span>
      </div>

      {/* Right cluster: Rover chip + Actor + Fault Simulator + E-Stop */}
      <div className="flex shrink-0 items-center gap-2">
        {rover && (
          <div className="hidden items-center gap-2 rounded border border-[#24242B] bg-[#09090B] px-2 py-1 font-mono text-[10px] tabular-nums md:flex">
            <span className="font-semibold text-[#F4F4F5]">{rover.robot_code}</span>
            <span
              className={`rounded border px-1.5 py-0.25 font-semibold leading-4 ${roverBadgeStyle(rover)}`}
            >
              {rover.status}
            </span>
            <span className="text-[#A1A1AA]">{rover.battery_pct.toFixed(0)}%</span>
            <span className="hidden text-[#71717A] xl:inline">
              ({rx.toFixed(2)}, {ry.toFixed(2)})
            </span>
          </div>
        )}

        <label className="flex items-center gap-1.5">
          <span className="sr-only">Active RBAC actor</span>
          <select
            id="rbac-actor"
            value={selectedActor}
            onChange={(e) => onSelectActor(e.target.value)}
            className="h-7 rounded border border-[#24242B] bg-[#17171C] px-2 font-mono text-[11px] text-[#F4F4F5] outline-none transition-colors hover:border-[#363640] focus:border-[#38BDF8]"
          >
            {RBAC_USERS.map((u) => (
              <option key={u.username} value={u.username} className="bg-[#101013]">
                {u.label}
              </option>
            ))}
          </select>
        </label>

        <button
          type="button"
          onClick={onOpenFaultDrawer}
          className="inline-flex h-7 items-center gap-1.5 whitespace-nowrap rounded border border-[#24242B] bg-[#17171C] px-2.5 text-[11px] font-medium text-[#F4F4F5] transition-colors hover:border-[#363640] hover:bg-[#1E1E24]"
        >
          <SlidersHorizontal className="h-3.5 w-3.5 text-[#A1A1AA]" />
          <span className="hidden sm:inline">Fault Simulator</span>
          <span className="sm:hidden">Sim</span>
        </button>

        <button
          type="button"
          disabled={estopBusy || !rover}
          onClick={onToggleEstop}
          className={`inline-flex h-7 items-center gap-1.5 whitespace-nowrap rounded border px-2.5 font-mono text-[11px] font-semibold tracking-wide transition-colors disabled:opacity-40 ${
            estopActive
              ? "border-[#10B981]/70 bg-[#10B981]/15 text-[#10B981] hover:bg-[#10B981]/25"
              : "border-[#EF4444]/80 bg-[#EF4444] text-[#09090B] hover:bg-[#DC2626] hover:text-white"
          }`}
        >
          <OctagonAlert className="h-3.5 w-3.5" />
          {estopActive ? "RELEASE E-STOP" : "ROVER E-STOP"}
        </button>
      </div>
    </header>
  );
}

