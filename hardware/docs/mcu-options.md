# MCU options: GaN full-bridge series-LC induction heater

Date: 2026-12-09. Researched on the web. Status: recommendation for v1.

Scope: one GaN H-bridge at about 33 kHz (30–60 kHz in sweeps), with phase-shift, frequency and dead-time control. The board streams on-board waveforms to a PC (equivalent-time sampling). **USB is not needed.** All flashing, debug and telemetry go over SWD (ST-LINK or J-Link) plus SWO, RTT or UART.

Legend:
- **[V]**: verified this session from a primary source (ST pin database, ST/TI product page, distributor page). The date is the page snapshot.
- **[U]**: unverified, or from memory. Check before committing.

Stock figures change daily. Re-check all of them at order time.

---

## 0. TL;DR

| | Choice | Why |
|---|---|---|
| **v1** | **STM32G474RE, used through a NUCLEO-G474RE** that plugs into an "MCU module" slot | HRTIM. 5 ADCs that can sample at the same time (one per fast signal). 7 comparators routed inside the chip to HRTIM fault and event inputs. The most mature open toolchain (GCC, CMake, CMSIS/LL, probe-rs, OpenOCD, Rust/embassy, Zephyr). The pin map below is checked against ST's own pin database. |
| **v1 bare chip** | STM32G474RET6 → G484RET6 → G473RET6 (all LQFP64, same G4x4 pinout) [pinout sameness: U] | The bare G474 is out of stock at DigiKey and LCSC. G484 has the same die plus AES. G473 has no HRTIM, but TIM8 CH1–CH4 sit on the **same pins PC6–PC9** (verified in the pin database), so the module wiring does not change. |
| **Fallback / v2** | **STM32G564RE (NUCLEO-G564RE)**: HRTIM 111 ps, 3× 5 MSPS ADC, 8 comparators | Same Nucleo-64 morpho form factor, so the same carrier slot. **Caveats:** the silicon is weeks old. Erratum ES0656 2.10.2, "HRTIM deadtime insertion mode not functional", has no workaround. The new HAL2/CubeMX2 stack has thin open tooling. LQFP64 HRTIM, ADC and COMP pin mapping could not be verified. |
| **Non-ST escape hatch** | TI F280039C on LAUNCHXL-F280039C (in stock at DigiKey UK) | Best-in-class PWM and comparators. The C28x toolchain is closed (no GCC, no probe-rs), and the LaunchPad form factor is different. Use it only if ST parts are unobtainable. |

---

## 1. Comparison table

