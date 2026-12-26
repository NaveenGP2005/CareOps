"use client";

import type { AIInvestigationReport } from "@/lib/types";
import { BrainCircuit, CheckCircle2, Compass, AlertTriangle } from "lucide-react";

const NEXT_STEP_STYLES: Record<string, string> = {
  REQUEST_HUMAN_APPROVAL: "border-emerald-700/60 bg-emerald-950/60 text-emerald-200",
  RECOMMEND_ROVER_INSPECTION: "border-sky-700/60 bg-sky-950/60 text-sky-200",
  FLAG_SENSOR_DRIFT: "border-amber-700/60 bg-amber-950/60 text-amber-200",
};

export function AIBriefingCard({ report }: { report: AIInvestigationReport }) {
  const isLlm = report.investigation_mode === "LLM_LANGGRAPH";
  const stepStyle =
    NEXT_STEP_STYLES[report.recommended_next_step] ??
    "border-slate-700 bg-slate-900 text-slate-200";

  return (
    <div className="mt-3 rounded-lg border border-indigo-800/50 bg-indigo-950/20 p-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-semibold text-indigo-200">
          <BrainCircuit className="h-3.5 w-3.5 text-indigo-400" />
          <span>AI Investigation Briefing</span>
          <span className="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
            {report.pass_type}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10px]">
          <span
            className={`rounded border px-1.5 py-0.5 font-semibold ${
              isLlm
                ? "border-violet-600/60 bg-violet-950/60 text-violet-200"
                : "border-slate-600 bg-slate-900 text-slate-300"
            }`}
          >
            {report.investigation_mode}
          </span>
          <span className={`flex items-center gap-1 rounded border px-1.5 py-0.5 ${stepStyle}`}>
            {report.recommended_next_step === "FLAG_SENSOR_DRIFT" ? (
              <AlertTriangle className="h-3 w-3" />
            ) : report.recommended_next_step === "RECOMMEND_ROVER_INSPECTION" ? (
              <Compass className="h-3 w-3" />
            ) : (
              <CheckCircle2 className="h-3 w-3" />
            )}
            {report.recommended_next_step}
          </span>
        </div>
      </div>

      <p className="mt-2 text-slate-200">{report.briefing_summary}</p>

      <div className="mt-2.5 space-y-2">
        {report.hypotheses.map((h, idx) => {
          const pct = Math.round(Math.max(0, Math.min(1, h.confidence)) * 100);
          return (
            <div key={`${h.cause}-${idx}`} className="rounded border border-slate-800 bg-slate-950/60 p-2">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-slate-100">
                  #{idx + 1} {h.cause}
                </span>
                <span className="font-mono text-[11px] text-indigo-300">{pct}%</span>
              </div>
              <div className="mt-1 h-1.5 w-full overflow-hidden rounded bg-slate-800">
                <div className="h-full bg-indigo-500" style={{ width: `${pct}%` }} />
              </div>
              <p className="mt-1 text-[11px] text-slate-400">{h.reasoning}</p>
              {h.supporting_evidence_ids.length > 0 && (
                <div className="mt-1.5 flex flex-wrap gap-1">
                  {h.supporting_evidence_ids.map((id) => (
                    <span
                      key={id}
                      className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[9px] text-slate-300"
                    >
                      {id.length > 26 ? `${id.slice(0, 23)}...` : id}
                    </span>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>

      <div className="mt-2.5 rounded border border-slate-800/80 bg-slate-950/40 p-2 text-[11px]">
        <div className="font-semibold text-slate-300">Uncertainty</div>
        <p className="text-slate-400">{report.uncertainty_statement}</p>
      </div>

      <div className="mt-2.5 rounded border border-slate-800/80 bg-slate-950/40 p-2 text-[11px]">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="font-semibold text-slate-300">Proposed Remediation</span>
          <span className="font-mono text-[10px] text-emerald-300">
            {report.proposed_remediation.action_type}
          </span>
        </div>
        {report.proposed_remediation.steps.length > 0 && (
          <ol className="mt-1 list-decimal space-y-0.5 pl-4 text-slate-300">
            {report.proposed_remediation.steps.map((s, i) => (
              <li key={i}>{s}</li>
            ))}
          </ol>
        )}
        {report.proposed_remediation.spare_parts_skus.length > 0 && (
          <div className="mt-1.5 flex flex-wrap gap-1">
            {report.proposed_remediation.spare_parts_skus.map((sku) => (
              <span
                key={sku}
                className="rounded border border-amber-700/50 bg-amber-950/40 px-1.5 py-0.5 font-mono text-[10px] text-amber-200"
              >
                SKU: {sku}
              </span>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

