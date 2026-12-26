"""Offline IR thermal hotspot evaluator & classifier (Mendeley Motor Thermal v3)."""

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from careops_schemas import DataOrigin


def classify_thermal_array(
    thermal_c: np.ndarray,
    *,
    ambient_c: float | None = None,
    warn_c: float = 70.0,
    crit_c: float = 85.0,
    data_origin: DataOrigin = DataOrigin.SIMULATED_ROBOT,
) -> dict[str, Any]:
    """Classify a 2D temperature matrix into `NORMAL | BEARING_HOTSPOT_WARN | HIGH`."""
    arr = np.asarray(thermal_c, dtype=np.float32)
    if arr.size == 0:
        raise ValueError("Thermal array must not be empty.")

    t_max = float(np.max(arr))
    t_ambient = float(ambient_c if ambient_c is not None else np.percentile(arr, 10))
    t_delta = t_max - t_ambient

    if t_max >= crit_c or (t_max >= 75.0 and t_delta >= 40.0):
        label = "BEARING_HOTSPOT_HIGH"
        confidence = min(0.98, round(0.75 + (t_max - 70.0) / 80.0, 3))
    elif t_max >= warn_c or t_delta >= 32.0:
        label = "BEARING_HOTSPOT_WARN"
        confidence = min(0.92, round(0.65 + (t_max - 60.0) / 100.0, 3))
    else:
        label = "NORMAL"
        confidence = min(0.96, round(0.80 + max(0.0, 60.0 - t_max) / 100.0, 3))

    return {
        "thermal_max_c": round(t_max, 2),
        "thermal_ambient_c": round(t_ambient, 2),
        "thermal_delta_c": round(t_delta, 2),
        "thermal_anomaly_class": label,
        "confidence": max(0.0, min(1.0, confidence)),
        "data_origin": data_origin.value,
    }


def evaluate_thermal_image(
    image_path: Path,
    *,
    min_temp_c: float = 20.0,
    max_temp_c: float = 100.0,
    data_origin: DataOrigin = DataOrigin.PUBLIC_BENCHMARK,
) -> dict[str, Any]:
    """Map grayscale/pseudocolor IR image intensities linearly onto `[min_temp_c, max_temp_c]`."""
    img = Image.open(image_path).convert("L")
    gray = np.asarray(img, dtype=np.float32) / 255.0
    thermal_c = min_temp_c + gray * (max_temp_c - min_temp_c)
    return classify_thermal_array(thermal_c, data_origin=data_origin)

