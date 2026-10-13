# esc-tank serial protocol (v1)

Transport: ST-LINK/V2-1 virtual COM port on the B-G431B-ESC1 daughterboard
(USART2, PB3/PB4). **1 000 000 baud, 8N1, no flow control.** (The ST-LINK/V2-1 virtual COM port loses data in long bursts at 2 Mbaud.) ASCII, one command per
line, terminated by `\n` (`\r` is ignored). Maximum line length 255 characters (including
an optional `@tag ` prefix), at most 48 whitespace-separated tokens per line.

## Framing

```
request : [@<tag> ]<command> [args...]\n
response: zero or more data lines, then exactly one status line:
          OK[ <payload>][ @<tag>]\n
          ERR <code> <message>[ @<tag>]\n
event   : !<event> <key=value ...>\n        (asynchronous, only between responses)
```

* `<tag>` is an optional client-chosen token (`[0-9A-Za-z_]{1,12}`), echoed on the status
  line so the host can match responses and discard stale lines. If the tag itself is
  malformed, or the line is too long, the reply is an **untagged** `ERR 2` (the tag cannot
  be trusted).
* An empty line is ignored silently (no response).
* Data lines never start with `OK`, `ERR` or `!`.
* Events are emitted only by the main loop *between* command responses, never inside a
  multi-line response:
  * `!BOOT fw=.. ver=.. git=.. reset=<cause> hse=0/1 cal=0/1 note=<text|->` once after reset.
  * `!FAULT name=<fault> info=0x<hex> faults=0x<latched> ms=<uptime>` for every newly
    latched fault (one line per fault).
  * `!STATE state=<idle|precharge|run|fault> ms=<uptime>` when the state differs from the
    last reported one. The state is sampled once per main-loop pass (after the commands
    received so far), so a short-lived intermediate state may not be reported.
* Payloads are `key=value` pairs separated by single spaces. Values never contain spaces,
  except the quoted `desc="..."` field of `list`/`tlist` output. Floats are printed with
  `%.6g` (integral values print without a decimal point, e.g. `40000`); `nan` means
  "not available / not valid".
* Every received byte feeds the communication watchdog (`wdt_ms`), and the watchdog is paused
  while a command executes (long outputs do not count as host silence). `wdt_ms` persists
  until changed or until the MCU resets.
* A line in which the UART detected a framing/noise/overrun error, or which lost bytes to a
  full receive buffer, is discarded with an untagged `ERR 2 rx error, line discarded`.

Error codes: `1` unknown command, `2` bad arguments, `3` unknown parameter,
`4` value out of range, `5` read-only parameter, `6` not allowed in current state
(e.g. parameter can only be changed while stopped, or is owned by the controller),
`7` fault active / protection input active, `8` precondition failed (e.g. VBUS too low,
no sweep available yet), `9` busy (e.g. `start` while already running).

## Commands

