# SOP: Chilled-Water Pump Drive-End Bearing Diagnostics (CHW-PUMP-01 / 02)

## Equipment Profile
`CHW-PUMP-01` (primary) and `CHW-PUMP-02` (standby) are 30 kW, 4-pole 50 Hz, ~1,480 RPM centrifugal chilled-water pumps mounted on rigid plinths in `ROOM_MECH_A` (`brick:Chilled_Water_Pump`, NABH `FMS.7.b`). Drive-end bearings use `SKF 6208-2RS` (`BRG-SKF-6208-2RS`).

## ISO 20816-3 Group 2 Rigid Thresholds
Evaluate mechanical vibration strictly during `RUNNING_STEADY` for at least 3 consecutive 5-second ticks. Suppress alarms during `STARTING` and `STOPPING` transients.
- Criterion II baseline drift: `value - baseline_mean >= 0.70 mm/s RMS` (`SEV-3`).
- Zone C warning: `vibration_rms_mms >= 2.80 mm/s RMS` (`SEV-2`).
- Zone D critical: `vibration_rms_mms >= 4.50 mm/s RMS` (`SEV-1`).

## Thermal Bearing Limits
Simulator housing surface limits sit below API 610 (93°C bearing metal) and IEC 60034-1 Class F (155°C winding) caps:
- Bearing surface warning: `bearing_temp_c >= 70.0°C` (`SEV-2`).
- Bearing surface critical: `bearing_temp_c >= 85.0°C` (`SEV-1`).

## Remediation & Standby Changeover
With authorized `DUTY_ENGINEER` approval, switch cooling load to standby pump `CHW-PUMP-02`, apply LOTO isolation on `CHW-PUMP-01`, reserve `BRG-SKF-6208-2RS` from `BIN-MECH-A-04`, replace the drive-end bearing, and verify coupling alignment.

## Recovery Verification Gate
Do not close the incident until human sign-off is recorded AND 60 continuous seconds (12 valid 5s ticks) satisfy `vibration_rms_mms < 2.00 mm/s`, `bearing_temp_c < 60.0°C`, and `quality_flag == GOOD`.

