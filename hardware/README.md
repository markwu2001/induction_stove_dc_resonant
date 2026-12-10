# Hardware: GaN full-bridge series-LC induction heater platform (v1)

atopile project for the platform described in `docs/design-review.md` (direct drive,
0.44 uF tank, EPC2305 + STDRIVEG600, ACS37030 Hall + 1:100 CT + INA241 shunt) and
`docs/mcu-options.md` (MCU-IF signal interface). The MCU is an **STM32G474VBT6 (LQFP-100)
on the board** with an SWD header; it talks to the rest of the board only through the
function-named `McuIfAnalog` / `McuIfDigital` interfaces, so another MCU module can be
substituted.

Status: **schematic capture / netlist only.** `ato build` passes and writes a KiCad PCB
with all footprints and nets, but nothing is placed or routed, several footprints are
placeholders (see below) and the design has not been reviewed against datasheets that
could not be read in this session. Do not order boards from this revision.

## Layout of this directory

```
hardware/
  ato.yaml                  atopile project (builds: default, c0g)
  elec/src/                 design source (.ato)
    induction_heater.ato    top level: InductionHeater (+ InductionHeaterC0G variant)
    interfaces.ato          McuIfAnalog, McuIfDigital, HalfBridgeCtrl, TankPort
    power_bridge.ato        HalfBridgeLeg, BusCapBank, FullBridge
    gate_driver.ato         GateDriver (slot) -> GateDriverSTDRIVEG600
    resonant_tank.ato       CapBank (slot) -> CapBankFilm / CapBankC0G, CoilTerminals, ResonantTank
    current_sense.ato       CurrentSensor (slot) -> Hall ACS37030 / CT PA1005 / shunt+INA241
    voltage_sense.ato       VoltageSense (slot) -> CompensatedDivider / BusDivider / DiffDividerAmp
    temp_sense.ato          NtcChannel (slot) -> NtcOnboard / NtcWired, TempSense (6 ch)
    protection.ato          DacThresholds (comparator thresholds), FaultLatch (external latch)
    mcu.ato                 McuModule (slot) -> McuStm32g474 (pin map in the file header)
    aux_power.ato           LM5164 84->12 V, TPS62933 12->5.2 V, 2x TLV75533 3.3 V
    fan_driver.ato          FanChannel (low-side PWM + tach conditioning), FanDriver (2 ch)
    connectors.ato          PowerInput (Degson DG135T screw terminal [XT90 kept as swappable module] + M5 bolts + ATO fuse), MountingHoles
    common.ato              AntiAliasRC
  elec/layout/<build>/      KiCad PCB written by `ato build` (footprints + nets, unplaced)
  elec/bom/<build>_bom.csv  full BOM extracted from the PCB (tools/pcb_bom.py)
  parts/                    local part library (generated, see parts/PARTS.md)
  tools/
    gen_parts.py            generates parts/ (KiCad 9.0.9 footprints + ato components)
    ato_build_checked.py    `ato build` + evaluation of every `assert` (see below)
    pcb_bom.py              BOM from the generated .kicad_pcb
    sexp.py                 tiny S-expression reader/writer used by the tools
  docs/                     design review, MCU options, calcs (inputs to this design)
```

## How to build

atopile **0.15.9** (needs Python 3.14):

```sh
uv tool install --python 3.14 atopile==0.15.9
cd hardware
ato build                        # builds `default` and `c0g`
# recommended: build + check every assert, report in build/assert_report_<build>.txt
~/.local/share/uv/tools/atopile/bin/python tools/ato_build_checked.py
python3 tools/pcb_bom.py elec/layout/default/default.kicad_pcb > elec/bom/default_bom.csv
```

`python3 tools/gen_parts.py` regenerates `parts/` (downloads KiCad footprints/symbols
from gitlab.com/kicad, tag 9.0.9, cached in `tools/.cache/`).

### Why local parts and a wrapper around `ato build`

- **Part picking needs sign-in.** atopile 0.15.x refuses to pick generic parts
  without signing in, and the package
  registry / LCSC / EasyEDA / docs.atopile.io were not reachable from this environment.
  So **every** part is a local atomic part in `parts/` (`is_atomic_part` +
  `has_part_picked` traits), including generic passives, which subclass the stdlib
  `Resistor` / `Capacitor` / `Inductor` so values and `assert`s still work.
  With sign-in, generic passives could be switched back to stdlib auto-picked parts.
