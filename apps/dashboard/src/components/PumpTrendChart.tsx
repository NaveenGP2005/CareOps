"use client";

import type { TelemetryPoint } from "@/lib/types";
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceArea,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

export function PumpTrendChart({
  assetCode,
  points,
}: {
  assetCode: string;
  points: TelemetryPoint[];
}) {
  const hasPumpMetrics = points.some(
    (pt) => pt.vibration_rms_mms !== undefined || pt.bearing_temp_c !== undefined
  );

  const data = points.map((pt) => ({
    time: new Date(pt.recorded_at).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }),
    vib: pt.vibration_rms_mms ?? null,
    temp: pt.bearing_temp_c ?? null,
  }));

  const latest = data.length > 0 ? data[data.length - 1] : null;
  const vibVal = latest?.vib;
  const tempVal = latest?.temp;

  const vibColor =
    vibVal !== null && vibVal !== undefined && vibVal >= 4.5
      ? "text-[#EF4444]"
      : vibVal !== null && vibVal !== undefined && vibVal >= 2.8
        ? "text-[#F59E0B]"
        : "text-[#38BDF8]";

  const tempColor =
    tempVal !== null && tempVal !== undefined && tempVal >= 85
      ? "text-[#EF4444]"
      : "text-[#F59E0B]";

  return (
    <div className="flex h-full min-h-[210px] flex-col border-t border-[#24242B] bg-[#101013]">
      {/* Precision instrumentation header */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[#24242B] px-3 py-1.5">
        <div className="flex items-center gap-2">
          <span className="text-[10px] font-semibold uppercase tracking-[0.14em] text-[#71717A]">
            Telemetry Oscilloscope
          </span>
          <span className="rounded border border-[#24242B] bg-[#17171C] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[#F4F4F5]">
            {assetCode}
          </span>
        </div>

        <div className="flex items-center gap-4 font-mono tabular-nums">
          <div className="flex items-baseline gap-1.5">
            <span className="inline-block h-1.5 w-1.5 rounded-full bg-[#38BDF8]" />
            <span className="text-[10px] uppercase tracking-wider text-[#71717A]">VIB</span>
            <span className={`text-sm font-semibold ${vibColor}`}>
              {vibVal !== null && vibVal !== undefined ? vibVal.toFixed(2) : "—"}
            </span>
            <span className="text-[10px] text-[#71717A]">mm/s</span>
          </div>

          <span className="h-3.5 w-px bg-[#24242B]" aria-hidden="true" />

          <div className="flex items-baseline gap-1.5">
            <span className="inline-block h-1.5 w-1.5 rounded-full bg-[#F59E0B]" />
            <span className="text-[10px] uppercase tracking-wider text-[#71717A]">BRG</span>
            <span className={`text-sm font-semibold ${tempColor}`}>
              {tempVal !== null && tempVal !== undefined ? tempVal.toFixed(1) : "—"}
            </span>
            <span className="text-[10px] text-[#71717A]">°C</span>
          </div>
        </div>
      </div>

      {/* Chart viewport */}
      <div className="relative flex-1 px-2 py-2">
        {data.length === 0 ? (
          <div className="flex h-full items-center justify-center rounded border border-dashed border-[#24242B] font-mono text-[11px] text-[#71717A]">
            Waiting for live telemetry from {assetCode}…
          </div>
        ) : !hasPumpMetrics ? (
          <div className="flex h-full flex-col items-center justify-center gap-1 rounded border border-dashed border-[#24242B] px-4 text-center font-mono text-[11px] text-[#A1A1AA]">
            <span>No vibration/bearing channels on {assetCode}.</span>
            <span className="text-[10px] text-[#71717A]">
              Live summary metrics appear in the left asset rail; select CHW-PUMP-01 for ISO 20816-3 traces.
            </span>
          </div>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data} margin={{ top: 8, right: 8, left: -8, bottom: 0 }}>
              <CartesianGrid stroke="#1C1C22" strokeDasharray="2 3" vertical={false} />
              <XAxis
                dataKey="time"
                stroke="#52525B"
                tick={{ fill: "#71717A", fontSize: 10, fontFamily: "var(--font-jetbrains-mono)" }}
                minTickGap={30}
                tickLine={false}
                axisLine={{ stroke: "#24242B" }}
              />
              <YAxis
                yAxisId="vib"
                stroke="#38BDF8"
                domain={[0, 8]}
                tick={{ fill: "#71717A", fontSize: 10, fontFamily: "var(--font-jetbrains-mono)" }}
                tickLine={false}
                axisLine={false}
                width={38}
              />
              <YAxis
                yAxisId="temp"
                orientation="right"
                stroke="#F59E0B"
                domain={[35, 100]}
                tick={{ fill: "#71717A", fontSize: 10, fontFamily: "var(--font-jetbrains-mono)" }}
                tickLine={false}
                axisLine={false}
                width={38}
              />

              {/* Translucent ISO 20816-3 threshold bands */}
              <ReferenceArea yAxisId="vib" y1={2.8} y2={4.5} fill="#F59E0B" fillOpacity={0.05} />
              <ReferenceArea yAxisId="vib" y1={4.5} y2={8.0} fill="#EF4444" fillOpacity={0.06} />

              <ReferenceLine
                yAxisId="vib"
                y={2.8}
                stroke="#F59E0B"
                strokeOpacity={0.65}
                strokeDasharray="4 4"
                label={{
                  value: "ISO C 2.8",
                  fill: "#F59E0B",
                  fontSize: 9,
                  fontFamily: "var(--font-jetbrains-mono)",
                  position: "insideTopLeft",
                }}
              />
              <ReferenceLine
                yAxisId="vib"
                y={4.5}
                stroke="#EF4444"
                strokeOpacity={0.75}
                strokeDasharray="4 4"
                label={{
                  value: "ISO D 4.5",
                  fill: "#EF4444",
                  fontSize: 9,
                  fontFamily: "var(--font-jetbrains-mono)",
                  position: "insideTopLeft",
                }}
              />
              <ReferenceLine
                yAxisId="temp"
                y={70}
                stroke="#F59E0B"
                strokeOpacity={0.5}
                strokeDasharray="2 4"
                label={{
                  value: "70°C WARN",
                  fill: "#F59E0B",
                  fontSize: 9,
                  fontFamily: "var(--font-jetbrains-mono)",
                  position: "insideBottomRight",
                }}
              />

              <Tooltip
                cursor={{ stroke: "#363640", strokeWidth: 1, strokeDasharray: "3 3" }}
                contentStyle={{
                  backgroundColor: "#17171C",
                  borderColor: "#363640",
                  borderRadius: "4px",
                  fontSize: "11px",
                  fontFamily: "var(--font-jetbrains-mono), monospace",
                  color: "#F4F4F5",
                  padding: "6px 8px",
                }}
                labelStyle={{ color: "#A1A1AA", marginBottom: "2px" }}
              />

              <Line
                yAxisId="vib"
                type="monotone"
                dataKey="vib"
                name="Vib (mm/s)"
                stroke="#38BDF8"
                strokeWidth={1.5}
                dot={false}
                activeDot={{ r: 3, fill: "#38BDF8", stroke: "#09090B", strokeWidth: 1 }}
                isAnimationActive={false}
              />
              <Line
                yAxisId="temp"
                type="monotone"
                dataKey="temp"
                name="Temp (°C)"
                stroke="#F59E0B"
                strokeWidth={1.5}
                dot={false}
                activeDot={{ r: 3, fill: "#F59E0B", stroke: "#09090B", strokeWidth: 1 }}
                isAnimationActive={false}
              />
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>
    </div>
  );
}
