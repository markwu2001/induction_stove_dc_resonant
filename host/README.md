# esc_tank: host tools for the B-G431B-ESC1 resonant-tank rig

This is the Python library, CLI and measurement scripts for the esc-tank firmware in `../fw/dev_B-G431B-ESC1`.
They talk to the ST-LINK virtual COM port using the ASCII line protocol described in
[`../docs/protocol.md`](../docs/protocol.md).

```
host/
  esc_tank/          library
    protocol.py      framing, @tag matching, ERR -> EscError, events, transports, lock
    device.py        EscTank: params (discovered via `list`), get/set, telemetry, wave,
                     wait_settled, heartbeat lease/watchdog, reset detection, presets
    mock.py          MockDevice: in-process firmware simulator with an R-L-C tank model
    scope.py         Scope interface, SCPI driver + vendor templates, DFT helpers
    sweep.py         sweep helpers: safe baseline, topologies, limits, CSV, measure_point,
                     adaptive frequency stepping
    plotting.py      Bode, heatmap, wave and step-response figures
    cli.py           `esc-tank` command line
  scripts/           bode_sweep.py, deadtime_scan.py, closed_loop_demo.py (+ hw_selftest.py)
  tests/             pytest suite (runs entirely against the mock)
```

## Install

From the repository root:

```powershell
pip install -e host[plot]          # + matplotlib
pip install -e host[plot,scope]    # + pyvisa for oscilloscope control
pip install -e host[all]           # + pytest
```

You need Python 3.10 or later, `pyserial` 3.5 or later, and `numpy`. The board shows up as
"STMicroelectronics STLink Virtual COM Port" (USB VID:PID `0483:374B`).
`EscTank.open()` and the CLI find it automatically. You can also pass `--port COM3` or
`port="COM3"`. The link runs at 1 000 000 baud. If another program holds the port, you get
a one-line `cannot open COM3 ...` error, not a traceback.

Every tool accepts `--mock` (or `EscTank.open(mock=True)`). This runs the same code against
a simulated firmware and tank (80 uH, 1.56 uF, 1.5 ohm, 24 V by default; the scripts size
C from `--f0`, see *The simulator*), so you can try everything without hardware.

## Quick start (Python, open loop, changing values on the fly)

```python
from esc_tank import EscTank

with EscTank.open() as dev:                      # auto-detect port; watchdog + heartbeat on
    print(dev.info())
    dev.apply_baseline()                          # ctrl=off, no soft start/slew, dt_min=250 ...
    dev.set(leg_a="pwm", leg_b="off", itank_a=1)  # split-cap half bridge on leg A
    dev.set(freq=30e3, dt_hs=400, dt_ls=400)      # ONE `set` line: all-or-nothing
    dev.start()                                   # precharge, then switching

    t = dev.wait_settled()                        # waits for 2 new clean sweeps
    print(t["f"], t["i1"], t["lag"], t["z"], t["icomm_r"], t["icomm_f"])

    dev.p.freq = 25e3                             # attribute proxy, live change
    dev.p.dt_hs = 300
    dev.set(ph_a=10)                              # per-leg phase [deg]
    t = dev.wait_settled()

    w = dev.wave()                                # last equivalent-time sweep
    print(w.freq, w.pos("ia")[:4], w.ia[:4])      # ia is nan where leg A's low side is off
    fit = w.fit_tank((1, 0, 0))                   # host-side repeat of the firmware fit
    print(w.fit("va"))                            # fit at va's TRUE sampling instants (dpos)
# leaving the block ALWAYS sends `stop` (also on exceptions and Ctrl-C)
```

The firmware watchdog is fed only while your program keeps talking to the board (see
*Watchdog, heartbeat and lease* below). In a notebook, where you may pause between cells,
open with a longer lease (`EscTank.open(lease_s=120)`) or call `dev.keepalive(seconds)`.

Useful API:

