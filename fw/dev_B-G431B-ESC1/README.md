# B-G431B-ESC1 resonant-tank test firmware

Firmware for the ST **B-G431B-ESC1** (STM32G431CB, three L6387 + STL180N6F7 half-bridges, 3 mΩ
low-side shunts) that drives an induction-heating resonant tank for bench characterization:

* **Open loop, changed live over USB:** switching frequency, per-leg phase (half bridge, full
  bridge, phase-shifted full bridge), per-leg duty, and separate deadtimes before the high-side
  and before the low-side turn-on.
* **Feedback:** VBUS, three leg currents, three switch-node voltages, NTC and MCU temperature.
  An equivalent-time sampler (~6 ns resolution) reconstructs the current waveform and fits the
  fundamental. That gives amplitude, impedance angle (lag), and the current at each switching
  edge (ZVS margin), with no oscilloscope needed for a first look.
* **Closed loop:** a generic PI controller. It regulates `i1`, `irms`, `lag`, `icomm` or `power`
  using `freq`, `ps_ab` or `duty_a`, with anti-windup, rate limiting and a ZVS guard.
* **Protection:** hardware over-current (three comparators) and hardware bus over-voltage, both
  tripping the TIM1 break in about 0.2 µs. Software also checks per-sample over-current, VBUS
  under- and over-voltage, NTC and MCU over-temperature, a communication watchdog and the
  daughterboard button (E-stop), backed by the IWDG.
* **Host side:** an ASCII protocol at 1 Mbaud over the on-board ST-LINK virtual COM port
  ([docs/protocol.md](../../docs/protocol.md)), and a Python package plus scripts in
  [host/](../../host/) (Bode and deadtime sweeps, closed-loop demo, CLI).

---

## 1. Build and flash

Tools (all free, no ST login): **xPack arm-none-eabi-gcc**, **xPack OpenOCD**, and `pip install cmake ninja`.
`fw.py` finds them on `PATH`, through `ARM_GCC_DIR` / `OPENOCD_DIR`, or under `~/tools/xpack-*`.

```
cd fw/dev_B-G431B-ESC1
python fw.py build            # Release build -> build/esc_tank_fw.elf/.hex/.bin
python fw.py flash            # build + program + verify + reset over the on-board ST-LINK
python fw.py backup old.bin   # dump the full 128 KB flash first, if you care about what is on it
python fw.py monitor          # raw serial monitor (COM3 @ 1 Mbaud by default)
```

You can also drag and drop `build/esc_tank_fw.bin` onto the `DIS_G431CB` USB drive.

The option bytes on the tested board are `FLASH_OPTR = 0xFBEFF8AA`: `nSWBOOT0=0`, `nBOOT0=1`. With
these, the chip always boots from flash even though PB8 (BOOT0, the Hall Z+ input) is pulled high
on this board. `info` reports `boot_from_flash=1/0`. If it ever says 0, the part would start the ROM
bootloader after a power cycle. Fix the option bytes (`nSWBOOT0=0 nBOOT0=1`) before connecting
power.

## 2. Talking to it

```
python -m esc_tank info                  # or: esc-tank info   (pip install -e host[plot])
python -m esc_tank shell                 # interactive; Ctrl-C sends 'stop'
```
```python
from esc_tank import EscTank
with EscTank.open() as dev:              # auto-detects the ST-LINK VCP, enables the comm watchdog
    dev.set(leg_a="pwm", freq=40e3, dt_hs=400, dt_ls=400)
    dev.start()
    dev.set(freq=30e3)                   # live
    dev.wait_settled()
    print(dev.telemetry())               # i1, lag, icomm_r, v1, z, power, vbus, ...
```                                      # leaving the 'with' block always sends 'stop'

Any serial terminal at 1 000 000 8N1 also works. Type `help`.

## 3. Wiring the tank: half bridge or full bridge

The power terminals are J5/J6 (VBUS, 3S–6S, ≤ 25 V recommended; the FETs are 60 V parts, the bulk
caps are ceramics) and the OUT1/OUT2/OUT3 pads (J7). Each pad is one half-bridge leg:

