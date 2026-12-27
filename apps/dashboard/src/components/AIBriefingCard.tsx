"use client";

import type { AIInvestigationReport } from "@/lib/types";
import { AlertTriangle, CheckCircle2, Compass } from "lucide-react";

const NEXT_STEP_STYLES: Record<string, string> = {
  REQUEST_HUMAN_APPROVAL: "border-[#10B981]/50 bg-[#10B981]/10 text-[#10B981]",
  RECOMMEND_ROVER_INSPECTION: "border-[#38BDF8]/50 bg-[#38BDF8]/10 text-[#38BDF8]",
  FLAG_SENSOR_DRIFT: "border-[#F59E0B]/50 bg-[#F59E0B]/10 text-[#F59E0B]",
};

export function AIBriefingCard({ report }: { report: AIInvestigationReport }) {
  const isLlm = report.investigation_mode === "LLM_LANGGRAPH";
  const stepStyle =
    NEXT_STEP_STYLES[report.recommended_next_step] ??
    "border-[#24242B] bg-[#17171C] text-[#A1A1AA]";

  return (
    <div className="rounded border border-[#24242B] bg-[#09090B] text-xs">
      {/* Dossier header */}
      <div className="flex flex-wrap items-center justify-between gap-1.5 border-b border-[#24242B] bg-[#101013] px-2.5 py-1.5">
        <div className="flex items-center gap-1.5">
          <span className="text-[10px] font-semibold uppercase tracking-[0.12em] text-[#A1A1AA]">
            AI Dossier
          </span>
          <span className="rounded border border-[#24242B] bg-[#17171C] px-1.5 py-0.5 font-mono text-[9px] text-[#F4F4F5]">
            {report.pass_type}
          </span>
        </div>
        <span
          className={`rounded border px-1.5 py-0.5 font-mono text-[9px] font-medium ${
            isLlm
              ? "border-[#38BDF8]/40 bg-[#38BDF8]/10 text-[#38BDF8]"
              : "border-[#24242B] bg-[#17171C] text-[#A1A1AA]"
          }`}
        >
          {report.investigation_mode}
        </span>
      </div>

      <div className="space-y-2.5 p-2.5">
        {/* Recommended next step */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-[10px] font-medium uppercase tracking-wider text-[#71717A]">
            Recommended Step
          </span>
          <span
            className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${stepStyle}`}
          >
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

        {/* Summary */}
        <p className="text-[11px] leading-relaxed text-[#E4E4E7]">{report.briefing_summary}</p>

        {/* Ranked hypotheses */}
        <div className="space-y-1.5">
          {report.hypotheses.map((h, idx) => {
            const pct = Math.round(Math.max(0, Math.min(1, h.confidence)) * 100);
            return (
              <div
                key={`${h.cause}-${idx}`}
                className="rounded border border-[#24242B] bg-[#101013] p-2"
              >
                <div className="flex items-start justify-between gap-2">
                  <span className="text-[11px] font-medium leading-snug text-[#F4F4F5]">
                    <span className="mr-1 font-mono text-[10px] text-[#71717A]">
                      {idx + 1}.
                    </span>
                    {h.cause}
                  </span>
                  <span className="shrink-0 font-mono text-[11px] font-semibold tabular-nums text-[#F4F4F5]">
                    {pct}%
                  </span>
                </div>
                <div className="mt-1.5 h-[3px] w-full overflow-hidden rounded-sm bg-[#24242B]">
                  <div
                    className={`h-full ${idx === 0 ? "bg-[#38BDF8]" : "bg-[#71717A]"}`}
                    style={{ width: `${pct}%` }}
                  />
                </div>
                <p className="mt-1.5 text-[11px] leading-snug text-[#A1A1AA]">{h.reasoning}</p>
                {h.supporting_evidence_ids.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {h.supporting_evidence_ids.map((id) => (
                      <span
                        key={id}
                        title={id}
                        className="rounded border border-[#24242B] bg-[#17171C] px-1.5 py-0.5 font-mono text-[9px] text-[#A1A1AA]"
                      >
                        {id.length > 26 ? `${id.slice(0, 23)}…` : id}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {/* Uncertainty */}
        <div className="rounded border border-[#24242B] bg-[#101013] p-2">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[#71717A]">
            Uncertainty
          </div>
          <p className="mt-0.5 text-[11px] leading-snug text-[#A1A1AA]">
            {report.uncertainty_statement}
          </p>
        </div>

        {/* Proposed Remediation */}
        <div className="rounded border border-[#24242B] bg-[#101013] p-2">
          <div className="flex flex-wrap items-center justify-between gap-1.5">
            <span className="text-[10px] font-semibold uppercase tracking-wider text-[#71717A]">
              Proposed Remediation
            </span>
            <span className="rounded border border-[#24242B] bg-[#17171C] px-1.5 py-0.5 font-mono text-[9px] text-[#10B981]">
              {report.proposed_remediation.action_type}
            </span>
          </div>
          {report.proposed_remediation.steps.length > 0 && (
            <ol className="mt-1.5 list-decimal space-y-1 pl-4 text-[11px] leading-snug text-[#E4E4E7]">
              {report.proposed_remediation.steps.map((s, i) => (
                <li key={i}>{s}</li>
              ))}
            </ol>
          )}
          {report.proposed_remediation.spare_parts_skus.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1">
              {report.proposed_remediation.spare_parts_skus.map((sku) => (
                <span
                  key={sku}
                  className="rounded border border-[#F59E0B]/40 bg-[#F59E0B]/10 px-1.5 py-0.5 font-mono text-[10px] font-medium text-[#F59E0B]"
                >
                  {sku}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
