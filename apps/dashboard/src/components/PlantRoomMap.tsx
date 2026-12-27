"use client";

import type { AssetItem, RobotItem } from "@/lib/types";
import { useEffect, useRef, useState } from "react";

// Exact seeded coordinates (meters, frame_id='map', world 24x14m)
const WORLD_W = 24;
const WORLD_H = 14;
const SCALE = 34; // 816 x 476 SVG viewBox (crisp CAD proportion)
const VIEW_W = WORLD_W * SCALE;
const VIEW_H = WORLD_H * SCALE;

const ASSET_COORDS: Record<string, [number, number]> = {
  "CHW-PUMP-01": [4.2, 2.1],
  "CHW-PUMP-02": [6.4, 2.1],
  "CHILLER-01": [9.2, 4.8],
  "HEADER-MAIN-01": [5.3, 5.5],
  "AHU-OT-01": [15.0, 2.8],
  "AHU-ICU-01": [18.5, 2.8],
  "DOM-PUMP-01": [21.5, 5.2],
  "UPS-CRIT-01": [3.4, 11.2],
  "PANEL-MDB-01": [7.0, 11.2],
  "ENV-PLANT-AMB": [1.2, 9.0],
};

// Label offsets so CAD tags never collide with adjacent glyphs or walls
const LABEL_OFFSET: Record<string, { dx: number; dy: number; anchor: "middle" | "start" | "end" }> = {
  "CHW-PUMP-01": { dx: 0, dy: 27, anchor: "middle" },
  "CHW-PUMP-02": { dx: 0, dy: 27, anchor: "middle" },
  "CHILLER-01": { dx: 0, dy: -24, anchor: "middle" },
  "HEADER-MAIN-01": { dx: 0, dy: -20, anchor: "middle" },
  "AHU-OT-01": { dx: 0, dy: 26, anchor: "middle" },
  "AHU-ICU-01": { dx: 0, dy: 26, anchor: "middle" },
  "DOM-PUMP-01": { dx: 0, dy: -22, anchor: "middle" },
  "UPS-CRIT-01": { dx: 0, dy: -22, anchor: "middle" },
  "PANEL-MDB-01": { dx: 0, dy: -22, anchor: "middle" },
  "ENV-PLANT-AMB": { dx: 18, dy: 4, anchor: "start" },
};

function toSvg(x: number, y: number): [number, number] {
  return [x * SCALE, (WORLD_H - y) * SCALE];
}