| Command | Response | Notes |
|---|---|---|
| `ping` | `OK pong` | |
| `info` | `OK fw=... ver=... git=... build=... mcu=... rev=0x.... uid=... hse=0/1 sysclk=... baud=... reset=... optr=0x... boot_from_flash=0/1 [note=...]` | |
| `help` | data lines, `OK` | |
| `list` | one `P ...` data line per parameter, then `OK n=<count>` | see below |
| `get <name> [<name> ...]` | `OK name=value ...` | `ERR 2` without names, `ERR 3` for an unknown name |
| `set <name> <value> [<name> <value> ...]` | `OK name=value ...` (values as stored, only the names given) | all-or-nothing: if any pair fails nothing is applied. Every successful `set` that touches anything but the controller (`ctrl*`, `zvs_lag_min`) or protection parameters starts a new *configuration epoch* (see `sweep_ok`) and restarts the sweep in progress; `start` does too |
| `t` | `OK key=value ...` | telemetry snapshot, keys below |
| `tlist` | one `T name=<key> unit=<u> desc="..."` data line per telemetry key, `OK n=<count>` | |
| `start` | `OK state=run` or `ERR 7/8/9 <reason>` | checks faults/VBUS/temperature, precharges, starts switching. `ERR 9` if already running, `ERR 8` if no leg is enabled |
| `stop` | `OK state=<idle\|fault>` | immediate: MOE=0, all gates low. Reports `fault` when faults are latched |
| `clear` | `OK faults=0x...` | clears latched faults whose cause is gone; the remaining ones are reported |
| `fault` | data lines `F name=<flag> active=0/1 latched=0/1 count=<n> info=0x<hex>`, `OK faults=0x...` | |
| `cal` | `OK ia0=... ib0=... ic0=...` | re-measure current-sense zero offsets (stopped only, `ERR 6` otherwise; `ERR 8` if the readings are implausible and the old offsets are kept) |
| `wave [raw]` | header data line `W ...`, `n` CSV data lines, `OK n=<count>` | last completed equivalent-time sweep; `ERR 8` if none yet |
| `stats` | `OK key=value ...` | sample counters, ISR timing, `stack_free` (bytes of stack never used since reset) (debug) |
| `regs` | data lines with raw peripheral registers, `OK` | debug |
| `pinscan [n]` | data lines `S <pos>:<bits> ...` (hex, 16 per line), `OK n=<n> period=<counts>` | samples the six gate signals + sync against the period position; for timing checks without a scope (see fw/dev_B-G431B-ESC1/README.md) |
| `reset` | `OK` then MCU reset | |

### `list` lines

```
P name=<name> type=<f|i|b|e> access=<rw|ro> live=<0|1> value=<v> min=<min> max=<max> unit=<unit|-> [enum=<a|b|c>] desc="<text>"
```

* `type`: `f` float, `i` integer, `b` boolean (0/1), `e` enum (value is the enum *name*;
  `set` accepts the name or its index).
* `live=1`: may be changed while the bridge is running. `live=0`: only while stopped
  (`ERR 6` otherwise). Rules `list` cannot express: `leg_x` may change between `off` and
  `pwm` while running, but not to/from `low` (`ERR 6`); `fstart` must be 0 or >= 3000
  (`ERR 4`); `vbus_min < vbus_max`, `dt_hs`/`dt_ls >= dt_min`, and `ctrl_min`/`ctrl_max` must leave a
  non-empty actuator range (see Control) (`ERR 4`).
* `min`/`max` are `-` for enums/booleans; `unit` is `-` for unitless parameters.

### `wave` output

```
W n=<points> period_counts=<T> freq=<Hz> sweep=<id> transient=<0|1> epoch_ok=<0|1> cols=pos_deg,ia,ib,ic,va,vb,vc,vbus[,valid] dpos=0,<d_ia>,<d_ib>,<d_ic>,<d_va>,<d_vb>,<d_vc>,<d_vbus>
<pos_deg>,<ia>,<ib>,<ic>,<va>,<vb>,<vc>,<vbus>
...
OK n=<points>
```

* `pos_deg`: true sampling instant of the first ADC rank (`ia`, `ib`), relative to the phase
  reference. **0 deg = the OCxREF rising edge of a leg with `ph_x = 0`, `inv_x = 0`**: its
  low-side FET turns off at 0 deg and its high-side FET turns on at 0 deg + `dt_hs`. ADC
  latency/aperture is already corrected (`adc_lat_ns`). Positions are
  `samp_start + k*samp_span/n` (the end point of a partial window is excluded) and are
  reported inside `[samp_start, samp_start + 360)`, so a window across 0 deg is monotonic.
* `dpos`: one value per column (the first, for `pos_deg` itself, is 0): offset in deg of
  that column's real sampling instant relative to `pos_deg`, which is the `ia` instant (the
  two ADCs convert 4 ranks in sequence). True instant of column k = `pos_deg + dpos[k]`.
  The firmware's fit uses the true instants.
