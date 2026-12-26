"use client";

import { AIBriefingCard } from "@/components/AIBriefingCard";
import {
  API_BASE,
  completeWorkOrder,
  decideApproval,
  getPostmortem,
  runInvestigation,
} from "@/lib/api";
import type { AIInvestigationReport, IncidentDetail } from "@/lib/types";
import { BrainCircuit, Check, FileText, ShieldAlert, Wrench, X } from "lucide-react";
import { useState } from "react";

const USERS = [
  { username: "eng_anita", label: "eng_anita (DUTY_ENGINEER)" },
  { username: "admin_ops", label: "admin_ops (ADMIN)" },
  { username: "tech_ravi", label: "tech_ravi (TECHNICIAN)" },
];

export function IncidentsPanel({
  incidents,
  onRefresh,
}: {
  incidents: IncidentDetail[];
  onRefresh: () => void;
}) {
  const [selectedUser, setSelectedUser] = useState("eng_anita");
  const [signoffBy, setSignoffBy] = useState("eng_anita");
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [postmortemMd, setPostmortemMd] = useState<{ title: string; md: string } | null>(null);

  async function handleDecision(token: string, decision: "APPROVE" | "REJECT", incNum: string) {
    setBusyId(incNum);
    setError(null);
    setFeedback(null);
    try {
      const res = await decideApproval(token, { decision, username: selectedUser });
      setFeedback(
        `${incNum}: ${decision} succeeded (state=${String(res.incident_state)}` +
          (res.work_order_code ? `, WO=${String(res.work_order_code)}` : "") +
          ")"
      );
      onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval failed");
    } finally {
      setBusyId(null);
    }
  }

  async function handleCompleteWo(woCode: string, incNum: string) {
    setBusyId(woCode);
    setError(null);
    setFeedback(null);
    try {
      await completeWorkOrder(woCode, { human_signoff_by: signoffBy });
      setFeedback(`${incNum}: Work order ${woCode} signed off. Recovery gate active (60s / 12 ticks).`);
      onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Work order completion failed");
    } finally {
      setBusyId(null);
    }
  }

  async function handleLoadPostmortem(incId: string, incNum: string) {
    setError(null);
    try {
      const res = await getPostmortem(incId);
      setPostmortemMd({ title: res.incident_number, md: res.markdown });
    } catch (err) {
      setError(err instanceof Error ? err.message : `Failed to load postmortem for ${incNum}`);
    }
  }

  async function handleInvestigate(
    incId: string,
    incNum: string,
    passType: "INITIAL" | "POST_INSPECTION"
  ) {
    setBusyId(`inv-${incId}`);
    setError(null);
    setFeedback(null);
    try {
      const report = await runInvestigation(incId, { pass_type: passType });
      setFeedback(
        `${incNum}: Investigation complete (${report.investigation_mode} -> ${report.recommended_next_step})`
      );
      onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : `Investigation failed for ${incNum}`);
    } finally {
      setBusyId(null);
    }
  }

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ShieldAlert className="h-4 w-4 text-amber-400" />
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
            Incidents, RBAC Approvals & Recovery Gate
          </h2>
        </div>
        <div className="flex items-center gap-2 text-xs">
          <label htmlFor="rbac-user" className="text-slate-400">
            Actor:
          </label>
          <select
            id="rbac-user"
            value={selectedUser}
            onChange={(e) => setSelectedUser(e.target.value)}
            className="rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-xs text-slate-200"
          >
            {USERS.map((u) => (
              <option key={u.username} value={u.username}>
                {u.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      {feedback && (
        <div className="mb-3 rounded border border-emerald-700/60 bg-emerald-950/50 px-3 py-2 text-xs text-emerald-200">
          {feedback}
        </div>
      )}
      {error && (
        <div className="mb-3 rounded border border-red-700/60 bg-red-950/50 px-3 py-2 text-xs text-red-200">
          {error}
        </div>
      )}

      {incidents.length === 0 ? (
        <div className="rounded-lg border border-dashed border-slate-700 py-8 text-center text-xs text-slate-400">
          No incidents recorded yet. Inject a fault below to trigger the deterministic M2 SRE loop.
        </div>
      ) : (
        <div className="space-y-3">
          {incidents.map((inc) => {
            const approval = inc.pending_approval;
            const activeWo = inc.work_orders[0];
            const rec = inc.recovery;
            const pct = rec
              ? Math.min(
                  100,
                  Math.round(
                    (rec.consecutive_good_readings / Math.max(1, rec.required_good_readings)) * 100
                  )
                )
              : 0;

            return (
              <div
                key={inc.id}
                className="rounded-lg border border-slate-800 bg-slate-950/70 p-3.5 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono font-bold text-slate-100">{inc.incident_number}</span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-200">
                      {inc.asset_code}
                    </span>
                    <span
                      className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                        inc.severity === "SEV-1"
                          ? "bg-red-900/70 text-red-200"
                          : inc.severity === "SEV-2"
                            ? "bg-amber-900/70 text-amber-200"
                            : "bg-sky-900/70 text-sky-200"
                      }`}
                    >
                      {inc.severity}
                    </span>
                  </div>
                  <div className="flex items-center gap-2 font-mono text-[11px]">
                    <span className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-emerald-300">
                      {inc.state}
                    </span>
                    <span className="text-slate-500">v{inc.version}</span>
                  </div>
                </div>

                {typeof inc.ai_summary?.briefing_summary === "string" && (
                  <p className="mt-2 text-slate-300">{inc.ai_summary.briefing_summary}</p>
                )}

                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <button
                    disabled={busyId === `inv-${inc.id}`}
                    onClick={() => void handleInvestigate(inc.id, inc.incident_number, "INITIAL")}
                    className="flex items-center gap-1 rounded border border-indigo-700/60 bg-indigo-950/60 px-2 py-1 text-[11px] font-medium text-indigo-200 hover:bg-indigo-900/60 disabled:opacity-50"
                  >
                    <BrainCircuit className="h-3.5 w-3.5" /> Run Investigation
                  </button>
                  <button
                    disabled={busyId === `inv-${inc.id}`}
                    onClick={() =>
                      void handleInvestigate(inc.id, inc.incident_number, "POST_INSPECTION")
                    }
                    className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-50"
                  >
                    Pass 2 (Post-Inspection)
                  </button>
                </div>

                {Boolean(inc.ai_summary?.ai_report) && (
                  <AIBriefingCard
                    report={inc.ai_summary.ai_report as unknown as AIInvestigationReport}
                  />
                )}

                {/* Rover Inspection Evidence */}
                {inc.inspection_reports && inc.inspection_reports.length > 0 && (
                  <div className="mt-3 rounded-lg border border-teal-800/50 bg-teal-950/20 p-2.5 text-[11px]">
                    <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-teal-200">
                        ROVER-01 Inspection Evidence
                      </span>
                      <span className="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-teal-300">
                        {inc.inspection_reports[0].data_origin}
                      </span>
                    </div>
                    <div className="grid grid-cols-2 gap-2 font-mono text-[10px] text-slate-200 sm:grid-cols-4">
                      <span>IR Max: {inc.inspection_reports[0].thermal_max_c.toFixed(1)}°C</span>
                      <span>Delta: {inc.inspection_reports[0].thermal_delta_c.toFixed(1)}°C</span>
                      <span>Acoustic: {inc.inspection_reports[0].acoustic_score.toFixed(2)}</span>
                      <span>Pose Err: {inc.inspection_reports[0].pose_error_m.toFixed(2)} m</span>
                    </div>
                    {(inc.inspection_reports[0].artifacts?.thermal_image_uri ||
                      inc.inspection_reports[0].artifacts?.rgb_image_uri) && (
                      <div className="mt-2 flex flex-wrap gap-2">
                        {inc.inspection_reports[0].artifacts?.thermal_image_uri && (
                          /* eslint-disable-next-line @next/next/no-img-element */
                          <img
                            src={`${API_BASE}${inc.inspection_reports[0].artifacts.thermal_image_uri}`}
                            alt="Thermal IR snapshot"
                            className="h-24 w-36 rounded border border-slate-700 object-cover"
                          />
                        )}
                        {inc.inspection_reports[0].artifacts?.rgb_image_uri && (
                          /* eslint-disable-next-line @next/next/no-img-element */
                          <img
                            src={`${API_BASE}${inc.inspection_reports[0].artifacts.rgb_image_uri}`}
                            alt="RGB snapshot"
                            className="h-24 w-36 rounded border border-slate-700 object-cover"
                          />
                        )}
                      </div>
                    )}
                  </div>
                )}

                {/* Correlated Evidence */}
                {inc.evidence.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {inc.evidence.slice(0, 4).map((ev) => (
                      <span
                        key={ev.id}
                        className="rounded border border-slate-800 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-slate-300"
                      >
                        {String(ev.payload.rule_id ?? ev.evidence_type)}:{" "}
                        {String(ev.payload.value ?? "")}
                      </span>
                    ))}
                  </div>
                )}

                {/* RBAC Approval Controls */}
                {inc.state === "AWAITING_APPROVAL" && approval?.demo_token && (
                  <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded border border-amber-700/50 bg-amber-950/20 p-2.5">
                    <div className="text-[11px] text-amber-200">
                      Requires <span className="font-mono font-bold">{approval.required_role}</span>{" "}
                      approval (token hashed in DB)
                    </div>
                    <div className="flex gap-2">
                      <button
                        disabled={busyId === inc.incident_number}
                        onClick={() =>
                          handleDecision(approval.demo_token!, "APPROVE", inc.incident_number)
                        }
                        className="flex items-center gap-1 rounded bg-emerald-600 px-2.5 py-1 font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                      >
                        <Check className="h-3.5 w-3.5" /> Approve
                      </button>
                      <button
                        disabled={busyId === inc.incident_number}
                        onClick={() =>
                          handleDecision(approval.demo_token!, "REJECT", inc.incident_number)
                        }
                        className="flex items-center gap-1 rounded bg-red-600 px-2.5 py-1 font-medium text-white hover:bg-red-500 disabled:opacity-50"
                      >
                        <X className="h-3.5 w-3.5" /> Reject
                      </button>
                    </div>
                  </div>
                )}

                {/* Work Order Completion Form */}
                {inc.state === "MAINTENANCE_IN_PROGRESS" && activeWo && (
                  <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded border border-sky-700/50 bg-sky-950/20 p-2.5">
                    <div className="flex items-center gap-1.5 text-sky-200">
                      <Wrench className="h-3.5 w-3.5" />
                      <span className="font-mono">{activeWo.work_order_code}</span>
                      <span className="text-slate-400">({activeWo.action_type})</span>
                    </div>
                    <div className="flex items-center gap-2">
                      <input
                        value={signoffBy}
                        onChange={(e) => setSignoffBy(e.target.value)}
                        placeholder="Sign-off engineer"
                        className="w-32 rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono text-[11px]"
                      />
                      <button
                        disabled={busyId === activeWo.work_order_code || !signoffBy.trim()}
                        onClick={() => handleCompleteWo(activeWo.work_order_code, inc.incident_number)}
                        className="rounded bg-sky-600 px-2.5 py-1 font-medium text-white hover:bg-sky-500 disabled:opacity-50"
                      >
                        Complete WO
                      </button>
                    </div>
                  </div>
                )}

                {/* Recovery Verification Progress Bar */}
                {(inc.state === "VERIFYING_RECOVERY" || (inc.state === "CLOSED" && rec)) && rec && (
                  <div className="mt-3 rounded border border-emerald-800/50 bg-emerald-950/20 p-2.5">
                    <div className="mb-1 flex items-center justify-between font-mono text-[11px]">
                      <span className="text-emerald-300">
                        Recovery Gate: {rec.consecutive_good_readings} /{" "}
                        {rec.required_good_readings} clean ticks ({rec.window_required_sec}s)
                      </span>
                      <span className="text-slate-400">
                        Failed windows: {rec.failed_window_count} / 3
                      </span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded bg-slate-800">
                      <div
                        className="h-full bg-emerald-500 transition-all"
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>
                )}

                {/* Postmortem Button */}
                {inc.postmortem_available && (
                  <div className="mt-3 flex justify-end">
                    <button
                      onClick={() => handleLoadPostmortem(inc.id, inc.incident_number)}
                      className="flex items-center gap-1 rounded border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] text-slate-200 hover:bg-slate-800"
                    >
                      <FileText className="h-3.5 w-3.5 text-emerald-400" /> View NABH Postmortem
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {postmortemMd && (
        <div className="mt-4 rounded-lg border border-slate-700 bg-slate-950 p-3">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="font-mono text-xs font-bold text-emerald-300">
              NABH Postmortem — {postmortemMd.title}
            </h3>
            <button
              onClick={() => setPostmortemMd(null)}
              className="text-xs text-slate-400 hover:text-slate-200"
            >
              Close
            </button>
          </div>
          <pre className="max-h-72 overflow-auto whitespace-pre-wrap font-mono text-[11px] leading-relaxed text-slate-200">
            {postmortemMd.md}
          </pre>
        </div>
      )}
    </section>
  );
}

