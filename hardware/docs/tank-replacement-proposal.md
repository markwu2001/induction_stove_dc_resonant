# Tank current path: placement proposal (no parts moved yet)

Source: `elec/layout/default/default.kicad_pcb` at 5a04bf2/bb98ab2 (coordinates are KiCad board mm, y down).
Tank path: SW_A -> Hall A (U7) -> CT primary (T1) -> cap bank -> coil stud -> external coil -> stud -> Hall B (U8) -> SW_B.

## Current placement (relevant parts)
| Part | Position | Notes |
|---|---|---|
| GaN leg A / B switch nodes | SW_A pads ~(115-119, 47-54), SW_B ~(115-119, 75-82) | bridge on the left |
| U7 Hall A | (132.5, 48.5) | pin1 = SW_A (131.2, 50.6), pin2 = TANK_A_HALL (133.8, 50.6) |
| T1 CT | (145, 55), 0 deg | pin 8 = TANK_A_HALL at (147.6, 55), pin 7 = CAP_HI at (142.4, 55) |
| Film bank C113-C116 | x 161-189, y 39-81 | CAP_HI pad x=161, CAP_LO pads x=183.5/188.5 |
| C0G bank (DNP in default) | x 161-194, y 96-111 | same nets as the film caps, it blocks the straight path south |
| Coil studs J8 / J9 | (170, 136) CAP_LO_COIL1 / (190, 136) TANK_B | bottom of the board |
| U8 Hall B | (132.5, 76), pin2 = TANK_B at (133.8, 78.1) | top-left, far from stud J9 |

## Problems
1. **CT pins are in line and the wrong way round.** TANK_A_HALL arrives from the left at pin 8, which is the
   *far* (right) pad, so the trace has to run past pin 7 and then double back to it. CAP_HI leaves pin 7 and
   must cross that same trace to reach the cap bank at x=161.
2. **TANK_B return is long.** From J9 (190,136) to U8 (133,78) the straight route is blocked by the C0G bank and the
   film bodies, so it must go around the west side (x ~150 corridor, which is free from y~60 to y~130).

## Proposal (minimum change)
A. **Rotate T1 by 180 deg about its centre (keep the position).** Pin 8 moves to x=142.4 (nearest Hall A), pin 7 to
   x=147.6 (nearest the cap bank). Current then runs left to right straight through the CT, no crossing. The
   CT secondary and burden R30/R29 rotate with it (secondary routes to the same MCU side, small re-route). Dot
   convention unchanged: current still enters pin 8.
B. **Hall B stays at (132.5, 76)** and TANK_B returns up the x ~ 150 corridor: J9 -> (150,128) -> (150,78) -> U8.
   Keep the corridor clear (no new parts in x 145-155, y 60-130). R87 (131,133) / vs_coil parts sit left of it.
C. **Optional, NOT recommended:** swap which stud is TANK_B vs CAP_LO_COIL1. Path length drops by ~30 mm, but the
   forward and return legs then spread to x=170..190 (area increases), and the vs_coil sense polarity flips
   (rp/rn must be swapped in atopile). Not worth it.

## Estimated path length and loop area
Centreline estimates, bridge to bridge, coil counted as stud-to-stud, film through-path 25 mm:

| Case | Path length | Notes |
|---|---|---|
| Before | 303 mm | CT doubling-back + crossing; forward and return cross near the studs (figure-8 loop, shoelace area 2949 mm2 is a signed difference and not meaningful) |
| After A | 293 mm (-10 mm) | CT straight through, no crossing at T1; Hall A -> cap exit 28 mm vs 38 mm |
| After A + C | 273 mm | adds the stud swap |

Loop area for A is about the same as today (~3,000-3,900 mm2 by shoelace). Stray loop inductance (tens of nH) is
negligible against the coil (tens of uH), so the benefit of A is mainly routing simplicity, a shorter path (~10 mm
of 20 A copper) and removing a crossing; it is not an EMI-driven change. The real loop-area gains come from
running forward and return copper on adjacent layers (F/B or In2) in the x ~ 150 corridor.

## Which routing-thread polygons this invalidates
Only polygons touching T1 and what feeds it:
- TANK_A_HALL: the U7 pin2 -> T1 segment.
- CAP_HI: the T1 pin 7 -> cap bank segment.
- Any CT secondary / burden (R29, R30) tracks and keepout around T1.
Unaffected under A: TANK_B (J9 -> corridor -> U8), CAP_LO_COIL1, SW_A/SW_B, VBUS, bank pours.
Under C everything touching J8/J9, TANK_B, CAP_LO_COIL1 and the vs_coil sense nets would be invalidated.

Unverified: estimates use my own pad coordinates and straight-segment routing, no router run. The film cap body
extent (assumed x 161-189) was read from pad positions, not the 3D model.