| Leg | Pad | TIM1 (HS / LS gate) | Shunt | Current sense | HW over-current |
|---|---|---|---|---|---|
| A | OUT1 | CH1 / CH1N (PA8 / PC13) | R54 | OPAMP1 → `ia` | COMP1 (PA1) |
| B | OUT2 | CH2 / CH2N (PA9 / PA12) | R55 | OPAMP2 → `ib` | COMP2 (PA7) |
| C | OUT3 | CH3 / CH3N (PA10 / PB15) | R56 | OPAMP3 → `ic` | COMP4 (PB0) |

The shunts are on the low side only (section 5). A leg's current is measured only while its
low-side FET or body diode conducts, and its comparator trips only on current flowing **into**
the node during that time.

**Changing topology is a parameter change, never a reflash.** The same firmware drives every
wiring below. Rewire with VBUS off, then `stop`, `set` the new parameter set, `start`. `mode` and
`inv_x` are not live (`ERR 6` while running), and neither is a change of `leg_x` to or from
`low`. The host scripts send a whole set with `--topology <name>` (presets: `TOPOLOGIES` in
`host/esc_tank/sweep.py`). In Python, `apply_topology(dev, name)` from `esc_tank.sweep` does the
same while the bridge is stopped.

| `--topology` | Wiring | Legs | Drive fundamental `v1` | Current seen by | HW OCP |
|---|---|---|---|---|---|
| `half` | split caps on OUT1 | A pwm | 2·VBUS/π | `ia`, half of each period | COMP1 |
| `half_b` | split caps on OUT2 | B pwm | 2·VBUS/π | `ib`, half of each period | COMP2 |
| `halflow` | OUT1 to OUT2 | A pwm, B low | 2·VBUS/π | `ib` all period, plus `ia` | COMP1, COMP2 |
| `full` | OUT1 to OUT2 | A pwm, B pwm inverted | 4·VBUS/π at `ps_ab=180` | `ia` and `ib` in turn | COMP1, COMP2 |

### Split-capacitor half bridge on OUT1 (`half`) or OUT2 (`half_b`)

As in `sim/qspice-v1/heater_induction`:
```
 VBUS ───── C1 ──┐
                 ├── coil ── OUT1 (leg A, half)  or  OUT2 (leg B, half_b)
 GND  ───── C2 ──┘
```
With C1 = C2 = 0.78 µF the tank sees C1 + C2 = 1.56 µF, so with 80 µH f0 ≈ 14.25 kHz and
Z0 ≈ 7.16 Ω. The midpoint sits at VBUS/2.

* `half`: `mode=phase leg_a=pwm leg_b=off leg_c=off inv_a=0 ps_ab=180 ph_a=0 itank_a=1 itank_b=0 itank_c=0 ref_leg=0`
* `half_b`: `mode=phase leg_a=off leg_b=pwm leg_c=off inv_b=0 ps_ab=180 ph_a=0 ph_b=0 itank_a=0 itank_b=1 itank_c=0 ref_leg=1`
* Drive: the node is a 0/VBUS square wave and the caps block its DC part, so `v1` = 2·VBUS/π.
* Current: only the driven leg's shunt (`ia` for `half`, `ib` for `half_b`), valid while its
  low side conducts: half of every period, minus `i_blank_ns`. The fit fills in the high-side
  half. Only that leg's comparator (COMP1 or COMP2) can trip, on the negative half-wave (current
  into the node). The other shunts and comparators see nothing.
* `half_b` is there because leg A's low-side gate signal is on the slow PC13 pin (section 7), so
  leg B gives cleaner edges for deadtime studies. Leg B then rises at 0°, as leg A does in `half`.

### Tank between OUT1 and OUT2 (`halflow` and `full`)

Both presets use the same wiring. The two caps go in series or in parallel:
```
 caps in series:    OUT1 (leg A) ── coil ── C1 ── C2 ── OUT2 (leg B)
                    C = 0.39 µF, f0 ≈ 28.5 kHz, Z0 ≈ 14.3 Ω

 caps in parallel:  OUT1 (leg A) ── coil ──┬── C1 ──┬── OUT2 (leg B)
                                           └── C2 ──┘
                    C = 1.56 µF, f0 ≈ 14.25 kHz, Z0 ≈ 7.16 Ω
```
The tank current is positive flowing out of OUT1 into the coil (`itank_a=1`, `itank_b=-1`).