* `ia/ib/ic`: leg current in A, positive = flowing **out** of the switch node into the load.
  `nan` when that leg's low-side FET was not conducting at that instant (the board only has
  low-side shunts), or within `i_blank_ns` after its low side turned on.
* `va/vb/vc`: switch-node voltage from the BEMF dividers (saturates around 17 V).
* `vbus`: bus voltage at that instant.
* Sweeps are never mixed across setpoint changes: any change (applied timing change, a
  measurement-relevant `set`, a controller actuation) aborts the sweep in progress, and a new
  one starts after `samp_settle` periods. A fit needs roughly 30 deg or more of angular
  coverage of valid samples to be valid.
* `epoch_ok=1`: the sweep was taken in the current configuration epoch (after the most recent
  measurement-relevant `set` and `start`). `transient` is `1 - epoch_ok` (kept for older hosts).
* `wave raw` prints raw 12-bit ADC codes instead and appends a `valid` bitmask column
  (bit x = leg x current valid).

## Parameters

Unless noted, parameters are `rw`. "live" = changeable while running.

### Modulator

| name | type | unit | range / default | live | meaning |
|---|---|---|---|---|---|
| `mode` | e | | `phase`\|`duty`, default `phase` | no | `phase`: 50 % square wave per leg with independent phase (TIM1 toggle mode). `duty`: center-aligned PWM with per-leg duty |
| `freq` | f | Hz | 3000..150000, default 40000 | yes | switching frequency setpoint. Resolution: one 170 MHz count of the (half-)period, i.e. ~2.4 Hz at 14 kHz |
| `freq_slew` | f | Hz/ms | 0..1e6, default 0 (instant) | yes | max rate of change of the applied frequency |
| `fstart` | f | Hz | 0 or 3000..150000, default 0 | yes | soft start: begin switching at this frequency, then ramp to `freq` at `start_slew` (0 = start directly at `freq`) |
| `start_slew` | f | Hz/ms | 0.1..1e6, default 100 | yes | ramp rate used during soft start |
| `dt_hs` | f | ns | 0..5900, default 500 | yes | deadtime before every **high-side** turn-on (TIM1 DTG). Quantized to 5.9 ns below 747 ns, coarser above |
| `dt_ls` | f | ns | 0..5900, default 500 | yes | deadtime before every **low-side** turn-on (TIM1 DTGF) |
| `dt_min` | f | ns | 0..2000, default 250 | yes | floor for `dt_hs`/`dt_ls`: a `set` that would leave either below it returns `ERR 4`. Shoot-through guard (STL180N6F7 behind 33 Ω gate resistors turns off in roughly 250-300 ns, plus ~105 ns driver delay); lower it deliberately to explore short deadtimes |
| `leg_a`,`leg_b`,`leg_c` | e | | `off`\|`pwm`\|`low`; default a=`pwm`, b,c=`off` | off<->pwm live | `off`: both FETs off. `pwm`: switching. `low`: low-side FET held on (e.g. return path of a half-bridge) |
| `inv_a`,`inv_b`,`inv_c` | b | | default 0 | no | invert the leg (adds 180 deg in `phase` mode; pulse centered at 270 instead of 90 deg in `duty` mode) |
| `ph_a`,`ph_b`,`ph_c` | f | deg | -90..90, default 0 | yes | per-leg phase (`phase` mode). Leg's OCxREF rises at `ph_x` (+180 if inverted); positive = later. Quantized to 180/N deg |
| `ps_ab` | f | deg | 0..180, default 180 | yes | convenience for a phase-shifted full bridge on legs A/B (needs `inv_b=1`): writes `ph_a=(180-ps_ab)/2`, `ph_b=-(180-ps_ab)/2` so that leg B rises `ps_ab` deg after leg A; 180 = full square wave across A-B, 0 = zero. Not updated when `ph_a`/`ph_b` are written directly; the `set` reply echoes only `ps_ab` |
| `ph_slew` | f | deg/ms | 0..1e6, default 0 | yes | max rate of change of applied phases |
| `duty_a`,`duty_b`,`duty_c` | f | | 0..0.98, default 0.5 | yes | per-leg high-side duty (`duty` mode); pulse centered at 90 deg (270 if inverted) |
| `precharge_us` | f | us | 10..10000, default 100 | yes | all used legs: low side on for this long before switching starts (bootstrap charge; the L6387 has no bootstrap UVLO). A leg switched from `off` to `pwm` while running gets a 20 us low-side precharge first. Independently, every leg's low side is kept on for at least 300 ns per period (frequency or duty is limited accordingly) |

