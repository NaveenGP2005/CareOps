"use client";

import { injectFault, resetFaults } from "@/lib/api";
import { RotateCcw, Zap } from "lucide-react";
import { useState } from "react";

const PROFILES = [
  { id: "NORMAL", label: "Normal Baseline", advance: 1 },
  { id: "GRADUAL_BEARING_DEGRADATION", label: "Gradual Bearing Degradation", advance: 70 },
  { id: "SUDDEN_BREAKDOWN", label: "Sudden Breakdown (Zone D)", advance: 1 },
  { id: "SENSOR_THERMAL_DRIFT", label: "Sensor Thermal Drift (+35°C)", advance: 2 },
  { id: "STARTUP_TRANSIENT", label: "Startup Transient (Suppressed)", advance: 0 },
  { id: "EQUIPMENT_RECOVERY", label: "Equipment Recovery", advance: 0 },
  { id: "CONCURRENT_INCIDENTS", label: "Concurrent SEV-1 + SEV-3", advance: 1 },
];

export function FaultInjectionPanel({ onTriggered }: { onTriggered: () => void }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function runInject(profile: string, advance: number) {
    setBusy(true);
    setMessage(null);
    try {
      await injectFault({ profile, asset_id: "CHW-PUMP-01", advance_ticks: advance });
      setMessage(`Injected ${profile} on CHW-PUMP-01.`);
      onTriggered();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Injection failed");
    } finally {
      setBusy(false);
    }
  }

  async function runReset() {
    setBusy(true);
    setMessage(null);
    try {
      await resetFaults();
      setMessage("Simulator reset to NORMAL baseline.");
      onTriggered();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Reset failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Zap className="h-4 w-4 text-violet-400" />
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
            Dev Fault Injection (Digital Twin)
          </h2>
        </div>
        <button
          disabled={busy}
          onClick={runReset}
          className="flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-700 disabled:opacity-50"
        >
          <RotateCcw className="h-3.5 w-3.5" /> Reset All
        </button>
      </div>

      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {PROFILES.map((p) => (
          <button
            key={p.id}
            disabled={busy}
            onClick={() => runInject(p.id, p.advance)}
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-left text-xs text-slate-200 transition hover:border-violet-500/70 hover:bg-slate-900 disabled:opacity-50"
          >
            <div className="font-semibold">{p.label}</div>
            <div className="font-mono text-[10px] text-slate-500">{p.id}</div>
          </button>
        ))}
      </div>

      {message && <p className="mt-2.5 font-mono text-xs text-violet-300">{message}</p>}
    </section>
  );
}

