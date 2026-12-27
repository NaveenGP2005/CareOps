"""Unit tests for offline ML scorers and on-demand dataset fetcher (zero downloads)."""

import numpy as np
import pytest

from careops_schemas import DataOrigin
from datasets.fetch_datasets import fetch_dataset
from ml.acoustic_ae import AcousticAnomalyScorer, extract_spectral_features
from ml.evaluate import run_offline_evaluation
from ml.thermal_classifier import classify_thermal_array
from ml.vibration_fft import extract_vibration_features


def test_acoustic_scorer_fallback_and_fitted_pca() -> None:
    rng = np.random.default_rng(42)
    sr = 16000
    t = np.linspace(0, 0.25, int(sr * 0.25), endpoint=False)
    normals = [
        np.sin(2 * np.pi * 120 * t) + 0.05 * rng.standard_normal(t.size) for _ in range(8)
    ]
    faulty = np.sin(2 * np.pi * 120 * t) + 1.5 * np.sin(2 * np.pi * 5400 * t)

    feats = extract_spectral_features(normals[0], sample_rate=sr)
    assert feats.shape == (16,)

    # Unfitted deterministic fallback
    fallback_scorer = AcousticAnomalyScorer()
    res_fb = fallback_scorer.score_waveform(faulty, sample_rate=sr)
    assert 0.0 <= res_fb["acoustic_anomaly_score"] <= 1.0
    assert res_fb["data_origin"] == DataOrigin.SIMULATED_ROBOT.value
    assert fallback_scorer.pca_model is None
    assert res_fb["model_source"] == "DETERMINISTIC_SPECTRAL_FALLBACK"

    # Fitted PCA scorer separates faulty high-freq spike from nominal baseline
    fitted = AcousticAnomalyScorer(n_components=2)
    fitted.fit(normals, sample_rate=sr)
    s_norm = fitted.score_waveform(
        normals[0], sample_rate=sr, data_origin=DataOrigin.PUBLIC_BENCHMARK
    )
    s_fault = fitted.score_waveform(
        faulty, sample_rate=sr, data_origin=DataOrigin.PUBLIC_BENCHMARK
    )
    assert fitted.pca_model is not None
    assert s_norm["model_source"] == "MIMII_PUMP_6DB_AE_V1"
    assert s_fault["model_source"] == "MIMII_PUMP_6DB_AE_V1"
    assert s_norm["data_origin"] == DataOrigin.PUBLIC_BENCHMARK.value
    assert s_fault["acoustic_anomaly_score"] > s_norm["acoustic_anomaly_score"]


def test_vibration_fft_feature_extractor() -> None:
    fs = 10000.0
    t = np.linspace(0, 0.5, int(fs * 0.5), endpoint=False)
    sig = 5.0 * np.sqrt(2) * np.sin(2 * np.pi * 50.0 * t)
    feats = extract_vibration_features(sig, sample_rate_hz=fs)
    assert 4.8 <= feats["rms"] <= 5.2
    assert 48.0 <= feats["dominant_freq_hz"] <= 52.0
    assert feats["iso_zone_c_exceeded"] is True
    assert feats["iso_zone_d_exceeded"] is True
    assert feats["data_origin"] == DataOrigin.PUBLIC_BENCHMARK.value


def test_thermal_classifier_thresholds() -> None:
    normal_arr = np.full((16, 16), 30.0, dtype=np.float32)
    normal_arr[6:10, 6:10] = 52.0
    r_norm = classify_thermal_array(normal_arr)
    assert r_norm["thermal_anomaly_class"] == "NORMAL"
    assert r_norm["data_origin"] == DataOrigin.SIMULATED_ROBOT.value

    hot_arr = np.full((16, 16), 30.0, dtype=np.float32)
    hot_arr[6:10, 6:10] = 77.4
    r_hot = classify_thermal_array(hot_arr, data_origin=DataOrigin.PUBLIC_BENCHMARK)
    assert r_hot["thermal_anomaly_class"] == "BEARING_HOTSPOT_HIGH"
    assert r_hot["data_origin"] == DataOrigin.PUBLIC_BENCHMARK.value


def test_offline_evaluator_reports_not_downloaded_honestly(tmp_path) -> None:
    out = run_offline_evaluation(raw_dir=tmp_path / "empty_raw", output_path=tmp_path / "m.json")
    assert out["data_origin"] == DataOrigin.PUBLIC_BENCHMARK.value
    for key in ("mimii", "hust", "mendeley"):
        assert out["benchmarks"][key]["status"] == "NOT_DOWNLOADED"


def test_dataset_fetcher_dry_run_and_rejections() -> None:
    info = fetch_dataset("mimii", dry_run=True)
    assert info["status"] == "DRY_RUN"
    assert info["data_origin"] == DataOrigin.PUBLIC_BENCHMARK.value
    assert "CC BY-SA 4.0" in info["license"]

    for rejected in ("ai4i", "cwru", "paderborn"):
        with pytest.raises(ValueError, match="rejected"):
            fetch_dataset(rejected, dry_run=True)