### Protection

| name | type | unit | range / default | live | meaning |
|---|---|---|---|---|---|
| `ocp_hw` | f | A | 5..40, default 30 | yes | hardware over-current trip (COMP1/2/4 + DAC -> TIM1 break, ~200 ns). Senses current flowing **into** the switch node through the low-side FET only (shunt polarity); accuracy about +/-5 A |
| `ovp_hw` | f | V | 10..34, default 30 | yes | hardware VBUS over-voltage trip (COMP3 + DAC1 -> TIM1 break) |
| `ocp_sw` | f | A | 1..70, default 25 | yes | software trip on any valid current sample, either polarity (checked in the sampler ISR). The thresholds are clamped to the amplifier's linear range, so into-node currents above roughly 38 A (output near the rail) always trip. With a partial sweep window, extra protection-only samples keep every switching leg checked |
| `vbus_min` | f | V | 0..30, default 9 | yes | `start` refused below; running below -> fault `uv` |
| `vbus_max` | f | V | 5..34, default 28 | yes | `start` refused above; running above -> fault `ov_sw` |
| `temp_max` | f | degC | 20..120, default 80 | yes | NTC (power stage) over-temperature |
| `wdt_ms` | i | ms | 0..60000, default 0 | yes | communication watchdog: stop + fault `comm` if nothing is received for this long while running (0 = off). The Python library enables it automatically |

### Sampler / measurement

| name | type | unit | range / default | live | meaning |
|---|---|---|---|---|---|
| `samp_n` | i | | 8..200, default 64 | yes | points per equivalent-time sweep |
| `samp_start` | f | deg | -360..360, default 0 | yes | sweep window start |
| `samp_span` | f | deg | 1..360, default 360 | yes | sweep window span (360 = full period; smaller = zoom, e.g. into a deadtime) |
| `samp_settle` | i | periods | 0..100000, default 60 | yes | after any change, wait this many periods before (re)starting a sweep. Should exceed ~3 tank time constants `Q/(pi*f0)` (an unloaded coil can have Q of 50 or more); use >= 2 |
| `i_blank_ns` | f | ns | 0..5000, default 800 | yes | current samples within this time after a low-side turn-on are marked invalid (OPAMP settling) |
| `itank_a`,`itank_b`,`itank_c` | i | | -1..1, default a=1, b=0, c=0 | yes | tank current definition (see below) |
| `ref_leg` | i | | 0..2, default 0 | yes | leg whose switching instants are used for `icomm_r/f` and `lag_ref` (and so by the ZVS guard) |
| `adc_lat_ns` | f | ns | -1000..2000, default 360 | yes | trigger-to-sample delay of the first ADC rank (incl. TIM1->TIM8 sync). Lower it by the current-sense analog delay (~200 ns) to compensate that delay too; negative values are allowed |

Measurement model:
* **Tank current**: every valid (leg x, sample) pair with `itank_x != 0` is one observation
  `y = itank_x * i_x` at that channel's true sampling instant. All observations are fitted
  jointly with `i_tank(theta) = a*cos(theta) + b*sin(theta)` (least squares, no DC term).
  Where several legs are valid at once they are effectively averaged, never summed.
  `irms`/`ipk` are taken over the same observations.
