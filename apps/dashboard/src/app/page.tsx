"use client";

import { AssetTreeRail } from "@/components/AssetTreeRail";
import { CommandStrip } from "@/components/CommandStrip";
import { FaultInjectionPanel } from "@/components/FaultInjectionPanel";
import { IncidentsPanel } from "@/components/IncidentsPanel";
import { PlantRoomMap } from "@/components/PlantRoomMap";
import { PumpTrendChart } from "@/components/PumpTrendChart";
import {
  getAssetTelemetry,
  getHealthLive,
  getWsUrl,
  listAssets,
  listIncidents,
  listRobots,
  setRobotEstop,
} from "@/lib/api";
import type {
  AssetItem,
  IncidentDetail,
  LiveWsMessage,
  RobotItem,
  TelemetryPoint,
} from "@/lib/types";
import { useCallback, useEffect, useRef, useState } from "react";

export default function DashboardPage() {
  const [assets, setAssets] = useState<AssetItem[]>([]);
  const [robots, setRobots] = useState<RobotItem[]>([]);
  const [selectedAsset, setSelectedAsset] = useState<string>("CHW-PUMP-01");
  const [selectedActor, setSelectedActor] = useState<string>("eng_anita");
  const [faultDrawerOpen, setFaultDrawerOpen] = useState(false);
  const [telemetrySeries, setTelemetrySeries] = useState<TelemetryPoint[]>([]);
  const [incidents, setIncidents] = useState<IncidentDetail[]>([]);
  const [wsConnected, setWsConnected] = useState(false);
  const [aiMode, setAiMode] = useState<string>("OFF");
  const [apiError, setApiError] = useState<string | null>(null);
  const [estopBusy, setEstopBusy] = useState(false);

  const selectedAssetRef = useRef(selectedAsset);
  selectedAssetRef.current = selectedAsset;

  const refreshAll = useCallback(async () => {
    try {
      const target = selectedAssetRef.current;
      const [a, t, inc, rob, health] = await Promise.all([
        listAssets(),
        getAssetTelemetry(target, 180).catch(() => [] as TelemetryPoint[]),
        listIncidents(),
        listRobots().catch(() => [] as RobotItem[]),
        getHealthLive().catch(() => null),
      ]);
      setAssets(a);
      setTelemetrySeries(t);
      setIncidents(inc);
      setRobots(rob);
      if (health?.ai_mode) setAiMode(health.ai_mode);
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

  // Refetch telemetry immediately when operator selects a different asset
  useEffect(() => {
    void getAssetTelemetry(selectedAsset, 180)
      .then((t) => setTelemetrySeries(t))
      .catch(() => setTelemetrySeries([]));
  }, [selectedAsset]);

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
              if (msg.robots && msg.robots.length > 0) {
                setRobots(msg.robots);
              }
              const target = selectedAssetRef.current;
              const live = msg.assets[target];
              if (live) {
                setTelemetrySeries((prev) => {
                  if (prev.some((p) => p.recorded_at === live.recorded_at)) return prev;
                  return [
                    ...prev.slice(-59),
                    {
                      recorded_at: live.recorded_at,
                      operating_state: live.operating_state,
                      vibration_rms_mms: live.metrics.vibration_rms_mms,
                      bearing_temp_c: live.metrics.bearing_temp_c,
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

  const rover = robots.find((r) => r.robot_code === "ROVER-01") ?? robots[0];

  async function handleToggleEstop() {
    if (!rover) return;
    setEstopBusy(true);
    try {
      await setRobotEstop(rover.robot_code, !rover.e_stop_active);
      void refreshAll();
    } catch (err) {
      setApiError(err instanceof Error ? err.message : "Failed to toggle E-Stop");
    } finally {
      setEstopBusy(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col bg-[#09090B] text-[#F4F4F5] lg:h-screen lg:overflow-hidden">
      <CommandStrip
        wsConnected={wsConnected}
        aiMode={aiMode}
        rover={rover}
        estopBusy={estopBusy}
        onToggleEstop={() => void handleToggleEstop()}
        selectedActor={selectedActor}
        onSelectActor={setSelectedActor}
        onOpenFaultDrawer={() => setFaultDrawerOpen(true)}
      />

      {apiError && (
        <div className="shrink-0 border-b border-[#EF4444]/40 bg-[#EF4444]/10 px-3 py-1 font-mono text-[11px] text-[#EF4444]">
          API ERROR: {apiError}
        </div>
      )}

      {/* 3-Pane Industrial Control Cockpit */}
      <div className="flex flex-1 flex-col lg:min-h-0 lg:flex-row lg:overflow-hidden">
        <AssetTreeRail
          assets={assets}
          selectedAsset={selectedAsset}
          onSelectAsset={setSelectedAsset}
        />

        {/* Center primary stage: 58% CAD floorplan / 42% Precision oscilloscope */}
        <main className="flex min-w-0 flex-1 flex-col lg:min-h-0 lg:overflow-hidden">
          <div className="lg:h-[58%] lg:min-h-0">
            <PlantRoomMap
              robots={robots}
              assets={assets}
              selectedAsset={selectedAsset}
              onSelectAsset={setSelectedAsset}
            />
          </div>
          <div className="lg:h-[42%] lg:min-h-0">
            <PumpTrendChart assetCode={selectedAsset} points={telemetrySeries} />
          </div>
        </main>

        <IncidentsPanel
          incidents={incidents}
          selectedActor={selectedActor}
          onRefresh={() => void refreshAll()}
        />
      </div>

      <FaultInjectionPanel
        open={faultDrawerOpen}
        onClose={() => setFaultDrawerOpen(false)}
        onTriggered={() => void refreshAll()}
      />
    </div>
  );
}
