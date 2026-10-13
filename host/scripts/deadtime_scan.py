#!/usr/bin/env python3
"""Deadtime scan at a fixed frequency: grid of dt_hs x dt_ls.

Per point: set dt_hs/dt_ls, wait for clean sweeps, record telemetry (icomm_r/icomm_f,
i1, lag, z, ...) and save a ``wave`` snapshot (one CSV per point, with the per-channel
sampling offsets ``dpos`` in its header) so the switching transitions can be inspected
afterwards (narrow the sampler window with ``--set samp_start=-20 samp_span=40`` to zoom
into the rising edge). From the same snapshot the impedance referred to the MEASURED
switch-node voltage is computed (``v1_act``, ``lag_act``, ``z_act``; VBUS < ~16.5 V, where
the BEMF dividers do not clip) - telemetry ``lag``/``z`` refer to the ideal command and do
not see the deadtime shift of the real edges.

ZVS reading: on the reference leg, ``icomm_r < 0`` (current flowing into the switch node
at the rising edge) and ``icomm_f > 0`` mean the node commutates by itself during the
deadtime. Too short a deadtime -> partial ZVS; too long -> the current reverses inside the
deadtime and the node swings back (visible in the wave snapshot of va, vb with half_b).

Leg A's low-side gate is driven from the slow PC13 pin; for clean edges study leg B with
``--topology half_b`` (split-capacitor half bridge on OUT2, ref_leg=1).

The default frequency is 1.26*f0 (17955 Hz for the default --f0 14250, above
resonance); pass --f0 28500 when the two caps are in series.

Deadtimes below the firmware floor ``dt_min`` (250 ns) are refused; pass ``--min-dt`` to
lower the floor deliberately (shoot-through risk - check the gate drive first).

Examples::

    python deadtime_scan.py --mock --freq 16000
    python deadtime_scan.py --freq 18000 --dt-hs 300:1500:100 --dt-ls 300:1500:100 --imax 8
    python deadtime_scan.py --freq 18000 --dt-hs 300:2000:100 --symmetric
    python deadtime_scan.py --topology half_b --dt-hs 300:1500:100 --symmetric   # leg B (OUT2)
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

from esc_tank.sweep import ACTUAL_FIELDS, CsvLog, SafetyAbort, measure_point, parse_list, read_csv

PROGRESS_KEYS = ("dt_hs", "dt_ls", "i1", "lag", "lag_act", "z", "icomm_r", "icomm_f")
#: Frequency default as a multiple of --f0 (18000 Hz for the 14.25 kHz tank).
F0_RATIOS = {"freq": 1.26}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_argument_group("scan")
    g.add_argument("--freq", type=float, default=None,
                   help="switching frequency [Hz] (default 1.26*f0; keep above resonance)")
    g.add_argument("--dt-hs", default="300:1500:200", help="dt_hs values [ns] (list or start:stop:step)")
    g.add_argument("--dt-ls", default="", help="dt_ls values [ns] (default: same as --dt-hs)")
    g.add_argument("--symmetric", action="store_true", help="only dt_hs == dt_ls (1-D scan)")
    g.add_argument("--no-waves", action="store_true", help="do not save wave snapshots (and no *_act columns)")
    add_device_args(ap)
    add_safety_args(ap)
    add_scope_args(ap)
    add_output_args(ap, "deadtime")
    return ap


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse and fill the frequency default (if not given explicitly) from --f0."""
    a = build_parser().parse_args(argv)
    resolve_f0(a, F0_RATIOS)
    return a