**`halflow`: half-bridge drive, OUT2 held low.** Handy for debugging the full-bridge wiring at
half the drive voltage, with the current visible over the whole period.
* `mode=phase leg_a=pwm leg_b=low leg_c=off inv_a=0 ps_ab=180 ph_a=0 itank_a=1 itank_b=-1 itank_c=0 ref_leg=0`
* Drive: `v1` = 2·VBUS/π. The caps block the VBUS/2 DC part of OUT1.
* Current: leg B's low side is on all period, so `ib` sees the tank current over the whole
  period, and `ia` adds samples while A's low side conducts (`fit_n` ≈ 1.5 × `samp_n`). COMP2
  sees current into OUT2 (the positive half-wave) all period, COMP1 current into OUT1 (the
  negative half-wave) while A's low side is on. Both polarities can trip the hardware.

**`full`: full bridge, leg B inverted.**
* `mode=phase leg_a=pwm leg_b=pwm leg_c=off inv_a=0 inv_b=1 ps_ab=180 ph_a=0 ph_b=0 itank_a=1 itank_b=-1 itank_c=0 ref_leg=0`
* Drive: `v1` = 4·VBUS/π at `ps_ab=180`, twice the half bridge, so about twice the current in
  the same tank at the same VBUS and frequency. In general `v1` = (4·VBUS/π)·sin(ps_ab/2).
* Current: `ia` while A's low side is on, `ib` while B's is. At `ps_ab=180` the two windows
  alternate and cover the whole period. Below 180, both low sides are on together for
  180 − `ps_ab` degrees per period (both valid, averaged) and both high sides for another
  180 − `ps_ab` degrees (no valid sample). COMP1 sees current into OUT1 while A's low side is on,
  COMP2 current into OUT2 while B's is: one polarity each.
* **Duty mode** also works on this wiring (`mode=duty`; `inv_b=1` centers B's pulse at 270°). But
  `ctrl_act=duty_a` moves only leg A's duty, so duty control is half-bridge oriented (and has no
  ZVS guard). On a full bridge, control with `ps_ab` or `freq`.

### Phase-shifted full bridge (`ps_ab`)

`ps_ab` (0–180°, live; needs `inv_b=1`) writes `ph_a = (180 − ps_ab)/2` and
`ph_b = −(180 − ps_ab)/2`, so leg B rises `ps_ab` degrees after leg A. The A–B voltage becomes
pulses `ps_ab` degrees wide, centered where the full square wave was, with
`v1` = (4·VBUS/π)·sin(ps_ab/2). That sets the power at a fixed frequency (closed loop:
`ctrl_act=ps_ab`).

* **Leg A is the critical leg for ZVS.** Its rising edge comes α = (180 − ps_ab)/2 after the
  rising zero crossing of the V_AB fundamental. Its high side therefore turns on at zero voltage
  only while the current lags V_AB by more than α (`lag > α`). Leg B's rising edge comes α
  before the falling zero crossing, so leg B always gets ZVS when the load is inductive
  (`lag > 0`). Lowering `ps_ab` at a fixed frequency costs leg A its ZVS first; a higher
  frequency (more lag) or a larger `ps_ab` restores it.
* **`lag_ref`** (telemetry, degrees) is the phase by which the reference leg's current lags that
  leg's own rising edge. `0 < lag_ref < 180` means current flows into the node at the edge, so
  the high side turns on at zero voltage (the same condition as `icomm_r < 0`, but independent
  of the amplitude). Keep `ref_leg=0` (as in `full`) so it watches leg A; then
  `lag_ref = lag − (180 − ps_ab)/2`. In `phase` mode on a half bridge, and at `ps_ab=180`,
  `lag_ref = lag`. In `duty` mode the rising edge moves with the duty:
  `lag_ref = lag − (180 − 360·duty_a)/2`, so a lower `duty_a` also costs leg A ZVS margin.
