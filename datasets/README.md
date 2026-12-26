# CareOps Offline Datasets (`datasets/`)

> **Data Provenance Notice:** All datasets referenced here are **offline public benchmark datasets** (`data_origin = "PUBLIC_BENCHMARK"`). They are **never** presented as live hospital telemetry, clinical data, or production plant-room readings.

Raw and processed dataset files are **git-ignored** (`raw/` and `processed/`). Only download scripts, manifests, and evaluation metadata belong in version control.

## Approved Public Datasets (Blueprint §4)
| Dataset | License | Intended Offline Use |
| :--- | :--- | :--- |
| **MIMII** (`6_dB_pump.zip`, `0_dB_pump.zip`) | CC BY-SA 4.0 | Rover acoustic anomaly autoencoder (`ml/`) |
| **HUST Bearing Dataset** (`6204`–`6208`) | CC0 1.0 | RMS vibration velocity & FFT bearing fault extractor validation |
| **Induction Motor Thermal Images v3** (Najafi et al.) | CC BY 4.0 | Rover thermal anomaly classifier benchmark |
| **LBNL FDD Chiller & Single-Duct AHU** | CC BY 4.0 | Post-MVP Scenario 2 HVAC benchmark & Brick `.ttl` reference |
| **BDG2** (optional) | CC BY 4.0 | Diurnal load calibration |
| **BattLeDIM** (optional) | CC BY | Post-MVP Scenario 3 hydraulic leak reference |

## On-Demand Download & SHA-256 Manifest
Datasets are **never** downloaded automatically during Docker builds, CI, or `pytest`. Use `datasets/fetch_datasets.py`:

```bash
python datasets/fetch_datasets.py --dataset mimii --dry-run
python datasets/fetch_datasets.py --dataset mimii --output-dir datasets/raw
# For manually downloaded archives:
python datasets/fetch_datasets.py --dataset hust --output-dir datasets/raw --register-only
```

Every registered download writes SHA-256 checksums and `data_origin: "PUBLIC_BENCHMARK"` into git-ignored `datasets/raw/manifest.json`. Disallowed datasets (`ai4i`, `cwru`, `paderborn`) are explicitly rejected by the script.

## Rejected Datasets
- UCI AI4I 2020 (synthetic CNC tool wear — domain mismatch)
- CWRU (unlicensed)
- Paderborn (CC BY-NC 4.0 — non-commercial restriction)

