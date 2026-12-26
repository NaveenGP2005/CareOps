"""Offline public-benchmark evaluation CLI (`data_origin='PUBLIC_BENCHMARK'`).

Strictly reports `NOT_DOWNLOADED` when raw datasets are absent — NEVER fabricates metrics
or mixes public benchmark evaluations with Digital Twin SRE operational metrics.
"""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from careops_schemas import DataOrigin
from ml.acoustic_ae import AcousticAnomalyScorer, load_wav_mono
from ml.thermal_classifier import evaluate_thermal_image
from ml.vibration_fft import extract_vibration_features, load_hust_mat_signal


def run_offline_evaluation(
    *,
    raw_dir: Path = Path("datasets/raw"),
    output_path: Path | None = Path("datasets/processed/eval_metrics.json"),
) -> dict[str, Any]:
    results: dict[str, Any] = {
        "data_origin": DataOrigin.PUBLIC_BENCHMARK.value,
        "evaluated_at": datetime.now(UTC).isoformat(),
        "note": (
            "Offline public-dataset benchmarks ONLY. Kept strictly separate from "
            "CareOps Digital Twin SRE operational metrics (MTTD/MTTA/MTTM)."
        ),
        "benchmarks": {},
    }

    # 1. MIMII acoustic dataset (.wav clips)
    mimii_dir = raw_dir / "mimii"
    wav_files = sorted(mimii_dir.rglob("*.wav")) if mimii_dir.exists() else []
    if not wav_files:
        results["benchmarks"]["mimii"] = {"status": "NOT_DOWNLOADED", "count": 0}
    else:
        scorer = AcousticAnomalyScorer()
        scores = []
        for wf in wav_files[:20]:
            wave_arr, sr = load_wav_mono(wf)
            scores.append(
                scorer.score_waveform(wave_arr, sr, data_origin=DataOrigin.PUBLIC_BENCHMARK)[
                    "acoustic_anomaly_score"
                ]
            )
        results["benchmarks"]["mimii"] = {
            "status": "EVALUATED",
            "count": len(scores),
            "mean_anomaly_score": round(sum(scores) / len(scores), 4),
        }

    # 2. HUST bearing vibration dataset (.mat files)
    hust_dir = raw_dir / "hust"
    mat_files = sorted(hust_dir.rglob("*.mat")) if hust_dir.exists() else []
    if not mat_files:
        results["benchmarks"]["hust"] = {"status": "NOT_DOWNLOADED", "count": 0}
    else:
        rms_vals = []
        for mf in mat_files[:20]:
            sig, fs = load_hust_mat_signal(mf)
            feats = extract_vibration_features(
                sig, sample_rate_hz=fs, data_origin=DataOrigin.PUBLIC_BENCHMARK
            )
            rms_vals.append(feats["rms"])
        results["benchmarks"]["hust"] = {
            "status": "EVALUATED",
            "count": len(rms_vals),
            "mean_rms": round(sum(rms_vals) / len(rms_vals), 5),
        }

    # 3. Mendeley thermal motor images (.png/.jpg)
    mendeley_dir = raw_dir / "mendeley"
    img_files = (
        sorted(p for p in mendeley_dir.rglob("*") if p.suffix.lower() in {".png", ".jpg", ".jpeg"})
        if mendeley_dir.exists()
        else []
    )
    if not img_files:
        results["benchmarks"]["mendeley"] = {"status": "NOT_DOWNLOADED", "count": 0}
    else:
        classes: dict[str, int] = {}
        for im in img_files[:20]:
            pred = evaluate_thermal_image(im, data_origin=DataOrigin.PUBLIC_BENCHMARK)
            cls = pred["thermal_anomaly_class"]
            classes[cls] = classes.get(cls, 0) + 1
        results["benchmarks"]["mendeley"] = {
            "status": "EVALUATED",
            "count": len(img_files[:20]),
            "class_counts": classes,
        }

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(results, indent=2, sort_keys=True), encoding="utf-8")

    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CareOps offline public benchmark evaluator")
    parser.add_argument("--raw-dir", default="datasets/raw")
    parser.add_argument("--output", default="datasets/processed/eval_metrics.json")
    args = parser.parse_args(argv)
    summary = run_offline_evaluation(
        raw_dir=Path(args.raw_dir),
        output_path=Path(args.output),
    )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