- **Asserts.** atopile 0.15 only evaluates `assert`s while picking parts, i.e. never in
  this project. `tools/ato_build_checked.py` hooks the build's post-solve stage and runs
  atopile's own solver once per `assert`; each is reported PASS / FAIL / UNVERIFIED and
  any FAIL fails the build (`--strict` also fails on UNVERIFIED). Current result:
  **38 PASS, 0 FAIL, 0 UNVERIFIED for both builds.** A deliberately wrong divider
  value (3.4k -> 34k) was confirmed to FAIL. The solver could not handle
  asserts on parameters declared in a base module and assigned in a derived one, or
  asserts that compare against `ElectricPower.voltage` of the bus, so those checks are
  written against literal design values (84 V bus, 36 A trip, ...) with comments.
- **BOM.** atopile's own BOM groups by LCSC number, so all parts without one collapse
  into a single line; use `elec/bom/*.csv` (from `tools/pcb_bom.py`) instead.
- **No KiCad in this environment:** no DRC, gerbers, STEP or images were produced.

## Module map

| Module (file) | Interface | v1 implementation | Key values (from the design review) |
|---|---|---|---|
| `FullBridge` (power_bridge) | `hv: ElectricPower`, `gate_vdd`, `ctrl_a/b: HalfBridgeCtrl`, `out: TankPort` | 2x `HalfBridgeLeg` + `BusCapBank` | Bus 39-84 V |
| `HalfBridgeLeg` | `hv`, `gate_vdd`, `ctrl`, `sw` | 2x EPC2305, `GateDriverSTDRIVEG600`, 4x 100 nF/100 V loop caps | assert 1.5x84 V <= 150 V |
| `BusCapBank` | `hv` | 12x GRM32DC72A475KE01L + 2x 220 uF/100 V (MPN TBD) | |
| `GateDriver` -> `GateDriverSTDRIVEG600` | `hin`, `lin`, `enable`, `vdd`, `hs/ls_gate`, `hs/ls_kelvin`, `sw` | STDRIVEG600, 10k input pull-downs, R_on 3.3 ohm / R_off 1 ohm, boot 2.2 ohm + 200 V Schottky + 220 nF, 5.6 V zener clamp | vdd 4.8-5.5 V (assert) |
| `ResonantTank` | `port: TankPort`, `cap_hi`, `cap_lo`, `coil_lo` | `CapBankFilm` + `CoilTerminals` (2x M5 stud) | 0.44 uF |
| `CapBank` -> `CapBankFilm` / `CapBankC0G` | `a`, `b` | both carry 4 TH film positions (22.5/27.5 mm) + 24x 1210; film: 2x 0.22 uF/1200 V populated; C0G: 20x C3225C0G2J223J230AA | asserts: 0.39-0.47 uF, voltage rating |
| `CurrentSensor` -> `HallCurrentSensorACS37030` | `ip_in`, `ip_out`, `out: ElectricSignal`, `power` | ACS37030LLZATR-040B3 + 100 ohm/220 pF AA | 33 mV/A, 36 A trip |
| `CurrentSensor` -> `CurrentTransformerSense` | + `bias` (1.65 V) | PA1005.100NL, 4.7 ohm burden | 28.3 A pk -> 1.33 V (assert <= 1.6 V) |
| `CurrentSensor` -> `ShuntCurrentSenseINA241` | | 2 mOhm 2512 3 W + INA241A2 (G = 20), REF to GND | 16.8 A -> 0.67 V |
| `VoltageSense` -> `CompensatedDivider` | `hi`, `lo`, `out`, `power` | 100k / 3.4k, 3.3 pF / 100 pF | v_swA, v_swB; 90 V -> 2.96 V |
| `VoltageSense` -> `BusDivider` | | 100k / 3.4k + 470 pF | 100 V -> 3.29 V |
| `VoltageSense` -> `DiffDividerAmp` | + `vmid` out | 4x 249k per leg, OPA2365 diff amp (3.24k), ch B buffers 1.65 V | +/-500 V -> +/-1.63 V; v_cap, v_coil |
| `TempSense` | 6x `NtcChannel.out` | 4x 0603 NTC (FET A, FET B, cap, ambient) + 2x JST PH (coil, spare) | 10k pull-up from VREF |
| `FaultLatch` (protection) | COMP outputs, `latch_rst`, `drv_arm` -> `fault`, `drv_enable` | 3x 74LVC1G32 OR -> 74LVC1G74 (D=1), POR preset, 74LVC1G08 with arm charge pump, fault LED | |
| `DacThresholds` (protection) | parameters only | | leg OC 36 A, V_C OVP 400 V, bus OC 22 A, bus OVP 90 V (asserts fit 0-3.3 V) |
| `McuModule` -> `McuStm32g474` | `ana: McuIfAnalog`, `dig: McuIfDigital`, `power_3v3`, `power_3v3a` | STM32G474VBT6, 24 MHz HSE, BOOT0 pull-down, NRST cap, 10-pin Cortex SWD, 4-pin UART (LPUART1), LED, 33 ohm/470 pF ADC kick-back RCs, 100 ohm PWM series R | pin map in `mcu.ato` |
| `AuxPower` | `hv` -> `p12v`, `p5v2`, `p3v3`, `p3v3a` | LM5164DDAT (10 ohm + 1 uF input RC), TPS62933DRLR, 2x TLV75533PDBVR | FB dividers asserted: 12.1 V, 5.2 V |
| `FanDriver` | `p12v`, `logic`, `fan1/2_pwm`, `tach1/2` | 2x `FanChannel`: low-side N-MOSFET, flyback Schottky, tach pull-up 10k + 1k + 1 nF | |
| `PowerInput` (connectors) | `bat_fused`, `gnd` | Degson DG135T-10.16-02P screw terminal (57 A, LCSC C708738; `InputConnector_XT90` swap-in) + M5 bolt pair, ATO fuse holder | |

