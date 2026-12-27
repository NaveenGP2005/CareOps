"""Offline pump acoustic spectral feature extractor & PCA anomaly scorer (MIMII)."""

import math
import wave
from pathlib import Path
from typing import Any

import numpy as np

from careops_schemas import DataOrigin


def load_wav_mono(path: Path) -> tuple[np.ndarray, int]:
    """Load PCM16 mono/stereo WAV file as float32 normalized to `[-1, 1]`."""
    with wave.open(str(path), "rb") as wf:
        sample_rate = wf.getframerate()
        n_channels = wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if n_channels > 1:
        samples = samples.reshape(-1, n_channels).mean(axis=1)
    return samples, sample_rate


def extract_spectral_features(
    waveform: np.ndarray,
    sample_rate: int = 16000,
    *,
    n_bands: int = 16,
) -> np.ndarray:
    """Compute compact log-energy FFT band features (deterministic, CPU-fast)."""
    sig = np.asarray(waveform, dtype=np.float32).flatten()
    if sig.size < 16:
        return np.zeros(n_bands, dtype=np.float32)

    sig = sig - float(np.mean(sig))
    window = np.hanning(sig.size).astype(np.float32)
    spectrum = np.abs(np.fft.rfft(sig * window)) ** 2
    edges = np.linspace(0, spectrum.size, n_bands + 1, dtype=int)
    bands = np.zeros(n_bands, dtype=np.float32)
    for i in range(n_bands):
        lo, hi = int(edges[i]), int(edges[i + 1])
        if hi <= lo:
            continue
        bands[i] = math.log1p(float(np.mean(spectrum[lo:hi])))
    _ = sample_rate
    return bands


class AcousticAnomalyScorer:
    """Lightweight PCA reconstruction-error scorer with deterministic fallback baseline."""

    def __init__(self, *, n_components: int = 4) -> None:
        self._n_components = n_components
        self._pca: Any | None = None
        self._mean: np.ndarray | None = None
        self._std: np.ndarray | None = None
        self._error_scale: float = 1.0

    @property
    def pca_model(self) -> Any | None:
        return self._pca

    def fit(self, normal_waveforms: list[np.ndarray], sample_rate: int = 16000) -> None:
        from sklearn.decomposition import PCA

        feats = np.vstack(
            [extract_spectral_features(w, sample_rate=sample_rate) for w in normal_waveforms]
        )
        self._mean = feats.mean(axis=0)
        self._std = np.maximum(feats.std(axis=0), 1e-4)
        norm = (feats - self._mean) / self._std
        n_comp = max(1, min(self._n_components, norm.shape[0], norm.shape[1]))
        self._pca = PCA(n_components=n_comp)
        self._pca.fit(norm)
        recon = self._pca.inverse_transform(self._pca.transform(norm))
        mse = np.mean((norm - recon) ** 2, axis=1)
        self._error_scale = float(max(np.percentile(mse, 95) * 2.0, 0.25))

    def score_waveform(
        self,
        waveform: np.ndarray,
        sample_rate: int = 16000,
        *,
        data_origin: DataOrigin = DataOrigin.SIMULATED_ROBOT,
    ) -> dict[str, Any]:
        feats = extract_spectral_features(waveform, sample_rate=sample_rate)
        if self.pca_model is not None and self._mean is not None and self._std is not None:
            norm = ((feats - self._mean) / self._std).reshape(1, -1)
            recon = self.pca_model.inverse_transform(self.pca_model.transform(norm))
            raw_err = float(np.mean((norm - recon) ** 2))
            score = 1.0 - math.exp(-raw_err / max(self._error_scale, 1e-4))
            model_source = "MIMII_PUMP_6DB_AE_V1"
        else:
            # Deterministic spectral high-frequency energy ratio fallback (no training data needed).
            total = float(np.sum(feats)) + 1e-6
            high_band = float(np.sum(feats[len(feats) // 2 :]))
            ratio = high_band / total
            score = max(0.0, min(1.0, (ratio - 0.25) / 0.55))
            model_source = "DETERMINISTIC_SPECTRAL_FALLBACK"

        score = round(max(0.0, min(1.0, score)), 4)
        return {
            "acoustic_anomaly_score": score,
            "model_source": model_source,
            "data_origin": data_origin.value,
        }

