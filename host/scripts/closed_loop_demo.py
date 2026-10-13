#!/usr/bin/env python3
"""Closed-loop demo: start open loop, enable a PI preset, log a setpoint step.

Modes (map onto the firmware ``ctrl_*`` parameters, see EscTank presets):

* ``current`` - i1 regulated by frequency (half bridge). kp, ki < 0. ``--fmin`` must be
  ABOVE resonance; the firmware ZVS guard (``zvs_lag_min``) pushes f up if lag gets small.
* ``pll``     - current lag regulated by frequency (phase lock near resonance). kp, ki > 0.
* ``ps``      - i1 regulated by ps_ab on a full bridge at fixed frequency. kp, ki > 0.
  Needs ``--topology full`` (the default half is switched to full; halflow, half_b and
  custom are refused).

Frequencies not given explicitly follow the expected tank resonance ``--f0`` (default
14250 Hz, caps split/in parallel; pass 28500 when the two caps are in series): open loop
at 1.75*f0 (current/pll) or 1.26*f0 (ps), ``--fmin`` 1.12*f0, ``--fmax`` 4.2*f0.

Telemetry is polled as fast as ``--log-dt`` allows and written to CSV; the plot shows the
measurement against the setpoint and the actuator. Starts from a known-safe open-loop
state (ctrl=off, no soft start/slew, ...) whatever an earlier session left in the firmware,
and always ends with stop + ctrl=off.

Examples::

    python closed_loop_demo.py --mock
    python closed_loop_demo.py --mode current --freq 25000 --fmin 16000 --sp1 3 --sp2 5 --imax 8
    python closed_loop_demo.py --mode pll --sp1 70 --sp2 55 --fmin 15000 --fmax 40000
    python closed_loop_demo.py --mode ps --topology full --f0 28500 --sp1 2 --sp2 4   # caps in series
"""
from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _common import (
    DEVICE_ERRORS,
    add_device_args,
    add_output_args,
    add_safety_args,
    limits_from,
    open_device,
    out_path,
    prepare,
    print_tank_note,
    resolve_f0,
    setup_logging,
)

from esc_tank.sweep import CsvLog, SafetyAbort, check_limits, read_csv