* **Tank voltage** (not measured): `v_tank = sum(itank_x * v_x)` where `v_x` is the ideal
  0/VBUS square wave of each `pwm` leg defined by its OCxREF edges (deadtime ignored). `low`
  legs are constant (no fundamental) and `off` legs are ignored. DC does not matter, so a
  split-capacitor half-bridge (`itank_a=1` only) gives `v1 = 2*VBUS/pi`.
* **Parallel legs** (two legs driving the same tank terminal) are not modelled: give only one
  of them a non-zero `itank`. `v1`, `lag` and `icomm` are then right, but `i1`/`irms`/`ipk`
  are that leg's share of the tank current, so `z` reads high by the number of legs in
  parallel.
* **Sample rate**: one trigger at a time, at least ~6 us apart, so at most ~110k samples/s; a
  64-point sweep takes about 64 periods at low frequency and ~0.5 ms at high frequency.

### Control (closed loop; off by default)

| name | type | unit | range / default | live | meaning |
|---|---|---|---|---|---|
| `ctrl` | e | | `off`\|`pi`, default `off` | yes | enable the PI loop (only acts while running) |
| `ctrl_meas` | e | | `i1`\|`irms`\|`lag`\|`icomm`\|`power`, default `i1` | yes | controlled quantity (`icomm` = telemetry `icomm_r`) |
| `ctrl_act` | e | | `freq`\|`ps_ab`\|`duty_a`, default `freq` | yes | actuator; own ranges: `freq` 3000..150000, `ps_ab` 0..180, `duty_a` 0..0.5 (the fundamental is monotonic in duty only up to 0.5). `duty_a` changes only leg A's duty (half-bridge oriented, no ZVS guard) |
| `ctrl_sp` | f | meas unit | -1e6..1e6, default 0 | yes | setpoint |
| `ctrl_kp` | f | act/meas | -1e9..1e9, default 0 | yes | proportional gain: `u = u_i + kp*e`, `e = sp - meas` |
| `ctrl_ki` | f | act/(meas*s) | -1e9..1e9, default 0 | yes | integral gain (per second) |
| `ctrl_min`,`ctrl_max` | f | act unit | default 0 / 0 | yes | actuator limits, each side on its own: 0 = the actuator's own bound for that side, otherwise intersected with it. `ERR 4` if the result is empty |
| `ctrl_slew` | f | act unit/s | 0..1e9, default 0 (none) | yes | actuator rate limit |
| `zvs_lag_min` | f | deg | -90..90, default 10 | yes | ZVS guard: with `ctrl=pi` and `ctrl_act=freq` or `ps_ab`, whenever `lag_ref - 180*f*(dt_hs+dt_ls)*1e-9` (the reference leg's lag minus the worst-case deadtime bias, `dt_hs`/`dt_ls` in ns; `lag` if `lag_ref` is `nan`) is below this, an actuator floor rises by 1 % (`freq`) or 2 deg (`ps_ab`) per step, capped at the upper limit; it decays slowly (x0.998 or -0.2 deg per step, never below the lower limit) once that lag is more than 5 deg above the limit. For `ps_ab` the floor is released whenever `lag` itself minus the bias is below this (`ps_ab` cannot help then, see below). `-90` switches the guard off. `duty_a` has no guard |

Controller behaviour:
* Runs once per completed sweep taken with the current configuration epoch (a few hundred Hz
  at most). Sweeps with `samp_span < 180` are ignored. After each actuation the sweep in
  progress is restarted, so every step sees the effect of the previous one.
* Bumpless start: the integrator starts at the actuator's present value (for `ps_ab`: derived
  from `ph_a`/`ph_b`). It re-initialises only when `ctrl`, `ctrl_meas` or `ctrl_act` change;
  setpoint, gain and limit changes keep its state. It holds while a soft start is running.
* Anti-windup by back-calculation: whenever the output is limited (range, ZVS floor or
  `ctrl_slew`) the integrator follows the applied output. `dt` comes from the CPU cycle counter.
