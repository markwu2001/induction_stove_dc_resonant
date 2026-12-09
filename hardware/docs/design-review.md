# Induction Heater Development Platform: Design Review (pre-schematic)

DC-powered (48–84 V Li-ion), GaN full bridge, series-LC tank driven **directly** (no transformer, no LCC/L-match), reusing the cooktop pancake coil.
Status: design review only. No atopile or layout yet. Prepared 2026-12-09; revised 2026-12-09 for Mark's direct-drive decision.

Calc scripts (re-runnable, all numbers below come from them):
- `/mnt/project-files/design/calcs/tank_and_losses.py`: coil data check, direct-drive power ceiling, choice of C, operating points at 48/72/84 V over the 3–10 Ω pan window (at resonance and at a ZVS-margined point), loss budget, coil heating, cap stress and options, sensor ranges, bus ripple, ZVS timing, sensor bandwidth. Output saved in `tank_and_losses_output.txt`.
- `/mnt/project-files/design/calcs/bom_total.py`: BoM roll-up.
- The previous transformer-based versions are kept for reference: `tank_and_losses_transformer.py`, `tank_and_losses_output_transformer.txt`, `bom_total_transformer.py`.

Conventions: rms unless marked "pk". The analysis uses the fundamental-harmonic approximation (FHA). For a full bridge at 50 % duty with phase shift ps = 180°, V1,rms = (2√2/π)·Vbus = 0.900·Vbus. In direct drive the bridge output current **is** the tank current.

---

## 1. Executive summary

**The main constraint.** Mark has chosen direct drive: the bridge drives the series C and the coil with nothing in between. At resonance the tank is purely resistive, so

P_max = V1² / R = (0.900·Vbus)² / R, independent of C.

With the pan-loaded coil at R = 5.74 Ω (ring-down) to 8.25 Ω (driven sweep):

| Vbus | R = 5.74 Ω | R = 8.25 Ω |
|---|---|---|
| 48 V | 325 W | 226 W |
| 72 V | 732 W | 509 W |
| 84 V (20s full) | 996 W | 693 W |

This is the accepted envelope: about 0.3 kW at 48 V up to about 1 kW at 84 V. Low-R pans (about 3 Ω) can draw more, and are held to **1.2 kW by a 20 A rms tank-current limit**. The design pushes toward the ceiling by running close to resonance (lag about 7–16°, set by a measured-ZVS guard), which keeps 92–99 % of the at-resonance power (section 3.4).

### Decisions for Mark to approve

