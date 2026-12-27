---
description: "ESC2-IH: 2-phase 150 V GaN induction-heater data-capture platform"
type: Project
about: "induction_stove_dc_resonant"
---

# ESC2-IH

## Core value
A small, reviewable KiCad board that recreates the B-G431B-ESC1 with two half bridges (one full bridge) of 150 V GaN, so a series-LC induction coil can be driven from a DC battery bus and every current in the power stage can be captured.

## What we are building
- Re-creation of ST's B-G431B-ESC1 with **2 phases instead of 3**, for an induction cooker (full bridge, series resonant tank, later Tesla Model Y camping use).
- **150 V GaN** switches (EPC2305), STDRIVEG600 half-bridge drivers, STM32G431CB (the ESC1 MCU).
- **In-phase coil current sense** (PA1005 current transformer in series with the coil).
- **Magnetic (Hall, ACS37030) current sense on every FET**: high side and low side of both legs.
- Series resonant capacitors on **both sides** of the coil.
- Data-capture platform: the high-side sense can be bypassed with a 0 ohm 2512 link (RB1/RB2) and the board still runs.

## Constraints (from Mark, 2026-12-27; older requirements are reference only)
- Reuse as much of the ESC1 as possible, keep the footprint small.
- 4-layer 1 oz board, JLCPCB rules; 0.3/0.6 mm power vias, 0.2/0.4 mm signal vias.
- Terminal blocks instead of XT90 for now.
- Any schematic/layout tool; first pass for review, then guided by Mark.

## Out of scope for this pass
Firmware, thermal heatsinking, enclosure, the final XT90 connector, a real 3D model for every part.
