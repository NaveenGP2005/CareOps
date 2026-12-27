"use client";

import { injectFault, resetFaults } from "@/lib/api";
import { RotateCcw, X } from "lucide-react";
import { useEffect, useState } from "react";

interface ScenarioItem {
  id: string;
  label: string;
  desc: string;
  advance: number;
  tone: "critical" | "warning" | "nominal";
}

const SCENARIO_GROUPS: Array<{ title: string; items: ScenarioItem[] }> = [
  {
    title: "Faults",
    items: [
      {
        id: "GRADUAL_BEARING_DEGRADATION",
        label: "Gradual Bearing Degradation",
        desc: "Advects CHW-PUMP-01 into ISO Zone C/D wear with thermal rise.",
        advance: 70,
        tone: "critical",
      },
      {
        id: "SUDDEN_BREAKDOWN",
        label: "Sudden Breakdown (Zone D)",
        desc: "Immediate catastrophic mechanical failure on CHW-PUMP-01.",
        advance: 1,
        tone: "critical",
      },
      {
        id: "CONCURRENT_INCIDENTS",
        label: "Concurrent SEV-1 + SEV-3",
        desc: "Fires overlapping incidents to exercise rover priority preemption.",
        advance: 1,
        tone: "critical",
      },
    ],
  },
  {
    title: "False Positives",
    items: [
      {
        id: "SENSOR_THERMAL_DRIFT",
        label: "Sensor Thermal Drift (+35°C)",
        desc: "Biases fixed sensor high while true housing heat stays normal.",
        advance: 2,
        tone: "warning",
      },
      {
        id: "STARTUP_TRANSIENT",
        label: "Startup Transient",
        desc: "Inrush vibration spike suppressed outside RUNNING_STEADY.",
        advance: 0,
        tone: "warning",
      },
    ],
  },
  {
    title: "Recovery",
    items: [
      {
        id: "EQUIPMENT_RECOVERY",
        label: "Equipment Recovery",
        desc: "Cools bearing and clears wear so the 60s gate can pass.",
        advance: 0,
        tone: "nominal",
      },
      {
        id: "NORMAL",
        label: "Normal Baseline",
        desc: "Returns CHW-PUMP-01 immediately to healthy steady operation.",
        advance: 1,
        tone: "nominal",
      },
    ],
  },
];

const DOT_COLOR = {
  critical: "bg-[#EF4444]",
  warning: "bg-[#F59E0B]",
  nominal: "bg-[#10B981]",
};

export function FaultInjectionPanel({
  open,
  onClose,
  onTriggered,
}: {
  open: boolean;
  onClose: () => void;
  onTriggered: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; isError?: boolean } | null>(null);

  useEffect(() => {
    if (!open) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  async function runInject(profile: string, advance: number) {
    setBusy(true);
    setMessage(null);
    try {
      await injectFault({ profile, asset_id: "CHW-PUMP-01", advance_ticks: advance });
      setMessage({ text: `Injected ${profile} on CHW-PUMP-01.` });
      onTriggered();
    } catch (err) {
      setMessage({
        text: err instanceof Error ? err.message : "Injection failed",
        isError: true,
      });
    } finally {
      setBusy(false);
    }
  }

  async function runReset() {
    setBusy(true);
    setMessage(null);
    try {
      await resetFaults();
      setMessage({ text: "Simulator reset to NORMAL baseline." });
      onTriggered();
    } catch (err) {
      setMessage({
        text: err instanceof Error ? err.message : "Reset failed",
        isError: true,
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-[#09090B]/70" onClick={onClose}>
      <aside
        className="flex h-full w-full max-w-sm flex-col border-l border-[#24242B] bg-[#101013]"
        onClick={(e) => e.stopPropagation()}
        aria-label="Fault Simulator Drawer"
      >
        <div className="flex h-12 shrink-0 items-center justify-between border-b border-[#24242B] px-4">
          <div>
            <div className="font-mono text-xs font-semibold uppercase tracking-wider text-[#F4F4F5]">
              Fault Simulator
            </div>
            <div className="font-mono text-[9px] text-[#71717A]">
              DIGITAL TWIN · TARGET CHW-PUMP-01
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded border border-[#24242B] bg-[#17171C] p-1 text-[#A1A1AA] transition-colors hover:border-[#363640] hover:text-[#F4F4F5]"
            aria-label="Close Fault Simulator"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-4">
          <button
            type="button"
            disabled={busy}
            onClick={() => void runReset()}
            className="flex h-9 w-full items-center justify-center gap-2 rounded border border-[#24242B] bg-[#17171C] font-mono text-[11px] font-semibold text-[#F4F4F5] transition-colors hover:border-[#363640] disabled:opacity-40"
          >
            <RotateCcw className="h-3.5 w-3.5 text-[#10B981]" /> Reset All Assets to Normal
          </button>

          {message && (
            <div
              className={`rounded border px-2.5 py-2 font-mono text-[10px] ${
                message.isError
                  ? "border-[#EF4444]/40 bg-[#EF4444]/10 text-[#EF4444]"
                  : "border-[#10B981]/40 bg-[#10B981]/10 text-[#10B981]"
              }`}
            >
              {message.text}
            </div>
          )}

          {SCENARIO_GROUPS.map((group) => (
            <div key={group.title}>
              <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-[0.14em] text-[#71717A]">
                {group.title}
              </div>
              <div className="space-y-1.5">
                {group.items.map((item) => (
                  <button
                    type="button"
                    key={item.id}
                    disabled={busy}
                    onClick={() => void runInject(item.id, item.advance)}
                    className="block w-full rounded border border-[#24242B] bg-[#09090B] px-3 py-2 text-left transition-colors hover:border-[#363640] hover:bg-[#17171C] disabled:opacity-40"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#F4F4F5]">
                        <span className={`h-1.5 w-1.5 rounded-full ${DOT_COLOR[item.tone]}`} />
                        {item.label}
                      </span>
                    </div>
                    <p className="mt-1 text-[11px] leading-snug text-[#A1A1AA]">{item.desc}</p>
                    <div className="mt-1 font-mono text-[9px] text-[#52525B]">{item.id}</div>
                  </button>
                ))}
              </div>
            </div>
          ))}
        </div>
      </aside>
    </div>
  );
}
