"""Offline pump acoustic spectral feature extractor & PCA anomaly scorer (MIMII).

Safe `.npz` weight serialization (zero `pickle`) with strict provenance tagging:
- Emits `MIMII_PUMP_6DB_AE_V1` ONLY when a model trained on real MIMII data is loaded.
- Emits `DETERMINISTIC_SPECTRAL_FALLBACK` when unfitted or loaded from `--synthetic-smoke`.
"""

import argparse
import math
import wave
from pathlib import Path
from typing import Any

import numpy as np

from careops_schemas import DataOrigin

MIMII_SOURCE_TAG = "MIMII_PUMP_6DB"
SYNTHETIC_SMOKE_TAG = "SYNTHETIC_SMOKE"
MIMII_MODEL_LABEL = "MIMII_PUMP_6DB_AE_V1"
FALLBACK_MODEL_LABEL = "DETERMINISTIC_SPECTRAL_FALLBACK"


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
    """Lightweight PCA reconstruction-error scorer with safe `.npz` persistence."""

    def __init__(self, *, n_components: int = 4) -> None:
        self._n_components = n_components
        self._pca: Any | None = None
        self._pca_components: np.ndarray | None = None
        self._pca_mean: np.ndarray | None = None
        self._mean: np.ndarray | None = None
        self._std: np.ndarray | None = None
        self._error_scale: float = 1.0
        self.model_metadata_source: str | None = None

    @property
    def pca_model(self) -> Any | None:
        if self._pca is not None:
            return self._pca
        if self._pca_components is not None and self._pca_mean is not None:
            return True
        return None

    def fit(
        self,
        normal_waveforms: list[np.ndarray],
        sample_rate: int = 16000,
        *,
        metadata_source: str = MIMII_SOURCE_TAG,
    ) -> None:
        from sklearn.decomposition import PCA

        feats = np.vstack(
            [extract_spectral_features(w, sample_rate=sample_rate) for w in normal_waveforms]
        )
        self._mean = feats.mean(axis=0).astype(np.float32)
        self._std = np.maximum(feats.std(axis=0), 1e-4).astype(np.float32)
        norm = (feats - self._mean) / self._std
        n_comp = max(1, min(self._n_components, norm.shape[0], norm.shape[1]))
        self._pca = PCA(n_components=n_comp)
        self._pca.fit(norm)
        self._pca_components = np.asarray(self._pca.components_, dtype=np.float32)
        self._pca_mean = np.asarray(self._pca.mean_, dtype=np.float32)
        recon = self._pca.inverse_transform(self._pca.transform(norm))
        mse = np.mean((norm - recon) ** 2, axis=1)
        self._error_scale = float(max(np.percentile(mse, 95) * 2.0, 0.25))
        self.model_metadata_source = metadata_source

    def save(self, path: Path | str) -> Path:
        """Persist PCA weights and metadata cleanly to a safe `.npz` archive (zero pickle)."""
        if (
            self._pca_components is None
            or self._pca_mean is None
            or self._mean is None
            or self._std is None
        ):
            raise RuntimeError("Cannot save an unfitted AcousticAnomalyScorer.")
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        source_tag = str(self.model_metadata_source or SYNTHETIC_SMOKE_TAG)
        np.savez(
            out,
            pca_components=self._pca_components.astype(np.float32),
            pca_mean=self._pca_mean.astype(np.float32),
            feat_mean=self._mean.astype(np.float32),
            feat_std=self._std.astype(np.float32),
            error_scale=np.asarray([self._error_scale], dtype=np.float32),
            metadata_source=np.asarray([source_tag], dtype="U64"),
        )
        return out

    @classmethod
    def load(cls, path: Path | str) -> "AcousticAnomalyScorer":
        """Load PCA weights from `.npz` with `allow_pickle=False` (no sklearn needed)."""
        target = Path(path)
        with np.load(target, allow_pickle=False) as data:
            components = np.asarray(data["pca_components"], dtype=np.float32)
            pca_mean = np.asarray(data["pca_mean"], dtype=np.float32)
            feat_mean = np.asarray(data["feat_mean"], dtype=np.float32)
            feat_std = np.asarray(data["feat_std"], dtype=np.float32)
            error_scale = float(np.asarray(data["error_scale"], dtype=np.float32)[0])
            meta_src = str(np.asarray(data["metadata_source"])[0])

        inst = cls(n_components=int(components.shape[0]))
        inst._pca_components = components
        inst._pca_mean = pca_mean
        inst._mean = feat_mean
        inst._std = np.maximum(feat_std, 1e-4)
        inst._error_scale = max(error_scale, 1e-4)
        inst.model_metadata_source = meta_src
        return inst

    def _reconstruct_error(self, feats: np.ndarray) -> float:
        assert (
            self._mean is not None
            and self._std is not None
            and self._pca_components is not None
            and self._pca_mean is not None
        )
        norm = ((feats - self._mean) / self._std).astype(np.float32)
        centered = norm - self._pca_mean
        proj = centered @ self._pca_components.T
        recon = proj @ self._pca_components + self._pca_mean
        return float(np.mean((norm - recon) ** 2))

    def score_waveform(
        self,
        waveform: np.ndarray,
        sample_rate: int = 16000,
        *,
        data_origin: DataOrigin = DataOrigin.SIMULATED_ROBOT,
    ) -> dict[str, Any]:
        feats = extract_spectral_features(waveform, sample_rate=sample_rate)
        if self.pca_model is not None and self._mean is not None and self._std is not None:
            raw_err = self._reconstruct_error(feats)
            score = 1.0 - math.exp(-raw_err / max(self._error_scale, 1e-4))
            model_source = (
                MIMII_MODEL_LABEL
                if self.model_metadata_source == MIMII_SOURCE_TAG
                else FALLBACK_MODEL_LABEL
            )
        else:
            # Deterministic spectral high-frequency energy ratio fallback (no training data needed).
            total = float(np.sum(feats)) + 1e-6
            high_band = float(np.sum(feats[len(feats) // 2 :]))
            ratio = high_band / total
            score = max(0.0, min(1.0, (ratio - 0.25) / 0.55))
            model_source = FALLBACK_MODEL_LABEL

        score = round(max(0.0, min(1.0, score)), 4)
        return {
            "acoustic_anomaly_score": score,
            "model_source": model_source,
            "data_origin": data_origin.value,
        }


def _train_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CareOps acoustic PCA scorer CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    tr = sub.add_parser("train", help="Train and save safe .npz acoustic anomaly model")
    tr.add_argument("--input-dir", default="datasets/raw/mimii")
    tr.add_argument("--output", default="ml/artifacts/mimii_pump_ae.npz")
    tr.add_argument("--n-components", type=int, default=4)
    tr.add_argument(
        "--synthetic-smoke",
        action="store_true",
        help="Train on tiny synthetic waveforms for serialization smoke testing (non-MIMII)",
    )
    args = parser.parse_args(argv)

    scorer = AcousticAnomalyScorer(n_components=args.n_components)
    if args.synthetic_smoke:
        rng = np.random.default_rng(42)
        sr = 16000
        t = np.linspace(0, 0.25, int(sr * 0.25), endpoint=False, dtype=np.float32)
        normals = [
            (np.sin(2 * np.pi * 120 * t) + 0.05 * rng.standard_normal(t.size)).astype(np.float32)
            for _ in range(8)
        ]
        scorer.fit(normals, sample_rate=sr, metadata_source=SYNTHETIC_SMOKE_TAG)
        out = scorer.save(args.output)
        print(f"Saved SYNTHETIC_SMOKE artifact to {out} (reports {FALLBACK_MODEL_LABEL})")
        return 0

    in_dir = Path(args.input_dir)
    wav_files = sorted(in_dir.rglob("*.wav")) if in_dir.exists() else []
    normal_wavs = [p for p in wav_files if "normal" in str(p).lower()] or wav_files
    if not normal_wavs:
        print(
            f"No .wav files found under {in_dir}. Download MIMII first or pass --synthetic-smoke."
        )
        return 1

    waveforms: list[np.ndarray] = []
    sr = 16000
    for wf in normal_wavs[:200]:
        arr, sr = load_wav_mono(wf)
        waveforms.append(arr)
    scorer.fit(waveforms, sample_rate=sr, metadata_source=MIMII_SOURCE_TAG)
    out = scorer.save(args.output)
    print(f"Saved {MIMII_MODEL_LABEL} artifact ({len(waveforms)} clips) to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_train_cli())