DEFAULTS = {  # mode: (sp1, sp2, kp, ki, meas key, actuator key, open-loop freq / f0)
    "current": (3.0, 5.0, -100.0, -10000.0, "i1", "f", 1.75),  # 25 kHz for the 14.25 kHz tank
    "pll": (70.0, 55.0, 5.0, 1000.0, "lag", "f", 1.75),
    "ps": (2.0, 4.0, 2.0, 400.0, "i1", "ctrl_u", 1.26),  # 18 kHz
}
#: --fmin / --fmax defaults as multiples of --f0 (16 / 60 kHz for the 14.25 kHz tank).
FMIN_RATIO, FMAX_RATIO = 1.12, 4.2
LOG_KEYS = ("f", "i1", "lag", "lag_ref", "irms", "ipk", "z", "power", "icomm_r", "icomm_f", "ctrl_u", "ph_a", "ph_b",
            "vbus", "t_ntc", "sweep", "sweep_ok", "state")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_argument_group("control")
    g.add_argument("--mode", choices=sorted(DEFAULTS), default="current")
    g.add_argument("--freq", type=float, default=None,
                   help="open-loop start frequency [Hz], above resonance (default 1.75*f0; 1.26*f0 for ps)")
    g.add_argument("--ps0", type=float, default=60.0, help="open-loop ps_ab for --mode ps [deg]")
    g.add_argument("--sp1", type=float, default=None, help="first setpoint (A or deg)")
    g.add_argument("--sp2", type=float, default=None, help="setpoint after the step")
    g.add_argument("--kp", type=float, default=None)
    g.add_argument("--ki", type=float, default=None)
    g.add_argument("--fmin", type=float, default=None,
                   help="actuator min [Hz] (current/pll, default 1.12*f0); keep above resonance")
    g.add_argument("--fmax", type=float, default=None, help="actuator max [Hz] (current/pll, default 4.2*f0)")
    g.add_argument("--zvs-lag-min", type=float, default=None, help="ZVS guard [deg] (firmware default 10)")
    g.add_argument("--t-step", type=float, default=1.5, help="time of the setpoint step [s]")
    g.add_argument("--duration", type=float, default=3.0, help="total closed-loop time [s]")
    g.add_argument("--log-dt", type=float, default=0.005, help="telemetry poll interval [s]")
    add_device_args(ap)
    add_safety_args(ap)
    add_output_args(ap, "closed_loop")
    return ap


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse and fill the frequencies not given explicitly from --f0."""
    a = build_parser().parse_args(argv)
    resolve_f0(a, {"freq": DEFAULTS[a.mode][6], "fmin": FMIN_RATIO, "fmax": FMAX_RATIO})
    return a


def check_topology(a: argparse.Namespace) -> None:
    """--mode ps acts on the A-B full bridge: half is switched to full, anything else refused."""
    if a.mode != "ps" or a.topology == "full":
        return
    if a.topology == "half":
        print("--mode ps needs the A-B full bridge: using --topology full instead of half", flush=True)
        a.topology = "full"
        return
    raise SystemExit(f"--mode ps needs the A-B full bridge (--topology full: leg_a/leg_b pwm, inv_b=1), "
                     f"not --topology {a.topology}")


def enable(dev, a: argparse.Namespace, sp: float, kp: float, ki: float) -> None:
    if a.mode == "current":
        dev.current_by_freq(sp, kp, ki, fmin=a.fmin, fmax=a.fmax, zvs_lag_min=a.zvs_lag_min)
    elif a.mode == "pll":
        dev.pll(sp, kp, ki, fmin=a.fmin, fmax=a.fmax, zvs_lag_min=a.zvs_lag_min)
    else:
        dev.ps_ab_control(sp, kp, ki, zvs_lag_min=a.zvs_lag_min)


def run(a: argparse.Namespace) -> tuple[Path, int]:
    sp1, sp2, kp, ki, meas, _act, _ratio = DEFAULTS[a.mode]
    sp1 = sp1 if a.sp1 is None else a.sp1
    sp2 = sp2 if a.sp2 is None else a.sp2
    kp = kp if a.kp is None else a.kp
    ki = ki if a.ki is None else a.ki
    check_topology(a)
    if a.mode != "ps" and a.fmin >= a.fmax:
        raise SystemExit(f"--fmin {a.fmin:g} Hz must be below --fmax {a.fmax:g} Hz")
    path = out_path(a.out, "closed_loop")
    limits = limits_from(a)
    status = 0
    print_tank_note(a)
    span = "" if a.mode == "ps" else f", f {a.fmin:g}..{a.fmax:g} Hz"
    print(f"closed loop ({a.mode}, {a.topology}): open loop at {a.freq:g} Hz (f0 {a.f0:g} Hz){span}, "
          f"{meas} sp {sp1:g} -> {sp2:g} at t={a.t_step:g}s, kp={kp:g} ki={ki:g} -> {path}")
    with open_device(a) as dev, CsvLog(path) as log:
        try:
            prepare(dev, a)
            dev.set(freq=a.freq)
            if a.mode == "ps":
                dev.set(ps_ab=a.ps0)
            dev.assert_open_loop()
            dev.start()
            tel = dev.wait_settled()
            check_limits(tel, limits)
            print(f"open loop: f={tel['f']:.6g} Hz i1={tel['i1']:.4g} A lag={tel['lag']:.4g} deg")
            enable(dev, a, sp1, kp, ki)
            t0 = time.monotonic()
            sp = sp1
            stepped = False
            while (t := time.monotonic() - t0) < a.duration:
                if not stepped and t >= a.t_step:
                    dev.set(ctrl_sp=sp2)
                    sp, stepped = sp2, True
                tel = dev.telemetry()
                row = {"time_s": time.monotonic() - t0, "ctrl_sp": sp}
                row.update({k: tel.get(k, math.nan) for k in LOG_KEYS})
                log.write(row)
                check_limits(tel, limits)
                time.sleep(a.log_dt)
            print(f"final: f={tel['f']:.6g} Hz {meas}={tel[meas]:.4g} (sp {sp:g}) ctrl_u={tel.get('ctrl_u')}")
        except SafetyAbort as e:
            print(f"ABORT: {e}", file=sys.stderr)
            status = 1
        except DEVICE_ERRORS as e:
            print(f"ERROR: {e}", file=sys.stderr)
            status = 2
        except KeyboardInterrupt:
            print("interrupted - stopping", file=sys.stderr)
            status = 130
        finally:
            try:
                dev.stop()  # stop first, then disable the loop (the actuator stays where it is)
                dev.ctrl_off()
            except DEVICE_ERRORS as e:  # the `with` block still tries an unacknowledged stop
                print(f"ERROR: stop/ctrl_off failed: {e}", file=sys.stderr)
                status = status or 2
    print(f"{log.rows} samples written to {path}")
    return path, status


def plot(path: Path, show: bool, mode: str) -> Path | None:
    import matplotlib

    if not show:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from esc_tank.plotting import plot_step

    rows = read_csv(path)
    if not rows:
        return None
    _, _, _, _, meas, act, _ = DEFAULTS[mode]
    out = path.with_suffix(".png")
    labels = {"i1": "i1 [A]", "lag": "lag [deg]", "f": "f [Hz]", "ctrl_u": "ps_ab [deg] (ctrl_u)"}
    plot_step(rows, meas, act, meas_label=labels.get(meas), act_label=labels.get(act), path=out)
    print(f"wrote {out}")
    if show:
        plt.show()
    return out


def main(argv: list[str] | None = None) -> int:
    a = parse_args(argv)
    setup_logging(a.verbose)
    path, status = run(a)
    if not a.no_plot and path.exists():
        plot(path, a.show, a.mode)
    return status


if __name__ == "__main__":
    sys.exit(main())
