"""Inspection artifact generator: queries simulator TRUE physical temp + renders PNGs."""

import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import numpy as np
from PIL import Image, ImageDraw

try:
    from ml.acoustic_ae import AcousticAnomalyScorer
except ImportError:
    AcousticAnomalyScorer = None  # type: ignore[assignment,misc]


def fetch_true_physical_state(
    simulator_base_url: str,
    target_asset_id: str,
    *,
    timeout_sec: float = 5.0,
) -> dict[str, Any]:
    """Read true physical surface temp (NOT biased fixed sensor) from simulator `:8010/state`."""
    url = f"{simulator_base_url.rstrip('/')}/state"
    with httpx.Client(timeout=timeout_sec) as client:
        resp = client.get(url)
        resp.raise_for_status()
        data = resp.json()
    asset_state = (data.get("assets") or {}).get(target_asset_id) or {}
    ambient_c = float(data.get("ambient_temp_c", 30.0))
    true_temp_c = float(asset_state.get("true_bearing_temp_c") or (ambient_c + 20.0))
    vib = float(asset_state.get("vibration_rms_mms") or 1.15)
    leak = bool((asset_state.get("extra_metrics") or {}).get("floor_leak_state", 0.0) >= 0.5)
    return {
        "ambient_temp_c": ambient_c,
        "true_bearing_temp_c": true_temp_c,
        "vibration_rms_mms": vib,
        "leak_detected": leak,
    }


def _compute_acoustic_score(vibration_rms_mms: float) -> tuple[float, str]:
    sr = 16000
    t = np.linspace(0, 0.2, int(sr * 0.2), endpoint=False, dtype=np.float32)
    # Synthesize simulated acoustic clip energy proportional to mechanical vibration RMS.
    high_freq_amp = max(0.02, min(2.5, (vibration_rms_mms - 1.0) * 0.65))
    waveform = (
        0.4 * np.sin(2 * np.pi * 120 * t)
        + high_freq_amp * np.sin(2 * np.pi * 4800 * t)
    )
    if AcousticAnomalyScorer is not None:
        res = AcousticAnomalyScorer().score_waveform(waveform, sample_rate=sr)
        return float(res["acoustic_anomaly_score"]), str(res["model_source"])
    score = max(0.05, min(0.98, round((vibration_rms_mms - 0.9) / 3.2, 3)))
    return score, "DETERMINISTIC_SPECTRAL_FALLBACK_V1"


def _thermal_color(norm: float) -> tuple[int, int, int]:
    v = max(0.0, min(1.0, norm))
    if v < 0.35:
        t = v / 0.35
        return (int(20 + 60 * t), int(30 + 90 * t), int(140 + 90 * t))
    if v < 0.7:
        t = (v - 0.35) / 0.35
        return (int(80 + 175 * t), int(120 + 80 * t), int(230 - 180 * t))
    t = (v - 0.7) / 0.3
    return (255, int(200 - 160 * t), int(50 - 30 * t))


def render_inspection_pngs(
    *,
    out_dir: Path,
    asset_code: str,
    ambient_c: float,
    hotspot_c: float,
) -> tuple[str, str]:
    """Render annotated thermal IR and RGB preview PNGs onto shared artifacts volume."""
    out_dir.mkdir(parents=True, exist_ok=True)
    w, h = 240, 160

    # Thermal heatmap image
    th = Image.new("RGB", (w, h))
    px = th.load()
    cx, cy = w * 0.55, h * 0.52
    for y in range(h):
        for x in range(w):
            dist = math.hypot(x - cx, y - cy) / 55.0
            local_t = ambient_c + (hotspot_c - ambient_c) * math.exp(-(dist * dist))
            norm = (local_t - 25.0) / 65.0
            px[x, y] = _thermal_color(norm)
    d_th = ImageDraw.Draw(th)
    d_th.rectangle([4, 4, w - 4, 24], fill=(10, 14, 24))
    d_th.text((8, 8), f"{asset_code} IR {hotspot_c:.1f}C", fill=(255, 220, 120))
    th_path = out_dir / "thermal.png"
    th.save(th_path)

    # Synthetic RGB plant snapshot
    rgb = Image.new("RGB", (w, h), color=(34, 42, 54))
    d_rgb = ImageDraw.Draw(rgb)
    d_rgb.rectangle([60, 48, 180, 122], fill=(45, 92, 130), outline=(140, 185, 220), width=2)
    d_rgb.ellipse([112, 66, 152, 106], fill=(70, 80, 96), outline=(220, 220, 230), width=2)
    d_rgb.rectangle([4, 4, w - 4, 24], fill=(10, 14, 24))
    d_rgb.text((8, 8), f"ROVER-01 RGB {asset_code}", fill=(180, 240, 210))
    rgb_path = out_dir / "rgb.png"
    rgb.save(rgb_path)
    return str(th_path), str(rgb_path)


def build_inspection_report(
    *,
    incident_id: str,
    robot_task_id: str,
    target_asset_id: str,
    pose_error_m: float,
    simulator_base_url: str,
    artifact_root: Path,
) -> dict[str, Any]:
    """Assemble canonical `InspectionReport` dict tagged `data_origin='SIMULATED_ROBOT'`."""
    phys = fetch_true_physical_state(simulator_base_url, target_asset_id)
    t_max = float(phys["true_bearing_temp_c"])
    t_amb = float(phys["ambient_temp_c"])
    t_delta = round(t_max - t_amb, 2)
    ac_score, ac_src = _compute_acoustic_score(float(phys["vibration_rms_mms"]))

    if t_max >= 70.0:
        t_class = "BEARING_HOTSPOT_HIGH"
    elif t_max >= 62.0:
        t_class = "BEARING_HOTSPOT_WARN"
    else:
        t_class = "NORMAL"

    out_dir = artifact_root / incident_id
    th_uri, rgb_uri = render_inspection_pngs(
        out_dir=out_dir,
        asset_code=target_asset_id,
        ambient_c=t_amb,
        hotspot_c=t_max,
    )
    return {
        "report_id": f"insp_{uuid4().hex[:12]}",
        "robot_task_id": robot_task_id,
        "incident_id": incident_id,
        "data_origin": "SIMULATED_ROBOT",
        "captured_at": datetime.now(UTC).isoformat(),
        "pose_error_m": round(max(0.0, pose_error_m), 4),
        "thermal_max_c": round(t_max, 2),
        "thermal_ambient_c": round(t_amb, 2),
        "thermal_delta_c": t_delta,
        "thermal_anomaly_class": t_class,
        "acoustic_anomaly_score": round(ac_score, 4),
        "acoustic_model_source": ac_src,
        "leak_visual_detected": bool(phys["leak_detected"]),
        "artifacts": {
            "thermal_image_uri": f"/api/v1/artifacts/{incident_id}/thermal.png",
            "rgb_image_uri": f"/api/v1/artifacts/{incident_id}/rgb.png",
            "audio_clip_uri": None,
        },
        "_local_files": {"thermal": th_uri, "rgb": rgb_uri},
    }

