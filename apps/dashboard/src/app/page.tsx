"use client";

import { FaultInjectionPanel } from "@/components/FaultInjectionPanel";
import { IncidentsPanel } from "@/components/IncidentsPanel";
import { PlantOverview } from "@/components/PlantOverview";
import { PlantRoomMap } from "@/components/PlantRoomMap";
import { PumpTrendChart } from "@/components/PumpTrendChart";
import { getAssetTelemetry, getWsUrl, listAssets, listIncidents, listRobots } from "@/lib/api";
import type {
  AssetItem,
  IncidentDetail,
  LiveWsMessage,
  RobotItem,
  TelemetryPoint,
} from "@/lib/types";
import { RefreshCw, Wifi, WifiOff } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

export default function DashboardPage() {
  const [assets, setAssets] = useState<AssetItem[]>([]);
  const [robots, setRobots] = useState<RobotItem[]>([]);
  const [pumpSeries, setPumpSeries] = useState<TelemetryPoint[]>([]);
  const [incidents, setIncidents] = useState<IncidentDetail[]>([]);
  const [wsConnected, setWsConnected] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<string>("—");
  const [apiError, setApiError] = useState<string | null>(null);

  const refreshAll = useCallback(async () => {
    try {
      const [a, t, inc, rob] = await Promise.all([
        listAssets(),
        getAssetTelemetry("CHW-PUMP-01", 180),
        listIncidents(),
        listRobots().catch(() => [] as RobotItem[]),
      ]);
      setAssets(a);
      setPumpSeries(t);
      setIncidents(inc);
      setRobots(rob);
      setLastUpdated(new Date().toLocaleTimeString());
      setApiError(null);
    } catch (err) {
      setApiError(err instanceof Error ? err.message : "Failed to reach CareOps Core API");
    }
  }, []);

  useEffect(() => {
    void refreshAll();
    const poll = setInterval(() => {
      void refreshAll();
    }, 5000);
    return () => clearInterval(poll);
  }, [refreshAll]);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let closed = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    function connect() {
      if (closed) return;
      try {
        ws = new WebSocket(getWsUrl());
        ws.onopen = () => setWsConnected(true);
        ws.onclose = () => {
          setWsConnected(false);
          if (!closed) timer = setTimeout(connect, 3000);
        };
        ws.onerror = () => {
          setWsConnected(false);
        };
        ws.onmessage = (evt) => {
          try {
            const msg = JSON.parse(evt.data) as LiveWsMessage;
            if (msg.type === "snapshot") {
              setLastUpdated(new Date().toLocaleTimeString());
              if (msg.robots && msg.robots.length > 0) {
                setRobots(msg.robots);
              }
              const pump = msg.assets["CHW-PUMP-01"];
              if (pump) {
                setPumpSeries((prev) => {
                  if (prev.some((p) => p.recorded_at === pump.recorded_at)) return prev;
                  return [
                    ...prev.slice(-59),
                    {
                      recorded_at: pump.recorded_at,
                      operating_state: pump.operating_state,
                      vibration_rms_mms: pump.metrics.vibration_rms_mms,
                      bearing_temp_c: pump.metrics.bearing_temp_c,
                    },
                  ];
                });
              }
            }
          } catch {
            // ignore malformed frame
          }
        };
      } catch {
        setWsConnected(false);
      }
    }

    connect();
    return () => {
      closed = true;
      if (timer) clearTimeout(timer);
      ws?.close();
    };
  }, []);

  return (
    <main className="mx-auto max-w-7xl space-y-5 px-4 py-6 sm:px-6">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-white">
            CareOps <span className="font-normal text-slate-400">SRE Control Plane</span>
          </h1>
          <p className="text-xs text-slate-400">
            Non-clinical MEP plant-room reliability · Zero-AI deterministic mode (`AI_MODE=OFF`)
          </p>
        </div>
        <div className="flex items-center gap-3 font-mono text-xs">
          <span
            className={`flex items-center gap-1.5 rounded-full border px-2.5 py-1 ${
              wsConnected
                ? "border-emerald-700 bg-emerald-950/60 text-emerald-300"
                : "border-amber-700 bg-amber-950/60 text-amber-300"
            }`}
          >
            {wsConnected ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
            {wsConnected ? "WS LIVE" : "POLLING"}
          </span>
          <span className="text-slate-500">Updated {lastUpdated}</span>
          <button
            onClick={() => void refreshAll()}
            className="flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700"
          >
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </button>
        </div>
      </header>

      {apiError && (
        <div className="rounded-lg border border-red-800 bg-red-950/40 px-4 py-2.5 text-xs text-red-200">
          API Error: {apiError}
        </div>
      )}

      <PlantOverview assets={assets} />
      <PlantRoomMap robots={robots} assets={assets} onRefresh={() => void refreshAll()} />
      <PumpTrendChart points={pumpSeries} />
      <IncidentsPanel incidents={incidents} onRefresh={() => void refreshAll()} />
      <FaultInjectionPanel onTriggered={() => void refreshAll()} />
    </main>
  );
}