* ZVS guard (`zvs_lag_min`, `ctrl_act=freq` or `ps_ab`): judged on `lag_ref` of `ref_leg`
  (`lag` when `lag_ref` is `nan`) minus the deadtime bias. It raises a floor under the
  actuator (effective lower limit `max(lower limit, floor)`, clamped to the range); the floor
  starts at the lower limit whenever the controller (re)initialises. Raising `freq` above
  resonance increases the tank's lag. In phase-shift mode **leg A (`ref_leg=0`) is the
  critical leg**: its rising edge comes `(180-ps_ab)/2` after the zero crossing of the
  bridge-voltage fundamental, so `lag_ref = lag - (180-ps_ab)/2` and leg A loses ZVS first;
  raising `ps_ab` shrinks that delay and restores it. Leg B's edges come `(180-ps_ab)/2`
  before the zero crossing (`lag_ref = lag + (180-ps_ab)/2`), so it switches with ZVS
  whenever the load is inductive. Keep `ref_leg=0` there: with `ref_leg=1` the guard would
  watch leg B and miss leg A's hard switching.
* `ps_ab` can raise leg A's `lag_ref` only up to `lag` (at `ps_ab = 180`). When `lag` minus the
  bias is itself below `zvs_lag_min` (near or below resonance), no `ps_ab` restores ZVS and
  more `ps_ab` only adds current: the guard then releases the floor to the PI. A released
  (or idle) floor starts pushing again only once `lag` minus the bias clears the limit by
  another bias, because `lag` drops by up to about the bias once leg A stops hard-switching.
  To get ZVS there, raise `freq` (more lag), e.g. with `ctrl_act=freq`.
* `zvs_lag_min = -90`, the bottom of its range, switches the guard off and puts its floor back
  at the lower limit (`lag_ref` spans (-180, 180], so on a phase-shifted bridge a limit of -90
  could otherwise still trigger).
* `ctrl_act=duty_a` only changes leg A's duty (`mode=duty`): it is meant for a half bridge on
  leg A and has no ZVS guard. Its rising edge moves later as the pulse narrows
  (`lag_ref = lag - (180 - 360*duty_a)/2`), so a lower `duty_a` costs leg A ZVS margin. For a
  full bridge use `ps_ab` (or `freq`).
* Frequency written by the controller is applied without `freq_slew` (use `ctrl_slew`).
* The controller writes its output into the actuator parameter itself (`freq`, `ps_ab` with
  `ph_a`/`ph_b`, or `duty_a`), so `get freq` shows the controller output and turning `ctrl`
  off leaves the actuator where it is. While `ctrl=pi` and running, `set` of the actuator
  parameter returns `ERR 6`. Controller writes do not start a new configuration epoch.

Recommended presets (the Python library has helpers):
* **Current/power control by frequency (half-bridge)**: `ctrl_meas=i1 ctrl_act=freq`,
  `kp<0`, `ki<0` (raising frequency above resonance lowers current), `ctrl_min` above resonance.
* **Resonance / phase-lock**: `ctrl_meas=lag ctrl_act=freq ctrl_sp=20` (deg), `kp>0, ki>0`.
* **Phase-shift full bridge**: `ctrl_meas=i1 ctrl_act=ps_ab`, `kp>0, ki>0`, `ref_leg=0` (the
  ZVS guard then watches leg A, the leading leg). Set `freq` far enough above resonance that
  `lag` minus the deadtime bias clears `zvs_lag_min`; otherwise `ps_ab` cannot give leg A ZVS.

### Calibration

| name | type | unit | default | live | meaning |
|---|---|---|---|---|---|
| `ia_gain`,`ib_gain`,`ic_gain` | f | A/V | 36.458 | yes | leg current per volt at the OPAMP output (1/27.43 mV) |
| `vbus_gain` | f | V/V | 10.389 | yes | VBUS per volt at PA0 |
| `vph_gain` | f | V/V | 5.545 | yes | switch-node volts per volt at the BEMF pin |
| `vph_off` | f | V | 0.164 | yes | BEMF pin voltage at 0 V switch node (diode term); `v = vph_gain*(v_pin - vph_off)` |
| `ntc_beta` | f | K | 3380 | yes | NTC beta |
| `ia0`,`ib0`,`ic0` | f | V | (ro) | | measured zero-current OPAMP output (`cal`, also done at boot) |