| Part | DIY package | PWM | ADC | Comparators | Toolchain / Claude-friendliness | Availability / price (snapshot) | Plug-in dev board |
|---|---|---|---|---|---|---|---|
| **STM32G474RE** | LQFP64 (also LQFP48/100) | HRTIM: 6 timers × 2 = 12 outputs, 184 ps, 10 ADC triggers, 6 fault inputs, 10 external events [V pins; ps figure from the ST product overview] | 5× 12-bit, 4 MSPS. On LQFP64 ADC5 reaches only PA8/PA9 and ADC4 only PB12/14/15 [V] | 7 COMP + 7 DAC (3 buffered external) [V pins] | Excellent: arm-none-eabi-gcc, CMake, CMSIS + LL/HAL (CubeMX optional), probe-rs, OpenOCD `stm32g4x`, Rust `stm32g4` PAC/embassy, Zephyr, libopencm3 | **Bare:** DigiKey 0 stock, 52-week lead [V, snapshot 27 Oct 2026]. LCSC C521608 0 stock, $12.65 @1 [V]. **The bare chip is effectively unavailable.** | **NUCLEO-G474RE:** DigiKey $20.13, 0 stock, "99 weeks", max 20/order [V, page undated]. ST eStore $19.90, stock not shown [V]. `design-review.md` recorded 1,795 in stock; **these conflict, so re-check.** Also TME, Farnell, RS, Mouser, AliExpress [U]. |
| STM32G484RE | LQFP64 | Same as G474 (adds AES) [U] | Same | Same | Same | Not checked [U] | None. Use the G474 Nucleo. |
| STM32G473RE | LQFP64 | **No HRTIM.** TIM1/TIM8/TIM20 at 170 MHz (5.9 ns). At 33 kHz that is about 5,100 counts per period, 6.6 Hz steps, finer with dithering. Fine for this job. | 5× ADC, as G474 | 7 COMP | Same | Not checked. An ST community thread (Nov 2026) suggests the G473 as the G474 substitute [V]. | None |
| STM32G431RB | LQFP64 | No HRTIM (TIM1/TIM8) | **2× ADC** only, so it cannot sample 5 channels at once | 4 COMP | Same | DigiKey 52-week lead, stock not visible [V] | NUCLEO-G431RB [U] |
| **STM32G564RE** | LQFP64 (RET6/RET3), TQFP64-EP (REZ3) [V order codes] | HRTIM on G5x4 only. 6 counters, 12 outputs, 111 ps (family figure) [V]. "Output availability depends on variant" [V, CNX]. **LQFP64 output count unverified.** **Errata ES0656 Rev 1 (Oct 2026):** dead-time insertion not functional (N/N), negative dead time not supported in push-pull, short/missing pulses for close set/reset events [V]. | 3× 12-bit, 5 MSPS, up to 39 channels (family) [V]. LQFP64 count [U]. | 8 COMP, 20 ns, plus 3 op-amps and 8 DAC [V] | Weaker for now: STM32CubeG5 **HAL2** and **CubeMX2** (new APIs) [V]. Zephyr has a `nucleo_g564re` board, flashed with CubeProgrammer or ST-LINK GDB server [V]. probe-rs and OpenOCD target support **unverified**. Not yet in ST's `STM32_open_pin_data` repo (filename probes returned 404) [V]. | ST: "Active, in volume production". **No distributor stock reported** [V, 7–8 Dec 2026]. ~$1.03 @10k (family headline price, probably the smallest variant) [V, CNX]. | **NUCLEO-G564RE:** $47.59 at the ST eStore (2+ units) [V, CNX]. Stock [U]. STLINK-V3EC on board, morpho and Arduino headers [V]. |
| TI AM13E232N9 / AM13E23019 | 64/80/100 LQFP, 128 TQFP, also BGA/WCSP | 232N9: 12 ePWM with **75 ps HRPWM** [V]. **23019: HRPWM not listed** [V]. MCPWM. | 3× 12-bit, 7.81 MSPS [V] | 4 CMPSS (8 comparators) [V] | CCS / TI Arm Clang, Keil Studio, SysConfig. AM13E2X-ZEPHYR-SDK 1.00 (Oct 2026). OpenOCD + XDS110 must be built from upstream [V]. | **Preview / Advance Information** (data sheet Nov 2026) [V] | LP-AM13E230 carries the **23019 (no HRPWM)**. "Prototype, limited quantities", shown as not available on ti.com [V]. **Not for v1.** |
| TI F280039C (C2000) | LQFP64/80/100 [U] | HRPWM ~150 ps [U]. CLB [V]. | 3× 12-bit ~3.45 MSPS [U] | CMPSS with DACs [U] | C28x needs TI cl2000 (free, closed) and CCS/C2000Ware. **No GCC, no probe-rs.** XDS110 on board [V]. Usable, but less Claude-friendly. | Bare chip not checked | **LAUNCHXL-F280039C:** DigiKey UK 45 in stock, £62.03 [V]. LaunchPad headers, not morpho. |
| TI F280049C | LQFP64/100 [U] | HRPWM [U] | 3× ADC [U] | 7 CMPSS [U] | As F28003x | Not checked | LAUNCHXL-F280049C [U] |
| TI MSPM0G3507 | LQFP64 | No HRPWM. 80 MHz timers (12.5 ns) [U]. | 2× 12-bit 4 MSPS [U] | 3 COMP [U] | GCC/TI Clang, SysConfig; probe-rs [U] | Not checked | LP-MSPM0G3507 [U]. Budget option; too few ADCs for 5 simultaneous channels. |
| Infineon XMC4400 | LQFP64/100 | HRPWM ~150 ps with CSG comparators [U] | VADC, 4 groups (speed [U], about 1–2 MSPS class) | 3–4 CSG comparators [U] | DAVE/XMCLib (GCC-based), J-Link on kits; open support patchy [U] | DigiKey offers XMC4400F64K512BAXQMA1 at $12.76 as a G474 substitute [V price; stock U] | XMC4400 kits [U] |
| Infineon XMC1400 | | No HRPWM [U] | | | | | Not suitable |
| Renesas RA6T2 | LQFP48/64/100, QFN48/64 [V] | 32-bit GPT, 10 channels [V]. HRPWM resolution not stated in the flyer [U]. | 2× **16-bit** SAR (21 + 17 channels), 3 S/H each [V] | 4 high-speed comparators [V] | FSP + GCC (e² studio); J-Link | Not checked | MCK-RA6T2 (RTK0EMA270S00020BJ) [V] |
| Microchip dsPIC33CK256MP506 | 64-pin TQFP/QFN | 8 PWM generators, 250 ps [U] | 3× 12-bit 3.5 MSPS [U] | 3 COMP with DAC [U] | XC-DSC (GCC-derived, free tier with licensed optimisation), MPLAB X, PICkit/Snap. No probe-rs/OpenOCD; 16-bit core; less common in open code. | Not checked | Curiosity/PIM boards [U] |
| dsPIC33A (33AK) | 64-pin | HRPWM [U] | 40 MSPS ADC claimed [U] | [U] | As above | Not checked | [U] |
| RP2350 | QFN60/80 | PIO only, no HR timer | 1× ~500 kSPS, 4/8 channels | None | Excellent | Good | Pico 2. **No:** too few, too slow ADCs, no comparators. |
| Small FPGA (iCE40/ECP5) | QFN/BGA | Arbitrary | Needs external ADCs | External | yosys/nextpnr fully open | Good | **Overkill:** external ADCs and comparators kill the cost and pin advantage. |