* **ZVS guard:** with `ctrl=pi`, the guard (`zvs_lag_min`) works for `ctrl_act=ps_ab` as well as
  for `ctrl_act=freq`. It judges on `lag_ref` minus the deadtime bias. While that is below
  `zvs_lag_min` it raises a floor under the actuator: +1 % per step for `freq`, +2° per step for
  `ps_ab`. With `ref_leg=1` it would watch leg B and miss leg A's hard switching.
  * `ps_ab` can lift `lag_ref` only up to `lag` (reached at `ps_ab=180`). While `lag` minus the
    bias is itself below `zvs_lag_min` (near or below resonance), the `ps_ab` floor is released
    instead of pushing to full drive. Use `freq` to get back above resonance. A released floor
    starts pushing again only with another bias to spare.
  * `zvs_lag_min = -90` (the bottom of its range) switches the guard off, e.g. to study hard
    switching on purpose.

### First power-up checklist
1. Run a flash/pin self-test **without VBUS**:
   `python host/scripts/hw_selftest.py`. It runs the modulator into the unpowered gate drivers and
   checks every edge with `pinscan`.
2. Use a current-limited supply (start at about 12 V and 1–2 A). The gate drive comes from an
   on-board buck fed by VBUS, so below about 11 V the gates get less than 10 V; below about 6 V the
   L6387 stays in UVLO.
3. Before connecting the tank, set the protection: `ocp_hw` 10–15 A, `ocp_sw` 10 A, `vbus_max` a
   little above your supply, `wdt_ms` 500–1000. The Python library sets `wdt_ms` when it connects
   (1000 ms by default, `--wdt-ms` in the scripts), and the scripts set `ocp_sw` from `--imax`
   (1.5 × `imax`, or `--ocp-sw`). `ocp_hw` and `vbus_max` keep their firmware defaults (30 A,
   28 V) unless you pass `--ocp-hw` / `--vbus-max` to a script or `set` them yourself.
4. Start **well above resonance** (for example `fstart=40000` with a ramp, or set `freq` high and
   then lower it), and approach resonance from above. Below resonance you lose ZVS
   (`lag < 0`, `icomm_r > 0`). On a phase-shifted full bridge leg A loses it earlier, at
   `lag_ref < 0`. The host scripts take `--f0`, the expected resonance (default 14250 Hz; pass
   28500 with the caps in series), and derive their frequency defaults from it.
5. At resonance the current is limited only by the tank/pan resistance R. With no pan
   (R ≈ 0.3 Ω) at 24 V that is about 50 A for a half bridge and about 100 A for a full bridge,
   beyond `ocp_hw` (40 A at most) and the current-sense range.
   The capacitor voltage is `V_C = i1·Z_C` with Z_C = 1/(2π·f·C). At resonance that is
   `V_C = Q·v1` with Q = Z0/R: Q·(2/π)·VBUS for a half bridge, Q·(4/π)·VBUS for a full bridge.
   For example, 10 A is about 72 V peak across 1.56 µF at 14.25 kHz, and 143 V across 0.39 µF
   at 28.5 kHz (shared by the two series caps). In the split-capacitor half bridge and in
   `halflow` this swing sits on a VBUS/2 DC bias. Check the capacitor ratings before raising
   VBUS.
6. The daughterboard **button stops the bridge** (fault `estop`). The red LED is solid while
   running, gives a short heartbeat blink when idle, and blinks fast when faulted.
7. **Scope sync:** PA15 (J3 pad 4, labelled "PWM") gives a rising edge at 0° of every switching
   period while running.

## 4. Timing conventions

```
            0°  = t_ref                                180°
OCxREF  ____|‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾|______________   (leg with ph=0, inv=0)
HS gate ____|<dt_hs>|‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾|______________
LS gate ‾‾‾‾|____________________________________|<dt_ls>|‾‾‾‾‾‾‾
```
* `ph_x` shifts a leg (positive = later). `inv_x=1` adds 180° (fixed at start).
* In `duty` mode, a leg's high pulse is centered at 90° (or 270° when inverted).
* All sample positions, `wave` positions and the sync output use the same 0°.
* `lag` > 0 means the current lags the ideal tank voltage (inductive, above resonance).
  `icomm_r` is the reference leg's current at its OCxREF rising edge. Negative means current
  flows into the node, which is what the high side needs to turn on at zero voltage.
* `lag_ref` is the phase by which the reference leg's current lags its own OCxREF rising edge;
  `0 < lag_ref < 180` is the same ZVS condition. It equals `lag` unless that edge is shifted
  against the tank voltage (phase-shifted full bridge, or `duty` mode away from 50 %;
  section 3).

