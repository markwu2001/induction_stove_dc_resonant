#!/usr/bin/env python3
"""Bode sweep of the resonant tank (optionally over several deadtimes).

For every point: set freq (and deadtime), wait for clean sweeps, record telemetry
(f, i1, lag, lag_ref, irms, ipk, v1, z, power, icomm_r, icomm_f, vbus, t_ntc, ...), the impedance
referred to the measured switch node (v1_act, lag_act, z_act; VBUS < ~16.5 V) and optional
scope measurements. Rows are appended to the CSV immediately, so an aborted run keeps its
data. The bridge is always stopped at the end, on abort and on Ctrl-C.

Default direction is HIGH -> LOW frequency: start on the safe (inductive, ZVS, low
current) side above resonance and approach resonance from there. The step adapts: it is
refined (--refine) while |lag| < --lag-band (inside the resonance peak), and once i1 passes
half of --imax the next point is extrapolated so that it stays below 0.9*imax; when that
needs a step below 0.1 % the row ends there ("stopped") and the next deadtime row starts.
The --imax abort and the firmware ocp_sw (programmed from --imax) remain as backstops.
Use --no-adaptive for a fixed grid.

The default range is 2.1*f0 -> 0.63*f0 around the expected tank resonance --f0 (default
14250 Hz, caps split/in parallel: 29925 -> 8978 Hz). With the two caps in series (typical
full-bridge wiring) pass --f0 28500.

Every run starts from a known-safe state (ctrl=off, no soft start/slew, dt_min=250 ns ...),
whatever an earlier session left in the firmware; add --reset for full defaults.

Examples::

    python bode_sweep.py --mock                                   # dry run
    python bode_sweep.py --fstart 30000 --fstop 9000 --points 60 --imax 8
    python bode_sweep.py --dt 300,500,800,1600 --outer dt         # one curve per deadtime
    python bode_sweep.py --topology full --f0 28500 --imax 8      # full bridge, caps in series
    python bode_sweep.py --scope rigol --scope-resource TCPIP0::192.168.1.50::INSTR --scope-i-scale 10
"""
from __future__ import annotations

import argparse
import itertools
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
    add_scope_args,
    add_scope_z,
    check_deadtimes,
    fmt_row,
    limits_from,
    open_device,
    out_path,
    prepare,
    print_tank_note,
    resolve_f0,
    scope_from,
    setup_logging,
)

from esc_tank.sweep import (
    CsvLog,
    FreqStepper,
    SafetyAbort,
    measure_point,
    parse_list,
    read_csv,
)