| # | Decision | Recommendation | Alternatives |
|---|---|---|---|
| D1 | **Tank topology** | **Direct drive (Mark's decision):** full bridge → series resonant C → pancake coil. No transformer, no LCC/L-match. Power ceiling (0.9·Vbus)²/R: 325 W at 48 V and 996 W at 84 V into 5.74 Ω. | Not in v1 (see section 12, "Future upgrade: impedance matching"): a step-up transformer, an LCC/L-match network, or a lower-turn coil. |
| D2 | **Resonant capacitor** | **C = 0.44 µF (window 0.39–0.47 µF): 2× "MKPH" PP induction film caps 0.22 µF / 1200 V DC in parallel**, through-hole. f0 = 32.5 kHz loaded, 24.3 kHz empty. Normal V_C ≤ 207 V pk at 1 kW, ≤ 298 V pk at the current limit. A 0.39 µF population (e.g. 1× 0.39–0.40 µF film, or 18× 22 nF C0G) reproduces the ESC1 tank exactly (34.5 / 25.9 kHz). | (a) **SMD C0G array:** 20× TDK C3225C0G2J223J230AA (22 nF / 630 V, 1210), 0.39–0.80 W total, about $15. (b) **KEMET KC-LINK** 2× CKC33C224KCGACAUTO (0.22 µF / 500 V), about $30. Section 3.5 explains why TH film stays the default. |
| D3 | **GaN switch** | **EPC2305:** 150 V, 2.2 / 3.0 mΩ, 3×5 mm QFN, $8.81 at DigiKey, 25.9k in stock. 84 V is 56 % of its rating, with a 180 V repetitive-transient rating. In direct drive it carries ≤ 14.1 A rms per FET (≤ 0.94 W each): large current headroom, kept for the voltage class and for a future matching upgrade. | EPC2302 (100 V): too little voltage margin at 84 V. EPC2304 (200 V, 5 mΩ max). Innoscience INN150FQ032A (150 V, 3.9 mΩ max). TI LMG2100R026 is rated 93 V continuous, so it is excluded. |
| D4 | **Gate driver** | **ST STDRIVEG600** (SO-16, hand-solderable, $6.33, 1.2k in stock), one per leg. Bootstrap with an external clamp to keep the high-side VGS ≤ 6 V. Dead time from the MCU HRTIM, adaptive. Unchanged by direct drive. | TI LMG1210 (0 stock until Feb 2027). ST STDRIVEG211 (0 stock at DigiKey). Isolated driver plus isolated supply. |
| D5 | **Control scheme** | **Frequency control just above resonance, with a measured-ZVS guard** (smallest lag that still swings the node within about 100 ns: lag 7–16° at the nominal loads). **20 A rms tank-current limit** (raise f). Phase-shift (with f) covers low power; PDM below about 15 %. The bus voltage sets the power ceiling. | Pure phase-shift at fixed f: the lagging leg loses ZVS; with GaN at ≤ 84 V that costs under 1 W, so it is fine as an experiment mode. Running exactly at resonance: +1–8 % power but partial hard switching (about 0.3–0.6 W, tolerable with GaN). |
| D6 | **MCU** | **STM32G474RET6** (LQFP64): HRTIM 184 ps, 5× 12-bit 4 Msps ADCs, 7 comparators, 7 DACs, USB FS, strong open toolchains. **Supply risk:** 0 stock at DigiKey (52-week lead time), LCSC and TME. Workaround: buy a NUCLEO-G474RE ($20.13, 1,795 in stock), take the MCU off it, and keep its ST-LINK as the programmer. | TI AM13E232N9: **Preview**, no USB. Revisit for v2. TI C2000: excellent PWM, weaker open tooling. |
| D7 | **Sensing set** | Two 5 MHz Hall leg-current sensors **ACS37030LLZATR-040B3** (±40 A, 33 mV/A, 0.7 mΩ; changed from the ±65 A 065B3 because peak current is now ≤ 28 A), a 1:100 tank CT kept as an independent channel, a **2 mΩ** input shunt with INA241A2 (was 0.5 mΩ; input current is now ≤ 17 A), compensated dividers on both switch nodes and the bus, differential dividers on V_cap and V_coil, and 6 NTCs. Five ADCs sample simultaneously with HRTIM-triggered ETS. | ACS37030LLZATR-065B3 (pin-compatible, ±65 A, coarser). Low-side source shunts (add power-loop inductance, not recommended). TMR (Allegro CT452/CT455). |
| D8 | **USB isolation and cooling** | **Isolate USB** with an ADuM4160 ($19). **Cooling: no electronics fan** (FETs ≤ 0.94 W each; a small heatsink is kept for margin). **The coil needs forced air:** about 66 W self-loss at 1 kW into 5.74 Ω and up to 152 W at the 1.2 kW current limit (upper bound, section 8). One 92 mm 12 V fan under the coil, ducted, for continuous operation above about 0.5 kW. | No isolation: risky ground loops. No coil fan: acceptable only for short runs or ≤ about 0.3–0.5 kW continuous, with the coil NTC derating. |

**Efficiency (DC in → pan):** 91.8 % at 48 V and 92.6 % at 84 V into 5.74 Ω; 93–95 % into 8.25–10 Ω; 86 % into 3 Ω. The coil's own copper loss (0.38 Ω / R = 6.6 % of tank power at 5.74 Ω) dominates. Semiconductors and drivers take only 0.8–2.5 W.

**BoM:**
- **$171.54** as specified (NUCLEO route for the MCU, generic 92 mm coil fan included): **$28.46 under the $200 target.**
- $162.11 with a bare STM32G474RET6 once it is back in stock.

The transformer core, Litz wire, tap hardware and the 60 mm electronics fan are removed. Neither figure includes the PCB, assembly or shipping (section 10).

---

## 2. Coil data extracted, and assumptions

### 2.1 Sources
- **`Resonant Bridge Basics.html`**: text table "The setup in one table", plus the ring-down discussion. Measured 2026-11-10 on an ST B-G431B-ESC1, VBUS 11.06 V, dead time 500 ns. Values are from ring-down fits.
- **`ESC1 Waveform Explorer.html`**: embedded JSON `const D = {...}` (meta: vbus 11.04 V, built 2026-11-11). It has three tabs:
  - **Bode:** 125 points, 21.7–72.5 kHz, ps = 180°.
  - **Phase-shift:** 365 points at 34.5 / 37 / 40 / 45 kHz, plus a "swapped" series.
  - **Dead time:** 31 points, 300–1500 ns.

### 2.2 Extracted values

| Quantity | Empty coil | Thin metal sheet on coil ("pan") | Source |
|---|---|---|---|
| f0 | 25.87 kHz | 34.54 kHz | Basics, ring-down |
| Q | 41.9 | 2.06 | Basics, ring-down |
| L | 97.1 µH | 54.5 µH | Basics. Assumes C = 0.39 µF nominal |
| R (series) | 0.38 Ω | 5.74 Ω | Basics. R = ω0·L/Q |
| Tank C | 0.39 µF nominal, **not measured** | same | Basics |
| Min driven \|Z\| | n/a | **8.25 Ω at 32.2 kHz** | Explorer bode data (`zm` min) |
| Max driven power at 11.04 V | n/a | 12.25 W at 34.1 kHz (i1 = 1.73 A) | Explorer |
| ZVS boundary, ps = 180° | n/a | 33.69 kHz (`fzvs`) | Explorer |
| Phase zero-cross (driven) | n/a | 35.59 kHz (`flag0`) | Explorer |
| Leg-A ZVS limit vs ps | n/a | 171° / 142° / 109° / 71° at 34.5 / 37 / 40 / 45 kHz | Basics, phase-shift scan |
| Commutation current | n/a | −0.81 to −0.78 A, independent of dead time (300–1500 ns) | Explorer dead-time tab |

**Consistency check** (`tank_and_losses.py`): f0 = 1/(2π√(LC)) with C = 0.39 µF gives 25.86 and 34.52 kHz, and R = ω0L/Q gives 0.38 and 5.74 Ω. The data is internally consistent.

**Cross-check of the direct-drive scaling against ESC1:** at 11.04 V the explorer measured 12.25 W. (0.9·11.04)²/8.25 Ω = 12.0 W, so the 8.25 Ω driven figure predicts the ESC1 power within 3 %; scaled to 84 V the same load gives 693 W. The ESC1 was itself a direct-drive full bridge into this same tank, so this platform is the ESC1 setup scaled from 11 V to 48–84 V.

### 2.3 Ambiguities and how this review handles them
1. **C was not measured.** L and R scale as 1/C, so a ±5 % error in C gives ∓5 % in L and R, and ±5 % in the predicted power. f0 and Q do not depend on C.
2. **Ring-down R (5.74 Ω) vs driven |Z|min (8.25 Ω).** The old page lists the cause as unidentified, and the shunt gain was never calibrated. In direct drive this matters directly: it is the difference between 996 W and 693 W at 84 V.
3. **The "pan" was a thin metal sheet**, not a real ferromagnetic pan. Real pans on domestic coils commonly reflect a few ohms up to about 10 Ω (literature range, not measured here).

**Design load window (worst cases):**
- R = 3 Ω: current worst case (current-limited at 20 A rms).
- R = 5.74 Ω: reference.
- R = 8.25–10 Ω: lowest-power case.
- L_loaded 54.5 µH (bare coil, no leakage term any more).
- L_empty 97.1 µH.

**Coil self-loss:** the empty-coil R of 0.38 Ω is taken as the coil's own AC resistance. It is an upper bound because it also includes the old cap ESR, FETs, shunts and wiring. It gives the coil heating figures in section 8.

**Bus window:** 13s to 20s Li-ion, so **39 V (13s empty) to 84 V (20s full, 4.2 V/cell)**. Power follows the bus: P ∝ Vbus², so a 20s pack delivers 996 W full, 732 W at 72 V (3.6 V/cell) and less as it discharges. All parts are rated for 84 V plus transients.

### 2.4 What the old explorer showed, which v2 must reproduce onboard
- **Per point:** f, ps, HS/LS dead time, power P, |Z|, lag (phase), V1 (fundamental of the bridge voltage), i1 (current fundamental), commutation current at each leg's rising gate edge (`icomm_a/c`, sign = ZVS or hard), fit residual, and an unlabelled "on" field.
- **Per snapshot:** 64 ETS samples per period of v_A, v_C, v_A−v_C, i_A (only while A's low side is on), −i_C (only while C's low side is on), and the fitted fundamental.
- **Ring-down ("ping")** with damped-sine fit for f0, Q, L and R, using 20-burst interleaving.

The old limits, from its own "does not settle" list:
- low-side shunts only, so current gaps;
- 0.36–0.4 µs sample grid, so no edge timing;
- the ZVS boundary is inferred from the gate command, not measured at the node;
- no capacitor voltage;
- no absolute current calibration.

Section 6 shows how v2 removes each of these.

---

## 3. Operating point and resonant capacitor

### 3.1 Direct-drive power ceiling: P_max = (0.9·Vbus)²/R at resonance, in W

| Vbus | R = 3 Ω | R = 5.74 Ω | R = 8.25 Ω | R = 10 Ω |
|---|---|---|---|---|
| 39 V | 411 | 215 | 149 | 123 |
| 48 V | 623 | 325 | 226 | 187 |
| 72 V | 1401 → **1200** (I limit) | 732 | 509 | 420 |
| 84 V | 1906 → **1200** (I limit) | 996 | 693 | 572 |

Tank current at resonance is I = 0.9·Vbus/R, e.g. 0.9·84/5.74 = 13.2 A. At R = 3 Ω and ≥ 72 V it would exceed the 20 A rms limit (21.6 and 25.2 A), so the controller raises f until I = 20 A and P = 20²·3 = 1.2 kW.

**Levers to get the most power within direct drive** (C does not change the ceiling):
1. **Bus voltage:** P ∝ Vbus². A full 20s pack (84 V) gives 1.36× the power of 72 V.
2. **Run close to resonance:** the measured-ZVS guard (section 3.4) keeps 92–99 % of the ceiling; running at resonance with partial hard switching recovers the rest for about 0.3–0.6 W extra loss.
3. **Pan choice:** a well-coupled, full-coverage ferromagnetic pan reflects lower R and draws more power, up to the 1.2 kW current limit.
4. **Lower frequency (larger C), unquantified:** for thick steel pans the reflected R rises roughly with √f (skin depth). A larger C lowers f and may raise power by a few percent (e.g. 0.56 µF: f −11 %, R about −6 % if R ∝ √f). That is an assumption to test with the board's own Bode mode, not a design number; it is capped by the audible limit below.

### 3.2 Choice of C

Bare coil, no leakage. Z0 = √(L/C). V_C at resonance = I·Z0.

| C | f0 loaded (54.5 µH) | f0 empty (97.1 µH) | f0 at 75 µH* | Z0 loaded | V_C pk, 84 V, 5.74 Ω (996 W) | V_C pk at the 20 A limit (84 V, 3 Ω) |
|---|---|---|---|---|---|---|
| 0.33 µF | 37.5 kHz | 28.1 kHz | 32.0 kHz | 12.9 Ω | 239 V | 332 V at 41.0 kHz |
| 0.39 µF (ESC1) | 34.5 kHz | 25.9 kHz | 29.4 kHz | 11.8 Ω | 220 V | 303 V at 38.0 kHz |
| **0.44 µF** | **32.5 kHz** | **24.3 kHz** | **27.7 kHz** | **11.1 Ω** | **207 V** | **284 V at 36.0 kHz** |
| 0.47 µF | 31.4 kHz | 23.6 kHz | 26.8 kHz | 10.8 Ω | 201 V | 274 V at 35.0 kHz |
| 0.56 µF | 28.8 kHz | 21.6 kHz | 24.6 kHz | 9.9 Ω | 184 V | 248 V at 32.4 kHz |
| 0.68 µF | 26.1 kHz | 19.6 kHz | 22.3 kHz | 9.0 Ω | 167 V | 223 V at 29.7 kHz |

\* 75 µH is a hypothetical heavier ferromagnetic or partly-covering pan (assumption, not measured): real pans may sit closer to the empty-coil L than the thin sheet did.

**Recommendation: C = 0.44 µF (2× 0.22 µF), window 0.39–0.47 µF.**
- Keeping a value close to the prototype's 0.39 µF is right. Without the transformer there is no leakage term, so the tank is exactly the ESC1 tank, and power at resonance does not depend on C. C only sets the frequency and V_C.
- 0.44 µF keeps the loaded operating band at about 32.5–37 kHz, comfortably above audio, and the empty-coil resonance (24.3 kHz) also above 20 kHz. Audio sets the upper limit: f0,empty > 20 kHz needs C < 0.65 µF, and with a heavier-L pan a 0.56–0.68 µF cap would operate at 22–25 kHz, too close to audible.
- Compared with 0.39 µF it gives 6 % lower V_C, and it splits the 13–20 A tank current between two parts, which matters for unbranded film caps with unknown current ratings.
- Populate 0.39 µF instead when an exact comparison with the ESC1 sweeps is wanted. The PCB's multi-pitch TH positions and C0G pads allow both.

The "up to ~5 µF" induction-cooker caps Mark has seen are usually the **MKP-X2 275 VAC DC-bus filter caps** in those cookers, not the resonant caps, which are typically 0.24–0.4 µF / 1200 V DC "MKPH". A µF-class value would put f0 near 10 kHz with this coil: audible, and not useful.

### 3.3 Operating-point solver
For a target lag φ above resonance, X = R·tan φ, and ωL − 1/(ωC) = X is solved as L·C·ω² − X·C·ω − 1 = 0. Then |Z| = √(R² + X²), I = V1/|Z|, P = I²·R, V_C = I/(ωC), V_L = I·ωL, the current at the switching edge is i_edge = √2·I·sin φ, and each FET carries I/√2 rms.

**ZVS guard:** the node must swing within 100 ns, so i_edge ≥ 2·Qoss(V)/100 ns = 1.65 A at 48 V, 2.02 A at 72 V and 2.31 A at 84 V (EPC2305 Qoss = 103 nC at 75 V, scaled). Substituting I = V1·cos φ/R gives sin 2φ = √2·i_edge,min·R/V1.

### 3.4 Operating points (C = 0.44 µF, ps = 180°, frequency control)

"ZVS" rows are the recommended operating points. "Res" rows are the ceiling at exact resonance.

| Vbus | R | Mode | f [kHz] | lag | P_tank [W] | I_tank [A] | I_tank pk [A] | I per FET [A] | V_C rms / pk [V] | V_L pk [V] | i_edge [A] | I_in [A] |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 48 | 5.74 | Res | 32.5 | 0° | 325 | 7.5 | 10.6 | 5.3 | 84 / 118 | 118 | 0 | 6.9 |
| 48 | 5.74 | **ZVS** | 33.9 | 9.0° | **317** | 7.4 | 10.5 | 5.3 | 79 / 112 | 122 | 1.6 | 6.7 |
| 48 | 8.25 | Res | 32.5 | 0° | 226 | 5.2 | 7.4 | 3.7 | 58 / 82 | 82 | 0 | 4.8 |
| 48 | 8.25 | **ZVS** | 35.5 | 13.2° | **215** | 5.1 | 7.2 | 3.6 | 52 / 74 | 88 | 1.6 | 4.6 |
| 48 | 3.00 | ZVS | 32.9 | 4.7° | 618 | 14.4 | 20.3 | 10.2 | 158 / 224 | 228 | 1.6 | 13.1 |
| 48 | 10.0 | ZVS | 37.1 | 16.3° | 172 | 4.1 | 5.9 | 2.9 | 40 / 57 | 74 | 1.6 | 3.7 |
| 72 | 5.74 | Res | 32.5 | 0° | 732 | 11.3 | 16.0 | 8.0 | 126 / 178 | 178 | 0 | 10.3 |
| 72 | 5.74 | **ZVS** | 33.6 | 7.3° | **720** | 11.2 | 15.8 | 7.9 | 121 / 171 | 182 | 2.0 | 10.1 |
| 72 | 8.25 | Res | 32.5 | 0° | 509 | 7.9 | 11.1 | 5.6 | 87 / 124 | 124 | 0 | 7.2 |
| 72 | 8.25 | **ZVS** | 34.8 | 10.7° | **492** | 7.7 | 10.9 | 5.5 | 80 / 113 | 130 | 2.0 | 6.9 |
| 72 | 3.00 | I limit | 34.3 | 22.2° | 1200 | 20.0 | 28.3 | 14.1 | 211 / **298** | 333 | 10.7 | 16.8 |
| 72 | 10.0 | ZVS | 36.1 | 13.1° | 399 | 6.3 | 8.9 | 4.5 | 63 / 90 | 110 | 2.0 | 5.6 |
| 84 | 5.74 | Res | 32.5 | 0° | 996 | 13.2 | 18.6 | 9.3 | 147 / 207 | 207 | 0 | 12.0 |
| 84 | 5.74 | **ZVS** | 33.6 | 7.2° | **981** | 13.1 | 18.5 | 9.2 | 141 / 199 | 213 | 2.3 | 11.8 |
| 84 | 8.25 | Res | 32.5 | 0° | 693 | 9.2 | 13.0 | 6.5 | 102 / 144 | 144 | 0 | 8.3 |
| 84 | 8.25 | **ZVS** | 34.8 | 10.4° | **671** | 9.0 | 12.7 | 6.4 | 94 / 133 | 152 | 2.3 | 8.1 |
| 84 | 3.00 | I limit | 36.0 | 37.5° | 1200 | 20.0 | 28.3 | 14.1 | 201 / 284 | 349 | 17.2 | 14.4 |
| 84 | 10.0 | ZVS | 36.0 | 12.8° | 544 | 7.4 | 10.4 | 5.2 | 74 / 105 | 129 | 2.3 | 6.5 |

V_L is the coil terminal voltage. I_in includes all losses.

**Unit check (84 V, 5.74 Ω, resonance):** V1 = 0.9003·84 = 75.6 V; I = 75.6/5.74 = 13.17 A; P = 13.17²·5.74 = 996 W. Xc = 1/(2π·32.5 kHz·0.44 µF) = 11.13 Ω, so V_C = 13.17·11.13 = 147 V rms = 207 V pk. FET rms = 13.17/√2 = 9.3 A.

**Design stresses:**
- **Tank current ≤ 20 A rms (28.3 A pk)** by the current limit. Compare 36–49 A rms bridge current in the transformer design.
- **V_C ≤ 298 V pk in normal operation** (72 V, 3 Ω, at the current limit); ≤ 207 V pk at 1 kW into 5.74 Ω. This is slightly lower than the transformer design's 320 V pk.
- **No pan, driven at the empty-coil resonance (24.3 kHz) from 84 V:** the tank would ring toward 199 A and 2.96 kV rms. That must never happen. Pan detection, the V_C over-voltage comparator, the tank/leg over-current comparators and a frequency floor (≥ 26 kHz) all prevent it. Lower than the transformer case (438 A, 6.6 kV), but still destructive.
- **No pan at 40 kHz / 84 V:** |Z| = 15.4 Ω, 4.9 A, 63 V pk. Harmless but useless; firmware detects it and stops.
- **Rated V_C = 1200 V DC (film)** or 630 V DC (C0G): ≥ 2× margin over the normal maximum, plus headroom for a 400 V pk OVP trip.

### 3.5 Resonant cap technology: SMD vs TH, at the new stress
Loss is estimated from tan δ as ESR = tan δ/(ωC). Evaluated at the 1 kW-class point (84 V, 5.74 Ω: I = 13.2 A, 32.5 kHz, 207 V pk) and at the current limit (84 V, 3 Ω: I = 20 A, 36.0 kHz, 284 V pk; worst V_C overall is 298 V pk at 72 V).

| Option | Parts | I per part (1 kW / limit) | Loss total (1 kW / limit) | V rating vs 298 V pk worst | Cost | Notes |
|---|---|---|---|---|---|---|
| C0G MLCC array | 20× TDK **C3225C0G2J223J230AA** (22 nF, 630 V, 1210) = 0.44 µF | 0.66 / 1.00 A | 0.39 / 0.80 W | 630 V DC: 2.1× | ~$15 (£0.585 at qty 10, 3,969 in stock) | Feasible, about 40 mW per part at the limit. Very stable C, so V_C = ∫i dt/C is accurate. Risks: shorts on failure (film self-heals), flex-cracking near heavy lugs, current sharing needs a symmetric layout. |
| KEMET KC-LINK | 2× **CKC33C224KCGACAUTO** (0.22 µF, 500 V, 3640) | 6.6 / 10.0 A | 0.39 / 0.80 W | 500 V DC: 1.7×, limited fault headroom | ~$30 (CA$21.10 each, 1,050 in stock) | Datasheet: 17–19 A rms per part at 100 kHz, ESR < 4 mΩ. Best SMD option, too expensive for v1. |
| **PP film "MKPH" induction cap** | **2× 0.22 µF / 1200 V DC** (AliExpress/eBay, generic) | 6.6 / 10.0 A | about 1.9 / 4.0 W (tan δ ≈ 1e-3 assumed; one listing states ≤ 7e-4 at 10 kHz) | 1200 V DC: 4.0× | about $1 (10-pack about $5, **unverified**) | Purpose-built for cooktops, self-healing, large creepage. Provenance unknown. |
| KEMET R76 PP film | e.g. **R76QR3330SE30J** (0.33 µF, 1 kV DC / 600 V AC) | 13.2 / 20 A if used alone: too high; use 2 parts | about 1.6 / 3.2 W for one part | 1 kV DC: 3.4× | £2.80 (858 in stock) | Branded fallback. The 0.22 µF sibling MPN was not verified. Check its rms-current curve before relying on it. |

**Verdict (unchanged in direction):**
- Cap current (13–20 A) is about the same as before (16–22 A) and cap voltage is slightly lower (≤ 298 V vs 320 V pk), so SMD is a little more comfortable than in the transformer design. The C0G array now has 2.1× voltage margin at the worst normal point and stays below its 630 V rating at the 400 V pk OVP trip.
- For v1 the default is still **TH PP film**: 4× the worst normal V_C, self-healing failures, cheapest, and proven in exactly this duty. The no-pan run-away case (kV-class) is the reason to keep the voltage margin.
- The PCB carries 4 TH positions (22.5 / 27.5 mm multi-pitch), 24× 1210 pads and 2× 3640 pads in parallel, so Mark can populate and compare technologies and values (0.39 / 0.44 / 0.47 µF); the platform's own V_C and i_tank telemetry measures the real ESR.

---

## 4. Switches, gate drive, and loss budget

### 4.1 Voltage class
- Pack maximum is 84 V (20s at 4.2 V). Charger overshoot and the battery cable's inductance together with bus-cap ringing can add about 10–20 V.
- GaN has **no avalanche rating**, so the margin must come from the voltage rating.
- 100 V parts at 84 V would run at 84 % of rating; EPC2302's 120 V transient rating is too thin.
- **150 V class is the sweet spot.** 200 V costs about 1.7× the conduction loss for margin that is not needed.
- Direct drive does not change the voltage stress on the switches (still Vbus), and it cuts the current to ≤ 14.1 A rms per FET. EPC2305 is oversized in current but there is no cheaper 150 V part with better margin among the candidates checked, and it leaves room for a later matching upgrade.

| Part | V (cont / transient) | Rds(on) typ / max at 25 °C | Qg | Qoss | Package | Price / stock | Verdict |
|---|---|---|---|---|---|---|---|
| **EPC2305** | 150 / 180 V | 2.2 / 3.0 mΩ | 22 nC | 103 nC at 75 V | 3×5 mm QFN, RθJC top 0.2 °C/W, RθJB 1.5 °C/W | **$8.81** (DigiKey, qty 1), 25,885 in stock | **Recommended** |
| EPC2302 | 100 / 120 V | 1.4 / 1.8 mΩ | 23 nC | 85 nC at 50 V | 3×5 QFN | LCSC C5353503 listed; price not captured | Margin too thin at 84 V |
| EPC2304 | 200 / 220 V | 3.5 / 5.0 mΩ | 21 nC | 120 nC at 100 V | 3×5 QFN | DigiKey listed; price not captured | Good fallback for a 100 V+ bus |
| Innoscience INN150FQ032A | 150 V | 3.2 / 3.9 mΩ | 20 nC | 130 nC at 75 V | FCQFN 4×6 | price unverified | Second source; slightly higher loss |
| TI LMG2100R026 (half-bridge with driver) | 93 V cont / 100 V pulsed | 2.6 mΩ | n/a | n/a | 7×4.5 QFN | not captured | **Excluded**: 93 V < 84 V + margin |
| TI LMG3100R017 (FET with driver) | 100 V class | 1.7 mΩ | n/a | n/a | QFN | not captured | Same voltage concern |
| Infineon IGC033S10S1 (CoolGaN G3) | 100 V | 2.4 mΩ (vendor page title) | n/a | n/a | PQFN 3×5 | not captured | 100 V class |
| Infineon (ex-GaN Systems) GS61008P | 100 V | 7 mΩ | n/a | n/a | GaNPX (embedded, bottom-side) | LCSC C35263386 listed | Older; 100 V |
| Navitas | n/a | n/a | n/a | n/a | n/a | n/a | Portfolio is 650 V GaNFast ICs; no fitting low-voltage part identified (not exhaustively checked) |

All candidates are under $15.

### 4.2 Gate drive
- **STDRIVEG600** (SO-16), one per leg: 45 ns propagation delay with tight matching, interlock, UVLO on both sides, ±200 V/ns dV/dt immunity, 2.4 A sink at 6 V, supply "down to 5 V". Its fit is set by the bus voltage and the GaN gate, not by the load current, so direct drive changes nothing here.
- **Gate rail 5.0–5.3 V.** EPC VGS max is 6 V, with −4 V minimum.
- **Bootstrap:** 200 V Schottky + 2 Ω + **5.6 V zener clamp** across the HS bootstrap cap. During dead time the GaN reverse-conducts at about −2 to −3 V at the switch node, which would otherwise overcharge the boot cap to about 7.5 V. The STDRIVEG600 datasheet could not be read here; **verify its UVLO thresholds and recommended GaN supply against a 5.3 V VCC** before committing. If it does not fit, use LMG1210 (back-order Feb 2027) or STDRIVEG211; the atopile GateDriver interface keeps them swappable.
- **Gate loop:** driver within 5 mm of the FET. Use the EPC2305 Kelvin source pin. Split R_on / R_off of about 2–5 Ω / 0–1 Ω.
- **Dead time:** generated in the HRTIM (184 ps resolution), not in the driver. The ZVS swing time is t ≈ 2·Qoss(V)/i_edge:

| Current at edge | 84 V | 48 V |
|---|---|---|
| 20 A | 11.5 ns | 8.2 ns |
| 10 A | 23 ns | 16.5 ns |
| 5 A | 46 ns | 33 ns |
| 2 A | 115 ns | 82 ns |
| 1 A | 231 ns | 165 ns |

  The edge currents are lower than in the transformer design (no magnetizing current, and the controller runs at small lag), typically 1.6–2.3 A at the ZVS-guard points, so dead times are longer: start at 100 ns fixed, then adapt (10–150 ns) from the measured node-transition time (section 5).
- Extra dead time costs V_SD(≈2.5 V)·I·t·f: under 0.1 W at these currents. If ZVS is lost entirely (running at resonance), the cost is about 4·½·Qoss·V·f = 0.26 W at 48 V and 0.64 W at 84 V.

### 4.3 Loss budget
Assumptions:
- EPC2305 Rds at max × 1.5 at Tj ≈ 100 °C, i.e. 4.5 mΩ (pessimistic). Conduction = 4·(I/√2)²·Rds = 2·I²·Rds.
- ZVS turn-off E_off = ½·V·i_edge·3 ns·0.3; plus ½·Qoss·V per edge when the node cannot swing (at resonance).
- Gate: 4·Qg·5 V·f plus 0.15 W per driver.
- Sense: input shunt 2 mΩ; Hall primaries 0.7 mΩ each (ACS37030, Pololu carrier spec page).
- PCB: 1 mΩ per leg path.
- Cap: PP film, tan δ 6e-4.
- Aux: 4 W (MCU, sensors, coil fan about 1.3 W).

| Case (ZVS-guard point unless noted) | Cond | Sw + rev-cond | Gate + drv | Sense | PCB | **FETs + drv** | Cap | **Coil self** | **Total loss** | P_pan | **η DC→pan** |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 48 V, R 5.74 (317 W) | 0.50 | 0.01 | 0.31 | 0.17 | 0.11 | **0.8** | 0.35 | 21.0 | 26.5 | 296 | **91.8 %** |
| 48 V, R 8.25 (215 W) | 0.23 | 0.02 | 0.32 | 0.08 | 0.05 | 0.6 | 0.16 | 9.9 | 14.7 | 205 | 93.3 % |
| 72 V, R 5.74 (720 W) | 1.13 | 0.02 | 0.31 | 0.38 | 0.25 | **1.5** | 0.81 | 47.7 | 54.6 | 672 | **92.5 %** |
| 72 V, R 8.25 (492 W) | 0.54 | 0.02 | 0.32 | 0.18 | 0.12 | 0.9 | 0.37 | 22.7 | 28.2 | 469 | 94.3 % |
| 84 V, R 5.74 (981 W) | 1.54 | 0.02 | 0.31 | 0.52 | 0.34 | **1.9** | 1.10 | 64.9 | 72.8 | 916 | **92.6 %** |
| 84 V, R 5.74, at resonance (996 W) | 1.56 | 0.63 | 0.31 | 0.53 | 0.35 | 2.5 | 1.16 | 66.0 | 74.5 | 930 | 92.6 % |
| 84 V, R 8.25 (671 W) | 0.73 | 0.02 | 0.32 | 0.24 | 0.16 | 1.1 | 0.51 | 30.9 | 36.9 | 640 | 94.6 % |
| 84 V, R 3, current limit (1200 W) | 3.60 | 0.15 | 0.32 | 0.98 | 0.80 | 4.1 | 2.41 | 152.0 | 164.3 | 1048 | 86.5 % |

All losses in W. η = P_pan / P_in, with P_pan = P_tank − I²·0.38 Ω (the ring-down R includes the coil's own resistance) and P_in = P_pan + total loss. The efficiency ceiling is set by the coil: η ≤ 1 − 0.38/R = 93.4 % at 5.74 Ω.

- **Per FET:** 0.55 W at 84 V / 5.74 Ω (max Rds), 0.44 W typical; 0.94 W at the 20 A current limit; 0.19 W at 48 V / 5.74 Ω.
- **Thermal, Tj rise at 0.94 W per FET (worst case):** about 20 °C with no heatsink on a 4-layer board (RθJA 21 °C/W, as on EPC's EVB); about 8 °C with a top-side heatsink in still air (about 8 °C/W per FET, estimate).
- **Conclusion:** no electronics fan is needed. The heatsink is optional at 25 °C ambient; it is kept (about $6) for hot ambient (camping) and for a later matching upgrade.
- **Bus capacitor ripple:** I_rip = √(I_bridge² − I_dc²).
  - 5.5 A at 84 V / 5.74 Ω (996 W);
  - 3.0 A at 48 V / 5.74 Ω;
  - 13.8 A at 84 V / 3 Ω (current limit).

  Bank: 12× GRM32DC72A475KE01L (4.7 µF / 100 V X7S, about 1.5–2 µF each effective at 72 V) plus 2× 100 V / 220 µF bulk. ΔV ≤ 0.72 V pk at 60 µF effective. The bank is now generous; it is kept because it is cheap and also handles the cable inductance and the battery-connect transient.

---

## 5. Sensing and protection architecture

### 5.1 Block diagram

```mermaid
flowchart LR
  BAT["Li-ion 39-84 V<br/>XT90-S + 30 A fuse"] --> SH["Input shunt 2 mohm<br/>INA241A2 (110 V CM)"] --> BUS(("HV bus<br/>MLCC + bulk"))
  BUS --> LEGA["Leg A: 2x EPC2305<br/>STDRIVEG600"] & LEGB["Leg B: 2x EPC2305<br/>STDRIVEG600"]
  LEGA --> HA["ACS37030-040<br/>5 MHz Hall i_legA"] --> CT["CT 1:100<br/>i_tank"] --> CAP["C_res 0.44 uF<br/>TH film / C0G / KC-LINK"] --> COIL["Pancake coil<br/>M5 studs + ring lugs"]
  COIL --> HB["ACS37030-040<br/>5 MHz Hall i_legB"] --> LEGB
  BUS -. "divider" .-> VB["v_bus"]
  LEGA -. "comp. divider" .-> VA["v_swA"]
  LEGB -. "comp. divider" .-> VBn["v_swB"]
  CAP -. "diff divider + OPA2365" .-> VC["v_cap"]
  COIL -. "diff divider + OPA2365" .-> VL["v_coil"]
  subgraph MCU["STM32G474RET6"]
    ADC["5x ADC 12-bit 4 Msps<br/>simultaneous, HRTIM-triggered ETS"]
    COMP["7x COMP + DAC thresholds"]
    HRTIM["HRTIM 184 ps<br/>PWM, dead time, captures, FAULT"]
    USB["USB FS"]
  end
  HA & HB & CT & VA & VBn & VC & VL & VB & SH --> ADC
  HA & HB & CT & VA & VBn & VC & SH --> COMP --> HRTIM
  HRTIM --> LEGA & LEGB
  COMP --> LATCH["HW fault latch<br/>-> driver EN"] --> LEGA & LEGB
  USB --> ISO["ADuM4160 USB isolator"] --> PC["PC: Waveform Explorer v2<br/>(WebUSB/Web Serial)"]
  NTC["NTC: FET x2, cap, coil, ambient, spare"] --> ADC
```

### 5.2 Sensors: parts and bandwidth

**Bandwidth requirement:** f_sw = 30–45 kHz in normal operation (up to 60 kHz in sweeps). To reconstruct to the 15th harmonic you need about 0.45–0.9 MHz. Phase accuracy matters more: 1° at 35 kHz is 79 ns. A first-order 5 MHz sensor adds 0.3–0.7° of phase lag, which is fixed and calibratable. A 1 MHz sensor adds 1.7–3.4°. **Target ≥ 2 MHz for anything used for phase or power, and ≥ 5 MHz for over-current.**

In direct drive i_legA = −i_legB = i_tank (series circuit), so the three current channels measure the same current. That is deliberate redundancy: two independent technologies (Hall, CT) on the protection path, and a consistency check (i_legA + i_legB ≈ 0) that flags a sensor fault or a leakage path to ground.

| Signal | Part | Bandwidth / speed | Range and scaling | Notes |
|---|---|---|---|---|
| i_legA, i_legB (bridge output = tank current) | **ACS37030LLZATR-040B3** (Allegro Hall, SOIC-6, 3.3 V, 3.5 kV rms isolation; LCSC C22406095, $4.00) | DC–5 MHz, 40 ns typical response | ±40 A, 33 mV/A. 28.3 A pk at the current limit → 0.93 V of the 1.32 V half-swing; OCP trip at 36 A pk → 1.19 V | Changed from 065B3 (±65 A): the old ±36–71 A primary currents are gone, and the 040B3 gives 1.65× the resolution. Primary 0.7 mΩ; the Pololu carrier ran about 55 A continuous at 25 °C, so 20 A rms is comfortable. The 065B3 is pin-compatible if 040B3 stock is short (LCSC showed only 8 pcs). Placed in each leg's output, **outside the commutation loop**. |
| i_tank | **Pulse PA1005.100NL** (1:100, 20 A; DigiKey back-order to 22 Dec 2026), or Eaton ECST1V0805-1100-R (in stock; spec unverified), or a hand-wound 1:200 ferrite toroid | Lm = 2 mH. With a 4.7 Ω burden the corner is about 0.4 kHz and the top is > 1 MHz | 20 A rms → ±1.33 V pk at 4.7 Ω, biased at 1.65 V by an OPA2365 buffer | Now an independent, isolated second channel rather than the only tank measurement. **Its 20 A rating equals the current limit**, and typical currents are 5–13 A: fits. Feeds the zero-cross comparator (low offset, no Hall drift). |
| i_in (DC) | **2 mΩ** shunt + **INA241A2IDDFR** (−5 to 110 V common mode, about 1 MHz class, gain 20) | about 1 MHz | 16.8 A max → 0.67 V; 0.57 W in the shunt | Shunt raised from 0.5 mΩ because the input current fell from 31 A to ≤ 17 A. Input power with Vbus. Bus OCP comparator. |
| v_swA, v_swB | Compensated divider (about 100 kΩ / 3.4 kΩ, plus C to match, about 30:1) → ADC fast channel and COMP | > 10 MHz if well compensated | 0–90 V → 0–3 V | Gives the node-transition time, i.e. **directly measured ZVS**. v_swA − v_swB is the bridge output voltage applied to the tank. |
| v_bus | Divider 30:1 + RC | 100 kHz | 0–100 V | ADC watchdog and COMP for OVP/UVP. |
| v_cap | Differential divider, each leg 4× 249 kΩ 1206 HV (≈1 MΩ), about 300:1, into OPA2365 diff amp (50 MHz GBW) | > 1 MHz | ±500 V → ±1.65 V | Normal max 298 V pk. The cross-check V_C = (1/C)∫i_tank dt also measures C. Feeds the V_C OVP comparator. |
| v_coil (across the coil studs) | Same as v_cap | > 1 MHz | ±500 V | Normal max 349 V pk. With i_tank this gives **live coil R and L per cycle** (load identification). |
| Temperatures | NTC 10 k: 2 at the FETs, 1 at the cap bank, 1 on the coil (wired; some cooktop coils already have a center NTC), 1 ambient, 1 spare wired | 10 Hz | n/a | OTP, plus derating maps. The coil NTC drives the coil-fan speed and power derating. |

### 5.3 ADC sampling strategy

**Real-time path.** All 5 ADCs are triggered by the same HRTIM ADC trigger, so they sample simultaneously (sub-ns skew):

| ADC | Signal |
|---|---|
| ADC1 | i_legA |
| ADC2 | v_swA |
| ADC3 | i_legB |
| ADC4 | v_swB |
| ADC5 | i_tank |

Then sequence v_cap, v_coil, v_bus and i_in on the injected groups. At 4 Msps that is about 115 samples per 35 kHz period per ADC: enough for fundamentals, power, |Z|, lag and harmonics up to about 10.

**Equivalent-time path (waveform explorer).** Each period, the HRTIM moves the trigger compare by T/N with N = 256–1024 (HRTIM resolution 184 ps). Over N periods (7–30 ms at 35 kHz) this builds a 50–200 ps-grid record, about 1000× finer than ESC1's 0.4 µs grid.

Effective resolution is then limited by:
- **sensor and front-end bandwidth:** keep anti-alias RCs at about 5–10 MHz;
- **ADC aperture:** about 2.5 ADC clocks, i.e. 15–40 ns at a 60–170 MHz ADC clock. ETS points are aperture-averaged; that is fine for current and is the reason the comparators, not the ADC, do edge timing.

The method requires a steady state, as the old platform's ETS did. Each record is tagged with f, ps, dead time and Vbus.

**Edge timing (no ADC needed).**
- The v_swA and v_swB comparators at mid-rail → HRTIM capture gives the delay from gate command to node mid-crossing, at 184 ps.
  - If the node crosses **before** the HS on-command: ZVS, and the margin is known.
  - If not: hard switch, flagged per cycle.
- The i_tank zero-cross comparator (with hysteresis) → HRTIM capture gives the **lag every cycle** at 0.0023° resolution at 35 kHz.

**Calibration.** Offset nulls run at idle. A gain check uses ring-down against the known C0G/film C: f0 and Q are C-independent, and V_C = ∫i/C closes the loop. Use a known resistive dummy load once.

### 5.4 Protection matrix

| Fault | Detection | Path / speed | Action |
|---|---|---|---|
| Leg over-current (pk) | COMP1/2 on i_legA/B vs DAC (36 A pk; current limit is 28.3 A pk) | Hall about 40 ns + COMP about 17 ns + HRTIM FLT about 20 ns ≈ **< 100 ns**, no firmware | HRTIM outputs to the safe state; latch; log a pre-trigger snapshot |
| Tank over-current / empty coil | COMP on i_tank (rectified window, or two thresholds via COMP plus ADC watchdog) | < 150 ns | Same; then a ping to re-classify the load |
| V_C over-voltage (> 400 V pk) | COMP on v_cap | < 150 ns | Same. Protects against pan removal and resonance run-away |
| Bus OVP / UVP | COMP + ADC watchdog on v_bus (OVP 90 V, UVP 38 V, adjustable) | µs | Stop; UVP protects the battery too (the BMS is primary) |
| Bus / input over-current | COMP on INA241 output (e.g. 22 A) | about 1 µs | Stop |
| Shoot-through | **Prevention:** STDRIVEG600 interlock plus HRTIM hardware dead time. Detection: i_in COMP. Desaturation sensing is not practical with 3 mΩ GaN. | Prevention is in hardware | Latch |
| Lost ZVS (hard switching) | Node-transition capture each cycle | 1 cycle | Firmware raises f or the dead time; trips after N consecutive hard cycles |
| Frequency below floor | HRTIM period register limit (≥ 26 kHz with 0.44 µF; the comparators remain the real protection) | hardware | Prevents driving the empty-coil resonance (24.3 kHz) |
| Over-temperature | NTCs via ADC | 10 ms | Derate, then stop |
| Firmware hang | IWDG plus an external latch that needs a toggling "arm" line before drivers enable | ms | Drivers disabled |
| Pan removed / unsuitable | Per-cycle R and L estimate. A Q jump (e.g. > 10) or a fall in R at constant drive | 1–3 cycles | Stop, then ping-detect every 1 s |

The external fault latch (74LVC1G74-class flip-flop) ORs the COMP outputs, which are available on GPIO via the COMPx_OUT alternate function, and drives the driver EN pins. Its trip path is independent of HRTIM configuration mistakes.

---

## 6. MCU, firmware and telemetry (Waveform Explorer v2)

### 6.1 MCU choice

| | STM32G474RET6 | TI AM13E232N9 | Comment |
|---|---|---|---|
| Status | Active. **0 stock** at DigiKey ($10.70, 52-week lead time), LCSC ($9.48) and TME ($7.15). NUCLEO-G474RE in stock (1,795, $20.13). | **Preview** on ti.com | AM13E is a real new TI MCU (verified), but pre-production |
| Core | Cortex-M4F, 170 MHz, CORDIC/FMAC | Cortex-M33, 250 MHz, TMU, "TinyEngine NPU" | |
| PWM | HRTIM, 184 ps, 6 timers × 2 outputs, 10 ADC triggers, captures, 6 fault inputs, burst mode | 12 ch MCPWM with 75 ps HRPWM | Both are excellent |
| ADC | 5× 12-bit, 4 Msps | 3× 12-bit, 7.81 Msps | |
| Comparators / DAC | 7 COMP + 7 DAC | 4 CMPSS (8 comparators) with DACs | |
| USB | FS device | **none listed** | USB is needed for the explorer, so this rules out AM13E for v1 |
| Packages (DIY) | LQFP64 / LQFP48 / LQFP100 | LQFP64 / 100, TQFP128 (also BGA/WCSP) | |
| Toolchains | GCC, CMake, CubeMX/LL, Rust (`stm32g4` PAC, embassy), Zephyr, libopencm3, OpenOCD / probe-rs | TI CCS / TI Arm Clang; community support unknown | G4 is much more "Claude-friendly" |

**Recommendation: STM32G474RET6.** For supply, buy one NUCLEO-G474RE and hot-air the MCU off it for the board; keep the Nucleo as programmer and test bench. ST also sells a power-focused board (B-G474E-DPOW1).

Alternatives considered and rejected:
- **RP2350:** no high-resolution timer; ADC about 0.5 Msps.
- **FPGA (iCE40/ECP5 with yosys/nextpnr):** fully open, but needs external ADCs and comparators. Overkill.
- **C2000:** strong HRPWM, but tooling is weaker for open workflows.

### 6.2 Firmware structure

**Core loops:**
- **Control ISR** at f_sw or f_sw/2 (CORDIC for sin/cos fits).
- **Outer power loop** at about 1 kHz.
- **Supervisory state machine:** IDLE → SELFTEST → PING (load classify) → SOFTSTART (sweep down from about 80 kHz) → RUN (PLL on lag and ZVS margin, 20 A rms current limit) → FAULT.

**Modes kept from ESC1:** Bode sweep, phase-shift scan, dead-time scan, ring-down ping with damped-sine fit, all per-point measured.

**New modes:**
- live closed-loop run;
- "max power" mode: track the smallest lag with measured ZVS (or exact resonance with ZVS loss accepted), so power follows the (0.9·Vbus)²/R ceiling as the pack discharges;
- bus-voltage-aware limits (power ceiling and current limit shown live);
- PDM;
- adaptive dead time;
- "scope" mode with trigger on any comparator or fault, and a pre-trigger circular buffer.

**Comms:** USB FS, vendor class (WebUSB) or CDC. Practical throughput is about 0.8–1 MB/s. One 8-channel × 512-point × 16-bit ETS record is 8 kB, so about 100 records/s.

**Host:** "Waveform Explorer v2", a single HTML page in the same style as the existing explorers, using Web Serial/WebUSB in Chrome. No install. CSV/JSON export, compatible with the existing `build_viewer.py` data model. Because the tank is the ESC1 tank (with 0.39 µF populated, identical), v2 sweeps overlay directly on the ESC1 data.

### 6.3 What v2 shows that ESC1 could not

| ESC1 limitation | v2 |
|---|---|
| Low-side shunts only, so current gaps | Continuous i_legA, i_legB and i_tank. HS/LS device currents by gate state. Leg-sum check (i_legA + i_legB ≈ 0) for sensor and leakage faults. |
| 0.4 µs grid, so edges invisible | 50–200 ps ETS grid for waveforms; **per-cycle node-transition timing** (ZVS margin in ns) from comparator captures. |
| ZVS inferred from gate command plus fundamental | Measured at the node; dead-time optimizer ("plateau" from the old page, now in ns). |
| No V_C | V_C measured and computed (∫i/C), so C and cap ESR can be estimated online. |
| Shunt gain unverified | Ring-down vs known C, plus dummy-load calibration. Absolute P_in (Vbus·I_in) vs P_tank (v·i), so live efficiency. Settles the 5.74 vs 8.25 Ω question. |
| n/a | Per-cycle coil-plus-pan R and L, i.e. pan identification and temperature-dependent R (Curie-point tracking for steel pans is a nice experiment). |
| n/a | Harmonic spectra (FFT of ETS records), Bode with |Z| and phase, ZVS maps vs (f, ps), thermal trends, fault replay. |

---

## 7. Aux power

| Rail | Part | Load | Notes |
|---|---|---|---|
| 12 V | **TI LM5164DDAT** (100 V, 1 A sync buck, HSOIC-8; DigiKey in stock, CA$5.85) | Coil fan about 0.1–0.2 A, 5 V buck input | **100 V abs max vs 84 V pack is 16 % headroom.** Use an input RC (10 Ω + 1 µF), place it away from the switch nodes, and take a Kelvin feed from the bulk caps. The 120 V **LM5169** (same DDA family; verify pinout) is preferred once stock returns (DigiKey: Feb 2027). A TVS cannot protect a 100 V part from an 84 V bus (clamps exceed 100 V). |
| 5.0–5.3 V | **TI TPS62933DRLR** (3 A, 3.8–30 V in, SOT-583) from 12 V | Gate drivers (about 30 mA incl. 4·Qg·V·f ≈ 3 mA), op-amps, Hall sensors' upstream regulator | Set to 5.2 V for GaN gate drive, with local LC and ferrite per driver |
| 3.3 V | **TI TLV75533PDBVR** (500 mA LDO) ×2 | MCU about 80 mA, ACS37030 2× 20 mA, analog | One for digital, one quiet rail for analog / VREF+ |
| USB-side 3.3 V | TLV75533 from USB VBUS | ADuM4160 upstream side | The isolation barrier stays intact |

The aux budget is under 4 W. This 2-stage chain was chosen over a single 84 → 3.3 V stage for noise and duty-cycle reasons (84 → 3.3 V would be a 4 % duty cycle).

---

## 8. Mechanical, thermal and cooling

**Board:** about 120 × 100 mm, 4-layer (smaller now that there are no transformer studs).
- 6× M3 mounting holes (3.2 mm, 7 mm keep-out, star-washer pads, not connected to the HV nets).
- Heatsink clamp over the FETs. EPC2305 top RθJC is 0.2 °C/W: use an **electrically insulating** gap pad (0.5 mm, ≥ 3 W/mK class) and a 60×60 mm (or smaller) finned heatsink, held by 2× M3 screws through the board. Optional at 25 °C ambient (section 4.3).
- The bottom-side path (RθJB 1.5 °C/W) through thermal vias into the bottom copper is a second path.

**Terminals:**
- Input: M5 bolt through a 5.3 mm plated hole, or Würth REDCUBE 7461103 (M5, 160 A, $6.45 each) as an upgrade. Use a ring lug to an **XT90-S anti-spark** pigtail and a **30 A fuse** near the pack (max input current 16.8 A).
- The PCB-mount XT90PW-M (rated 30 A on LCSC) is now acceptable for the input, since the input is ≤ 17 A.
- Coil: 2× M5 studs with ring lugs, as on the existing coil.
- **Spacing:** ≥ 15 mm between studs for lugs. **Tank-side HV nodes (cap and coil, up to about 350 V pk) need ≥ 4 mm creepage** to low-voltage circuitry (IPC-2221 B2 gives 2.5 mm up to 500 V; add margin and routed slots), plus a conformal-coat zone.

**Thermal budget at 1 kW (84 V, 5.74 Ω):**
- FETs and drivers about 2 W;
- cap about 1–2 W;
- sensing and copper about 1 W;
- **coil about 66 W** (0.38 Ω upper bound); 152 W at the 1.2 kW current limit into 3 Ω.

**Does the coil still need forced air? Yes, above about 0.5 kW continuous.** Coil loss is I²·0.38 Ω = 6.6 % of tank power at 5.74 Ω: 20 W at 300 W, 33 W at 500 W, 66 W at 1 kW. A rough natural-convection estimate for a pancake coil (about 0.05 m² of surface, h ≈ 10 W/m²K, so about 0.5 W/K) gives about 60 K rise at 30 W, and the pan above the coil adds heat. Induction cooktops blow air under the coil for exactly this reason.

**Is the fan still needed? The electronics fan, no; a coil fan, yes.**
- **Electronics:** no fan. The 60 mm Noctua NF-A6x25 is removed from the BoM. FET Tj rise is ≤ 20 °C even without a heatsink.
- **Coil:** one 92 mm 12 V PWM fan under the coil with a short duct (generic, about $8 est.; Noctua NF-A9x14 PWM, $42.72 at AVADirect, as a quiet option). Place the board so the fan's exhaust also passes the heatsink. Speed is controlled from the coil NTC.
- Without the coil fan: limit to short runs, or about 0.3 kW (48 V operation) continuous, with NTC derating.
- Litz insulation class is unknown; assume 130–155 °C max.

**Chassis (JLCCNC aluminium):**
- **No metal within about 30–40 mm of the coil's field**, except ferrite bars. Aluminium under or around the coil will eddy-heat and detune the tank.
- The coil top surface should be glass-ceramic, mica or another non-metallic sheet.
- Keep the coil leads and the series cap ≥ 20 mm from the Hall sensors where possible, and twist the coil leads.
- Provide a cable-strain relief for the input leads (12 AWG is enough for 17 A).

**3D models:**
- EPC provides STEP files for EPC2305.
- Würth, Amass and ST (SO-16) STEP files are available.
- Noctua publishes fan CAD.
- KiCad's library covers the passives.
- atopile parts imported from LCSC/EasyEDA usually bring 3D models.
- **Model the coil, heatsink and coil-fan duct manually** (simple extrusions) for the JLCCNC enclosure.

---

## 9. atopile module breakdown

Each module is defined against an **interface** so that implementations can be swapped (driver, sensor, MCU, cap technology). The stdlib `ElectricPower`, `ElectricLogic`, `ElectricSignal`, `USB2_0`, `I2C`/`SPI` and the generic `Resistor`/`Capacitor` (auto-picked from LCSC) are used throughout.

| Module | Interfaces (in → out) | Implementations / notes |
|---|---|---|
| `HvBus` | battery terminals → `hv: ElectricPower` (39–84 V) | Shunt + INA241, MLCC/bulk bank, bus divider. Custom footprints: M5 bolt terminal, REDCUBE option. |
| `GateDriver` (interface) | `pwm_hi`, `pwm_lo`, `en`, `fault: ElectricLogic`; `vdd: ElectricPower`; `hb/hs/ho/lo` | `GateDriver_STDRIVEG600` (v1), `GateDriver_LMG1210`, `GateDriver_STDRIVEG211`. Includes bootstrap and clamp. |
| `HalfBridgeLeg` | `hv`, `GateDriver`, → `sw_node` (power), `v_sw_sense: ElectricSignal`, `ntc` | 2× EPC2305, HF decoupling, Kelvin gate routing; layout reused for A and B (atopile layout reuse). |
| `CurrentSense` (interface) | conductor in/out → `out: ElectricSignal`, `vref`, attrs: range, gain, bandwidth | `ACS37030` (v1, 040B3 / 065B3 variants), `TMR_CT455`, `ShuntINA241`, `CurrentTransformer` (burden + bias buffer). |
| `VoltageSense` (interface) | `hi`, `lo` → `out: ElectricSignal`, attrs: ratio, bandwidth | `CompensatedDivider` (single-ended), `DiffDividerAmp` (OPA2365). |
| `ResonantTank` | bridge outputs → CT → cap bank → coil studs → bridge; `i_tank`, `v_cap`, `v_coil` signals | Cap-bank variants: `CapBank_TH_Film` (2–4 positions, 22.5/27.5 mm), `CapBank_C0G` (24× 1210), `CapBank_KCLINK` (2× 3640). Keep the tank port as an interface so a future matching network can be inserted (section 12). |
| `McuCore` | `hrtim[6×2]`, `adc_fast[5]`, `adc_slow[n]`, `comp_in[7]`, `comp_out`, `swd`, `usb`, `power` | `STM32G474RET6` (v1). A carrier variant for WeAct/Nucleo is possible. |
| `Protection` | comp outputs → `drv_en`; arm/heartbeat input | Latch, OR gate, LEDs, test buttons. |
| `AuxPower` | `hv` → `p12v`, `p5v2`, `p3v3`, `p3v3a` | LM5164 → TPS62933 → TLV75533 ×2. |
| `UsbIsolated` | `USB2_0` (PC side) ↔ `USB2_0` (MCU side) | USB-C + ESD + ADuM4160 + upstream LDO. |
| `Thermal` | NTC channels → ADC | 0603 on-board NTCs plus 2-pin JST for wired ones. |
| `Fan` | `p12v`, `pwm`, `tach` | 4-pin header for the coil fan. |

**Registry and parts status:**
- atopile ships first-party packages (e.g. `atopile/ti-tlv75901`, `atopile/usb-connectors` seen in atopile's own agent-skill docs, and an `atopile/rp2040` repo).
- The registry page (packages.atopile.io) now redirects to a sign-in page, so the full package list (an STM32G4 package, a buck regulator, etc.) **could not be verified**.
- Expect to create the following with `ato create part` (LCSC/EasyEDA import) or by hand: **EPC2305** (LCSC only lists the `EPC2305ENGRT` sample part, C5393492: use EPC's land pattern), STDRIVEG600, ACS37030 (040B3: C22406095; 065B3: C24075908), INA241A2 (C5240853), LM5164, TPS62933 (C3200405), ADuM4160, OPA2365 (C130011).
- **Custom footprints needed:** M5 bolt terminals, multi-pitch TH film caps, CT, heatsink keep-outs, tank creepage slots.
- atopile's latest pre-release is **v0.14.x (Feb 2026, "complete core rewrite", VS Code extension)**; v0.12.5 is the last tagged "Latest". **Pin one version** for the whole project.
- The atopile repo ships agent-skill files for Claude, which helps Claude-assisted capture.

---

## 10. BoM (components only; PCB fab and assembly separate)

Prices are USD at qty 1 unless noted. **V** = seen on a distributor page during this review; those pages are cached snapshots dated 2026-10 to 2026-12, so stock and price can move. **est.** = estimate, not verified. FX: £1 = $1.27, CA$1 = $0.72.

| Block | Part | MPN | Source | Qty | Unit $ | Ext $ |
|---|---|---|---|---|---|---|
| Power stage | GaN FET 150 V 3 mΩ | EPC2305 | DigiKey | 4 | 8.81 V | 35.24 |
| Power stage | Half-bridge GaN driver, SO-16 | STDRIVEG600 | DigiKey | 2 | 6.33 V | 12.66 |
| Power stage | Bootstrap diode + 5.6 V clamp + gate R per leg | generic (LCSC basic) | LCSC | 2 | 0.30 est. | 0.60 |
| Power stage | Bus MLCC 4.7 µF 100 V X7S 1210 | GRM32DC72A475KE01L | DigiKey/LCSC | 12 | 0.55 est. | 6.60 |
| Power stage | Bulk electrolytic 100 V ~220 µF low-ESR | **MPN TBD** | LCSC | 2 | 1.50 est. | 3.00 |
| Tank | Resonant PP film 0.22 µF 1200 V DC "MKPH", 10-pack (2 used) | generic | AliExpress | 1 | 5.00 est. | 5.00 |
| Sensing | Leg current sensor 5 MHz ±40 A | ACS37030LLZATR-040B3 | LCSC (C22406095) | 2 | 4.00 V | 8.00 |
| Sensing | Tank CT 1:100 20 A | PA1005.100NL (alt. ECST1V0805-1100-R) | DigiKey | 1 | 2.28 V | 2.28 |
| Sensing | Input current-sense amp | INA241A2IDDFR | LCSC (C5240853)/DigiKey | 1 | 3.00 est. | 3.00 |
| Sensing | Input shunt 2 mΩ 3 W | generic 2512/2725 | LCSC | 1 | 1.00 est. | 1.00 |
| Sensing | Dual op-amp 50 MHz | OPA2365AIDR | LCSC (C130011) | 2 | 1.08 V | 2.16 |
| Sensing | HV divider resistors (1206, 0.1–0.5 %) + comp. caps | generic | LCSC | 1 | 3.00 est. | 3.00 |
| Sensing | NTC 10 k ×4 + 2 wired NTCs | generic | LCSC/AliExpress | 1 | 2.00 est. | 2.00 |
| MCU | STM32G474RET6, via NUCLEO-G474RE (harvest MCU, keep ST-LINK) | NUCLEO-G474RE | DigiKey | 1 | 20.13 V | 20.13 |
| MCU | Crystal 24 MHz, decoupling, SWD footprint, LEDs | generic | LCSC | 1 | 2.00 est. | 2.00 |
| Comms | USB isolator 5 kV, full speed | ADUM4160BRWZ | DigiKey | 1 | 19.06 V (CA$26.47) | 19.06 |
| Comms | USB-C + ESD + upstream LDO | generic + TLV75533PDBVR | LCSC | 1 | 1.20 est. | 1.20 |
| Aux | 100 V sync buck 84 → 12 V | LM5164DDAT | DigiKey | 1 | 4.21 V (CA$5.85) | 4.21 |
| Aux | 12 → 5.2 V buck | TPS62933DRLR | LCSC (C3200405) | 1 | 0.60 est. | 0.60 |
| Aux | 3.3 V LDO | TLV75533PDBVR | LCSC (C404027) | 2 | 0.15 est. | 0.30 |
| Aux | Inductors / caps / diodes | generic | LCSC | 1 | 2.50 est. | 2.50 |
| Protection | Fault latch + OR logic (74LVC1G74 / 74LVC1G32 class) | generic | LCSC | 1 | 1.00 est. | 1.00 |
| Mechanical | M5 bolts / nuts / ring lugs (4 terminations: input, coil) | hardware | Amazon | 1 | 4.00 est. | 4.00 |
| Mechanical | XT90-S anti-spark pair (cable side) | Amass XT90-S | Amazon/AliExpress | 1 | 4.00 est. | 4.00 |
| Mechanical | 30 A inline fuse + holder | generic | Amazon | 1 | 6.00 est. | 6.00 |
| Thermal | Heatsink ~60×60 mm + insulating gap pad | generic | AliExpress | 1 | 6.00 est. | 6.00 |
| Thermal | Coil fan 92 mm 12 V PWM (under coil, ducted) | generic 92×92×25 mm 12 V | AliExpress/Amazon | 1 | 8.00 est. | 8.00 |
| Misc | Passives, headers, test points, ferrites | generic | LCSC | 1 | 8.00 est. | 8.00 |
| | | | | | **TOTAL** | **$171.54** |

**Against the $200 target:** **$171.54, which is $28.46 under.** Changes from the transformer design ($213.49):
- removed: E65 core and bobbin (−$12.00), Litz wire (−$20.00), 60 mm electronics fan (−$15.95), 4 transformer terminations (−$2.00);
- added: generic 92 mm coil fan (+$8.00), now in the total because the coil needs it at ~1 kW;
- changed at the same price: ACS37030 040B3 instead of 065B3, 2 mΩ shunt instead of 0.5 mΩ, 30 A fuse instead of 40 A.

Further optional savings: a bare STM32G474RET6 ($10.70) once stock returns instead of the Nucleo (−$9.43, total **$162.11**); omit the heatsink at 25 °C ambient (−$6.00). Not included: the coil (owned), PCB, JLC assembly and global-sourcing fees, shipping and tariffs.

**Optional or alternative lines (not in the total):**

| Option | MPN | Qty | Unit $ | Ext $ |
|---|---|---|---|---|
| SMD C0G resonant array | C3225C0G2J223J230AA | 20 | 0.74 V (£0.585 at qty 10) | 14.86 |
| KC-LINK resonant pair | CKC33C224KCGACAUTO | 2 | 15.19 V | 30.38 |
| REDCUBE M5 terminals | 7461103 | 4 | 6.45 V | 25.80 |
| Branded TH film | R76QR3330SE30J | 2 | 3.56 V | 7.11 |
| Quiet coil fan instead of generic | Noctua NF-A9x14 PWM | 1 | 42.72 V (AVADirect; Newegg listed $60.27) | 42.72 |
| ±65 A Hall variant (pin-compatible) | ACS37030LLZATR-065B3 | 2 | 4.00 est. | 8.00 |

**Assembly (Mark hand-assembles; be honest about difficulty):**

| Part | Difficulty | Approach |
|---|---|---|
| EPC2305 (3×5 QFN, large pads, exposed die top) | Hard by iron; OK with stencil + hot-plate/hot-air | **Recommend JLC PCBA for these 4.** LCSC lists only the ENG sample part, so use JLC global sourcing from DigiKey/Mouser or consign. |
| TPS62933 (SOT-583), LM5164 (HSOIC with pad), ACS37030 (SOIC-6 with large pads), INA241 (TSOT-23-8) | Medium–hard | JLC PCBA |
| STM32G474 LQFP64 0.5 mm | Medium (drag solder) | Hand, or JLC |
| STDRIVEG600 SO-16, OPA2365 SOIC-8, ADuM4160 SOIC-16W, 0603+ passives | Easy | Hand |
| TH film caps, studs, connectors, fan header | Easy | Hand |

---

## 11. PCB stackup, power-loop layout and AI-assisted layout

**Stackup:** JLC 4-layer, 1.6 mm, **2 oz outer / 1 oz inner** (confirm in the JLC quote).
- L1: power and components.
- L2: **solid GND/return plane on thin prepreg (about 0.2 mm in JLC's 7628 stack)**.
- L3: signals and secondary power.
- L4: GND, thermal pads and bottom cooling.

**Power loop (EPC "optimal layout"):**
- Place 4–6 HF ceramics (100 V X7S, 0805/1206) immediately beside each leg's HS drain / LS source, with the return directly underneath on L2. Target < 0.5 nH loop inductance.
- **Copy EPC's EPC90142 evaluation board layout** for EPC2305 (it is the board EPC uses for the RθJA = 21 °C/W figure).
- The leg-output Hall sensor sits **after** the switch node, never inside the HS-LS-cap loop.
- Keep switch-node copper compact (EMI); it carries ≤ 20 A rms (28 A pk).
- High-current runs: L1 and L4 in parallel with via arrays (about 20 vias of 0.3 mm per 10 A), ≥ 8 mm wide, short (< 30 mm) to the studs.

**Gate and analog:**
- Driver within 5 mm of the FETs, Kelvin source return, HS driver area kept compact.
- Analog ground referenced at the MCU's VSSA.
- Anti-alias RCs (about 5–10 MHz) at the MCU pins.
- Sensor traces as guarded differential pairs.
- Keep CT and Hall parts away from the coil leads and the coil's leakage field.

**HV tank region:** ≥ 4 mm creepage plus routed slots, conformal coat, and a silkscreen hazard border (normal operation reaches about 300–350 V pk on the cap and coil).

**AI-assisted layout tools (late 2026):**

| Tool | Status | Use for this board |
|---|---|---|
| **atopile** (v0.14 pre-release) | Code-first capture; layout through KiCad with per-module layout reuse (verify in the pinned version) | Use for capture and reuse the half-bridge layout for both legs |
| **KiCad 9/10 + Freerouting** | Mature, deterministic autorouter; not AI | Fine for slow digital nets after hand-placing the power stage |
| **Quilter** | Physics-aware autonomous layout; KiCad in/out; per-board pricing with a free option. Vendor claims checks for bypass-cap placement, switching-converter layout and IPC current capacity, but its comparison article is marketing. | Try it on the MCU and sensing section; do **not** trust it with the GaN loop |
| **DeepPCB** (InstaDeep) | KiCad support, credit-based, geometric DRC only (per Quilter's comparison) | Same limits |
| **Flux.ai Auto-Layout** | Own browser environment; published examples are 2–4 layers and 40–100 parts; its docs say it does not fully autoroute every class of board | Less suitable with an atopile/KiCad flow |

**Honest assessment:** none of these replaces hand placement of a ns-edge GaN power stage. Use them for the low-speed digital and analog routing only.

---

## 12. Risks and open questions

1. **Real-pan load R and L are unknown** (design window 3–10 Ω; 5.74 Ω measured on a thin sheet; 8.25 Ω driven). In direct drive this sets the power directly (P ∝ 1/R) and there is no tap to compensate: a 10 Ω pan gets only 572 W at 84 V and 187 W at 48 V. **First task on the new board:** ping and low-power Bode sweeps with Mark's real pans at 24–48 V.
2. **Tank C (0.39 µF) and the old shunt gain were never measured**, so absolute L, R and P carry about ±5–10 % uncertainty. The 5.74 vs 8.25 Ω discrepancy is a 1.44× power difference.
3. **Coil self-loss of about 66 W at 1 kW** and up to 152 W at the 1.2 kW current limit (using 0.38 Ω, an upper bound). The coil needs forced air above about 0.5 kW continuous; its insulation class is unknown.
4. **Power falls with pack state of charge** (P ∝ Vbus²): 996 W at 84 V, 732 W at 72 V, 325 W at 48 V into 5.74 Ω. This is inherent to direct drive.
5. **STM32G474 supply:** 0 stock at DigiKey, LCSC and TME at the dates checked. The Nucleo-harvest workaround is in the BoM.
6. **Gate driver:** STDRIVEG600 operation at 5.2 V VCC and its UVLO thresholds **are not confirmed** (datasheet not read). The bootstrap clamp is mandatory with GaN. The LMG1210 and STDRIVEG211 alternatives are out of stock at DigiKey (LMG1210 expected Feb 2027).
7. **ACS37030-040B3 stock:** only 8 pcs were in stock at LCSC when checked. The 065B3 (JLC C24075908) is pin-compatible with lower resolution. The 0.7 mΩ primary resistance and the about 55 A continuous figure come from Pololu's carrier page, not from the Allegro datasheet.
8. **Tank CT rated 20 A, equal to the 20 A rms current limit.** Typical currents are 5–13 A. Check its temperature rise at the limit, or hand-wind a 1:200 toroid.
9. **Aux buck LM5164 at 100 V abs max on an 84 V bus.** Keep the input clean, and move to LM5169 (120 V) when available.
10. **USB isolator cost** ($19). TI ISOUSB111/211 and other cheaper isolators were not verified.
11. **Prices:** DigiKey/LCSC figures are cached page snapshots from Oct–Dec 2026. AliExpress and Amazon prices (film caps, heatsink, generic coil fan, fuse) are **estimates, not verified**.
12. **Safety:** the tank reaches about 200–350 V pk in normal operation, with kV possible in a no-pan run-away if every protection failed. Up to 17 A DC from a high-energy pack. A real enclosure, interlocked lid and fuse are mandatory before unattended or camping use.
13. **TI AM13E232N9** is in Preview with no USB. Reassess for v2 once it is in production and its toolchain is known.
14. The atopile registry's package list could not be read (sign-in redirect), so which packages already exist is unverified.

### Future upgrade: impedance matching
Direct drive caps power at (0.9·Vbus)²/R, about 1 kW at 84 V into 5.74 Ω. If more power is wanted later (1.5 kW from 48–72 V needs a 103–124 V equivalent drive), the options evaluated in the previous revision were: a ferrite step-up transformer of about 1:2.2 with taps (E65/32/27, Litz, about 9 W loss, about $32 of parts, moves bridge current to 36–49 A rms); an LCC/L-match network (one 10 µH / 35 A inductor plus about 1.5 µF shunt C, narrow-band and pan-dependent); or a lower-turn coil (about 12–14 turns, 25–30 µH). The details and numbers are in `tank_and_losses_transformer.py` / `tank_and_losses_output_transformer.txt`. To keep that path open at no cost, v1 keeps the 150 V / 3 mΩ EPC2305, a ±65 A-capable Hall footprint (065B3 pin-compatible), and the `ResonantTank` port as an interface so a matching stage can be inserted between the bridge and the tank.

### Numbers I am least sure about
- Coil self-R (0.38 Ω) used for coil heating and efficiency.
- The pan R (5.74 vs 8.25 Ω, and real pans 3–10 Ω), which sets the delivered power directly.
- The √f scaling of pan R used only qualitatively in section 3.1.
- Film-cap tan δ at 30–40 kHz and the current rating of unbranded MKPH caps.
- Qoss(V) scaling used for the ZVS guard and dead-time start value.
- Heatsink RθSA (8 °C/W per FET is an estimate) and the coil natural-convection estimate.

---

## Sources
- Input files: `/mnt/project-files/Resonant Bridge Basics.html`, `/mnt/project-files/ESC1 Waveform Explorer.html`
- [EPC2305 datasheet](https://EPC-CO.COM/epc/documents/datasheets/EPC2305_datasheet.pdf), [DigiKey EPC2305](https://www.digikey.com/en/products/detail/epc/EPC2305/21529593), [EPC2304 datasheet](https://EPC-CO.COM/epc/documents/datasheets/EPC2304_datasheet.pdf), [EPC2302 datasheet](https://EPC-CO.COM/epc/documents/datasheets/EPC2302_datasheet.pdf), [JLC EPC2305ENGRT](https://jlcpcb.com/partdetail/6268835-EPC2305ENGRT/C5393492)
- [Innoscience INN150FQ032A datasheet](https://shop.mev-elektronik.com/wp-content/uploads/INN150FQ032A_Datasheet_Rev-1.0.pdf), [TI LMG2100R026](https://ti.com/product/LMG2100R026), [Infineon IGC033S10S1](https://infineon.com/cms/en/product/power/gan-hemt-gallium-nitride-transistor/igc033s10s1), [LCSC GS61008P](https://lcsc.com/product-detail/GaN-Transistors-GaN-HEMT_Infineon-Technologies-GS61008P-TR_C35263386.html)
- [TI LMG1210](https://ti.com/product/LMG1210/part-details/LMG1210RVRT), [DigiKey LMG1210RVRR](https://www.digikey.co.uk/en/products/detail/texas-instruments/LMG1210RVRR/10434847), [ST STDRIVEG600](https://st.com/en/power-management/stdriveg600.html), [DigiKey STDRIVEG600](https://www.digikey.com/en/products/detail/stmicroelectronics/STDRIVEG600/14645813), [ST STDRIVEG211](https://www.st.com/en/power-management/stdriveg211.html), [DigiKey STDRIVEG211QTR](https://www.digikey.de/en/products/detail/stmicroelectronics/STDRIVEG211QTR/26694368)
- [TI AM13E232N9](https://www.ti.com/product/de-de/AM13E232N9), [DigiKey STM32G474RET6](https://www.digikey.com/en/products/detail/stmicroelectronics/STM32G474RET6/10326780), [LCSC STM32G474RET6](https://www.lcsc.com/product-detail/C521608.html), [TME STM32G474RET6](https://www.tme.com/us/en-us/details/stm32g474ret6/st-microcontrollers/stmicroelectronics/), [DigiKey NUCLEO-G474RE](https://www.digikey.com/en/products/detail/stmicroelectronics/NUCLEO-G474RE/10231585), [WeAct STM32G474 core board](https://relatedrepos.com/gh/WeActStudio/WeActStudio.STM32G474CoreBoard)
- [LCSC ACS37030LLZATR-040B3](https://www.lcsc.com/product-detail/C22406095.html), [ACS37030 40 A carrier specs (33 mV/A, 0.7 mΩ, about 55 A continuous)](https://core-electronics.com.au/pololu-acs37030-compact-isolated-hall-effect-current-sensor-carrier-40a-3v3.html.plain.md), [Allegro ACS37030/32 datasheet](https://www.allegromicro.com/-/media/files/datasheets/acs37030-32-datasheet.pdf), [JLC ACS37030LLZATR-065B3](https://api.jlcpcb.com/partdetail/25806989-ACS37030LLZATR065B3/C24075908), [Pololu ACS37030 specs](https://www.pololu.com/product/5231/specs), [Allegro CT452](https://www.allegromicro.com/en/products/sense/current-sensor-ics/field-current-sensors/ct452), [DigiKey PA1005.100NL](https://www.digikey.com/en/products/detail/pulse-electronics/PA1005-100NL/5436457), [TI INA241A2IDDFR](https://www.ti.com/product/INA241A/part-details/INA241A2IDDFR), [LCSC OPA2365AIDR](https://www.lcsc.com/product-detail/C130011.html)
- [KEMET KC-LINK datasheet](https://www.mouser.com/pdfdocs/KEMET_C1039_KC-LINK.pdf), [DigiKey CKC33C224KCGACAUTO](https://www.digikey.ca/en/products/detail/kemet/CKC33C224KCGACAUTO/8126400), [DigiKey TDK C3225C0G2J223J230AA](https://www.digikey.co.uk/en/products/detail/tdk/C3225C0G2J223J230AA/3956544), [DigiKey KEMET R76QR3330SE30J](https://www.digikey.co.uk/en/products/detail/kemet/R76QR3330SE30J/18302384), [MKPH 0.33 µF 1200 V listing](https://makerselectronics.com/product/high-voltage-resonance-film-capacitor-for-induction-0-33uf-1200v/), [eBay MKPH 0.4 µF listing](https://www.ebay.com/itm/175203900131), [Murata GRM32DC72A475KE01L](https://www.digikey.co.uk/en/products/detail/murata-electronics/GRM32DC72A475KE01L/6606100)
- [DigiKey ADuM4160BRWZ](https://www.digikey.ca/en/products/detail/analog-devices-inc/ADUM4160BRWZ/2108218), [DigiKey LM5169FDDAR](https://www.digikey.co.uk/en/products/detail/texas-instruments/LM5169FDDAR/16893953), [DigiKey LM5164DDAR / DDAT](https://www.digikey.ca/en/products/detail/texas-instruments/LM5164DDAR/10434708), [LCSC TPS62933DRLR](https://www.lcsc.com/product-image/C3200405.html), [LCSC TLV75533PDBVR](https://www.lcsc.com/product-detail/C404027.html)
- [LCSC XT90PW-M.G.Y](https://www.lcsc.com/product-detail/C3040689.html), [DigiKey Würth 7461103](https://www.digikey.com.br/en/products/detail/w%C3%BCrth-elektronik/7461103/2682517), [Noctua NF-A9x14 PWM at AVADirect](https://www.avadirect.com/NF-A9X14-PWM-92mm-2200-RPM-29-7-CFM-19-9-dBA-Cooling-Fan/Product/7991014), [Noctua NF-A9x14 PWM at Newegg](https://www.newegg.com/noctua-nf-a9x14-pwm-case-fan/p/N82E16835608086)
- [atopile releases](https://www.github.com/atopile/atopile/releases), [atopile agent skill (package examples)](https://claudskills.com/skills/ato/SKILL.md), [Quilter 2026 comparison (vendor-authored)](https://www.quilter.ai/blog/the-2026-guide-to-autonomous-pcb-design-quilter-vs-deeppcb-vs-flux-ai)