**Note on HRTIM vs. a plain timer at 33 kHz:** HRTIM is valuable for edge capture (ZVS margin, lag), for fine dead time and for ETS trigger stepping. For bare frequency control, a 170 MHz advanced timer (5.9 ns) is already adequate. This is why the G473 (TIM8) is an acceptable chip-level fallback.

---

## 2. Pin budget

### 2.1 STM32G474RE LQFP64: checked against ST `STM32_open_pin_data` (`STM32G474R(B-C-E)Tx.xml`)

Design choices:
- The bridge runs on **HRTIM Timer E/F (PC6–PC9)**, not A/B. This frees **PA8/PA9**, which are the only ADC5 inputs on LQFP64, so i_tank gets its own ADC.
- The ADC allocation matches `design-review.md` §5.3: ADC1 i_legA, ADC2 v_swA, ADC3 i_legB, ADC4 v_swB, ADC5 i_tank.
- Every signal below has its pin function confirmed in the ST pin database [V].
- Internal COMPx→HRTIM FLT/EEV routing is per RM0440 [U]. Check the exact source mapping.

| Signal | Pin (LQFP64 #) | Function used | Also available | Nucleo-64 note |
|---|---|---|---|---|
| Leg A high (HS gate) | PC8 (40) | HRTIM1_CHE1 | TIM8_CH3, COMP7_OUT | CN10-2 [V] |
| Leg A low | PC9 (41) | HRTIM1_CHE2 | TIM8_CH4 | CN10-1 [V] |
| Leg B high | PC6 (38) | HRTIM1_CHF1 | TIM8_CH1, COMP6_OUT | CN10-4 [V] |
| Leg B low | PC7 (39) | HRTIM1_CHF2 | TIM8_CH2, FLT5 | CN10-19, also Arduino D9 [V] |
| i_legA (Hall A) | PA1 (13) | **ADC1_IN2** (fast) + **COMP1_INP** (leg OCP) | ADC2_IN2 | Arduino A1 |
| v_swA | PA7 (21) | **ADC2_IN4** (fast) + **COMP2_INP** (node mid-rail → HRTIM capture) | | Arduino D11 |
| i_legB (Hall B) | PB13 (35) | **ADC3_IN5** (fast) + **COMP5_INP** (leg OCP) | | CN10-30 [V] |
| v_swB | PB14 (36) | **ADC4_IN4** + **COMP7_INP** (node mid-rail capture) | ADC1_IN5 | CN10-28 [V] |
| i_tank (CT) | PA8 (42) | **ADC5_IN1** | | CN10-23 [V], Arduino D7 |
| i_tank, same net | PB0 (24) | **COMP4_INP** (zero cross → HRTIM capture/EEV) | ADC1_IN15/ADC3_IN12 | Arduino A3 |
| v_cap | PC1 (9) | ADC1/2_IN7 + **COMP3_INP** (V_C OVP) | | Arduino A4 |
| i_in (INA241) | PB11 (33) | ADC1/2_IN14 + **COMP6_INP** (bus OCP) | HRTIM1_FLT4 | CN10-18 [V] |
| v_coil | PA6 (20) | ADC2_IN3 | | Arduino D12 |
| v_bus | PA0 (12) | ADC1/2_IN1 (OVP/UVP via **ADC analog watchdog**) | COMP3_INP alt | Arduino A0 |
| NTC 1–4 | PC0, PC2, PC3, PA4 (8, 10, 11, 18) | ADC1/2_IN6, IN8, IN9; ADC2_IN17 | | morpho |
| NTC 5–6 | PB12, PB15 (34, 37) | ADC1_IN11/ADC4_IN3; ADC2_IN15/ADC4_IN5 | | CN10-16, CN10-26 [V] |
| Spare analog | PB1, PB2, PA9 | ADC1_IN12/ADC3_IN1; ADC2_IN12; ADC5_IN2 | | |
| COMP → external latch (OR gate) | PA11 = COMP1_OUT (legA OC), PA9 = COMP5_OUT (legB OC), PB7 = COMP3_OUT (V_C OV), PA10 = COMP6_OUT (bus OC) | AF outputs [V] | | PA9/PA10 = D8/D2. If PA9 is used here it is no longer a spare ADC5 input. |
| External fault in → HRTIM | PA12 (46) | HRTIM1_FLT1 (latch Q or driver fault) | | CN10-12 [V] |
| Spare HRTIM faults | PA15 FLT2, PB10 FLT3, PC10 FLT6 | | | PA15 = JTDI, free under SWD |
| Fan 1 PWM | PB4 (57) | TIM3_CH1 (25 kHz) | | CN10-27 [V] |
| Fan 2 PWM | PB5 (58) | TIM3_CH2 | | |
| Fan tach | PB6 (59) | TIM4_CH1 input capture | | CN10-17 [V] |
| Debug/telemetry UART | PA2/PA3 (14/17) | LPUART1 TX/RX | | **Hard-wired to the ST-LINK VCP; not on headers** [V] |
| Aux UART | PC4/PC5 (22/23) | USART1_TX/RX | | |
| Driver arm/EN toggle, latch reset, latch status, relay | PC11, PC12, PD2, PB9 | GPIO | | morpho |
| LED / button | PA5 / PC13 | GPIO | | Nucleo LD2 / B1 (solder bridges) [V] |
| SWD / SWO | PA13, PA14, PB3 (SWO), NRST | | | ST-LINK on Nucleo; SWO via SB15 [V] |
| **Avoid** | PB8 (= BOOT0), PC14/PC15 (LSE), PF0/PF1 (Nucleo HSE crystal [U, check UM2505]) | | | |

Totals:
- 4 HRTIM outputs.
- 15 analog signals on 16 pins, plus 3 spare.
- **7 of 7 comparators** used: 2 leg OCP, 2 node-edge capture, i_tank ZCD, V_C OVP, bus OCP. Bus OVP/UVP uses the ADC watchdog. Tank OCP relies on the leg Hall OCP, since it is the same series current, plus an ADC5 watchdog.
- 4 COMP outputs go to the external latch.
- 4 spare FLT inputs, fan PWM ×2 + tach, 2 UARTs, 4+ GPIO, SWD/SWO.

**The budget fits, with about 6 pins spare.**

What is still unverified on the G474:
- the exact COMPx→HRTIM_FLTy/EEVz internal source mapping (RM0440 HRTIM chapter);
- the fast vs. slow channel classification and per-channel max rate for IN6+;
- whether the Nucleo's HSE uses PF0/PF1 (UM2505);
- the morpho positions for pins not listed in the [V] Nucleo source.

### 2.2 STM32G564RE LQFP64: could not be verified

The ST datasheet text I could reach stops before the pin tables. The part is not yet in `STM32_open_pin_data`. Only the following is confirmed:
- 12 HRTIM outputs, 8 fault inputs and 16 external events at family level;
- 8 COMP, 3 ADC, 3 op-amps;
- LQFP64 exists (RET6/RET3), plus TQFP64-EP (REZ3);
- NUCLEO-G564RE: LPUART1 VCP on **PA2/PA3**, LED on PG3, button PC13, STLINK-V3EC (Zephyr board doc).

Checklist before using it. Get the answers from the DS pin table, or from CubeMX2 once it has the G5 database.

| Need | Requirement | Status |
|---|---|---|
| 4 HRTIM outputs, 2 timer units with CHx1/CHx2 pairs, on LQFP64 | ≥ 4 pins | [U]: "output availability depends on variant" |
| 5 fast signals, 1 per ADC (only 3 ADCs) | Only 3 truly simultaneous channels. Two signals must be interleaved, or use ETS on 3 + 2 passes. | **Architectural downgrade vs. G474's 5 ADCs** (partly offset by 5 MSPS and op-amps) |
| ≥ 7 COMP+ inputs on distinct pins | 8 exist at family level | [U] per package |
| Dead time | Must be built from explicit set/reset events per output (4 compare events, 2 per leg) because of erratum 2.10.2 | Workable but error-prone. Hardware interlock in STDRIVEG600 still protects. |
| HRTIM pins compatible with the G474 PC6–PC9 / PA8 map | Unknown | [U] |

---

## 3. Recommendation and the swappable MCU module

### 3.1 v1 and fallback

1. **v1: NUCLEO-G474RE in a morpho adapter module.** It needs no fine-pitch soldering, has ST-LINK V3 built in (SWD, SWO, VCP), and is the cheapest path. Buy 2–3 Nucleos as soon as any distributor shows stock: ST eStore, Mouser, TME, Farnell, RS, LCSC/AliExpress.
2. **v1 bare-chip module:** STM32G474RET6, or G484RET6 or G473RET6 (with TIM8 on PC6–PC9; firmware path [U], not prototyped). Alternatively, transplant the MCU from a Nucleo by hot air, as proposed in `design-review.md`.
3. **Fallback/v2: NUCLEO-G564RE** in the same morpho slot, on a G5-specific adapter. Adopt it only after:
   - the LQFP64 pin map is verified;
   - a manual dead-time scheme is proven on the bench;
   - probe-rs or OpenOCD can flash it, or you accept STM32CubeProgrammer.
4. **Last resort:** LAUNCHXL-F280039C on a LaunchPad adapter. The firmware port is large (C28x, closed compiler).

### 3.2 Module concept (atopile)

The power board never sees pin names, only signal names. All pin-to-function mapping lives on the module.

**Connector set "MCU-IF"** (male on the module, female on the power board, 2.54 mm, keyed or shrouded):

| Connector | Size | Contents |
|---|---|---|
| **J_ANA** | 2×16 | Row A: 15 analog signals + `VREF_OUT`. Row B: all AGND (each signal sits next to a ground). Signals: i_legA, i_legB, i_tank, v_swA, v_swB, v_cap, v_coil, v_bus, i_in, NTC1–6. `VREF_OUT` (the module's VDDA/VREF+, 3.3 V) lets the power board derive its 1.65 V mid-bias **from the ADC reference**. |
| **J_DIG** | 2×16 | `PWM_AH/AL/BH/BL`; `FLT_IN` (latch → HRTIM FLT); `OC_LEGA, OC_LEGB, OV_CAP, OC_IN` (COMP outputs → latch); `DRV_ARM`, `LATCH_RST`, `LATCH_STAT`, `RELAY`; `FAN1_PWM, FAN2_PWM, TACH1, TACH2`; `AUX_TX/RX`; `SWDIO, SWCLK, SWO, NRST` (used only by the bare-chip module; left unconnected on the Nucleo module); `+5V` ×2, `+3V3` ×1 (module output, low current), DGND ×5. |

**Module variants:**
- **M1 `mcu_nucleo64_g474`:** a passive adapter. Two 2×19 female morpho sockets on top, at Nucleo-64 CN7/CN10 positions (take them from ST's KiCad/Altium Nucleo template; [U] coordinates). MCU-IF male headers underneath.
  - 0 Ω options on the dual-use nets: i_tank → PA8 + PB0; COMP_OUT nets.
  - 5 V feeds the Nucleo E5V/5V pin; set the Nucleo jumper JP5/power-select accordingly [U].
  - Nucleo-specific pins are left unused: PA2/PA3 (VCP), PA5 (LED), PB8.
- **M2 `mcu_g474_bare`:** LQFP64 STM32G474/G484/G473, plus:
  - 8 MHz or 24 MHz HSE;
  - 10-pin 1.27 mm Cortex-Debug (SWD + SWO + NRST), and optionally a TC2030 footprint;
  - a 4-pin UART header for an external USB-UART, or an STLINK-V3MINIE with VCP;
  - VDDA ferrite + 1 µF/100 nF, and VREF+ decoupling;
  - BOOT0 pull-down.
- **M3 `mcu_nucleo64_g564`:** same mechanics as M1, with G5 pin routing (after §2.2 is verified). Optionally **M4 `mcu_launchxl_f28003x`**.

**Analog hygiene across the connector:**
- Put the op-amp buffers (OPA2365 etc.) and the 5–10 MHz anti-alias RC on the **power board**.
- Put the ADC "kick-back" RC (for example 22–47 Ω plus 220 pF–1 nF; size it for the sample time) on the **module**, close to the pins.
- Use a solid AGND row, and keep analog and PWM on different connectors.
- The PWM lines run straight to the STDRIVEG600 inputs. Add a 100 Ω series resistor at the module.
- **Gate-driver inputs need pull-downs on the power board**, so that pulling a module out is safe.

**atopile structure (syntax sketch; check it against your atopile version):**

```ato
# mcu_if.ato
interface McuIfAnalog:
    signal i_leg_a; signal i_leg_b; signal i_tank
    signal v_sw_a; signal v_sw_b; signal v_cap; signal v_coil; signal v_bus; signal i_in
    signal ntc1; signal ntc2; signal ntc3; signal ntc4; signal ntc5; signal ntc6
    signal vref; signal agnd

interface McuIfDigital:
    signal pwm_ah; signal pwm_al; signal pwm_bh; signal pwm_bl
    signal flt_in; signal oc_leg_a; signal oc_leg_b; signal ov_cap; signal oc_in
    signal drv_arm; signal latch_rst; signal latch_stat; signal relay
    signal fan1_pwm; signal fan2_pwm; signal tach1; signal tach2
    signal aux_tx; signal aux_rx
    signal swdio; signal swclk; signal swo; signal nrst
    power_5v = new Power; power_3v3 = new Power

module McuModule:            # abstract slot: J_ANA + J_DIG footprints and the two interfaces
    ana = new McuIfAnalog
    dig = new McuIfDigital

module McuNucleoG474 from McuModule:   # M1: morpho sockets, nets mapped per §2.1
module McuBareG474 from McuModule:     # M2: LQFP64 + HSE + SWD header, same nets
```

- The **power board** instantiates `McuModule`'s connector footprints only. Each module is its own small atopile project/PCB that imports `mcu_if.ato`.
- One `pinmap_g474.ato` (pin → net) is shared by M1 and M2, so they cannot drift.
- Keep §2.1 as the source of truth, and regenerate it if the G5 is adopted.

---

## 4. Waveform streaming without USB

**ETS on the G474:**
- One HRTIM ADC trigger fires all 5 ADCs at once. Its compare offset advances by Δt each switching period (or each burst).
- With burst mode (for example 16 conversions at 4 MSPS per trigger) and K interleaved offsets, a 30 µs period at a 10 ns grid (3,000 points) builds in about 190 periods ≈ 6 ms.
- Δt granularity of HRTIM ADC triggers [U]:
  - it may be the HRTIM clock (5.88 ns) rather than the 184 ps high-res step;
  - either way it is finer than the ADC aperture (about 15–40 ns).
- Clock the ADCs **synchronously from HCLK** (CKMODE = HCLK/2 or /4). An asynchronous ADC clock adds up to 1 ADC-clock (≈ 17–24 ns) of trigger jitter [U, RM0440 ADC chapter].

**Record size:**

| Record | Size |
|---|---|
| 5 ch × 3,000 pt × 2 B | 30 kB |
| 8 ch × 512 pt × 2 B (design-review format) | 8 kB |

**Transport options:**

| Path | How | Expected throughput | Pros / cons |
|---|---|---|---|
| **UART → ST-LINK VCP** (LPUART1 PA2/PA3, DMA, COBS frames + CRC16) | The PC sees a COM port. The browser Waveform Explorer can use **Web Serial** directly, with no extra host software. | STLINK-V3 VCP is specified to **15 Mbps** (ST community, V3J10M3) [V]. Start at **2 Mbaud ≈ 200 kB/s** (≈ 24 × 8 kB records/s, or 6 × 30 kB records/s). Try 4–8 Mbaud once the BRR error and host are checked. **Not guaranteed lossless** (ST), so use sequence numbers. The VCP firmware version on the Nucleo (V3E/V3EC) affects the ceiling [U]. The LPUART can reach fCK/3 [U]; the VCP is the bottleneck. | **Recommended primary path.** Works with any probe that has a VCP, and with a cheap USB-UART on the bare module. |
| **RTT** (SEGGER RTT ring buffer in RAM, read by the probe over SWD) | probe-rs (`probe-rs attach`/`run` with RTT, defmt) or OpenOCD `rtt server` → TCP → a small bridge to the browser (WebSocket) | J-Link: "up to ~3.5 MB/s" in background mode [V, SEGGER]. ST-LINK via probe-rs/OpenOCD is memory polling, roughly 0.1–0.5 MB/s [U, measure it]. | Zero pins, non-halting, ideal for logs, `defmt` and commands. Needs the debug probe attached, and a host bridge for the browser. **Secondary path.** |
| **SWO** (ITM stimulus port, NRZ) | PB3 SWO → ST-LINK (SB15) or J-Link; OpenOCD `tpiu`/`swo`, CubeProgrammer SWV | ST-LINK V3 SWO reported working at 16 MHz [U] → ≈ 1.2–1.5 MB/s after ITM framing [U]. Lossy on overflow; open-host tooling is fiddly. | Good for event timestamps (DWT, PC sampling). **Not recommended** for bulk waveforms. |

**Plan:**
- Bring up `defmt`/RTT logging over probe-rs first.
- Waveform records go over the VCP UART with DMA, in a framed protocol: header {seq, f, phase shift, dead time, Vbus, Δt, N, channel mask} + int16 payload + CRC.
- The Waveform Explorer page reads Web Serial.
- The same protocol later works over RTT through a WebSocket bridge if you need more speed with a J-Link.

---

## 5. Open items / to verify

1. Live stock for NUCLEO-G474RE, STM32G474/G484/G473RET6 and NUCLEO-G564RE: DigiKey, Mouser, LCSC, TME, ST eStore, AliExpress. The DigiKey snapshots conflict with `design-review.md`.
2. RM0440: the COMP→HRTIM FLT/EEV source map; HRTIM ADC-trigger timing granularity; ADC fast/slow channel rates.
3. UM2505 (NUCLEO-G474RE): HSE on PF0/PF1, solder-bridge defaults, morpho coordinates, STLINK version (V3E?).
4. STM32G564 datasheet pin tables (LQFP64):
   - HRTIM CHx availability;
   - ADC/COMP pin map;
   - probe-rs/OpenOCD support;
   - whether erratum 2.10.2 affects the planned (non-push-pull) complementary mode.
5. If the G473 fallback is used, prototype the TIM8 4-channel phase-shift and dead-time scheme.

## Sources

- ST STM32G474 LQFP64 pin database: https://raw.githubusercontent.com/STMicroelectronics/STM32_open_pin_data/master/mcu/STM32G474R(B-C-E)Tx.xml
- DigiKey STM32G474RET6: https://www.digikey.com/en/products/detail/stmicroelectronics/STM32G474RET6/10326780
- LCSC C521608: https://www.lcsc.com/product-image/C521608.html
- DigiKey NUCLEO-G474RE: https://www.digikey.com/en/products/detail/stmicroelectronics/NUCLEO-G474RE/10231585
- ST eStore NUCLEO-G474RE: https://estore.st.com/en/nucleo-g474re-cpn.html
- NUCLEO-G474RE pinout: https://deepbluembedded.com/nucleo-g474re-pinout-datasheet-schematic/
- ST community, G474 availability (Nov 2026): https://community.st.com/stm32-mcus-products-25/stm32g474vet6-availability-169285
- STM32G564RE product page: https://www.st.com/en/microcontrollers-microprocessors/stm32g564re.html
- STM32G564 datasheet: https://www.st.com/resource/en/datasheet/stm32g564ce.pdf
- STM32G5 errata ES0656: https://www.st.com/resource/en/errata_sheet/es0656-stm32g564xx-stm32g554xx-stm32g563xx-and-stm32g553xx-device-errata-stmicroelectronics.pdf
- CNX on STM32G5: https://www.cnx-software.com/2026/11/10/280-mhz-stmicro-stm32g5-cortex-m33-mixed-signal-mcu-targets-digital-power-and-motor-control-applications/
- NUCLEO-G564RE: https://www.st.com/en/evaluation-tools/nucleo-g564re.html
- Zephyr nucleo_g564re board: https://docs.zephyrproject.org/latest/boards/st/nucleo_g564re/doc/index.html
- TI AM13E232N9 data sheet: https://www.ti.com/lit/gpn/AM13E232N9
- TI AM13E23019: https://www.ti.com/product/am13e23019
- LP-AM13E230: https://www.ti.com/tool/LP-AM13E230
- AM13E2X SDK: https://www.ti.com/tool/AM13E2X-SDK
- Zephyr lp_am13e230 board: https://docs.zephyrproject.org/latest/boards/ti/lp_am13e230/doc/index.html
- LAUNCHXL-F280039C (TI): https://www.ti.com/tool/LAUNCHXL-F280039C
- LAUNCHXL-F280039C (DigiKey UK): https://www.digikey.co.uk/en/products/detail/texas-instruments/LAUNCHXL-F280039C/16592526
- Renesas RA6T2 flyer: https://renesas.com/en/document/fly/ra6t2-group-flyer
- STLINK-V3 VCP speed (ST community): https://community.st.com/t5/stm32-mcus-boards-and-hardware/stlink-v3-fw-v3j10m3-max-vcp-speed-reduced-to-15mbps/td-p/132826
- SEGGER RTT: https://kb.segger.com/RTT