function EquipmentGlyph({
  code,
  stroke,
  fill,
}: {
  code: string;
  stroke: string;
  fill: string;
}) {
  // Centrifugal Pump + impeller
  if (code.includes("PUMP")) {
    return (
      <g>
        <rect x={-13} y={-8} width={11} height={16} rx={1.5} fill={fill} stroke={stroke} strokeWidth={1.3} />
        <circle cx={4} cy={0} r={9.5} fill={fill} stroke={stroke} strokeWidth={1.4} />
        <circle cx={4} cy={0} r={3} fill="none" stroke={stroke} strokeWidth={1.1} />
        <line x1={4} y1={-9.5} x2={4} y2={-13} stroke={stroke} strokeWidth={1.5} />
        <line x1={0} y1={-13} x2={8} y2={-13} stroke={stroke} strokeWidth={1.4} />
        <path d="M4 -3 L4 -7 M6.5 1.5 L9.5 3.5 M1.5 1.5 L-1.5 3.5" stroke={stroke} strokeWidth={1} />
      </g>
    );
  }
  // Chiller heat-exchanger vessel
  if (code.includes("CHILLER")) {
    return (
      <g>
        <rect x={-19} y={-12} width={38} height={24} rx={2} fill={fill} stroke={stroke} strokeWidth={1.4} />
        <line x1={-13} y1={-6} x2={13} y2={-6} stroke={stroke} strokeWidth={1} />
        <line x1={-13} y1={0} x2={13} y2={0} stroke={stroke} strokeWidth={1} />
        <line x1={-13} y1={6} x2={13} y2={6} stroke={stroke} strokeWidth={1} />
        <circle cx={-15} cy={-8} r={1.6} fill={stroke} />
        <circle cx={15} cy={8} r={1.6} fill={stroke} />
      </g>
    );
  }
  // Pipe header manifold
  if (code.includes("HEADER")) {
    return (
      <g>
        <rect x={-20} y={-6} width={40} height={12} rx={1.5} fill={fill} stroke={stroke} strokeWidth={1.4} />
        <line x1={-12} y1={-6} x2={-12} y2={-12} stroke={stroke} strokeWidth={1.4} />
        <line x1={0} y1={-6} x2={0} y2={-12} stroke={stroke} strokeWidth={1.4} />
        <line x1={12} y1={-6} x2={12} y2={-12} stroke={stroke} strokeWidth={1.4} />
        <line x1={-12} y1={6} x2={-12} y2={11} stroke={stroke} strokeWidth={1.2} />
        <line x1={12} y1={6} x2={12} y2={11} stroke={stroke} strokeWidth={1.2} />
      </g>
    );
  }
  // AHU fan & duct unit
  if (code.includes("AHU")) {
    return (
      <g>
        <rect x={-16} y={-11} width={32} height={22} rx={2} fill={fill} stroke={stroke} strokeWidth={1.4} />
        <circle cx={-3} cy={0} r={7} fill="none" stroke={stroke} strokeWidth={1.2} />
        <path d="M-3 -5 L1 0 L-3 5 L-7 0 Z" fill="none" stroke={stroke} strokeWidth={1} />
        <line x1={8} y1={-7} x2={13} y2={7} stroke={stroke} strokeWidth={1} />
        <line x1={11} y1={-7} x2={13} y2={0} stroke={stroke} strokeWidth={1} />
      </g>
    );
  }
  // Electrical rack (UPS / MDB)
  if (code.includes("UPS") || code.includes("PANEL")) {
    return (
      <g>
        <rect x={-14} y={-11} width={28} height={22} rx={1.5} fill={fill} stroke={stroke} strokeWidth={1.4} />
        <line x1={0} y1={-11} x2={0} y2={11} stroke={stroke} strokeWidth={1} />
        <line x1={-10} y1={-5} x2={-4} y2={-5} stroke={stroke} strokeWidth={1.1} />
        <line x1={-10} y1={0} x2={-4} y2={0} stroke={stroke} strokeWidth={1.1} />
        <path d="M6 -6 L3 0 H7 L4 6" fill="none" stroke={stroke} strokeWidth={1.2} strokeLinejoin="round" />
      </g>
    );
  }
  // Ambient environmental sensor
  return (
    <g>
      <circle cx={0} cy={0} r={8.5} fill={fill} stroke={stroke} strokeWidth={1.3} strokeDasharray="3 2" />
      <circle cx={0} cy={0} r={2.4} fill={stroke} />
      <line x1={0} y1={-11} x2={0} y2={-8.5} stroke={stroke} strokeWidth={1.2} />
      <line x1={0} y1={8.5} x2={0} y2={11} stroke={stroke} strokeWidth={1.2} />
    </g>
  );
}

function buildMiniTelemetryTag(asset: AssetItem | undefined): string | null {
  if (!asset) return null;
  const vib = asset.latest_metrics["vibration_rms_mms"]?.value;
  const brg = asset.latest_metrics["bearing_temp_c"]?.value;
  const parts: string[] = [];
  if (brg !== undefined) parts.push(`${brg.toFixed(1)}°C`);
  if (vib !== undefined) parts.push(`${vib.toFixed(2)} mm/s`);
  if (parts.length > 0) return parts.join(" · ");
  const first = Object.entries(asset.latest_metrics).find(([k]) => k !== "operating_state");
  if (!first) return null;
  if (first[0] === "floor_leak_state") return first[1].value >= 1 ? "LEAK" : "DRY";
  return `${first[1].value.toFixed(1)}${first[1].unit}`;
}

