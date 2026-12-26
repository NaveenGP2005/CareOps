# SOP: Fixed-Sensor Thermal Drift vs Physical Fault Verification

## Purpose
Prevent unnecessary pump shutdowns and blind bearing replacements caused by biased fixed RTD or thermocouple sensors (`SENSOR_THERMAL_DRIFT`).

## Ambiguity Signals (Pass 1)
Suspect fixed-sensor drift when:
- `bearing_temp_c` jumps steeply or sits `>= 70.0°C` (e.g., `+35°C` bias),
- `vibration_rms_mms` stays nominal (`< 2.00 mm/s`), and
- `motor_current_a` stays nominal (`< 56.0 A`).
Single-sensor anomalies without multi-sensor corroboration warrant `RECOMMEND_ROVER_INSPECTION` prior to maintenance approval.

## Independent Non-Contact Verification (Pass 2)
Dispatch `ROVER-01` to capture independent thermal IR (`thermal_max_c`), ambient delta, and acoustic anomaly score:
- **Drift confirmed (`FLAG_SENSOR_DRIFT`):** Fixed `bearing_temp_c >= 70.0°C` while rover IR reports normal physical surface temperature (`thermal_max_c < 60.0°C`) with nominal vibration and current. Recommend `INSPECT_SENSOR_CALIBRATION` and close as `FALSE_POSITIVE` after human review.
- **Physical fault confirmed (`REQUEST_HUMAN_APPROVAL`):** Rover IR `thermal_max_c >= 65.0°C` or `acoustic_score >= 0.65` confirms genuine mechanical heating/wear. Proceed to human approval for bearing replacement.