## Telemetry keys (`t`)

| key | unit | meaning |
|---|---|---|
| `state` | | `idle`, `precharge`, `run`, `fault` (`fault` = idle with latched faults) |
| `faults` | hex | latched fault bitmask (see `fault`) |
| `ms` | ms | uptime |
| `vbus` | V | DC bus (filtered) |
| `t_ntc` | degC | power-stage NTC |
| `t_mcu` | degC | MCU die |
| `vdda` | V | from VREFINT |
| `pot` | 0..1 | daughterboard potentiometer |
| `btn` | 0/1 | user button pressed (pressing it while running trips fault `estop`) |
| `f` | Hz | applied switching frequency (after slewing and quantization); 0 when idle |
| `period` | counts | switching period in 170 MHz timer counts; 0 when idle |
| `dt_hs`,`dt_ls` | ns | applied (quantized) deadtimes |
| `ph_a`,`ph_b`,`ph_c` | deg | applied phases (after slewing/quantization) |
| `ia`,`ib`,`ic` | A | running: most recent valid sample of each leg current (`nan` if none recent). Idle: the instantaneous reading (shows the zero offset) |
| `sweep` | | completed sweep counter |
| `sweep_ok` | 0/1 | running, nothing is slewing or pending, and the last sweep has a valid fit and was taken in the current configuration epoch |
| `i1` | A | fundamental amplitude (peak) of the tank current |
| `lag` | deg | impedance angle: phase of the ideal tank-voltage fundamental minus phase of the tank-current fundamental. Positive = current lags = inductive = above resonance (ZVS side). `nan` when the ideal voltage fundamental is ~0 |
| `irms` | A | RMS of the valid tank-current observations |
| `ipk` | A | max abs valid tank-current observation |
| `lag_ref` | deg | phase by which the **reference leg's** current (out of its switch node, `itank_ref * i_tank`, or `i_tank` if `itank_ref = 0`, as for `icomm_r`) lags that leg's OCxREF rising edge, wrapped to (-180, 180]. `icomm_r = -i1*sin(lag_ref)`, so the high-side turn-on is ZVS when `0 < lag_ref < 180`. Equals `lag` for a half bridge at 50 % duty (`mode=phase`) and for a full bridge at `ps_ab = 180`; it is `lag - (180-ps_ab)/2` for leg A (`ref_leg=0`) and `lag + (180-ps_ab)/2` for leg B of a phase-shifted full bridge, and `lag - (180 - 360*duty_a)/2` for a half bridge on leg A in `mode=duty` (the rising edge moves with the pulse width around the fixed pulse centre). `nan` whenever `icomm_r` is `nan`. Used by the ZVS guard |
| `icomm_r`,`icomm_f` | A | fitted current **of the reference leg** (out of its switch node, `itank_ref * i_tank`, or `i_tank` if `itank_ref = 0`) at that leg's OCxREF rising / falling edge. ZVS of the high-side turn-on needs `icomm_r < 0`; ZVS of the low-side turn-on needs `icomm_f > 0`. `nan` if the reference leg is not switching |
| `fit_rms` | A | RMS residual of the fit |
| `fit_n` | | number of observations in the fit |
| `v1` | V | fundamental amplitude of the ideal tank voltage |
| `z` | ohm | `v1 / i1` |
| `power` | W | `0.5 * v1 * i1 * cos(lag)` |
| `ctrl_u` | | controller output (`nan` when the loop is not active) |
| `isr_us` | us | worst-case ISR duration since the last `t` |

While idle, all fit-derived keys (`i1` ... `power`) are `nan`.