export function PlantRoomMap({
  robots,
  assets,
  selectedAsset,
  onSelectAsset,
}: {
  robots: RobotItem[];
  assets: AssetItem[];
  selectedAsset: string;
  onSelectAsset: (assetCode: string) => void;
}) {
  const rover = robots.find((r) => r.robot_code === "ROVER-01") ?? robots[0];
  const assetMap = new Map(assets.map((a) => [a.asset_code, a]));

  const rx = rover?.pose?.x ?? 0.5;
  const ry = rover?.pose?.y ?? 0.5;
  const ryaw = rover?.pose?.yaw ?? 0.0;
  const [roverSvgX, roverSvgY] = toSvg(rx, ry);
  const [dockX, dockY] = toSvg(0.5, 0.5);
  const headingDeg = (-ryaw * 180) / Math.PI;

  // Client-side fading trajectory trail (last ~35 positions)
  const [trail, setTrail] = useState<Array<{ x: number; y: number }>>([]);
  const lastPoseRef = useRef<{ x: number; y: number } | null>(null);

  useEffect(() => {
    const prev = lastPoseRef.current;
    if (!prev) {
      lastPoseRef.current = { x: rx, y: ry };
      setTrail([{ x: roverSvgX, y: roverSvgY }]);
      return;
    }
    const dist = Math.hypot(rx - prev.x, ry - prev.y);
    if (dist > 6.5) {
      // Simulator reset or teleport jump: clear trail cleanly
      lastPoseRef.current = { x: rx, y: ry };
      setTrail([{ x: roverSvgX, y: roverSvgY }]);
    } else if (dist > 0.08) {
      lastPoseRef.current = { x: rx, y: ry };
      setTrail((cur) => [...cur.slice(-34), { x: roverSvgX, y: roverSvgY }]);
    }
  }, [rx, ry, roverSvgX, roverSvgY]);

  const isActiveNav =
    rover &&
    (rover.status === "NAVIGATING" ||
      rover.status === "INSPECTING" ||
      rover.status === "RETURNING");

  // 60° thermal IR FOV cone (~2.2m range) projected in local rover coordinates
  const fovRangePx = 2.2 * SCALE;
  const halfAngleRad = (30 * Math.PI) / 180;
  const fovY = Math.sin(halfAngleRad) * fovRangePx;
  const fovX = Math.cos(halfAngleRad) * fovRangePx;
  const fovPath = `M 0 0 L ${fovX.toFixed(1)} ${(-fovY).toFixed(1)} A ${fovRangePx.toFixed(1)} ${fovRangePx.toFixed(1)} 0 0 1 ${fovX.toFixed(1)} ${fovY.toFixed(1)} Z`;

  const trailPoints = trail.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");

  return (
    <div className="flex h-full min-h-[280px] flex-col bg-[#101013]">
      {/* Compact CAD pane header */}
      <div className="flex h-9 shrink-0 items-center justify-between border-b border-[#24242B] px-3">
        <div className="flex items-center gap-2">
          <span className="text-[10px] font-semibold uppercase tracking-[0.14em] text-[#71717A]">
            Plant Floorplan · CAD Map
          </span>
          <span className="font-mono text-[10px] text-[#52525B]">24m × 14m · frame:map</span>
        </div>
        <div className="flex items-center gap-3 font-mono text-[10px] tabular-nums text-[#71717A]">
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-1.5 w-1.5 rounded-full bg-[#38BDF8]" />
            FOV 60°
          </span>
          <span className="hidden items-center gap-1 sm:inline-flex">
            <span className="inline-block h-1.5 w-1.5 rounded-full bg-[#10B981]" />
            DOCK
          </span>
          {rover && (
            <span className="text-[#A1A1AA]">
              ({rx.toFixed(2)}, {ry.toFixed(2)})m
            </span>
          )}
        </div>
      </div>

      {/* SVG CAD Canvas */}
      <div className="relative flex flex-1 items-center justify-center overflow-hidden bg-[#09090B] p-2">
        <svg
          viewBox={`-10 -10 ${VIEW_W + 20} ${VIEW_H + 20}`}
          className="h-full w-full max-h-full max-w-full"
          preserveAspectRatio="xMidYMid meet"
        >
          <defs>
            {/* 0.5m minor / 2m major blueprint grid */}
            <pattern id="cad-grid-minor" width={SCALE / 2} height={SCALE / 2} patternUnits="userSpaceOnUse">
              <path
                d={`M ${SCALE / 2} 0 L 0 0 0 ${SCALE / 2}`}
                fill="none"
                stroke="#18181D"
                strokeWidth="0.6"
              />
            </pattern>
            <pattern id="cad-grid-major" width={SCALE * 2} height={SCALE * 2} patternUnits="userSpaceOnUse">
              <rect width={SCALE * 2} height={SCALE * 2} fill="url(#cad-grid-minor)" />
              <path
                d={`M ${SCALE * 2} 0 L 0 0 0 ${SCALE * 2}`}
                fill="none"
                stroke="#202027"
                strokeWidth="0.9"
              />
            </pattern>
            <linearGradient id="fov-cone-grad" x1="0%" y1="50%" x2="100%" y2="50%">
              <stop offset="0%" stopColor="#38BDF8" stopOpacity="0.30" />
              <stop offset="100%" stopColor="#38BDF8" stopOpacity="0.03" />
            </linearGradient>
          </defs>

          {/* Blueprint Grid Floor */}
          <rect x={0} y={0} width={VIEW_W} height={VIEW_H} fill="url(#cad-grid-major)" />

          {/* Subtle zone watermarks */}
          <text
            x={16}
            y={toSvg(0, 7.1)[1]}
            fill="#27272A"
            fontSize={16}
            fontWeight={600}
            fontFamily="var(--font-jetbrains-mono), monospace"
            letterSpacing="0.12em"
          >
            ROOM_MECH_A
          </text>
          <text
            x={16}
            y={toSvg(0, 6.5)[1]}
            fill="#3F3F46"
            fontSize={9}
            fontFamily="var(--font-jetbrains-mono), monospace"
          >
            CHILLER &amp; HYDRONIC PUMPS
          </text>

          <text
            x={12 * SCALE + 16}
            y={toSvg(0, 7.1)[1]}
            fill="#27272A"
            fontSize={16}
            fontWeight={600}
            fontFamily="var(--font-jetbrains-mono), monospace"
            letterSpacing="0.12em"
          >
            ROOM_MECH_B
          </text>
          <text
            x={12 * SCALE + 16}
            y={toSvg(0, 6.5)[1]}
            fill="#3F3F46"
            fontSize={9}
            fontFamily="var(--font-jetbrains-mono), monospace"
          >
            HVAC / AHUs &amp; DOMESTIC PUMP
          </text>

          <text
            x={16}
            y={toSvg(0, 13.1)[1]}
            fill="#27272A"
            fontSize={16}
            fontWeight={600}
            fontFamily="var(--font-jetbrains-mono), monospace"
            letterSpacing="0.12em"
          >
            ROOM_ELEC_C
          </text>
          <text
            x={16}
            y={toSvg(0, 12.5)[1]}
            fill="#3F3F46"
            fontSize={9}
            fontFamily="var(--font-jetbrains-mono), monospace"
          >
            UPS &amp; MAIN DISTRIBUTION BOARD
          </text>

          {/* Double-line architectural walls */}
          {/* ROOM_MECH_A (0..12, 0..8) */}
          <rect
            x={0}
            y={toSvg(0, 8)[1]}
            width={12 * SCALE}
            height={8 * SCALE}
            fill="none"
            stroke="#363640"
            strokeWidth={4}
          />
          <rect
            x={0}
            y={toSvg(0, 8)[1]}
            width={12 * SCALE}
            height={8 * SCALE}
            fill="none"
            stroke="#09090B"
            strokeWidth={1.6}
          />

          {/* ROOM_MECH_B (12..24, 0..8) */}
          <rect
            x={12 * SCALE}
            y={toSvg(0, 8)[1]}
            width={12 * SCALE}
            height={8 * SCALE}
            fill="none"
            stroke="#363640"
            strokeWidth={4}
          />
          <rect
            x={12 * SCALE}
            y={toSvg(0, 8)[1]}
            width={12 * SCALE}
            height={8 * SCALE}
            fill="none"
            stroke="#09090B"
            strokeWidth={1.6}
          />

          {/* ROOM_ELEC_C (0..10, 8..14) */}
          <rect
            x={0}
            y={toSvg(0, 14)[1]}
            width={10 * SCALE}
            height={6 * SCALE}
            fill="none"
            stroke="#363640"
            strokeWidth={4}
          />
          <rect
            x={0}
            y={toSvg(0, 14)[1]}
            width={10 * SCALE}
            height={6 * SCALE}
            fill="none"
            stroke="#09090B"
            strokeWidth={1.6}
          />

          {/* Doorway gaps (clear wall segments + subtle threshold dashes) */}
          <rect
            x={12 * SCALE - 4}
            y={toSvg(0, 4.5)[1]}
            width={8}
            height={2.5 * SCALE}
            fill="#09090B"
          />
          <line
            x1={12 * SCALE}
            y1={toSvg(0, 4.5)[1]}
            x2={12 * SCALE}
            y2={toSvg(0, 2.0)[1]}
            stroke="#27272A"
            strokeWidth={1}
            strokeDasharray="4 4"
          />
          <rect
            x={1.5 * SCALE}
            y={toSvg(0, 8)[1] - 4}
            width={2.5 * SCALE}
            height={8}
            fill="#09090B"
          />
          <line
            x1={1.5 * SCALE}
            y1={toSvg(0, 8)[1]}
            x2={4.0 * SCALE}
            y2={toSvg(0, 8)[1]}
            stroke="#27272A"
            strokeWidth={1}
            strokeDasharray="4 4"
          />

          {/* Charging Dock Pad */}
          <g transform={`translate(${dockX}, ${dockY})`}>
            <rect
              x={-13}
              y={-13}
              width={26}
              height={26}
              rx={2}
              fill="#10B981"
              fillOpacity={0.08}
              stroke="#10B981"
              strokeWidth={1.2}
              strokeDasharray="4 2"
            />
            <path
              d="M -3 -5 L -3 1 L 0 1 L -1 6 L 4 -1 L 1 -1 L 2 -5 Z"
              fill="#10B981"
              fillOpacity={0.85}
            />
            <text
              x={18}
              y={3}
              fill="#10B981"
              fontSize={9}
              fontWeight={600}
              fontFamily="var(--font-jetbrains-mono), monospace"
            >
              DOCK
            </text>
          </g>

          {/* Scale bar (0m — 5m) in bottom-right empty void */}
          <g transform={`translate(${14.5 * SCALE}, ${toSvg(0, 10.6)[1]})`}>
            <rect x={-12} y={-22} width={5 * SCALE + 24} height={44} rx={3} fill="#101013" stroke="#24242B" strokeWidth={1} />
            <line x1={0} y1={2} x2={5 * SCALE} y2={2} stroke="#71717A" strokeWidth={1.2} />
            <line x1={0} y1={-4} x2={0} y2={8} stroke="#A1A1AA" strokeWidth={1.2} />
            <line x1={2.5 * SCALE} y1={-2} x2={2.5 * SCALE} y2={6} stroke="#71717A" strokeWidth={1} />
            <line x1={5 * SCALE} y1={-4} x2={5 * SCALE} y2={8} stroke="#A1A1AA" strokeWidth={1.2} />
            <text x={0} y={-8} fill="#A1A1AA" fontSize={9} fontFamily="var(--font-jetbrains-mono), monospace">
              0m
            </text>
            <text x={2.5 * SCALE - 8} y={-8} fill="#71717A" fontSize={9} fontFamily="var(--font-jetbrains-mono), monospace">
              2.5m
            </text>
            <text x={5 * SCALE - 12} y={-8} fill="#A1A1AA" fontSize={9} fontFamily="var(--font-jetbrains-mono), monospace">
              5m
            </text>
            <text x={0} y={16} fill="#52525B" fontSize={8} fontFamily="var(--font-jetbrains-mono), monospace">
              SCALE 1:{Math.round(100 / 1)} · 0.5m GRID
            </text>
          </g>

          {/* Rover trajectory trail (cyan dashed polyline) */}
          {trail.length > 1 && (
            <polyline
              points={trailPoints}
              fill="none"
              stroke="#38BDF8"
              strokeOpacity={0.55}
              strokeWidth={1.6}
              strokeDasharray="4 3"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          )}

          {/* Assets with custom CAD silhouettes */}
          {Object.entries(ASSET_COORDS).map(([code, [ax, ay]]) => {
            const [sx, sy] = toSvg(ax, ay);
            const asset = assetMap.get(code);
            const inc = asset?.open_incident;
            const isSelected = code === selectedAsset;
            const isCrit = inc?.severity === "SEV-1";
            const stroke = inc ? (isCrit ? "#EF4444" : "#F59E0B") : isSelected ? "#F4F4F5" : "#71717A";
            const fill = inc ? (isCrit ? "#2A1215" : "#271E0F") : "#141418";
            const labelCfg = LABEL_OFFSET[code] ?? { dx: 0, dy: -22, anchor: "middle" };
            const miniTag = inc ? buildMiniTelemetryTag(asset) : null;

            return (
              <g
                key={code}
                transform={`translate(${sx}, ${sy})`}
                onClick={() => onSelectAsset(code)}
                className="cursor-pointer"
                role="button"
                aria-label={`Select asset ${code}`}
              >
                {/* Pulsing target reticle for faulting assets */}
                {inc && (
                  <>
                    <circle
                      cx={0}
                      cy={0}
                      r={20}
                      fill="none"
                      stroke={isCrit ? "#EF4444" : "#F59E0B"}
                      strokeWidth={1.4}
                      className="animate-target-ring"
                    />
                    <circle
                      cx={0}
                      cy={0}
                      r={18}
                      fill="none"
                      stroke={isCrit ? "#EF4444" : "#F59E0B"}
                      strokeWidth={0.9}
                      strokeOpacity={0.6}
                      strokeDasharray="3 3"
                    />
                  </>
                )}

                {/* Selection corner brackets */}
                {isSelected && (
                  <path
                    d="M -22 -16 L -22 -22 L -16 -22 M 16 -22 L 22 -22 L 22 -16 M 22 16 L 22 22 L 16 22 M -16 22 L -22 22 L -22 16"
                    fill="none"
                    stroke="#38BDF8"
                    strokeWidth={1.3}
                  />
                )}

                <EquipmentGlyph code={code} stroke={stroke} fill={fill} />

                <text
                  x={labelCfg.dx}
                  y={labelCfg.dy}
                  textAnchor={labelCfg.anchor}
                  fill={inc ? (isCrit ? "#FCA5A5" : "#FCD34D") : isSelected ? "#F4F4F5" : "#A1A1AA"}
                  fontSize={9}
                  fontWeight={isSelected || inc ? 600 : 500}
                  fontFamily="var(--font-jetbrains-mono), monospace"
                >
                  {code}
                </text>

                {/* Floating mini telemetry tag on faulting assets */}
                {miniTag && (
                  <g transform={`translate(0, ${labelCfg.dy > 0 ? -31 : 21})`}>
                    <rect
                      x={-48}
                      y={-10}
                      width={96}
                      height={16}
                      rx={2}
                      fill="#101013"
                      stroke={isCrit ? "#EF4444" : "#F59E0B"}
                      strokeWidth={0.9}
                    />
                    <text
                      x={0}
                      y={1}
                      textAnchor="middle"
                      fill={isCrit ? "#EF4444" : "#F59E0B"}
                      fontSize={8.5}
                      fontWeight={600}
                      fontFamily="var(--font-jetbrains-mono), monospace"
                    >
                      {miniTag}
                    </text>
                  </g>
                )}
              </g>
            );
          })}

          {/* Bevelled Differential-Drive ROVER-01 + 60° Thermal IR FOV Cone */}
          {rover && (
            <g
              style={{
                transform: `translate(${roverSvgX}px, ${roverSvgY}px) rotate(${headingDeg}deg)`,
                transition: "transform 480ms cubic-bezier(0.25, 0.46, 0.45, 0.94)",
              }}
            >
              {/* Translucent 60° FOV scanning cone during active mission */}
              {isActiveNav && (
                <path
                  d={fovPath}
                  fill="url(#fov-cone-grad)"
                  stroke="#38BDF8"
                  strokeWidth={0.8}
                  strokeOpacity={0.35}
                />
              )}

              {/* 4 wheel treads */}
              <rect x={-9} y={-11} width={7} height={3} rx={0.8} fill="#27272A" stroke="#52525B" strokeWidth={0.6} />
              <rect x={3} y={-11} width={7} height={3} rx={0.8} fill="#27272A" stroke="#52525B" strokeWidth={0.6} />
              <rect x={-9} y={8} width={7} height={3} rx={0.8} fill="#27272A" stroke="#52525B" strokeWidth={0.6} />
              <rect x={3} y={8} width={7} height={3} rx={0.8} fill="#27272A" stroke="#52525B" strokeWidth={0.6} />

              {/* Bevelled chassis body */}
              <polygon
                points="-11,-7 8,-7 13,-3.5 13,3.5 8,7 -11,7 -13,4 -13,-4"
                fill="#17171C"
                stroke={
                  rover.e_stop_active || rover.status === "SAFE_HALTED" || rover.status === "RETURN_FAILED"
                    ? "#EF4444"
                    : rover.status === "OFFLINE"
                      ? "#52525B"
                      : isActiveNav
                        ? "#38BDF8"
                        : "#10B981"
                }
                strokeWidth={1.4}
              />

              {/* Central LiDAR turret */}
              <circle cx={-1} cy={0} r={4.2} fill="#09090B" stroke="#71717A" strokeWidth={1} />
              <circle
                cx={-1}
                cy={0}
                r={1.6}
                fill={
                  rover.e_stop_active || rover.status === "SAFE_HALTED"
                    ? "#EF4444"
                    : isActiveNav
                      ? "#38BDF8"
                      : "#10B981"
                }
              />

              {/* Directional nose chevron */}
              <path
                d="M 6 -3 L 10.5 0 L 6 3"
                fill="none"
                stroke="#F4F4F5"
                strokeWidth={1.3}
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </g>
          )}
        </svg>
      </div>
    </div>
  );
}
