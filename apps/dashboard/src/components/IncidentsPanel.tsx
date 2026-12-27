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
import { Check, CheckCircle2, FileText, Mic, Play, Wrench, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

const FSM_STAGES = [
  { key: "DETECTED", label: "DETECT" },
  { key: "TRIAGING", label: "TRIAGE" },
  { key: "ROVER", label: "ROVER" },
  { key: "AWAITING_APPROVAL", label: "APPROVE" },
  { key: "MAINTENANCE_IN_PROGRESS", label: "MAINT" },
  { key: "VERIFYING_RECOVERY", label: "60s GATE" },
  { key: "CLOSED", label: "CLOSED" },
];

function stateToStageIndex(state: string): number {
  switch (state) {
    case "DETECTED":
      return 0;
    case "TRIAGING":
      return 1;
    case "DISPATCHING_ROVER":
    case "INSPECTING":
    case "RE_INVESTIGATING":
      return 2;
    case "AWAITING_APPROVAL":
    case "ESCALATED":
      return 3;
    case "MAINTENANCE_IN_PROGRESS":
      return 4;
    case "VERIFYING_RECOVERY":
      return 5;
    case "CLOSED":
      return 6;
    default:
      return 0;
  }
}

export function IncidentsPanel({
  incidents,
  selectedActor,
  onRefresh,
}: {
  incidents: IncidentDetail[];
  selectedActor: string;
  onRefresh: () => void;
}) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [signoffBy, setSignoffBy] = useState(selectedActor);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [postmortemMd, setPostmortemMd] = useState<{ title: string; md: string } | null>(null);
  const [lightboxImg, setLightboxImg] = useState<{ src: string; alt: string } | null>(null);

  useEffect(() => {
    setSignoffBy(selectedActor);
  }, [selectedActor]);

  // Keep valid selection, auto-select newest active incident if none chosen
  const activeIncident = useMemo(() => {
    if (incidents.length === 0) return null;
    if (selectedId) {
      const found = incidents.find((i) => i.id === selectedId);
      if (found) return found;
    }
    const firstOpen = incidents.find(
      (i) => i.state !== "CLOSED" && i.state !== "FALSE_POSITIVE" && i.state !== "REJECTED"
    );
    return firstOpen ?? incidents[0];
  }, [incidents, selectedId]);

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setLightboxImg(null);
        setPostmortemMd(null);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  async function handleDecision(token: string, decision: "APPROVE" | "REJECT", incNum: string) {
    setBusyId(incNum);
    setError(null);
    setFeedback(null);
    try {
      const res = await decideApproval(token, { decision, username: selectedActor });
      setFeedback(
        `${incNum}: ${decision} -> ${String(res.incident_state)}` +
          (res.work_order_code ? ` (${String(res.work_order_code)})` : "")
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
      setFeedback(`${incNum}: ${woCode} signed off -> 60s recovery gate active`);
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
        `${incNum}: ${passType} complete -> ${report.investigation_mode} (${report.recommended_next_step})`
      );
      onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : `Investigation failed for ${incNum}`);
    } finally {
      setBusyId(null);
    }
  }

  const inc = activeIncident;
  const approval = inc?.pending_approval;
  const activeWo = inc?.work_orders[0];
  const rec = inc?.recovery;
  const isTerminalAlt = inc?.state === "FALSE_POSITIVE" || inc?.state === "REJECTED";
  const stageIdx = inc ? stateToStageIndex(inc.state) : 0;

  const voiceNotes = useMemo(() => {
    if (!inc) return [];
    if (inc.voice_notes && inc.voice_notes.length > 0) return inc.voice_notes;
    return inc.evidence
      .filter((ev) => ev.evidence_type === "VOICE_NOTE")
      .map((ev) => ({
        id: ev.id,
        transcript: String(ev.payload.transcript ?? ""),
        duration_sec:
          typeof ev.payload.duration_sec === "number" ? ev.payload.duration_sec : null,
        telegram_user_id:
          typeof ev.payload.telegram_user_id === "number"
            ? ev.payload.telegram_user_id
            : null,
        source_ref_id: ev.source_ref_id,
        data_origin: ev.data_origin,
        captured_at: ev.captured_at,
      }));
  }, [inc]);

  const alarmEvidence = useMemo(
    () => (inc ? inc.evidence.filter((ev) => ev.evidence_type !== "VOICE_NOTE") : []),
    [inc]
  );

  return (
    <aside className="flex w-full shrink-0 flex-col bg-[#101013] lg:h-full lg:w-[430px] lg:border-l lg:border-[#24242B]">
      {/* Header */}
      <div className="flex h-9 shrink-0 items-center justify-between border-b border-[#24242B] px-3">
        <span className="text-[10px] font-semibold uppercase tracking-[0.14em] text-[#71717A]">
          Incident &amp; AI Dossier
        </span>
        <span className="font-mono text-[10px] tabular-nums text-[#71717A]">
          {incidents.length} recorded
        </span>
      </div>

      {/* Incident switcher strip */}
      {incidents.length > 0 && (
        <div className="flex shrink-0 gap-1 overflow-x-auto border-b border-[#24242B] bg-[#09090B] px-2.5 py-2">
          {incidents.map((item) => {
            const isActive = item.id === inc?.id;
            const dotColor =
              item.state === "CLOSED"
                ? "bg-[#10B981]"
                : item.state === "FALSE_POSITIVE" || item.state === "REJECTED"
                  ? "bg-[#71717A]"
                  : item.severity === "SEV-1"
                    ? "bg-[#EF4444]"
                    : "bg-[#F59E0B]";
            return (
              <button
                type="button"
                key={item.id}
                onClick={() => {
                  setSelectedId(item.id);
                  setFeedback(null);
                  setError(null);
                }}
                className={`inline-flex shrink-0 items-center gap-1.5 rounded border px-2 py-1 font-mono text-[10px] transition-colors ${
                  isActive
                    ? "border-[#363640] bg-[#17171C] font-semibold text-[#F4F4F5]"
                    : "border-[#24242B] bg-[#101013] text-[#A1A1AA] hover:border-[#363640]"
                }`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${dotColor}`} />
                {item.incident_number.replace("INC-2026-", "")}
              </button>
            );
          })}
        </div>
      )}

      {/* Main scrollable dossier body */}
      <div className="flex-1 overflow-y-auto p-3">
        {feedback && (
          <div className="mb-2.5 rounded border border-[#10B981]/40 bg-[#10B981]/10 px-2.5 py-1.5 font-mono text-[10px] text-[#10B981]">
            {feedback}
          </div>
        )}
        {error && (
          <div className="mb-2.5 rounded border border-[#EF4444]/40 bg-[#EF4444]/10 px-2.5 py-1.5 font-mono text-[10px] text-[#EF4444]">
            {error}
          </div>
        )}

        {!inc ? (
          <div className="flex h-full min-h-[260px] flex-col items-center justify-center rounded border border-[#24242B] bg-[#09090B] px-6 text-center">
            <CheckCircle2 className="mb-3 h-7 w-7 text-[#10B981]" />
            <div className="font-mono text-[11px] font-semibold uppercase tracking-[0.12em] text-[#F4F4F5]">
              All Plant Systems Nominal
            </div>
            <div className="mt-1 font-mono text-[10px] text-[#71717A]">
              MONITORING 40 CHANNELS · 3 ZONES · ZERO ACTIVE INCIDENTS
            </div>
          </div>
        ) : (
          <div className="space-y-3">
            {/* Incident identity strip */}
            <div className="rounded border border-[#24242B] bg-[#09090B] p-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  <span className="font-mono text-xs font-bold tabular-nums text-[#F4F4F5]">
                    {inc.incident_number}
                  </span>
                  <span
                    className={`rounded border px-1.5 py-0.5 font-mono text-[9px] font-semibold ${
                      inc.severity === "SEV-1"
                        ? "border-[#EF4444]/50 bg-[#EF4444]/10 text-[#EF4444]"
                        : "border-[#F59E0B]/50 bg-[#F59E0B]/10 text-[#F59E0B]"
                    }`}
                  >
                    {inc.severity}
                  </span>
                </div>
                <span className="font-mono text-[10px] tabular-nums text-[#71717A]">
                  {inc.asset_code} · v{inc.version}
                </span>
              </div>

              {/* Horizontal 7-stage FSM stepper */}
              <div className="mt-2.5">
                {isTerminalAlt ? (
                  <div className="flex items-center justify-between rounded border border-[#24242B] bg-[#17171C] px-2 py-1 font-mono text-[10px]">
                    <span className="text-[#A1A1AA]">TERMINAL STATE</span>
                    <span className="font-semibold text-[#F59E0B]">{inc.state}</span>
                  </div>
                ) : (
                  <div className="grid grid-cols-7 gap-0.5">
                    {FSM_STAGES.map((st, idx) => {
                      const done = idx < stageIdx || inc.state === "CLOSED";
                      const active = idx === stageIdx && inc.state !== "CLOSED";
                      return (
                        <div key={st.key} className="flex flex-col items-center gap-1">
                          <div
                            className={`h-1 w-full rounded-sm ${
                              done
                                ? "bg-[#10B981]"
                                : active
                                  ? inc.severity === "SEV-1"
                                    ? "bg-[#EF4444]"
                                    : "bg-[#38BDF8]"
                                  : "bg-[#24242B]"
                            }`}
                          />
                          <span
                            className={`truncate font-mono text-[8px] tracking-tight ${
                              done
                                ? "text-[#10B981]"
                                : active
                                  ? "font-semibold text-[#F4F4F5]"
                                  : "text-[#52525B]"
                            }`}
                          >
                            {st.label}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Compact investigation triggers */}
              <div className="mt-2.5 flex items-center gap-1.5 border-t border-[#24242B] pt-2">
                <button
                  type="button"
                  disabled={busyId === `inv-${inc.id}`}
                  onClick={() => void handleInvestigate(inc.id, inc.incident_number, "INITIAL")}
                  className="inline-flex h-6 flex-1 items-center justify-center gap-1 rounded border border-[#24242B] bg-[#17171C] font-mono text-[10px] font-medium text-[#F4F4F5] transition-colors hover:border-[#363640] disabled:opacity-40"
                >
                  <Play className="h-3 w-3 text-[#38BDF8]" /> Run Investigation
                </button>
                <button
                  type="button"
                  disabled={busyId === `inv-${inc.id}`}
                  onClick={() =>
                    void handleInvestigate(inc.id, inc.incident_number, "POST_INSPECTION")
                  }
                  className="inline-flex h-6 items-center justify-center rounded border border-[#24242B] bg-[#101013] px-2.5 font-mono text-[10px] text-[#A1A1AA] transition-colors hover:border-[#363640] hover:text-[#F4F4F5] disabled:opacity-40"
                >
                  Pass 2
                </button>
              </div>
            </div>

            {/* Structured Monochrome AI Dossier */}
            {Boolean(inc.ai_summary?.ai_report) ? (
              <AIBriefingCard
                report={inc.ai_summary.ai_report as unknown as AIInvestigationReport}
              />
            ) : (
              typeof inc.ai_summary?.briefing_summary === "string" && (
                <div className="rounded border border-[#24242B] bg-[#09090B] p-2.5 text-[11px] leading-relaxed text-[#A1A1AA]">
                  {inc.ai_summary.briefing_summary}
                </div>
              )
            )}

            {/* Rover Physical Evidence Strip */}
            {inc.inspection_reports && inc.inspection_reports.length > 0 && (
              <div className="rounded border border-[#24242B] bg-[#09090B]">
                <div className="flex items-center justify-between border-b border-[#24242B] bg-[#101013] px-2.5 py-1.5">
                  <span className="text-[10px] font-semibold uppercase tracking-[0.12em] text-[#A1A1AA]">
                    Rover Evidence
                  </span>
                  <span className="font-mono text-[9px] text-[#38BDF8]">
                    {inc.inspection_reports[0].data_origin}
                  </span>
                </div>
                <div className="space-y-2 p-2.5">
                  {(inc.inspection_reports[0].artifacts?.thermal_image_uri ||
                    inc.inspection_reports[0].artifacts?.rgb_image_uri) && (
                    <div className="grid grid-cols-2 gap-2">
                      {inc.inspection_reports[0].artifacts?.thermal_image_uri && (
                        <button
                          type="button"
                          onClick={() =>
                            setLightboxImg({
                              src: `${API_BASE}${inc.inspection_reports![0].artifacts.thermal_image_uri}`,
                              alt: `${inc.incident_number} Thermal IR`,
                            })
                          }
                          className="group relative overflow-hidden rounded border border-[#24242B] bg-[#101013] text-left transition-colors hover:border-[#363640]"
                        >
                          {/* eslint-disable-next-line @next/next/no-img-element */}
                          <img
                            src={`${API_BASE}${inc.inspection_reports[0].artifacts.thermal_image_uri}`}
                            alt="Thermal IR snapshot"
                            className="h-24 w-full object-cover"
                          />
                          <span className="block border-t border-[#24242B] px-1.5 py-0.5 font-mono text-[9px] text-[#A1A1AA] group-hover:text-[#F4F4F5]">
                            THERMAL IR
                          </span>
                        </button>
                      )}
                      {inc.inspection_reports[0].artifacts?.rgb_image_uri && (
                        <button
                          type="button"
                          onClick={() =>
                            setLightboxImg({
                              src: `${API_BASE}${inc.inspection_reports![0].artifacts.rgb_image_uri}`,
                              alt: `${inc.incident_number} RGB Camera`,
                            })
                          }
                          className="group relative overflow-hidden rounded border border-[#24242B] bg-[#101013] text-left transition-colors hover:border-[#363640]"
                        >
                          {/* eslint-disable-next-line @next/next/no-img-element */}
                          <img
                            src={`${API_BASE}${inc.inspection_reports[0].artifacts.rgb_image_uri}`}
                            alt="RGB snapshot"
                            className="h-24 w-full object-cover"
                          />
                          <span className="block border-t border-[#24242B] px-1.5 py-0.5 font-mono text-[9px] text-[#A1A1AA] group-hover:text-[#F4F4F5]">
                            RGB VIEW
                          </span>
                        </button>
                      )}
                    </div>
                  )}

                  <div className="grid grid-cols-4 gap-1 font-mono tabular-nums">
                    <div className="rounded border border-[#24242B] bg-[#101013] px-1.5 py-1">
                      <div className="text-[8px] text-[#71717A]">IR MAX</div>
                      <div className="text-[11px] font-semibold text-[#F59E0B]">
                        {inc.inspection_reports[0].thermal_max_c.toFixed(1)}°
                      </div>
                    </div>
                    <div className="rounded border border-[#24242B] bg-[#101013] px-1.5 py-1">
                      <div className="text-[8px] text-[#71717A]">DELTA</div>
                      <div className="text-[11px] font-semibold text-[#F4F4F5]">
                        {inc.inspection_reports[0].thermal_delta_c.toFixed(1)}°
                      </div>
                    </div>
                    <div className="rounded border border-[#24242B] bg-[#101013] px-1.5 py-1">
                      <div className="text-[8px] text-[#71717A]">ACOUSTIC</div>
                      <div className="text-[11px] font-semibold text-[#38BDF8]">
                        {inc.inspection_reports[0].acoustic_score.toFixed(2)}
                      </div>
                    </div>
                    <div className="rounded border border-[#24242B] bg-[#101013] px-1.5 py-1">
                      <div className="text-[8px] text-[#71717A]">POSE ERR</div>
                      <div className="text-[11px] font-semibold text-[#A1A1AA]">
                        {inc.inspection_reports[0].pose_error_m.toFixed(2)}m
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            )}

            {/* Dedicated Field Voice Notes section */}
            {voiceNotes.length > 0 && (
              <div className="rounded border border-[#24242B] bg-[#09090B]">
                <div className="flex items-center justify-between border-b border-[#24242B] bg-[#101013] px-2.5 py-1.5">
                  <span className="inline-flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-[0.12em] text-[#A1A1AA]">
                    <Mic className="h-3 w-3 text-[#38BDF8]" /> Field Voice Notes
                  </span>
                  <span className="font-mono text-[9px] tabular-nums text-[#71717A]">
                    {voiceNotes.length} logged
                  </span>
                </div>
                <div className="space-y-1.5 p-2">
                  {voiceNotes.map((vn) => {
                    const ts = new Date(vn.captured_at).toLocaleTimeString([], {
                      hour: "2-digit",
                      minute: "2-digit",
                      second: "2-digit",
                    });
                    return (
                      <div
                        key={vn.id}
                        className="rounded border border-[#24242B] bg-[#17171C] px-2.5 py-2"
                      >
                        <div className="flex items-center justify-between gap-2 font-mono text-[9px] text-[#71717A]">
                          <span>
                            {vn.telegram_user_id ? `tg:${vn.telegram_user_id}` : "field_operator"}
                            {vn.duration_sec ? ` · ${vn.duration_sec}s` : ""}
                          </span>
                          <span className="tabular-nums">{ts}</span>
                        </div>
                        <p className="mt-1 text-[11px] leading-relaxed text-[#F4F4F5]">
                          &ldquo;{vn.transcript || "(empty transcript)"}&rdquo;
                        </p>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Correlated evidence chips */}
            {alarmEvidence.length > 0 && (
              <div className="flex flex-wrap gap-1">
                {alarmEvidence.slice(0, 6).map((ev) => (
                  <span
                    key={ev.id}
                    className="rounded border border-[#24242B] bg-[#09090B] px-1.5 py-0.5 font-mono text-[9px] tabular-nums text-[#A1A1AA]"
                  >
                    {String(ev.payload.rule_id ?? ev.evidence_type)}
                    {ev.payload.value !== undefined ? `: ${String(ev.payload.value)}` : ""}
                  </span>
                ))}
              </div>
            )}

            {/* RBAC Approval Controls */}
            {inc.state === "AWAITING_APPROVAL" && approval?.demo_token && (
              <div className="rounded border border-[#F59E0B]/50 bg-[#F59E0B]/5 p-2.5">
                <div className="flex items-center justify-between text-[10px]">
                  <span className="font-semibold text-[#F59E0B]">
                    Approval Required · {approval.required_role}
                  </span>
                  <span className="font-mono text-[#A1A1AA]">actor: {selectedActor}</span>
                </div>
                <div className="mt-2 grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    disabled={busyId === inc.incident_number}
                    onClick={() =>
                      void handleDecision(approval.demo_token!, "APPROVE", inc.incident_number)
                    }
                    className="inline-flex h-8 items-center justify-center gap-1.5 rounded bg-[#10B981] font-mono text-[11px] font-semibold text-[#09090B] transition-colors hover:bg-[#059669] hover:text-white disabled:opacity-40"
                  >
                    <Check className="h-3.5 w-3.5" /> APPROVE
                  </button>
                  <button
                    type="button"
                    disabled={busyId === inc.incident_number}
                    onClick={() =>
                      void handleDecision(approval.demo_token!, "REJECT", inc.incident_number)
                    }
                    className="inline-flex h-8 items-center justify-center gap-1.5 rounded border border-[#EF4444]/60 bg-[#EF4444]/15 font-mono text-[11px] font-semibold text-[#EF4444] transition-colors hover:bg-[#EF4444] hover:text-[#09090B] disabled:opacity-40"
                  >
                    <X className="h-3.5 w-3.5" /> REJECT
                  </button>
                </div>
              </div>
            )}

            {/* Work Order Completion */}
            {inc.state === "MAINTENANCE_IN_PROGRESS" && activeWo && (
              <div className="rounded border border-[#38BDF8]/40 bg-[#38BDF8]/5 p-2.5">
                <div className="flex items-center justify-between font-mono text-[10px]">
                  <span className="inline-flex items-center gap-1 font-semibold text-[#38BDF8]">
                    <Wrench className="h-3 w-3" /> {activeWo.work_order_code}
                  </span>
                  <span className="truncate text-[#A1A1AA]">{activeWo.action_type}</span>
                </div>
                <div className="mt-2 flex items-center gap-2">
                  <input
                    value={signoffBy}
                    onChange={(e) => setSignoffBy(e.target.value)}
                    placeholder="Sign-off engineer"
                    className="h-8 min-w-0 flex-1 rounded border border-[#24242B] bg-[#09090B] px-2 font-mono text-[11px] text-[#F4F4F5] outline-none focus:border-[#38BDF8]"
                  />
                  <button
                    type="button"
                    disabled={busyId === activeWo.work_order_code || !signoffBy.trim()}
                    onClick={() =>
                      void handleCompleteWo(activeWo.work_order_code, inc.incident_number)
                    }
                    className="h-8 shrink-0 rounded bg-[#38BDF8] px-3 font-mono text-[11px] font-semibold text-[#09090B] transition-colors hover:bg-[#0EA5E9] disabled:opacity-40"
                  >
                    Complete WO
                  </button>
                </div>
              </div>
            )}

            {/* Segmented 12-tick 60s Recovery Gate */}
            {(inc.state === "VERIFYING_RECOVERY" || (inc.state === "CLOSED" && rec)) && rec && (
              <div className="rounded border border-[#10B981]/40 bg-[#10B981]/5 p-2.5">
                <div className="mb-1.5 flex items-center justify-between font-mono text-[10px] tabular-nums">
                  <span className="font-semibold text-[#10B981]">
                    60s Recovery Gate · {rec.consecutive_good_readings}/{rec.required_good_readings}
                  </span>
                  <span className="text-[#A1A1AA]">
                    Failed: {rec.failed_window_count}/3
                  </span>
                </div>
                <div className="grid grid-cols-12 gap-1">
                  {Array.from({ length: Math.max(12, rec.required_good_readings) }).map((_, i) => (
                    <span
                      key={i}
                      className={`h-2 rounded-[2px] ${
                        i < rec.consecutive_good_readings ? "bg-[#10B981]" : "bg-[#24242B]"
                      }`}
                    />
                  ))}
                </div>
                {inc.state === "VERIFYING_RECOVERY" && rec.consecutive_good_readings === 0 && (
                  <p className="mt-2 text-[10px] leading-snug text-[#F59E0B]">
                    Waiting for physical asset metrics &lt; 2.0 mm/s &amp; &lt; 60°C — trigger
                    Equipment Recovery in Fault Simulator for local demo
                  </p>
                )}
              </div>
            )}

            {/* Postmortem trigger */}
            {inc.postmortem_available && (
              <button
                type="button"
                onClick={() => void handleLoadPostmortem(inc.id, inc.incident_number)}
                className="flex h-8 w-full items-center justify-center gap-1.5 rounded border border-[#24242B] bg-[#17171C] font-mono text-[11px] font-medium text-[#F4F4F5] transition-colors hover:border-[#363640]"
              >
                <FileText className="h-3.5 w-3.5 text-[#10B981]" /> View NABH Postmortem
              </button>
            )}
          </div>
        )}
      </div>

      {/* NABH Postmortem Modal */}
      {postmortemMd && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#09090B]/85 p-4"
          onClick={() => setPostmortemMd(null)}
        >
          <div
            className="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-md border border-[#363640] bg-[#101013]"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-[#24242B] px-4 py-2.5">
              <span className="font-mono text-xs font-semibold text-[#10B981]">
                NABH Postmortem · {postmortemMd.title}
              </span>
              <button
                type="button"
                onClick={() => setPostmortemMd(null)}
                className="rounded border border-[#24242B] bg-[#17171C] px-2 py-0.5 font-mono text-[10px] text-[#A1A1AA] hover:text-[#F4F4F5]"
              >
                Close (Esc)
              </button>
            </div>
            <pre className="flex-1 overflow-auto whitespace-pre-wrap p-4 font-mono text-[11px] leading-relaxed text-[#E4E4E7]">
              {postmortemMd.md}
            </pre>
          </div>
        </div>
      )}

      {/* Thermal / RGB Image Lightbox */}
      {lightboxImg && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#09090B]/90 p-6"
          onClick={() => setLightboxImg(null)}
        >
          <div
            className="max-w-3xl overflow-hidden rounded-md border border-[#363640] bg-[#101013]"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-[#24242B] px-3 py-2">
              <span className="font-mono text-xs text-[#F4F4F5]">{lightboxImg.alt}</span>
              <button
                type="button"
                onClick={() => setLightboxImg(null)}
                className="rounded border border-[#24242B] bg-[#17171C] px-2 py-0.5 font-mono text-[10px] text-[#A1A1AA] hover:text-[#F4F4F5]"
              >
                Close
              </button>
            </div>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={lightboxImg.src} alt={lightboxImg.alt} className="max-h-[75vh] w-auto object-contain" />
          </div>
        </div>
      )}
    </aside>
  );
}
