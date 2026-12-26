"""Offline RMS vibration & FFT bearing feature extractor (HUST `.mat` compatible)."""

from pathlib import Path
from typing import Any

import numpy as np
from scipy.io import loadmat
from scipy.stats import kurtosis

from careops_schemas import DataOrigin


def load_hust_mat_signal(path: Path) -> tuple[np.ndarray, float]:
    """Load 1D vibration array and sampling rate from a HUST `.mat` file."""
    mat = loadmat(str(path))
    fs = float(np.squeeze(mat.get("fs", 51200.0)))
    for key in ("data", "signal", "acc", "vibration"):
        if key in mat:
            return np.asarray(mat[key], dtype=np.float64).flatten(), fs
    # Fall back to first non-dunder numeric array.
    for key, val in mat.items():
        if not key.startswith("__") and isinstance(val, np.ndarray) and val.size > 16:
            return val.astype(np.float64).flatten(), fs
    raise ValueError(f"No vibration waveform array found in {path}")


def extract_vibration_features(
    signal: np.ndarray,
    *,
    sample_rate_hz: float = 51200.0,
    data_origin: DataOrigin = DataOrigin.PUBLIC_BENCHMARK,
) -> dict[str, Any]:
    """Compute RMS, peak, crest factor, kurtosis, dominant FFT peak & high-freq ratio."""
    sig = np.asarray(signal, dtype=np.float64).flatten()
    if sig.size < 16:
        raise ValueError("Vibration signal must contain at least 16 samples.")

    centered = sig - float(np.mean(sig))
    rms = float(np.sqrt(np.mean(centered**2)))
    peak = float(np.max(np.abs(centered)))
    crest_factor = peak / rms if rms > 1e-12 else 0.0
    kurt = float(kurtosis(centered, fisher=False)) if rms > 1e-12 else 3.0

    window = np.hanning(centered.size)
    fft_mag = np.abs(np.fft.rfft(centered * window))
    freqs = np.fft.rfftfreq(centered.size, d=1.0 / sample_rate_hz)
    # Ignore DC bin.
    if fft_mag.size > 1:
        peak_idx = int(np.argmax(fft_mag[1:])) + 1
        dominant_hz = float(freqs[peak_idx])
    else:
        dominant_hz = 0.0

    high_mask = freqs >= (0.25 * (sample_rate_hz / 2.0))
    total_energy = float(np.sum(fft_mag**2)) + 1e-12
    high_ratio = float(np.sum(fft_mag[high_mask] ** 2)) / total_energy

    return {
        "rms": round(rms, 5),
        "peak": round(peak, 5),
        "crest_factor": round(crest_factor, 4),
        "kurtosis": round(kurt, 4),
        "dominant_freq_hz": round(dominant_hz, 2),
        "high_freq_energy_ratio": round(high_ratio, 4),
        "iso_zone_c_exceeded": rms >= 2.80,
        "iso_zone_d_exceeded": rms >= 4.50,
        "data_origin": data_origin.value,
    }

