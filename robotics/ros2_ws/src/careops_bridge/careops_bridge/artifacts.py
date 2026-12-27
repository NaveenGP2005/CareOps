"""Inspection artifact generator consuming decoupled `/rover/thermal/observation` readings."""

import logging
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
from PIL import Image, ImageDraw

try:
    from ml.acoustic_ae import FALLBACK_MODEL_LABEL, AcousticAnomalyScorer
except ImportError:
    AcousticAnomalyScorer = None  # type: ignore[assignment,misc]
    FALLBACK_MODEL_LABEL = "DETERMINISTIC_SPECTRAL_FALLBACK"

logger = logging.getLogger("careops.bridge.artifacts")


def load_acoustic_scorer(model_path: str | None = None) -> Any | None:
    """Instantiate `AcousticAnomalyScorer` ONCE at node startup from safe `.npz` if present."""
    if AcousticAnomalyScorer is None:
        return None
    if model_path:
        target = Path(model_path)
        if target.is_file():
            try:
                scorer = AcousticAnomalyScorer.load(target)
                logger.info(
                    "Loaded acoustic model from %s (source=%s)",
                    target,
                    scorer.model_metadata_source,
                )
                return scorer
            except Exception as exc:
                logger.warning(
                    "Failed loading acoustic model %s (%s); using fallback.", target, exc
                )
    return AcousticAnomalyScorer()


def _compute_acoustic_score(
    vibration_rms_mms: float,
    acoustic_scorer: Any | None = None,
) -> tuple[float, str]:
    sr = 16000
    t = np.linspace(0, 0.2, int(sr * 0.2), endpoint=False, dtype=np.float32)
    high_freq_amp = max(0.02, min(2.5, (vibration_rms_mms - 1.0) * 0.65))
    waveform = (
        0.4 * np.sin(2 * np.pi * 120 * t)
        + high_freq_amp * np.sin(2 * np.pi * 4800 * t)
    )
    scorer = acoustic_scorer
    if scorer is not None:
        res = scorer.score_waveform(waveform, sample_rate=sr)
        return float(res["acoustic_anomaly_score"]), str(res["model_source"])
    score = max(0.05, min(0.98, round((vibration_rms_mms - 0.9) / 3.2, 3)))
    return score, FALLBACK_MODEL_LABEL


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
    thermal_observation: dict[str, Any],
    artifact_root: Path,
    acoustic_scorer: Any | None = None,
) -> dict[str, Any]:
    """Assemble canonical `InspectionReport` strictly from `/rover/thermal/observation`."""
    t_max = float(thermal_observation.get("thermal_max_c", 30.0))
    t_amb = float(thermal_observation.get("thermal_ambient_c", 30.0))
    t_delta = round(t_max - t_amb, 2)
    vib = float(thermal_observation.get("vibration_rms_mms", 1.15))
    leak = bool(thermal_observation.get("leak_detected", False))
    ac_score, ac_src = _compute_acoustic_score(vib, acoustic_scorer=acoustic_scorer)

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
        "leak_visual_detected": leak,
        "artifacts": {
            "thermal_image_uri": f"/api/v1/artifacts/{incident_id}/thermal.png",
            "rgb_image_uri": f"/api/v1/artifacts/{incident_id}/rgb.png",
            "audio_clip_uri": None,
        },
        "_local_files": {"thermal": th_uri, "rgb": rgb_uri},
    }
