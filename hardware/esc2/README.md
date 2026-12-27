# ESC2-IH: 2-phase, 150 V GaN re-creation of the B-G431B-ESC1 for induction heating

First-pass KiCad 7 project, generated from one Python netlist so the schematic and the PCB cannot drift apart.
All older requirements and the `hardware-v1` atopile design were treated as reference only.

```
hardware/esc2/
  build/design.py       <- the netlist: 127 parts, 70 nets (single source of truth)
  build/gen_sch.py      -> out/esc2*.kicad_sch   (root + 5 block sheets)
  build/gen_pcb.py      -> out/esc2.kicad_pcb    (placement, power pours, stitching vias)
  build/route.py        -> out/esc2_routed.kicad_pcb (Freerouting + refill)
  build/drc.py, drcsum.py, verify_netlist.py, render.sh
  lib/esc2.pretty       custom footprints (EPC2305, ACS37030 LZ, PA1005), lib/3d STEP files
  out/                  generated project (open out/esc2.kicad_pro)
```

## What the board is

| Block | Parts | Notes |
|---|---|---|
| Two half bridges = one full bridge | 4x EPC2305 (150 V GaN, 2.2 mohm) + 2x STDRIVEG600 | Same role as the three STDRIVE101 half bridges on the ESC1, minus one phase. Bus 36 to 84 V. |
| Magnetic current sense on every FET | 4x ACS37030LLZATR-040B3 (Hall + eddy, +/-40 A, 33 mV/A, DC to 5 MHz) | S1 = leg A high side (VBUS to drain), S2 = leg A low side (source to GND), S3/S4 = leg B. Each output has a 100 ohm / 1 nF filter into its own ADC pin. |
| In-phase coil current | PA1005.100NL 1:100 CT in series with the coil + OPA365 level shifter | 4.7 ohm burden, output = 1.65 V minus the secondary voltage (inverted), +/-1.33 V at 28 A pk. |
| Series resonant tank | 4x 0.47 uF / 630 V film (2 in parallel on each side of the coil) | Capacitors on **both** sides of the coil: SW_A -> CA1||CA2 -> CT -> J2 -> coil -> J2 -> CB1||CB2 -> SW_B. Total 0.47 uF, f0 about 31 kHz loaded. |
| Data-capture mode | RB1 / RB2: 0 ohm 2512 footprints (DNP) across S1 / S3 | Populate to bypass the high-side sensors and run the board without them. |
| MCU | STM32G431CBU6 (same as ESC1), SWD header, UART header, BOOT0 jumper, LED, button | TIM1 CH1/CH1N + CH2/CH2N drive the two legs; ADC1/ADC2 sample high-side and low-side sensors in pairs. |
| Aux power | LM5164 (100 V buck) 5.2 V -> TLV75533 3.3 V + ferrite-filtered 3.3 V analog | 5.2 V is the GaN gate rail (VGS max 6 V). |

Stack-up assumption: JLCPCB 4-layer 1 oz, L1 parts and power pours, L2 solid GND, L3 power pours and GND fill, L4 signals and GND. L1-L2 should be the thinnest prepreg (3313 / 0.1 mm) so the GaN loop closes under the trace.
Vias: 0.6/0.3 mm for power (stitching), 0.4/0.2 mm for signals. Design rules in `out/esc2.kicad_pro` (net classes Default 0.15 mm, Power 0.2 mm, HV 0.25 mm) and `out/esc2.kicad_dru`.

## ESC1 reuse

Same MCU (STM32G431CB), same TIM1 PWM pairs and ADC-based sensing approach, SWD + UART like the ESC1 debug, user LED / button, NTC, VBUS divider, BOOT0. Not carried over: ST-LINK, CAN transceiver, Hall/encoder connector, potentiometer, 3rd phase. The 3-phase STDRIVE101 + MOSFET stage is replaced by 2x STDRIVEG600 + 4x EPC2305.

## Assumptions I made (please correct)

1. **"2 phase"** = two half bridges forming one full bridge that drives the coil (not a 2-phase motor).
2. **High and low side magnetic sensing** = one ACS37030 in the drain path of each high-side FET and the source path of each low-side FET (4 sensors), in addition to the coil CT.
3. **"Shorting the high-side current sense"** = RB1/RB2 0 ohm 2512 links in parallel with S1/S3. The sensor stays in parallel with the link (0.68 mohm), so a bypassed sensor still sees a small share of the current. If you want the sensor fully out of the loop, tell me and I will add a cut-link.
4. Bus range 36 to 84 V (13s to 20s Li-ion), tank current up to the old 20 A rms limit.
5. Tank caps are through-hole film. They set the board size (126 x 86 mm). An SMD C0G array or an off-board cap bank would shrink it to about 80 x 55 mm.
6. STM32 pin map follows the datasheet alternate functions in KiCad's `STM32G431C_6-8-B_Ux` symbol (checked there, not against DS12589): PA8/PB13 = TIM1 CH1/CH1N, PA9/PA12 = TIM1 CH2/CH2N, PB12 = TIM1_BKIN (driver fault readback), PB10 = driver enable, ADC1: PA0 IS_HA, PA1 IS_HB, PA2 I_COIL; ADC2: PA4 IS_LA, PA5 IS_LB, PA6 NTC, PA7 VBUS.

