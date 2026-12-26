# SOP: Chiller & OT/ICU AHU ASHRAE 170 Verification

## Chiller Envelope (CHILLER-01)
`CHILLER-01` is a 250 TR R134a screw chiller in `ROOM_MECH_A` (`brick:Chiller`, NABH `FMS.7.b`).
- Chilled-water supply temperature: warn `>= 9.0°C`, critical `>= 11.5°C` (baseline `7.0°C`).
- Chilled-water return temperature: warn `>= 14.5°C`, critical `>= 16.5°C`.
- Condenser pressure: warn `>= 14.0 bar`, critical `>= 16.0 bar`.

## OT & ICU Air Handling Units (AHU-OT-01 / AHU-ICU-01)
Aligned with ASHRAE 170 non-clinical plant utility envelopes in `ROOM_MECH_B`:
- Supply air temperature: warn `>= 21.0°C`, critical `>= 24.0°C` (baseline `18.0°C`).
- Supply relative humidity: warn `>= 60%`, critical `>= 68%` (baseline `48%`).
- Filter differential pressure: warn `>= 220 Pa`, critical `>= 300 Pa` (baseline `110 Pa`).
- Cooling valve saturation: warn `>= 90%`, critical `>= 98%`.

## Remediation Guidance
When filter DP crosses `220 Pa` or cooling valve saturates above `90%`, schedule `CLEAN_FILTER_AND_CHECK_VALVE` during non-critical switching windows and confirm ASHRAE 170 supply air temp and RH return to baseline before closing.