## 5. How the measurements work (and their limits)

* The shunts are **low-side only**. A leg's current is visible only while its low-side FET or
  body diode conducts. In a half bridge that is half of every period. With `halflow`, and with
  `full` at `ps_ab=180`, the other leg's shunt covers the rest (section 3).
  * Samples outside that window, or within `i_blank_ns` (default 800 ns) after the low side turns
    on, are marked invalid (`nan` in `wave`).
  * The fundamental is a least-squares sinusoid fit over the valid samples. That is accurate for a
    tank that filters reasonably well (Q > ~2). Check `fit_rms`.
* **Equivalent-time sampling.** TIM8 is reset by every TIM1 update. Each ADC trigger lands at a
  chosen point in the period, and successive points come from successive periods.
  * Resolution is one timer count (5.9 ns). `samp_start` / `samp_span` zoom in, for example into a
    deadtime.
  * The bridge must be in steady state. Every change aborts the sweep in progress and waits
    `samp_settle` periods.
  * The ADC is limited to about 110 k samples/s. A 64-point sweep takes about 64 periods at low
    frequency.
* **The current sense chain is slow.** The OPAMP PGA ×16 has about 0.8 MHz bandwidth (typical). That
  is roughly 200 ns of group delay, or about 2° of extra apparent lag at 30 kHz. To compensate,
  *lower* `adc_lat_ns` by the measured delay once you have a current probe to compare against.
  The trigger then fires that much later, so each sample shows the current at its reported
  position. The tank voltage is not measured; `v1`, `lag` and `lag_ref` use the ideal switching
  waveform and the measured VBUS. For accurate Bode data use a scope on the coil current and
  node voltage (`host/scripts/bode_sweep.py --scope ...`). The firmware numbers are for a quick
  look and for closed-loop control.
* Switch-node voltages (`va..vc`) come from the BEMF dividers. They saturate at about 17 V and
  only work with PB5 low (the firmware sets it).

## 6. Protection

| Layer | Trigger | Action | Notes |
|---|---|---|---|
| HW over-current | COMP1/2/4 (PA1/PA7/PB0, biased un-amplified shunt node) > DAC3/DAC1 threshold (`ocp_hw`) | TIM1 break → MOE=0 in about 0.2 µs (188 ns digital filter) | Senses current **into** the node via the low side only; about ±5 A accuracy |
| HW over-voltage | COMP3 (PA0, VBUS divider) > DAC1_CH1 (`ovp_hw`) | TIM1 break | |
| Clock failure / core lockup | CSS / TIM1 system break | MOE=0, then reset with a note | |
| SW over-current | any valid sample beyond `ocp_sw` (either polarity) | stop + latch `ocp_sw` | sampler ISR |
| SW VBUS over-voltage | per sample > `vbus_max` | stop + latch `ov_sw` | |
| UV / OV / NTC / MCU temperature | ~1 kHz checks | stop + latch | start is refused under the same conditions |
| Comm watchdog | no line for `wdt_ms` while running | stop + latch `comm` | |
| E-stop | daughterboard button held 20 ms | stop + latch `estop` | |
| Firmware hang | IWDG 250 ms | MCU reset | at reset all gate inputs float low (L6387 pull-downs) |

After a reset, faults stay latched until `clear`, and `clear` only clears faults whose cause has
gone away.

## 7. Hardware notes (B-G431B-ESC1 / MB1419 C-01)

* **Leg A low-side gate signal (TIM1_CH1N)** is on **PC13**, a backup-domain pin limited to
  2 MHz / 30 pF. Its edges are slower than the other five gate signals. For the cleanest deadtime
  studies, use leg B or C as the measured leg, or calibrate the difference.
* **Current sense:** shunt → 1.5k/22k/2.2k bias network (×0.571, +0.129 V) → OPAMP PGA ×16
  referenced to the shunt's Kelvin ground. That gives 27.4 mV/A and about 2.06 V at 0 A. The
  usable range is about −40 A to +70 A of leg current (out of the node).
  * Zero offsets are measured at boot and by `cal`.
  * The gains are nominal. Calibrate them against a current probe if you need accuracy.
* With only USB connected, VBUS reads about 4.7 V (back-fed through the BEC regulators). That is
  below gate-driver UVLO, so `start` is safe. Set `vbus_min 0` to run the self-test.