## Known gaps and risks (not hidden)

- **STDRIVEG600** uses KiCad's stock SOIC-16; ST's recommended land is different (project notes say so). **ACS37030 LZ** footprint is the hand-transcribed one from `hardware-v1` and must be checked against Allegro's land pattern. **EPC2305** uses EPC's `D0606F_200V` footprint (the file the earlier work chose). **PA1005** uses the LCSC C428625 footprint. 3D STEP files for EPC2305 and PA1005 are in `lib/3d` but not linked to the footprints yet. No 3D models for the rest.
- **Loop inductance**: the high-side sensor sits between the decoupling caps and the drain, and the low-side sensor between source and GND (about 2 nH each inside the commutation loop). Driver PGND is tied to the FET-side source node (SRC_LA/LB) and SGND to GND; this needs a scope check of the gate waveforms.
- **Copper**: tank corridors are 8 to 9 mm wide on L1 plus L3 (1 oz). That is roughly 15 to 20 A rms at a 20 C rise by IPC-2221. The PA1005 is rated 20 A DC. For the 20 A rms limit use 2 oz outer copper or widen further.
- LM5164 values were derived from the old design notes, not re-simulated. The 5.2 V output and ripple injection network need a bench check.
- Test points for the sensors' VREF pins were dropped (pins left open).
- Tank films are generic MKP 0.47 uF / 630 V, pitch 27.5 mm: no MPN chosen yet.

## Rebuild

```
python3 build/gen_sch.py && python3 build/verify_netlist.py     # schematic + netlist check
/usr/bin/python3 build/gen_pcb.py                               # placement + pours (needs KiCad 7 pcbnew)
/usr/bin/python3 build/route.py --passes 60 --oit 20            # Freerouting 2.1 + refill
/usr/bin/python3 build/drc.py out/esc2_routed.kicad_pcb /tmp/drc.rpt
```

kicad-cli 7 has no `pcb drc`, so DRC runs through `pcbnew.WriteDRCReport`. Unconnected items are counted as ratsnest lines (see results below).

## First-pass results (honest status)

| Check | Result |
|---|---|
| Schematic vs PCB netlist (`verify_netlist.py`) | 70 nets, 0 mismatches |
| Routed board (`out/esc2_routed.kicad_pcb`) | **8 connections open**, 0 clearance errors, 3 dangling stubs/vias, 3 courtyard overlaps, 2 silk-to-edge nits |
| Power pours (VBUS, VD_Hx, SW_x, SRC_Lx, X_A, TANK_x, F.Cu and inner) | all joined, no pour-to-pour opens in DRC |
| Board | 126 x 86 mm, 4 layers, 1 oz |

Open connections (all around the STM32 U5 or its headers):
- BOOT0: U5 pin 46 to R_BT0 and J5
- U5 exposed pad (pin 49) GND via
- IS_HA (pin 8) and IS_HB (pin 9) from the Hall-sensor filters
- SWDIO (pin 36) to J3
- UART_RX (pin 45) and UART_TX (pin 44) to J4

What blocks them: long B.Cu, L2 and L3 tracks of other nets (HIN_A, LIN_A, I_COIL, BTN) run straight under the MCU, so no escape via fits next to those pins (`build/dogbone.py` tried 35 spots per pin and found none). Closing them needs those tracks moved first, which is hand work in KiCad.

History: first-pass commit `339f6ce` (22 open, 1 clearance error), `fb16450` (14 open).
Hand-fix tools: `build/fix.py` (transactional fixes, kept only if DRC does not get worse), `build/cutters.py` (lists tracks cutting pours), `build/snap.py`, `build/dogbone.py`.

Footprint checks: ACS37030 LZ pads match the datasheet drawing (1.27 mm pitch, 2.54 mm IP pad spacing, 6.0 mm lead span). STDRIVEG600 uses the stock SOIC-16 land and PA1005 the LCSC footprint, which the parts branch compared with ST and Pulse drawings.

Size: set by the four 0.47 uF/630 V film caps (about 1,600 mm2) and the 6 mm Hall current corridors. A re-place toward about 110x75 mm is possible but not attempted.

Images and schematic PDFs are in `out/img/`.