PROGRESS_KEYS = ("f", "dt_hs", "dt_ls", "i1", "ipk", "lag", "z", "icomm_r", "icomm_f")
#: Frequency defaults as multiples of --f0 (30000 / 9000 Hz for the 14.25 kHz tank).
F0_RATIOS = {"fstart": 2.1, "fstop": 0.63}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_argument_group("sweep")
    g.add_argument("--fstart", type=float, default=None, help="first frequency [Hz] (default 2.1*f0, above resonance)")
    g.add_argument("--fstop", type=float, default=None, help="last frequency [Hz] (default 0.63*f0)")
    g.add_argument("--points", type=int, default=41, help="nominal number of points (coarse step)")
    g.add_argument("--lin", action="store_true", help="linear spacing (default log)")
    g.add_argument("--no-adaptive", action="store_true", help="fixed grid: no refinement, no predictive stop")
    g.add_argument("--refine", type=int, default=4, help="step divisor near resonance (|lag| < --lag-band)")
    g.add_argument("--lag-band", type=float, default=45.0, help="refine while |lag| is below this [deg]")
    g.add_argument("--dt", default="", help="deadtimes for both dt_hs and dt_ls [ns], e.g. 300,500,800 or 300:1500:200")
    g.add_argument("--dt-hs", default="", help="dt_hs list [ns] (grid with --dt-ls)")
    g.add_argument("--dt-ls", default="", help="dt_ls list [ns] (grid with --dt-hs)")
    g.add_argument("--outer", choices=("dt", "freq"), default="dt",
                   help="outer loop: dt (full freq sweep per deadtime) or freq (all deadtimes per frequency)")
    g.add_argument("--no-restart", action="store_true",
                   help="with --outer dt: keep running between rows instead of stop/start (frequency jumps back up)")
    g.add_argument("--actual", choices=("auto", "on", "off"), default="auto",
                   help="v1_act/lag_act/z_act from the measured switch node (auto: while VBUS < 16.5 V)")
    add_device_args(ap)
    add_safety_args(ap)
    add_scope_args(ap)
    add_output_args(ap, "bode")
    return ap


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse and fill the frequency defaults not given explicitly from --f0."""
    a = build_parser().parse_args(argv)
    resolve_f0(a, F0_RATIOS)
    return a


def dt_pairs(a: argparse.Namespace) -> list[tuple[float | None, float | None]]:
    if a.dt:
        return [(d, d) for d in parse_list(a.dt)]
    hs, ls = parse_list(a.dt_hs), parse_list(a.dt_ls)
    if hs or ls:
        return list(itertools.product(hs or [None], ls or [None]))
    return [(None, None)]


def setpoints(f: float, pair: tuple[float | None, float | None]) -> dict[str, float]:
    sp = {"freq": float(f)}
    if pair[0] is not None:
        sp["dt_hs"] = pair[0]
    if pair[1] is not None:
        sp["dt_ls"] = pair[1]
    return sp


def dt_label(pair: tuple[float | None, float | None]) -> str:
    hs, ls = pair
    if hs is None and ls is None:
        return "dev"
    if hs == ls:
        return f"{hs:g}"
    return f"{'-' if hs is None else f'{hs:g}'}/{'-' if ls is None else f'{ls:g}'}"


def make_stepper(a: argparse.Namespace) -> FreqStepper:
    if a.no_adaptive:
        return FreqStepper(a.fstart, a.fstop, a.points, log_spacing=not a.lin, imax=None, refine=1, lag_band=0.0)
    return FreqStepper(a.fstart, a.fstop, a.points, log_spacing=not a.lin, imax=a.imax,
                       refine=a.refine, lag_band=a.lag_band)


def run(a: argparse.Namespace) -> tuple[Path, int]:
    """Do the sweep; returns (csv path, exit status)."""
    pairs = dt_pairs(a)
    check_deadtimes([v for p in pairs for v in p], a)
    path = out_path(a.out, "bode")
    limits = limits_from(a)
    actual = {"auto": "auto", "on": True, "off": False}[a.actual]
    status = 0
    print_tank_note(a)
    print(f"bode sweep: {a.fstart:.0f}->{a.fstop:.0f} Hz (f0 {a.f0:g} Hz), ~{a.points} points"
          f"{'' if a.no_adaptive else ' (adaptive)'} x {len(pairs)} deadtime(s) -> {path}")
    with open_device(a) as dev, CsvLog(path) as log:
        scope = scope_from(a, dev)
        t0 = time.monotonic()
        i = 0

        def point(f: float, pair: tuple[float | None, float | None], row_id: int) -> dict:
            nonlocal i
            row = measure_point(
                dev, setpoints(f, pair), n_sweeps=a.settle_sweeps, timeout=a.settle_timeout, limits=limits,
                scope=scope, scope_i_scale=a.scope_i_scale, actual=actual,
                extra={"idx": i, "row": row_id, "dt_ns": dt_label(pair)}, t0=t0,
            )
            add_scope_z(row, a.scope_i_scale)
            log.write(row)
            i += 1
            print(f"[{i:3d}] {fmt_row(row, PROGRESS_KEYS)}", flush=True)
            return row

        try:
            prepare(dev, a)
            dev.set(setpoints(a.fstart, pairs[0]))
            dev.assert_open_loop()
            dev.start()
            if a.outer == "dt":
                for row_id, pair in enumerate(pairs):
                    if row_id and not a.no_restart:
                        dev.stop()
                        dev.set(setpoints(a.fstart, pair))
                        dev.assert_open_loop()
                        dev.start()
                    st = make_stepper(a)
                    for f in st:
                        row = point(f, pair, row_id)
                        st.report(f, row["i1"], row["lag"])
                    if st.stopped:
                        print(f"row dt={dt_label(pair)}: stopped early - {st.stopped}", flush=True)
            else:
                st = make_stepper(a)
                for f in st:
                    rows = [point(f, pair, k) for k, pair in enumerate(pairs)]
                    i1s = [r["i1"] for r in rows if isinstance(r["i1"], float) and math.isfinite(r["i1"])]
                    lags = [r["lag"] for r in rows if isinstance(r["lag"], float) and math.isfinite(r["lag"])]
                    st.report(f, max(i1s) if i1s else math.nan, min(lags, key=abs) if lags else math.nan)
                if st.stopped:
                    print(f"sweep stopped early - {st.stopped}", flush=True)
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
                dev.stop()
            except DEVICE_ERRORS as e:  # the `with` block still tries an unacknowledged stop
                print(f"ERROR: stop failed: {e}", file=sys.stderr)
                status = status or 2
            finally:
                if hasattr(scope, "close"):
                    scope.close()
    print(f"{log.rows} points written to {path}")
    return path, status


def plot(path: Path, show: bool) -> list[Path]:
    import matplotlib

    if not show:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from esc_tank.plotting import plot_bode, plot_heatmap

    rows = read_csv(path)
    if not rows:
        return []
    outs = [path.with_suffix(".bode.png")]
    plot_bode(rows, group_key="dt_ns", group_label="dt", path=outs[0])
    groups = {str(r.get("dt_ns")) for r in rows}
    if len(groups) > 1:
        outs.append(path.with_suffix(".icomm.png"))
        fig = plot_heatmap(rows, "freq_set", "dt_ns", "icomm_r", diverging=True, log_x=True,
                           xlabel="frequency setpoint [Hz]", ylabel="deadtime [ns]",
                           zlabel="icomm_r [A]  (< 0: ZVS on rising edge)")
        fig.axes[0].set_title("Tank current at the reference rising edge (ZVS margin)")
        fig.savefig(outs[-1], dpi=130, facecolor="white", bbox_inches="tight")
    for o in outs:
        print(f"wrote {o}")
    if show:
        plt.show()
    return outs


def main(argv: list[str] | None = None) -> int:
    a = parse_args(argv)
    setup_logging(a.verbose)
    path, status = run(a)
    if not a.no_plot and path.exists():
        plot(path, a.show)
    if path.exists():
        rows = read_csv(path)
        z = [(r["z"], r["f"]) for r in rows if isinstance(r.get("z"), float) and math.isfinite(r["z"])]
        if z:
            zmin, fmin = min(z)
            print(f"min |Z| of the measured points = {zmin:.4g} ohm at f = {fmin:.6g} Hz")
    return status


if __name__ == "__main__":
    sys.exit(main())
