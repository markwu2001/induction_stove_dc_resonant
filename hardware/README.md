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
    connectors.ato          PowerInput (XT90PW-M + M5 bolts + ATO fuse), MountingHoles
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
| `PowerInput` (connectors) | `bat_fused`, `gnd` | XT90PW-M + M5 bolt pair in parallel, ATO fuse holder | |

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

1. **Verify STDRIVEG600 pinout** (all 16 pin numbers are placeholders), SD polarity, VCC
   range/UVLO at 5.2 V, and whether its internal bootstrap diode makes the external one
   redundant. If it does not fit, implement `GateDriverLMG1210` / `GateDriverSTDRIVEG211`.
2. **Replace placeholder footprints**: EPC2305 (use EPC land pattern / EPC90142 layout),
   ACS37030 LZ package (also confirm pin numbers), PA1005.100NL CT (also confirm pins),
   film-cap multi-pitch pattern body size.
3. LM5164: RON (f_sw), BST cap, EN/UVLO divider, COT ripple-injection network; inductor
   value (100 uH placeholder). Move to LM5169 (120 V) when stocked.
4. TPS62933: RT, SS, inductor (10 uH placeholder) per datasheet.
5. Crystal load caps (12 pF placeholder) for the chosen 24 MHz crystal.
6. Confirm OPA2365 and INA241 (KiCad INA241A2xDDF symbol) pin maps against TI datasheets.
7. Confirm XT90PW-M + / - pad assignment.
8. Pick MPNs for all generic parts (table below) and for the 220 uF / 100 V bulk caps.
9. Placement + routing in KiCad: power loop per section 11 of the review (EPC90142 copy),
   Kelvin routing of the shunt, >= 4 mm creepage + slots around the tank, heatsink holes.
   Consider atopile layout reuse for the two legs.
10. Optional: KEMET KC-LINK (2x CKC33C224KCGACAUTO) cap-bank variant and REDCUBE input
    terminals (review options) are not drawn.
11. Firmware-relevant: COMP->HRTIM FLT/EEV internal mapping (RM0440) still unverified.

## Parts without a verified MPN and/or footprint

Full list with notes: `parts/PARTS.md`. Summary:

| Part | MPN status | Footprint status |
|---|---|---|
| EPC2305 | from review | **placeholder** (generated) |
| STDRIVEG600 | from review | SOIC-16 OK, **pin numbers placeholder** |
| ACS37030LLZATR-040B3 (LCSC C22406095) | from review | **placeholder**, pins unverified |
| PA1005.100NL CT | from review | **placeholder**, pins unverified |
| MKPH 0.22 uF / 1200 V film | generic (review: unbranded) | generated multi-pitch 22.5/27.5 mm, body size TBD |
| Bulk 220 uF / 100 V electrolytic | **TBD** (review) | CP_Radial_D12.5mm_P5.00mm, confirm can size |
| 74LVC1G74 / 1G32 / 1G08 | class only, suffix TBD | VSSOP-8 / SOT-23-5 (KiCad) |
| 24 MHz crystal, Schottkys (200 V, 40 V), 5.6 V zener, fan N-MOSFET, LEDs, NTCs | generic | KiCad standard |
| Inductors (12 V / 5.2 V bucks) | generic, values TBD | Bourns SRN8040 / SRN6045 footprints |
| 2 mOhm 3 W shunt | generic | 2512 (consider 4-terminal) |
| All R/C passives | generic (value + tolerance + voltage set in .ato) | KiCad standard |
| ATO fuse holder, headers, fan headers, M3/M5 holes | generic | KiCad standard |
| JST PH 2-pin | B2B-PH-K-S (from KiCad footprint name, not from the review) | KiCad standard |

Parts with MPN from the review and KiCad footprints: GRM32DC72A475KE01L,
C3225C0G2J223J230AA, INA241A2IDDFR, OPA2365AIDR, LM5164DDAT, TPS62933DRLR,
TLV75533PDBVR, STM32G474VBT6, XT90PW-M.
