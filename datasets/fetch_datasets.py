"""On-demand CC-licensed public benchmark dataset fetcher (`data_origin='PUBLIC_BENCHMARK'`).

NEVER auto-run during CI or pytest. Raw downloads stay inside git-ignored `datasets/raw/`.

Usage:
    python datasets/fetch_datasets.py --dataset mimii --dry-run
    python datasets/fetch_datasets.py --dataset hust --output-dir datasets/raw
"""

import argparse
import hashlib
import json
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

APPROVED_DATASETS: dict[str, dict[str, Any]] = {
    "mimii": {
        "name": "MIMII Sound Dataset (Pump 6 dB SNR)",
        "license": "CC BY-SA 4.0",
        "source_url": "https://zenodo.org/records/3384388/files/6_dB_pump.zip?download=1",
        "filename": "6_dB_pump.zip",
        "notes": "Offline rover acoustic anomaly autoencoder training/evaluation only.",
    },
    "hust": {
        "name": "HUST Bearing Dataset (6204-6208)",
        "license": "CC0 1.0",
        "source_url": "https://data.mendeley.com/datasets/cbv7jyx4p9/3",
        "filename": "hust_bearing_dataset.zip",
        "notes": (
            "Manual browser download may be required if Mendeley serves an HTML landing page; "
            "place archive in datasets/raw/hust/ and re-run with --register-only."
        ),
    },
    "mendeley": {
        "name": "Induction Motor Thermal Images v3 (Najafi et al.)",
        "license": "CC BY 4.0",
        "source_url": "https://data.mendeley.com/datasets/m93n9k3f4y/3",
        "filename": "motor_thermal_v3.zip",
        "notes": "Offline thermal anomaly classifier benchmark only.",
    },
}

REJECTED_DATASETS: dict[str, str] = {
    "ai4i": "UCI AI4I 2020 rejected: synthetic CNC tool wear (domain mismatch).",
    "cwru": "CWRU rejected: unlicensed dataset.",
    "paderborn": "Paderborn rejected: CC BY-NC 4.0 non-commercial restriction.",
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def update_manifest(output_dir: Path, dataset_key: str, entry: dict[str, Any]) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        manifest = {"data_origin": "PUBLIC_BENCHMARK", "datasets": {}}
    manifest["datasets"][dataset_key] = entry
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return manifest_path


def fetch_dataset(
    dataset_key: str,
    *,
    output_dir: Path = Path("datasets/raw"),
    dry_run: bool = False,
    register_only: bool = False,
) -> dict[str, Any]:
    key = dataset_key.strip().lower()
    if key in REJECTED_DATASETS:
        raise ValueError(REJECTED_DATASETS[key])
    if key not in APPROVED_DATASETS:
        allowed = ", ".join(sorted(APPROVED_DATASETS))
        raise ValueError(f"Unknown dataset '{dataset_key}'. Approved keys: {allowed}")

    spec = APPROVED_DATASETS[key]
    target_dir = output_dir / key
    target_file = target_dir / spec["filename"]

    entry: dict[str, Any] = {
        "dataset": key,
        "name": spec["name"],
        "license": spec["license"],
        "source_url": spec["source_url"],
        "data_origin": "PUBLIC_BENCHMARK",
        "target_path": str(target_file),
        "notes": spec["notes"],
    }

    if dry_run:
        entry["status"] = "DRY_RUN"
        return entry

    target_dir.mkdir(parents=True, exist_ok=True)
    if not register_only:
        urllib.request.urlretrieve(spec["source_url"], target_file)  # noqa: S310

    if not target_file.exists():
        raise FileNotFoundError(
            f"Expected dataset archive at {target_file}. Download manually or omit --register-only."
        )

    entry["status"] = "DOWNLOADED"
    entry["sha256"] = sha256_file(target_file)
    entry["size_bytes"] = target_file.stat().st_size
    entry["recorded_at"] = datetime.now(UTC).isoformat()
    update_manifest(output_dir, key, entry)
    return entry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CareOps on-demand public dataset fetcher")
    parser.add_argument("--dataset", required=True, help="mimii | hust | mendeley")
    parser.add_argument("--output-dir", default="datasets/raw", help="Destination root directory")
    parser.add_argument("--dry-run", action="store_true", help="Print metadata without downloading")
    parser.add_argument(
        "--register-only",
        action="store_true",
        help="Compute SHA-256 and update manifest for an already-placed local archive",
    )
    args = parser.parse_args(argv)
    try:
        info = fetch_dataset(
            args.dataset,
            output_dir=Path(args.output_dir),
            dry_run=args.dry_run,
            register_only=args.register_only,
        )
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(info, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