* PB3 (USART2_TX) is also SWO, so SWO trace is not available. Debugging is SWD only.
* Errata handled (ES0431, silicon rev X / 0x2003):
  * 2.8.2: toggle-mode CCR is kept in [1, ARR].
  * 2.5.11: ADC1/2 run in dual injected mode.
  * 2.5.9: the ADC is never idle for more than 1 ms.
  * 2.7.1: OPAMP VINM pins are never toggled.
  * 2.2.7: SRAM dummy reads in startup.
  * 2.2.6: backup-domain reset after a brown-out.
  * 2.3.1: per-flag DMA clears.
  * 2.1.3: `DISDEFWBUF` is set.

## 8. Firmware architecture

| Module | Role |
|---|---|
| `pwm.c` | TIM1 modulator: toggle/center modes, start/precharge/stop, per-period update ISR (decimated compute, slew) |
| `sampler.c` | TIM8 trigger scheduling, ADC1_2 ISR (sweeps, validity windows, fast SW protection), sync output |
| `analog.c` | OPAMPs, ADC1/2 dual injected sequence, slow channels, scaling, offset calibration |
| `protect.c` | DAC/COMP hardware trips, TIM1 break ISR, fault latching, slow checks, NMI/HardFault |
| `meas.c` | least-squares fundamental fit, `lag`, `lag_ref`, `icomm`, `v1`, `z`, `power` |
| `control.c` | PI controller with ZVS guard |
| `params.c` / `cli.c` | parameter table and the line protocol |
| `sys.c`, `uart.c` | clocks (170 MHz from the 8 MHz HSE, HSI fallback), IWDG, DMA UART |

* **Interrupts:**
  * TIM1 break: priority 0.
  * TIM1 update and ADC1_2: priority 1. Both run from CCM SRAM; worst case about 4 µs each.
  * UART: priority 4–5.
  * SysTick: priority 6.
* Everything else runs in the main loop.
* **Memory:** about 68 KB flash and 19.4 KB of 22 KB SRAM. CCM SRAM (10 KB) holds the 4 KB
  stack at its bottom, followed by about 5 KB of ISR code.
  * The ISR code pages are write-protected at boot.
  * Because the stack sits at the bottom, an overflow runs into unmapped memory and faults:
    core lockup, which trips the TIM1 system break, then an IWDG reset. It never overwrites
    the ISRs.
  * `stats` reports `stack_free`, the number of stack bytes never used since reset. After the
    full self-test it is about 2.1 KB.

## 9. What has been verified

Verified **on the board, with the gate drivers unpowered** (VBUS from USB back-feed):
* Clocks, 1 Mbaud link (no data loss in long dumps; at 2 Mbaud the ST-LINK virtual COM port dropped bytes).
* Every register setting.
* Modulator edge positions, deadtimes, inversion, ps_ab, duty mode, live changes (frequency,
  phase, deadtime, leg on/off), soft start, from 3 kHz to 150 kHz (the upper limit), all checked with `pinscan`.
  HS/LS gate overlap was never observed.
* Sampler operation 5–150 kHz with no stalls or modulator overruns.
* Software break → fault latch, software OCP, UV, comm watchdog, parameter rules.

**Not yet verified with power applied:**
* Real currents and voltages, the current-sense scaling and sign.
* HW OCP/OVP trip levels.
* The fit and `lag` accuracy.
* Controller tuning.

Do the first powered runs at low voltage with a current-limited supply.

## 10. Reference documents

Downloaded from st.com into `docs/reference/` (git-ignored):
* UM2516 (board user manual): <https://www.st.com/resource/en/user_manual/um2516-electronic-speed-controller-discovery-kit-for-drones-with-stm32g431cb-stmicroelectronics.pdf>
* MB1419 C-01 schematic: <https://www.st.com/resource/en/schematic_pack/mb1419-g431cbu6-c01_schematic.pdf>
* RM0440, the STM32G431CB datasheet and ES0431 errata, L6387E, STL180N6F7, AN5306 (OPAMP).
  All are under `https://www.st.com/resource/en/...`.

[docs/research_notes.md](../../docs/research_notes.md) holds a register-level fact sheet with
citations, written for this firmware.
