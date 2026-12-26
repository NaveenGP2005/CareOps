"use client";

import type { TelemetryPoint } from "@/lib/types";
import { Gauge } from "lucide-react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

export function PumpTrendChart({ points }: { points: TelemetryPoint[] }) {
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

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Gauge className="h-4 w-4 text-sky-400" />
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-200">
            CHW-PUMP-01 Live Vibration & Bearing Temp
          </h2>
        </div>
        <div className="flex gap-4 font-mono text-xs">
          <span className="text-sky-300">
            Vib: {latest?.vib !== null && latest?.vib !== undefined ? `${latest.vib.toFixed(2)} mm/s` : "—"}
          </span>
          <span className="text-amber-300">
            Brg: {latest?.temp !== null && latest?.temp !== undefined ? `${latest.temp.toFixed(1)} °C` : "—"}
          </span>
        </div>
      </div>

      <div className="h-72 w-full">
        {data.length === 0 ? (
          <div className="flex h-full items-center justify-center rounded-lg border border-dashed border-slate-700 text-xs text-slate-400">
            Waiting for live telemetry from CHW-PUMP-01…
          </div>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
              <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" />
              <XAxis dataKey="time" stroke="#94a3b8" fontSize={11} minTickGap={24} />
              <YAxis
                yAxisId="vib"
                stroke="#38bdf8"
                fontSize={11}
                domain={[0, 8]}
                unit=" mm/s"
              />
              <YAxis
                yAxisId="temp"
                orientation="right"
                stroke="#fbbf24"
                fontSize={11}
                domain={[35, 100]}
                unit="°C"
              />
              <Tooltip
                contentStyle={{
                  backgroundColor: "#0f172a",
                  borderColor: "#334155",
                  fontSize: "12px",
                }}
              />
              <Legend wrapperStyle={{ fontSize: "12px" }} />
              <ReferenceLine
                yAxisId="vib"
                y={2.8}
                stroke="#f59e0b"
                strokeDasharray="4 4"
                label={{ value: "ISO C 2.8", fill: "#f59e0b", fontSize: 10, position: "insideTopLeft" }}
              />
              <ReferenceLine
                yAxisId="vib"
                y={4.5}
                stroke="#ef4444"
                strokeDasharray="4 4"
                label={{ value: "ISO D 4.5", fill: "#ef4444", fontSize: 10, position: "insideTopLeft" }}
              />
              <ReferenceLine
                yAxisId="temp"
                y={70}
                stroke="#fb923c"
                strokeDasharray="2 4"
                label={{ value: "70°C Warn", fill: "#fb923c", fontSize: 10, position: "insideTopRight" }}
              />
              <Line
                yAxisId="vib"
                type="monotone"
                dataKey="vib"
                name="Vibration (mm/s)"
                stroke="#38bdf8"
                strokeWidth={2}
                dot={false}
                isAnimationActive={false}
              />
              <Line
                yAxisId="temp"
                type="monotone"
                dataKey="temp"
                name="Bearing Temp (°C)"
                stroke="#fbbf24"
                strokeWidth={2}
                dot={false}
                isAnimationActive={false}
              />
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>
    </section>
  );
}