| call | what it does |
|---|---|
| `dev.params` | `{name: ParamInfo}`, discovered with `list` (type, access, live, min, max, unit, enum, desc). `.value` is a cache; use `dev.get()` when it matters |
| `dev.get("freq")`, `dev.get("freq", "dt_hs")`, `dev.get()` | typed values: `float`/`int`/`bool`/enum name |
| `dev.set(freq=25e3, dt_hs=300)` / `dev.set({...})` | one atomic `set`. Checked first against type, range, read-only access and the deadtime floor. Raises `EscError(code)` |
| `dev.p.<name>` | read or write a single parameter |
| `dev.apply_baseline(**overrides)` | known-safe open-loop state (`SAFE_BASELINE`): `ctrl=off`, `fstart=0`, no slew limits, full sampling window, `dt_min=250`, `dt_hs=dt_ls=500` |
| `dev.telemetry()` | `t` as a typed dict (`faults` is an int, `state` is a str, `nan` stays `nan`). Unknown keys are kept |
| `dev.wait_settled(n_sweeps=2, timeout=5)` | blocks until `n` new sweeps with `sweep_ok=1` finish after the last `set()`/`start()`. Raises `EscMeasurementError` quickly if sweeps keep completing with an invalid fit |
| `dev.wave(raw=False)` | `Wave`: numpy columns, header (`dpos`, `epoch_ok` ...), `pos(col)` true sampling instants, `fit(col)`, `fit_tank(itank)`, `actual_metrics(itank, legs)` |
| `dev.keepalive(seconds)` | keep feeding the watchdog without API calls (long sleeps, slow instruments) |
| `dev.start()`, `dev.stop()`, `dev.clear()`, `dev.faults()`, `dev.cal()`, `dev.stats()`, `dev.reset()` | commands |
| `dev.stale`, `dev.recover()` | after an unexpected firmware reset: see *Firmware reset* below |
| `dev.events` / `dev.on_event(cb)` | asynchronous `!FAULT`, `!STATE`, `!BOOT` events |
| `dev.request("raw line")` | any protocol line; returns a `Response` with `.kv`, `.data` and `.payload`. Raw lines bypass the client-side checks |

Errors: `EscError.code` follows the spec (1 unknown command ... 9 busy) and `.name` gives
its meaning. `.local` is `True` when the client rejected the value before sending anything.
`EscFaultError` is code 7, which is also raised when the bridge faults during
`wait_settled`. `EscResetError` means the firmware rebooted behind your back,
`EscMeasurementError` that the tank-current fit stays invalid. Timeouts raise
`EscTimeoutError`, port problems `EscConnectionError`.

## CLI

```powershell
esc-tank info                      # or: python -m esc_tank info
esc-tank list dt                   # parameters matching "dt"
esc-tank get freq dt_hs dt_ls
esc-tank set freq=30000 dt_hs=400 dt_ls=400
esc-tank t                         # one telemetry snapshot
esc-tank start --set freq=30000 --watch 0.2      # runs until Ctrl-C / --duration, then stops
esc-tank wave --run --set freq=25000 --plot      # start, capture a sweep, stop, plot
esc-tank wave --run --csv wave.csv --png wave.png
esc-tank faults ; esc-tank clear
esc-tank topology full             # stop, then apply a leg preset (see Bridge topologies)
esc-tank shell                     # interactive: type protocol lines
esc-tank --mock shell              # same against the simulator
```

Every CLI run opens the port, does its job and then stops the bridge. Commands that switch
(`start`, `wave --run`) keep it running only while the command is active. In `esc-tank shell`
you type lines such as `set freq 25000 dt_hs 300`, `t`, `wave` or `fault`; `set` lines are
checked like `dev.set()` (ranges, deadtime floor, reset detection). Local commands are `:t`
(telemetry), `:w 0.2` (watch telemetry), `:p dt` (parameters), `:k 120` (keep the watchdog
fed for 120 s), `:recover` and `:q` (quit). **Ctrl-C at the prompt sends `stop`.** `!` events
print as they arrive. The shell's lease is 60 s (`--lease`): stay idle at the prompt longer
than that and the firmware stops the bridge (fault `comm`; `clear` + `start` resumes).

## Bridge topologies

The board has three half-bridge legs, A/B/C on terminals OUT1/OUT2/OUT3, with low-side
shunts only. Your tank is an ~80 uH coil and two 0.78 uF capacitors. How the capacitors
are wired sets the resonance; how many legs drive the tank sets the drive voltage.