def run(a: argparse.Namespace) -> tuple[Path, int, bool]:
    hs = parse_list(a.dt_hs)
    ls = parse_list(a.dt_ls) if a.dt_ls else hs
    pairs = [(h, h) for h in hs] if a.symmetric else list(itertools.product(hs, ls))
    check_deadtimes([*hs, *ls], a)
    path = out_path(a.out, "deadtime")
    wave_dir = path.with_suffix("")
    wave_dir = wave_dir.parent / f"{wave_dir.name}_waves"
    if not a.no_waves:
        wave_dir.mkdir(parents=True, exist_ok=True)
    limits = limits_from(a)
    status = 0
    print_tank_note(a)
    print(f"deadtime scan at {a.freq:g} Hz (f0 {a.f0:g} Hz, {a.topology}): {len(pairs)} points -> {path}")
    with open_device(a) as dev, CsvLog(path) as log:
        scope = scope_from(a, dev)
        try:
            prepare(dev, a)
            dev.set(freq=a.freq, dt_hs=pairs[0][0], dt_ls=pairs[0][1])
            dev.assert_open_loop()
            dev.start()
            itank, legs = dev.leg_config()
            t0 = time.monotonic()
            for i, (h, lo) in enumerate(pairs):
                row = measure_point(dev, {"freq": a.freq, "dt_hs": h, "dt_ls": lo}, n_sweeps=a.settle_sweeps,
                                    timeout=a.settle_timeout, limits=limits, scope=scope,
                                    scope_i_scale=a.scope_i_scale, actual=False, extra={"idx": i}, t0=t0)
                add_scope_z(row, a.scope_i_scale)
                row["wave_file"] = ""
                if not a.no_waves:
                    w = dev.wave()
                    wf = wave_dir / f"wave_{i:03d}_hs{h:g}_ls{lo:g}.csv"
                    w.to_csv(wf)
                    row["wave_file"] = str(wf.name)
                    if row.get("meas_ok"):
                        m = w.actual_metrics(itank, legs)
                        for k in ACTUAL_FIELDS:
                            row[k] = m[k]
                log.write(row)
                print(f"[{i + 1:3d}/{len(pairs)}] {fmt_row(row, PROGRESS_KEYS)}", flush=True)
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
    print(f"{log.rows} points written to {path}" + ("" if a.no_waves else f", waves in {wave_dir}"))
    return path, status, a.symmetric or len(set(ls)) == 1 or len(set(hs)) == 1


def plot(path: Path, show: bool, one_d: bool) -> list[Path]:
    import matplotlib

    if not show:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from esc_tank.plotting import CATEGORICAL, INK2, _col, _style, plot_heatmap

    rows = read_csv(path)
    if not rows:
        return []
    out = path.with_suffix(".png")
    has_act = any(math.isfinite(v) for v in _col(rows, "lag_act"))
    lag_key = "lag_act" if has_act else "lag"
    lag_label = "lag_act [deg] (measured node)" if has_act else "lag [deg] (ideal command)"
    panels = (("icomm_r", True, "icomm_r [A] (<0: ZVS rising)"), ("icomm_f", True, "icomm_f [A] (>0: ZVS falling)"),
              (lag_key, False, lag_label), ("z", False, "|Z| [ohm]"))
    fig, axes = plt.subplots(2, 2, figsize=(11, 8), constrained_layout=True)
    if one_d:
        hs_vary = len({r["dt_hs_set"] for r in rows}) > 1
        xk = "dt_hs_set" if hs_vary else "dt_ls_set"
        x = _col(rows, xk)
        for ax, (key, _, label), c in zip(axes.flat, panels, CATEGORICAL):
            ax.plot(x, _col(rows, key), color=c, lw=2, marker="o", ms=4)
            if key == "lag_act":
                ax.plot(x, _col(rows, "lag"), color=INK2, lw=1.2, ls="--", label="lag (ideal command)")
                ax.legend(frameon=False, fontsize=8)
            ax.set_xlabel(f"{xk.replace('_set', '')} [ns]")
            ax.set_ylabel(label)
            if key.startswith("icomm"):
                ax.axhline(0, color="#c3c2b7", lw=1)
            _style(ax)
    else:
        for ax, (key, div, label) in zip(axes.flat, panels):
            plot_heatmap(rows, "dt_hs_set", "dt_ls_set", key, ax=ax, diverging=div,
                         xlabel="dt_hs [ns]", ylabel="dt_ls [ns]", zlabel=label)
    fig.suptitle(f"deadtime scan at {rows[0].get('freq_set', float('nan')):g} Hz")
    fig.savefig(out, dpi=130, facecolor="white", bbox_inches="tight")
    print(f"wrote {out}")
    if show:
        plt.show()
    return [out]


def main(argv: list[str] | None = None) -> int:
    a = parse_args(argv)
    setup_logging(a.verbose)
    path, status, one_d = run(a)
    if not a.no_plot and path.exists():
        plot(path, a.show, one_d)
    return status


if __name__ == "__main__":
    sys.exit(main())