**Swapping parts.** Every slot is a base module with ports; implementations use
`module X from Slot`. To swap, retype in a variant, e.g. `InductionHeaterC0G` does
`tank -> ResonantTankC0G` and `ResonantTankC0G` does `bank -> CapBankC0G`. A new gate
driver, sensor or MCU module is added the same way (e.g. `module GateDriverLMG1210 from GateDriver`).

**Named nets** (in the PCB): VBUS, GND, BAT_RAW, BAT_FUSED, SW_A, SW_B, TANK_A_HALL, CAP_HI,
CAP_LO_COIL1, TANK_B, 12V, 5V2_GATE, 3V3, 3V3A, VMID_1V65, all MCU-IF analog signals
(I_LEG_A, I_LEG_B, I_TANK, V_SW_A, V_SW_B, V_CAP, V_COIL, V_BUS_SENSE, I_IN, NTC1..6) and
digital ones (PWM_AH/AL/BH/BL, OC_LEG_A/B, OV_CAP, OC_IN, FAULT, DRV_ARM, LATCH_RST_N,
DRV_EN, FAN1/2_PWM, TACH1/2).

## Deviations from the design review (intentional)

- MCU: STM32G474**VBT6** (LQFP-100) on board instead of RET6 / Nucleo (per current plan).
  Same port pins as `mcu-options.md` section 2.1; checked against ST's `STM32_open_pin_data`
  for the LQFP-100 package. TACH2 is on PD13 (TIM4_CH2), which LQFP-64 does not have.
- No USB / ADuM4160: `mcu-options.md` (newer) says USB is not needed; telemetry via SWD +
  LPUART1 header (ST-LINK V3 VCP or USB-UART).
- Single GND net (power and analog ground are one net; star-point/plane split is a layout task).
- Op-amps: two OPA2365 as in the BoM; each `DiffDividerAmp` uses channel A for the
  difference amp and channel B to buffer its own 1.65 V mid reference; the CT is biased
  from the v_cap amp's buffer. The CT output goes straight to the ADC through the AA RC.
- Gate-driver enable: one `DRV_EN` net drives both STDRIVEG600 shutdown inputs.

## Open TODOs

Resolved locally (see git log): STDRIVEG600, EPC2305 (7 pads, no Kelvin pad), INA241A2, OPA2365,
LM5164 and TPS62933 pinouts/values were checked against the manufacturer datasheets; the
EPC2305 / ACS37030 LZ / PA1005 footprints are now drawn from the datasheet land-pattern
drawings. Each driver's SD/OD pin also serves as an over-temperature output, so every driver
gets a 1 kOhm series resistor from the shared `DRV_EN` net.

Still **not verified** (datasheet unavailable, drawing not to scale, or unbranded part):

1. XT90PW-M + / - pad assignment (the datasheet drawing shows no polarity).
2. PA1005.100NL: now the LCSC C428625 footprint; confirm pin numbering and polarity dots against the Pulse drawing.
3. EPC2305: footprint is now EPC's official D0606F_200V. Its copper strips are 0.70 mm wide at 0.85 mm pitch
   (0.15 mm gap): check JLCPCB can make that on 2 oz outer copper (KiCad reports 'padstack' warnings for EPC's
   negative-mask-margin trick; mask/paste openings are drawn as graphics in the footprint).