| preset (`--topology`) | wiring | parameters | drive fundamental (peak) | f0 of your tank |
|---|---|---|---|---|
| `half` (default) | coil from OUT1 to the midpoint of the two caps; the caps go to VBUS and GND (split caps) | `leg_a=pwm`, B and C `off`, `itank_a=1`, `ref_leg=0` | 2·VBUS/pi | split = parallel for AC: 1.56 uF, **14.25 kHz**, Z0 = 7.16 ohm (default `--f0 14250`) |
| `half_b` | as `half`, on OUT2 | `leg_b=pwm`, A and C `off`, `inv_b=0`, `itank_b=1`, `ref_leg=1` | 2·VBUS/pi | 14.25 kHz, 7.16 ohm (default `--f0`) |
| `halflow` | coil and caps from OUT1 to OUT2 (the full-bridge wiring) | `leg_a=pwm`, `leg_b=low` (B's low side held on), `itank_a=1`, `itank_b=-1`, `ref_leg=0` | 2·VBUS/pi | caps in series: 0.39 uF, **28.5 kHz**, Z0 = 14.3 ohm (`--f0 28500`); caps in parallel: 14.25 kHz, 7.16 ohm |
| `full` | coil and caps from OUT1 to OUT2 | `leg_a=pwm`, `leg_b=pwm`, `inv_b=1`, `ps_ab=180`, `itank_a=1`, `itank_b=-1`, `ref_leg=0` | 4·VBUS/pi (× sin(ps_ab/2)) | as `halflow`: series 28.5 kHz / 14.3 ohm (`--f0 28500`), parallel 14.25 kHz / 7.16 ohm |
| `custom` | anything | nothing changed (the safe baseline still applies) | | |

Every preset except `custom` also sets `mode=phase` and zero leg phases
(`esc_tank.sweep.TOPOLOGIES`). A single 0.78 uF capacitor in series gives 20.15 kHz and
Z0 = 10.1 ohm (`--f0 20150`). Use `--set name=value ...` to set any other parameter
first, for example `--set samp_n=128 i_blank_ns=300`.

* **Half bridge for debugging.** `half`, or `half_b` for deadtime studies (leg A's low-side
  gate is driven from the slow PC13 pin, so leg B's edges are cleaner), or `halflow` when
  the tank is already wired as a full bridge (no rewiring, half the drive voltage).
* **Full bridge for the end game.** `full` doubles the drive voltage and allows
  phase-shift power control at a fixed frequency (see *Phase-shift mode* below).

Selecting a topology is a runtime setting, **never a reflash**: stop the bridge, apply the
preset (`esc-tank topology NAME`, `esc-tank set ...`, or a script's `--topology`), then
start again. `mode` and `inv_x` cannot change while switching (`ERR 6`). The scripts apply
their `--topology` (default `half`) on every run, after stopping; pass `--topology custom`
to keep legs you configured by hand.

```powershell
esc-tank topology full             # stops, applies the preset, prints the stored values
esc-tank start --set freq=40000 --duration 2
```

**Expected resonance `--f0`.** The scripts derive every frequency default you do not set
explicitly from `--f0` (default 14250 Hz: caps split or in parallel), with the ratios that
were tuned on the 14.25 kHz tank, clamped to the firmware's 3000..150000 Hz:

| script | option | default | at f0 = 14250 / 28500 Hz |
|---|---|---|---|
| `bode_sweep.py` | `--fstart` / `--fstop` | 2.1·f0 / 0.63·f0 | 29925 / 8978, 59850 / 17955 |
| `deadtime_scan.py` | `--freq` | 1.26·f0 | 17955, 35910 |
| `closed_loop_demo.py` | `--freq` (open loop) | 1.75·f0 (current, pll), 1.26·f0 (ps) | 24938 / 17955, 49875 / 35910 |
| `closed_loop_demo.py` | `--fmin` / `--fmax` | 1.12·f0 / 4.2·f0 | 15960 / 59850, 31920 / 119700 |

An explicit value always wins; the run summary prints the resolved values. **With the two
caps in series (the usual full-bridge wiring) pass `--f0 28500`.** Otherwise the defaults
are chosen for 14.25 kHz: a sweep starts at 29.9 kHz, right next to the 28.5 kHz
resonance, and the other scripts run *below* it (capacitive, hard switching, high
current). With `--topology full` or `halflow` and no `--f0`, the scripts print
`assuming tank resonance f0=14250 Hz (caps in parallel); pass --f0 28500 if the two caps are in series`.

## Bode sweep (with deadtime)

```powershell
cd host\scripts
python bode_sweep.py --mock                                   # dry run (a few seconds)
python bode_sweep.py --fstart 30000 --fstop 9000 --points 60 --imax 8   # half bridge, 14.25 kHz tank
python bode_sweep.py --dt 300,500,800,1600 --outer dt --imax 8   # one curve per deadtime
python bode_sweep.py --dt-hs 300,800 --dt-ls 300,800 --outer freq
python bode_sweep.py --topology full --f0 28500 --imax 8      # full bridge, caps in series: 59.9 -> 18 kHz
python bode_sweep.py --mock --topology full --f0 28500        # the same against a 0.39 uF simulated tank
```

Every script first puts the firmware into a known-safe state, whatever an earlier session
left in RAM (parameters survive until the MCU resets): `ctrl=off` (a left-over `ctrl=pi`
would own `freq`), `fstart=0` (a soft start below resonance would ramp through it), no
slew limits, full sampling window, deadtime floor `dt_min=250`. Then it applies
`--topology`, `--set` and the protection settings (`ocp_sw`, and `ocp_hw`/`vbus_max` when
`--ocp-hw`/`--vbus-max` are given). `--reset` resets the MCU first (all defaults).

For each point the script sets `freq` (and `dt_hs`/`dt_ls`), waits for clean sweeps,
records `f, i1, lag, lag_ref, irms, ipk, v1, z, power, icomm_r, icomm_f, vbus, t_ntc, ...`,
checks the limits and appends a row to `data/bode_<timestamp>.csv`. Rows are written as they are
measured, so an aborted run keeps its data. Extra columns: `meas_ok` (0 = the fit stayed
invalid or settling timed out; the row is kept with `nan` and `note` says why), `sp_ok`
(0 = the applied `f`/`dt`/`ph` differ from the setpoint) and `v1_act, lag_act, z_act` (see
*Measurement model*).

Frequency stepping is adaptive (`--no-adaptive` for a fixed grid):
- inside the resonance peak (`|lag| < --lag-band`, default 45 deg, i.e. the -3 dB band)
  the step is divided by `--refine` (default 4), so a high-Q tank gets several points
  across its bandwidth;
- once `i1` passes half of `--imax`, the next point is extrapolated from the last two and
  the step shortened so it stays below 0.9·imax. When that would need a step below 0.1 %,
  the row ends there ("stopped early") and the next deadtime row starts. The `--imax`
  abort and the firmware `ocp_sw` stay as backstops.

When it finishes it saves:
- `*.bode.png` with |Z| = v1/i1 and phase (= current lag) against f, one curve per deadtime;
  dashed: scope (fundamentals), dotted: impedance referred to the measured switch node.
- With several deadtimes, `*.icomm.png`, a heatmap of `icomm_r` against (f, deadtime). On
  the reference leg, `icomm_r < 0` (blue) means current flows into the switch node at the
  rising edge, so the node commutates by itself (ZVS). Red means hard switching.

The leg configuration comes from `--topology` (see *Bridge topologies*). With `halflow`
leg B's low side conducts all period, so the current is visible over the whole period.

### With an oscilloscope

```powershell
pip install -e host[scope]
python bode_sweep.py --scope rigol    --scope-resource "TCPIP0::192.168.1.50::INSTR" --scope-i-scale 10
python bode_sweep.py --scope keysight --scope-resource "USB0::0x2A8D::0x1797::MY12345678::INSTR"
python bode_sweep.py --scope json --scope-commands myscope.json --scope-resource ...
python bode_sweep.py --mock --scope mock                     # exercise the scope path offline
```

Wire CH1 to the switch node (half bridge) or across the bridge (full bridge, see below)
and CH2 to the coil current probe.
`--scope-i-scale` is the probe's A per displayed volt (1 if the scope already shows amperes).

**On a full bridge, measure V_AB = OUT1 - OUT2 with a differential probe** (or two probes on
OUT1 and OUT2 and a math channel CH1-CH3 for viewing). A single-ended probe on one node
sees only half the drive fundamental (2·VBUS/pi instead of 4·VBUS/pi), so a |Z| computed
from it reads half the real value. The scripts' scope |Z| uses CH1 (`--scope-wf v=1`): put
the differential probe there. With `halflow`, OUT2 sits at GND, so a single-ended probe on
OUT1 is V_AB.
By default (`--scope-wf v=1,i=2`) the script downloads both waveforms and computes the
fundamentals with a single-bin DFT at the switching frequency: `scope_z = |V1|/|I1|` and
`scope_lag` (current lag, same sign as telemetry `lag`). The peak-peak ratio is kept as
`scope_z_vpp`, but it is **not** |Z| when CH1 is a square wave (for a half bridge it is
`VBUS/(2·I1)` against `v1/i1 = 2·VBUS/(pi·I1)`, 21 % low). Before every point the vertical
scales are set from the device's `vbus` and `ipk` (`--no-scope-autorange` to disable),
so CH2 neither clips near resonance nor sits in the noise far from it. All scope keys are
written for every row (`nan` when a read failed), so a failed first read loses nothing.

The vendor templates (`rigol`, `siglent`, `keysight`, `tek`) are **starting points. Check
every command against your scope's programming manual.** Command syntax varies between
series and firmware versions, and so does the sign convention for phase. The `siglent`
template has no waveform download (its `WF?` format is binary): add `wf_*` commands with
`--scope json`, otherwise only `scope_z_vpp` is available.

## Deadtime scan

```powershell
python deadtime_scan.py --mock --freq 16000
python deadtime_scan.py --freq 18000 --dt-hs 300:1500:100 --dt-ls 300:1500:100 --imax 8   # half bridge, 14.25 kHz tank
python deadtime_scan.py --freq 18000 --dt-hs 300:2000:100 --symmetric --set samp_start=-20 samp_span=40
python deadtime_scan.py --freq 18000 --dt-hs 100:600:50 --symmetric --min-dt 100   # deliberately below 250 ns
python deadtime_scan.py --topology half_b --dt-hs 300:1500:100 --symmetric          # leg B (OUT2), 1.26·f0
```

Leg A's low-side gate is driven from the slow PC13 pin; for clean edges study leg B with
`--topology half_b` (split caps on OUT2; `ref_leg=1`, so `icomm_r/f` and `lag_ref` refer to
leg B, and its node is `vb` in the wave). Without `--freq` the scan runs at 1.26·f0.

This runs at a fixed frequency over a `dt_hs` × `dt_ls` grid. It saves a summary CSV, one
`wave` CSV per point in `<out>_waves/` (the header carries `dpos`, the per-column sampling
offsets), and heatmaps (or line plots for a 1-D scan) of `icomm_r`, `icomm_f`, `lag_act`
(or `lag`) and `|Z|`. Narrow the sampler window with `samp_start`/`samp_span` to zoom in on
an edge. In `va` (plotted at its true instants) you can see whether the node finished
commutating before the FET turned on. A deadtime that is too short gives partial ZVS. One
that is too long lets the current reverse and swing the node back.

Deadtimes below the firmware's `dt_min` (default 250 ns) are refused before anything is
sent. The floor comes from the gate drive (STL180N6F7 behind 33 ohm turns off in roughly
250-300 ns, plus ~105 ns driver delay); `--min-dt` lowers it deliberately.

## Closed loop

The firmware has a PI loop driven by `ctrl_*` parameters. While `ctrl=pi` and running, the
loop owns its actuator (`set freq` returns `ERR 6`), writes its output into the actuator
parameter (`get freq` shows it) and `ctrl=off` leaves the actuator where it is. The library
has presets for the recommended setups:

```python
# limits for the 14.25 kHz tank (caps split / in parallel); scale them with f0 otherwise
dev.current_by_freq(i_target=4.0, fmin=16e3, fmax=40e3)   # i1 by frequency, kp,ki < 0, fmin ABOVE resonance
dev.pll(lag_deg=30, fmin=15e3, fmax=40e3)                 # lag (phase lock) by frequency, kp,ki > 0
dev.ps_ab_control(i_target=3.0)                           # full bridge only, i1 by ps_ab, kp,ki > 0
dev.set(ctrl_sp=5.0)                                      # change the setpoint on the fly
dev.ctrl_off()
```

A missing `fmax`/`fmin`/`psmax`/`psmin` is filled from the actuator parameter's own range,
so both bounds are always sent explicitly (an early firmware rejected a single bound with
`ERR 4`; the current one reads 0 per side as "that side's own bound").

```powershell
python closed_loop_demo.py --mock                          # current mode, 3 A -> 5 A step
python closed_loop_demo.py --mode current --freq 25000 --fmin 16000 --sp1 3 --sp2 5 --imax 8   # 14.25 kHz tank
python closed_loop_demo.py --mode pll --sp1 70 --sp2 55
python closed_loop_demo.py --mode ps --topology full --f0 28500            # caps in series: open loop at 35.9 kHz
```

`--freq` is the open-loop start frequency (default 1.75·f0, 1.26·f0 for `ps`), `--fmin` and
`--fmax` the frequency limits (default 1.12·f0 and 4.2·f0); all follow `--f0` unless given.

The default gains are tuned on the mock, where the loop runs once per sweep (about 200 Hz).
On hardware, start with smaller `--kp/--ki` and increase them. The gain from frequency to
current changes by about 10× between resonance and 2·f_r. The firmware ZVS guard
(`zvs_lag_min`, `--zvs-lag-min`) pushes the frequency up whenever the lag drops too low.

### Phase-shift mode (full bridge)

`ps_ab < 180` shifts the two legs apart (`ph_a = (180-ps_ab)/2`, `ph_b = -(180-ps_ab)/2`,
with `inv_b=1`), so V_AB becomes a three-level wave with the fundamental
4·VBUS/pi·sin(ps_ab/2): power control at a fixed frequency.

* **It requires the `full` topology.** `dev.ps_ab_control()` raises a local `EscError`
  (code 8) unless the device has `leg_a=pwm leg_b=pwm inv_b=1`; on a half bridge `ps_ab`
  would only shift leg A's phase. `closed_loop_demo.py --mode ps` switches the default
  `--topology half` to `full` (and says so) and refuses `halflow`, `half_b` and `custom`.
* **Leg A is the critical leg.** Its rising edge sits alpha = (180-ps_ab)/2 after the zero
  crossing of the V_AB fundamental, so its high-side turn-on is ZVS only while the tank
  current lags V_AB by more than alpha. Leg B's edges come alpha early: it always gets ZVS
  when the load is inductive. The smaller `ps_ab`, the more lag leg A needs, so run the
  phase-shift loop well above resonance.
* **`lag_ref`** (telemetry, recorded by the scripts next to `lag`) is the phase by which the
  reference leg's current lags that leg's rising edge: `lag - alpha` for leg A
  (`ref_leg=0`, as in the `full` preset). `0 < lag_ref < 180` means ZVS.
* **Firmware ZVS guard.** With `ctrl_act=ps_ab` (as with `freq`) the guard judges `lag_ref`
  minus the deadtime bias against `zvs_lag_min` and raises a floor under `ps_ab` while it is
  too small. Keep `ref_leg=0` so it watches leg A (with `ref_leg=1` it would watch leg B
  and miss leg A's hard switching). See `../docs/protocol.md`.

`ctrl_act=duty_a` is half-bridge oriented: it only changes leg A's duty (`mode=duty`) and
has no ZVS guard. On a full bridge use `ps_ab` (or `freq`).

## Safety notes

* **Start above resonance at low VBUS.** Every script sweeps from high to low frequency by
  default, so it starts on the inductive (ZVS, low-current) side and approaches resonance
  from there. At resonance the current is only limited by R: with 24 V on a half bridge and
  R = 0.3 ohm (unloaded coil) that is about 50 A. Begin with a bench supply at 12 V and a
  current limit. "Above resonance" depends on the capacitor wiring: pass `--f0 28500` when
  the caps are in series (see *Bridge topologies*).
* **The full bridge doubles the drive.** 4·VBUS/pi instead of 2·VBUS/pi, so at the same
  frequency it drives about twice the current: about 100 A at 24 V on an unloaded coil at
  resonance (4·24/(pi·0.3)). Bring it up at low VBUS with a low `--imax`, after the half
  bridge (or `halflow` on the same wiring) behaves.
* **Current limits.** `--imax` aborts a script when `ipk` or `i1` goes over it (and the
  adaptive sweep stops each row before 0.9·imax). Each script also sets the firmware
  software trip `ocp_sw` to 1.5 × `imax`, which reacts within one sweep without the host.
  `ocp_hw` (hardware comparator, default 30 A) only senses current flowing *into* the
  switch node through the low-side shunt, with a trip accuracy of about ±5 A. While running, `i1=nan`
  with no current observations (`fit_n=0`) aborts too: the current is then unobservable.
  `--ocp-hw` [A] and `--vbus-max` [V] program `ocp_hw` and the bus over-voltage fault
  `vbus_max` (clamped to the device's ranges; by default the firmware values stay).
* **Capacitor voltage.** At resonance the capacitance sees about `i1 · Z0`. At 10 A that is
  ±72 V per cap with split or parallel caps (Z0 = 7.16 ohm) and ±143 V across a series
  pair (Z0 = 14.3 ohm, ±72 V per cap). With split caps and with `halflow` (on either cap
  wiring) this swing sits on a VBUS/2 DC bias. On a full bridge the current, and so the
  capacitor voltage, is about twice the half bridge's at the same VBUS. Check the
  capacitor ratings before raising VBUS.
* **Deadtime floor.** `dt_hs`/`dt_ls` below `dt_min` (250 ns) are rejected by the library
  and by the firmware. Lower `dt_min` only deliberately, in the same `set` as the short
  deadtime.
* **Watchdog, heartbeat and lease.** On connect the library sets `wdt_ms` (default 1000).
  A background thread pings every `wdt_ms/3` when nothing else is being sent, but only
  while the *lease* is fresh: every API call renews it for `lease_s` (default 10 s);
  `dev.keepalive(s)` extends it. So if your script hangs (a stuck instrument call, a
  deadlock, `input()`, an exception in a notebook cell outside a `with` block) or the
  process is ending, the heartbeat stops and the firmware stops the bridge with fault
  `comm` about `lease_s + wdt_ms` later; a pulled USB cable trips it after `wdt_ms`.
  `wdt_ms=0` turns the watchdog off; `lease_s=None` feeds it for as long as the process
  lives (not recommended). `wdt_ms` stays set in the firmware after you disconnect.
* **The bridge always stops.** Leaving `with EscTank.open() as dev:` (normally, by
  exception or by Ctrl-C) sends `stop`. So does `close()`. Dropping the last reference
  sends `stop` and releases the port immediately (no reference cycles); a `weakref.finalize`
  backstop does the same at interpreter exit. Prefer `with`/`close()` anyway. Connecting
  also sends `stop` first. Scripts catch Ctrl-C, stop the bridge and keep the partial CSV.
* **Firmware reset.** The MCU resets on its own independent watchdog, a brown-out, the
  reset button or reflashing, and comes back with defaults: `wdt_ms=0` (no comms
  watchdog), `ocp_sw=25`, default legs and `itank`. On an unexpected `!BOOT` the session is
  marked stale: `set()` and `start()` raise `EscResetError` until you call `dev.recover()`
  (re-reads parameters, re-arms `wdt_ms`) and re-apply your configuration. Scripts abort.
* Client-side checks reject values outside the `list` ranges before anything is sent. The
  firmware still has the final say on everything (ERR 4/6/7/8).

## Measurement model (what the numbers mean)

The board only has low-side shunts, so a leg's current can only be measured while its
low-side FET conducts. `wave` reports `nan` elsewhere, and within `i_blank_ns` after a
low-side turn-on. The firmware treats every valid (leg, sample) with `itank_x != 0` as one
observation `itank_x * i_x` at that channel's true sampling instant and fits the
fundamental by least squares (so with `halflow`, `fit_n` is about 1.5 × `samp_n`). That
gives `i1` (peak) and the fitted current used for `icomm_r/f` (the current out of the
reference leg's node at its rising and falling edge). `lag` is the phase of the **ideal
tank voltage** `sum(itank_x * v_x)` (0/VBUS square waves of the `pwm` legs, from the
commanded OCxREF edges, deadtime ignored) minus the phase of the current; positive means
inductive. `v1` is that voltage's fundamental, `z = v1/i1`, `power = 0.5·v1·i1·cos(lag)`.
Currents are positive when flowing **out** of the switch node. For ZVS you want
`icomm_r < 0` and `icomm_f > 0`. `lag_ref` is the same rising-edge information as a phase:
the reference leg's current lag behind that leg's rising edge (`icomm_r = -i1·sin(lag_ref)`,
ZVS while `0 < lag_ref < 180`). It equals `lag` on a half bridge and on a full bridge at
`ps_ab=180`, and differs by (180-ps_ab)/2 in phase-shift mode (`nan` on firmware without it).

Because `lag`/`z` refer to the ideal command, hard switching below resonance (the real
edge moves by up to the deadtime) shows up as a deadtime-dependent `lag` that is not the
tank. While VBUS is below about 16.5 V (the BEMF dividers clip at ~17 V) the scripts also
compute `v1_act, lag_act, z_act` from the measured switch-node voltages in `wave`
(`Wave.actual_metrics`), which do include the real edges.

The ADC converts the channels in sequence: `pos_deg` is the instant of the first rank and
the `wave` header's `dpos` gives each column's offset (the voltage ranks are ~9-15 deg late
at 18 kHz, several deadtimes). `Wave.pos(col)`, `Wave.fit(col)`, `Wave.fit_tank()` and the
wave plots use the true instants. `Wave.transient` is true when the sweep was taken before
the most recent `set` (`epoch_ok=0`).

## Adding a scope driver

There are two ways:

1. **JSON command map** for the built-in SCPI driver. Copy a template and override fields
   (`init`, `setup`, `queries`, `wf_*`, `vscale`). `{tdiv}`, `{freq}`, `{period}`, `{ch}` and
   `{vdiv}` are substituted:

   ```json
   {
     "base": "keysight",
     "setup": [":TIMebase:SCALe {tdiv:.6g}", ":ACQuire:TYPE AVERage", ":ACQuire:COUNt 16"],
     "queries": {"ch1_vpp": ":MEASure:VPP? CHANnel1", "ch2_vpp": ":MEASure:VPP? CHANnel3",
                 "phase_12": ":MEASure:PHASe? CHANnel1,CHANnel3"}
   }
   ```

   Then run `--scope json --scope-commands myscope.json --scope-resource ...`.

2. **Python class.** Any object with `setup(freq_hint: float) -> None` and
   `measure() -> dict[str, float]` (plus optional `close()`, `keys`, and a `levels=`
   keyword on `setup` for autoranging) satisfies `esc_tank.scope.Scope`:

   ```python
   from esc_tank.scope import tone_phasor
   class MyScope:
       def setup(self, freq_hint, levels=None): self.f = freq_hint; ...   # timebase, V/div
       def measure(self):
           t, v = self.grab(1); _, i = self.grab(2)           # your waveform download
           pv, pi = tone_phasor(t, v, self.f), tone_phasor(t, i, self.f)
           return {"wf_v_amp": abs(pv), "wf_i_amp": abs(pi), "wf_i_deg": np.degrees(np.angle(pi/pv))}
   ```

   Pass it to `esc_tank.sweep.measure_point(..., scope=MyScope())`, or add it to
   `esc_tank.scope.make_scope` so the scripts can select it.

## The simulator

`MockDevice` implements the protocol and mirrors the firmware's rules (`fw/dev_B-G431B-ESC1/src`):
the parameter table, all-or-nothing `set` with the cross checks (`vbus_min < vbus_max`,
`ctrl_min <= ctrl_max`, `dt_hs/dt_ls >= dt_min`), `ERR 6` for non-live and
controller-owned parameters, `ERR 9` for a second `start`, configuration epochs and
`sweep_ok`, the stacked-observation fit at true sampling instants (`dpos`), the PI
controller writing its actuator, faults, the watchdog and the `!BOOT`/`!FAULT`/`!STATE`
events. `tests/test_conformance.py` replays a request/reply table derived from the firmware
against it (and against the board with `ESC_TANK_PORT=COM3`, bridge unpowered). Its
physics is a series R-L-C tank fed by the legs' square waves, solved by superposing
harmonics up to the 31st, with deadtime and ZVS per edge via a switch-node capacitance
`c_node`. Knobs: `MockConfig(L, C, R, r_exp, vbus, c_node, noise_a, time_scale, virtual_dt,
wiring)`; `virtual_dt` advances simulated time per received line instead of the wall
clock (deterministic). In the scripts use `--mock-r`, `--mock-vbus`, `--mock-l` [H],
`--mock-c` [F] and `--mock-speed`. Without `--mock-c` the simulated C resonates with L
(80 uH or `--mock-l`) at `--f0`: C = 1/((2·pi·f0)²·L), so `--mock --topology full --f0 28500`
simulates the full bridge with the caps in series (0.39 uF). `dev.mock.truth()` returns the exact model values, `dev.mock.simulate_reset()` an
unexpected MCU reset.

## Tests and checks

```powershell
cd host
python -m pytest -q        # ~30 s, never touches the serial port (except loop://)
python -m ruff check .
python -m mypy
```
