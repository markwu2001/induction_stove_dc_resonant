---
description: "ESC2-IH current position"
type: ProjectState
about: "induction_stove_dc_resonant"
---

# Project State

**Core value:** reviewable 2-phase 150 V GaN ESC1 re-creation with full current capture.
**Current focus:** Milestone 1, Phase 1 (first pass) -- UNIFY done with open items (22 unrouted MCU fan-out nets), waiting for review

## Loop position
```
PLAN ──▶ APPLY ──▶ UNIFY
  ✓        ✓        ✓     [Phase 1 complete, ready for Phase 2 review]
```

## Decisions log
- 2026-12-27: all older requirements scratched; old design (atopile, hardware-v1) is reference only.
- 2026-12-27: single Python source of truth (`hardware/esc2/build/design.py`) generates schematic and PCB, so they cannot drift.
- 2026-12-27: KiCad 7.0.11 (Ubuntu) + Freerouting 2.1.0; kicad-cli 7 has no DRC, so DRC runs through pcbnew (`build/drc.py`).
- 2026-12-27: tank caps are through-hole film (0.47 uF/630 V x2 per side); they set the board size.

## Open items for Mark
See `hardware/esc2/README.md` section "Review questions".