4. ACS37030 LZ drawing is marked "preliminary / reference only".
5. Film cap body size and pitch (unbranded part), 220 uF bulk cap MPN, 68 uH buck inductor
   MPN (Isat > 1.8 A, SRN6045 footprint assumed), crystal load caps.
6. JLCPCB 2 oz outer / 1 oz inner 4-layer stackup availability and the rule values in
   `*.kicad_dru` (0.2 mm track/space, 0.8/0.4 mm vias, 0.2 mm min drill are conservative
   guesses, not checked against JLCPCB's current capability page).
7. COMP->HRTIM FLT/EEV internal mapping (RM0440) still unverified.
8. Optional KEMET KC-LINK cap-bank variant and REDCUBE terminals are not drawn.

## Footprint sources

Priority used: manufacturer-recommended > LCSC/EasyEDA > `tools/gen_parts.py` generator > KiCad stock. Curated files
are in `parts_footprints/` (copied into `parts/` by `gen_parts.py`; atopile needs the internal footprint name to equal
the file name); 3D models in `parts_models/` and `parts_review_datasheets/step/`. `parts_review_*` hold the
datasheets, LCSC fetches and fpgen comparison reports (review only).

## Layout status (KiCad 9, `elec/layout/{default,c0g}`)

**This is a first-pass, scripted layout, not a finished board.** Regenerate with
`tools/layout/build_layout.sh elec/layout/<target>/<target>.kicad_pcb`, which runs, in order:
`setup_board.py` (170 x 120 mm outline, 4-layer stackup F/In1(GND)/In2/B, 2 oz outer,
net classes + `.kicad_dru` rules: 0.6 mm for the 84 V nets, 2.5 mm for the tank nets,
relaxed to 0.2 mm inside the two GaN-leg rule areas because the EPC2305 pad gaps are 0.4 mm),
`place.py` (all 299 parts placed in functional zones) and `route.py` (hand-defined copper
pours for VBUS / SW_A / SW_B / BAT_*, GND vias into the unbroken In1 plane under both GaN
legs, GND via stubs, then a small pure-python grid autorouter for the remaining nets).
KiCad's bundled python has no pcbnew stackup API, so the stackup is text-patched.

State after the last run (`kicad-cli pcb drc`):

- **Fully routed: most signal and gate nets.** Not routed (shown as unconnected in DRC,
  about 160 items on each target): the **entire resonant tank** (CAP_HI, CAP_LO_COIL1,
  TANK_B, TANK_A_HALL: the autorouter cannot do 2.5 mm clearance wide copper) and a few
  dozen signal nets (listed in the route.py output; e.g. LATCH_RST_N, FAULT, I_TANK, some
  3V3 / 12V branches).
- Remaining DRC errors: 2 tank-clearance violations of 0.04 mm (2.46 vs 2.5 mm), dangling
  vias/tracks (stitching vias whose pour was not filled), 2 isolated-copper warnings.
- **Not done**: tank copper (needs manual routing with slots for >= 4 mm creepage), thermal
  / current-density check of the 2 oz pours (VBUS trunk is ~2.4 mm wide on F.Cu plus a B.Cu
  mirror), Kelvin routing of the shunt, heat-sink holes, silkscreen clean-up, and a review of
  the power loop against EPC90143 (the loop is: bus-cap row, loop caps, HS, LS, via to In1
  directly underneath; its inductance has not been simulated or measured).
- Gotcha: a fresh `ato build` PCB fails if a custom footprint contains an `fp_circle` on
  F.SilkS; the generated footprints use lines instead.

## Parts without a verified MPN and/or footprint

Full list with notes: `parts/PARTS.md`. Summary:

| Part | MPN status | Footprint status |
|---|---|---|
| EPC2305 | from review | **EPC official** D0606F_200V (+ D0606F STEP); copper gap 0.15 mm < JLCPCB 2 oz limit, ask JLCPCB |
| STDRIVEG600 | from review | ST land (DS13548 Fig. 17) via fpgen, STEP from LCSC C3655710 |
| ACS37030LLZATR-040B3 (LCSC C22406095) | from review | drawn from preliminary drawing |
| PA1005.100NL CT | from review | LCSC C428625 footprint (replaces my hand-drawn one; pitch differs: 1.85 vs 2.54 mm) - verify vs Pulse drawing |
| MKPH 0.22 uF / 1200 V film | generic (review: unbranded) | generated multi-pitch 22.5/27.5 mm, body size TBD |
| Bulk 220 uF / 100 V electrolytic | **TBD** (review) | CP_Radial_D12.5mm_P5.00mm, confirm can size |
| 74LVC1G74 / 1G32 / 1G08 | class only, suffix TBD | VSSOP-8 / SOT-23-5 (KiCad) |
| 24 MHz crystal, Schottkys (200 V, 40 V), 5.6 V zener, fan N-MOSFET, LEDs, NTCs | generic | KiCad standard |
| Inductors (12 V / 5.2 V bucks) | generic, 68 uH / 6.8 uH | Bourns SRN8040 / SRN6045 footprints |
| 2 mOhm 3 W shunt | generic | 2512 (consider 4-terminal) |
| All R/C passives | generic (value + tolerance + voltage set in .ato) | KiCad standard |
| ATO fuse holder, headers, fan headers, M3/M5 holes | generic | KiCad standard |
| JST PH 2-pin | B2B-PH-K-S (from KiCad footprint name, not from the review) | KiCad standard |

Parts with MPN from the review and KiCad footprints: GRM32DC72A475KE01L,
C3225C0G2J223J230AA, INA241A2IDDFR, OPA2365AIDR, LM5164DDAT, TPS62933DRLR,
TLV75533PDBVR, STM32G474VBT6, XT90PW-M.


## Update 2026-12-10: 1 oz stackup, via classes, terminal block, PA1005

* **Stackup**: 4 layers, 1 oz on all layers (`setup_board.py`). JLCPCB capability page: multilayer 1 oz min
  track/space 0.09/0.09 mm, so EPC's 0.15 mm pad gap is allowed. https://jlcpcb.com/capabilities/pcb-capabilities
  (page does not split 4L/6L or outer/inner values; dielectrics still unverified against the order form).
* **Vias**: power/bus/tank/rail 0.6 pad / 0.3 drill; signal/gate 0.4 pad / 0.2 drill (net classes + DRC minima).
  JLCPCB min is 0.15 drill / 0.25 pad; 0.2 mm drills with pad < 0.45 mm cost extra; the 0.4/0.2 via has a 0.1 mm
  annular ring (below the 0.15 mm absolute minimum JLCPCB lists for PTH pads, OK for vias per the via row, confirm in order review).
  Via-in-pad needs filled-and-capped vias.
* **Ampacity (IPC-2221, 20 K rise)**: 1 oz external: 17 A needs 9.8 mm on one layer or ~3.8 mm per layer on F+B;
  20 A rms tank needs 12.3 mm single layer (~4.7 mm each on F+B at 10 A each); inner layers ~2.6x wider.
  VBUS trunk, BAT_RAW, BAT_FUSED, SW bars are now F+B stitched (5.5 mm / 3.3 mm). **BAT_RAW at 3.3 mm F+B
  carries ~8.5 A per layer at 20 K, not 17 A: widen or accept a higher rise before 17 A continuous.** The tank
  (20 A rms) is still unrouted: hand-route it as wide pours on F+B (>= 5 mm each) with stitching vias.
* **Input connector**: Degson DG135T-10.16-02P-14-00A(H), 2 pole, 10.16 mm, 57 A, LCSC C708738 (footprint + STEP
  from EasyEDA, `parts_review_lcsc/C708738`; not checked against the Degson drawing). XT90 module retained.
* **PA1005.100NL**: Pulse drawing (SPM2007_58): small pads 1.27 mm wide at 1.85 mm pitch, large 2.54 x 3.05 mm
  pads; the earlier 2.54 mm "pitch" was the big-pad width. Primary 8-7, secondary 1-3, dots on 8 and 1. 3D model:
  LCSC STEP (no official Pulse STEP found); leads align on the 1.85 mm pads. Not verifiable: row-to-row distance
  (7.1 mm taken from the STEP) and the 1.27 vs 1.52 mm pad height difference.
* **Layout/DRC**: default 201 unconnected, 6 clearance; c0g 194 unconnected, 4 clearance. Open: tank, many signals.

### JLCPCB values cross-check (routing-tools `rules.json`, 2026-12-10)
Same source as above (capability page, no 4L/6L or outer/inner split). Board DRC is already at or stricter than
every value (min clearance/track 0.2 vs 0.09, edge 0.3 vs 0.2, hole-to-hole 0.5 vs 0.45, via 0.4/0.2 vs 0.25/0.15).
Nothing changed. Only exception: PTH-to-track is 0.28 (recommended 0.35) vs our 0.25 hole clearance; setting it to
0.28 flags 18 NPTH-hole-to-GND-pour spots per board (0.2505 mm), so NPTH holes stay at 0.25 (JLCPCB NPTH figure unknown).
Still unknown (jlcpcb._missing): 4L/6L dielectric thicknesses and impedance, outer vs inner 1 oz trace/space,
filled-via surcharge and ordering-page warnings.
