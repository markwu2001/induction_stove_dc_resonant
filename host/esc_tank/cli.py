"""Command line interface: ``esc-tank`` / ``python -m esc_tank``.

Every invocation opens the port, does its job and closes it again - and closing always
sends ``stop``. Commands that need the bridge running (``start``, ``wave --run``) keep it
running only while the command is active (Ctrl-C ends it). For interactive work use
``esc-tank shell`` or Python (see README).

The firmware watchdog is fed only while the program keeps talking to the board (lease,
``--lease``): ``esc-tank shell`` left idle at the prompt longer than the lease lets the
firmware stop the bridge (fault ``comm``; ``clear`` + ``start`` to resume).
"""
from __future__ import annotations

import argparse
import logging
import math
import sys
import time
from collections.abc import Sequence
from typing import Any

from .device import DEFAULT_LEASE_S, EscTank, ParamInfo
from .protocol import EscConnectionError, EscError, EscTimeoutError, Event
from .sweep import TOPOLOGIES, apply_topology

DEFAULT_KEYS = ("state", "f", "i1", "lag", "irms", "ipk", "z", "power", "icomm_r", "icomm_f",
                "vbus", "t_ntc", "sweep", "sweep_ok")


# --------------------------------------------------------------------------- formatting


def fmt(v: Any, width: int = 0) -> str:
    """Compact value formatting for tables."""
    if isinstance(v, bool):
        s = "1" if v else "0"
    elif isinstance(v, int):
        s = str(v)
    elif isinstance(v, float):
        s = "nan" if math.isnan(v) else f"{v:.5g}"
    else:
        s = str(v)
    return s.rjust(width) if width else s


def print_table(rows: Sequence[Sequence[Any]], header: Sequence[str]) -> None:
    cells = [[fmt(c) for c in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in cells)) if cells else len(h) for i, h in enumerate(header)]
    print("  ".join(h.ljust(w) for h, w in zip(header, widths)))
    for r in cells:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)))


def print_kv(d: dict[str, Any]) -> None:
    w = max((len(k) for k in d), default=0)
    for k, v in d.items():
        print(f"{k.ljust(w)}  {fmt(v)}")


class TelemetryPrinter:
    """Prints telemetry rows with a header every ``every`` lines."""

    def __init__(self, keys: Sequence[str], every: int = 20):
        self.keys = list(keys)
        self.every = every
        self.n = 0
        self.widths = [max(9, len(k)) for k in self.keys]

    def row(self, tel: dict[str, Any]) -> None:
        if self.n % self.every == 0:
            print("  ".join(k.rjust(w) for k, w in zip(self.keys, self.widths)))
        print("  ".join(fmt(tel.get(k, "-"), w) for k, w in zip(self.keys, self.widths)), flush=True)
        self.n += 1


def _keys(s: str | None) -> list[str]:
    return [k.strip() for k in s.split(",") if k.strip()] if s else list(DEFAULT_KEYS)


# --------------------------------------------------------------------------- commands


def cmd_info(dev: EscTank, a: argparse.Namespace) -> int:
    print_kv(dev.info())
    return 0


def cmd_ping(dev: EscTank, a: argparse.Namespace) -> int:
    rtts = [dev.ping() for _ in range(a.count)]
    print(f"pong: min {min(rtts)*1e3:.2f} ms, max {max(rtts)*1e3:.2f} ms over {len(rtts)}")
    return 0


def cmd_list(dev: EscTank, a: argparse.Namespace) -> int:
    rows = []
    for p in dev.params.values():
        if a.filter and a.filter not in p.name:
            continue
        rng = "|".join(p.enum) if p.enum else (
            f"{p.min:g}..{p.max:g}" if p.min is not None and p.max is not None else "")
        rows.append([p.name, p.type, p.access, "live" if p.live else "stop", fmt(p.value), rng, p.unit, p.desc])
    print_table(rows, ["name", "t", "acc", "when", "value", "range", "unit", "description"])
    return 0


def cmd_get(dev: EscTank, a: argparse.Namespace) -> int:
    names = a.names or list(dev.params)
    print_kv(dev.get_many(names))
    return 0


def _parse_assignments(items: Sequence[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for it in items:
        k, sep, v = it.partition("=")
        if not sep or not k:
            raise SystemExit(f"expected name=value, got {it!r}")
        out[k.strip()] = v.strip()
    return out


def cmd_set(dev: EscTank, a: argparse.Namespace) -> int:
    print_kv(dev.set(_parse_assignments(a.assignments)))
    return 0


def _watch(dev: EscTank, keys: Sequence[str], interval: float, count: int | None, duration: float | None) -> None:
    pr = TelemetryPrinter(keys)
    t_end = time.monotonic() + duration if duration else math.inf
    n = 0
    while (count is None or n < count) and time.monotonic() < t_end:
        t0 = time.monotonic()
        pr.row(dev.telemetry())
        n += 1
        time.sleep(max(0.0, interval - (time.monotonic() - t0)))


def cmd_t(dev: EscTank, a: argparse.Namespace) -> int:
    if a.watch:
        try:
            _watch(dev, _keys(a.keys), a.watch, a.count, None)
        except KeyboardInterrupt:
            pass
    else:
        tel = dev.telemetry()
        print_kv({k: v for k, v in tel.items() if not a.keys or k in _keys(a.keys)})
    return 0


def cmd_start(dev: EscTank, a: argparse.Namespace) -> int:
    if a.set:
        dev.set(_parse_assignments(a.set))
    print(f"state={dev.start()}  (Ctrl-C stops)", flush=True)
    try:
        _watch(dev, _keys(a.keys), a.watch, None, a.duration)
    except KeyboardInterrupt:
        pass
    print(f"state={dev.stop()}")
    return 0


def cmd_stop(dev: EscTank, a: argparse.Namespace) -> int:
    print(f"state={dev.stop()}")
    return 0


def cmd_topology(dev: EscTank, a: argparse.Namespace) -> int:
    print(f"state={dev.stop()}")  # mode/inv_x are not live
    stored = apply_topology(dev, a.name)
    if stored:
        print_kv(stored)
    else:
        print(f"{a.name}: nothing changed")
    return 0


def cmd_clear(dev: EscTank, a: argparse.Namespace) -> int:
    print(f"faults=0x{dev.clear():x}")
    return 0


def cmd_faults(dev: EscTank, a: argparse.Namespace) -> int:
    rows = [[f.get("name"), int(bool(f.get("active"))), int(bool(f.get("latched"))), f.get("count"), f.get("info", "")]
            for f in dev.faults()]
    print_table(rows, ["name", "active", "latched", "count", "info"])
    return 0


def cmd_stats(dev: EscTank, a: argparse.Namespace) -> int:
    print_kv(dev.stats())
    return 0


def cmd_cal(dev: EscTank, a: argparse.Namespace) -> int:
    print_kv(dev.cal())
    return 0


def cmd_reset(dev: EscTank, a: argparse.Namespace) -> int:
    dev.reset()
    print("reset done")
    return 0


def cmd_wave(dev: EscTank, a: argparse.Namespace) -> int:
    if a.run:
        if a.set:
            dev.set(_parse_assignments(a.set))
        dev.start()
        try:
            dev.wait_settled(n_sweeps=2, timeout=5.0)
            w = dev.wave(raw=a.raw)
        finally:
            dev.stop()
    else:
        w = dev.wave(raw=a.raw)
    def hv(v: Any) -> str:
        if isinstance(v, list):
            return ",".join(f"{x:.6g}" if isinstance(x, float) else str(x) for x in v)
        return str(v)

    print(" ".join(f"{k}={hv(v)}" for k, v in w.header.items()))
    if w.transient:
        print("note: this sweep was taken before the most recent set (epoch_ok=0)")
    if a.csv:
        w.to_csv(a.csv)
        print(f"wrote {a.csv}")
    if not a.csv and not a.plot and not a.png:
        print_table([[w.columns[c][i] for c in w.cols] for i in range(w.n)], w.cols)
    if not w.raw:
        itank, legs = dev.leg_config()
        fit = w.fit_tank(itank)
        print(f"host fit of tank current: amp={fit.amp:.4g} A  phase={fit.phase_deg:.4g} deg  n={fit.n}")
        m = w.actual_metrics(itank, legs)
        if math.isfinite(m["v1_act"]):
            print(f"measured node voltage: v1_act={m['v1_act']:.4g} V  lag_act={m['lag_act']:.4g} deg  "
                  f"z_act={m['z_act']:.4g} ohm")
    if a.plot or a.png:
        import matplotlib

        if not a.plot:
            matplotlib.use("Agg")
        from .plotting import plot_wave

        plot_wave(w, path=a.png)
        if a.png:
            print(f"wrote {a.png}")
        if a.plot:
            import matplotlib.pyplot as plt

            plt.show()
    return 0


SHELL_HELP = """\
Protocol lines are sent as typed (an @tag is added), e.g.:
  set freq 30000 dt_hs 300     get freq     t     wave     fault
'set' lines are checked first (ranges, deadtime floor dt_min, firmware reset detection).
Local commands:
  :t            telemetry, one key per line      :w [sec]   watch telemetry (Ctrl-C ends)
  :p [filter]   parameter list                   :q         quit (sends stop)
  :k <sec>      keep the watchdog fed for <sec> without typing (lease)
  :recover      accept an unexpected firmware reset (re-reads params, re-arms wdt_ms)
Ctrl-C at the prompt sends 'stop' immediately. The heartbeat keeps the watchdog fed only
while you keep typing (lease); idle longer and the firmware stops the bridge (fault comm)."""


def cmd_shell(dev: EscTank, a: argparse.Namespace) -> int:
    try:  # line editing / history where available
        import readline  # noqa: F401
    except ImportError:
        pass

    def on_event(ev: Event) -> None:
        print(f"\n{ev.raw}", flush=True)

    dev.on_event(on_event)
    print(f"connected: {dev}  (:h for help, :q to quit)")
    while True:
        try:
            line = input("esc> ").strip()
        except EOFError:
            print()
            return 0
        except KeyboardInterrupt:
            dev.emergency_stop()
            print(f"\n[stop] state={dev.stop()}")
            continue
        if not line:
            continue
        try:
            if line in (":q", ":quit", "quit", "exit"):
                return 0
            if line in (":h", ":help", "?"):
                print(SHELL_HELP)
            elif line == ":t":
                print_kv(dev.telemetry())
            elif line.startswith(":w"):
                parts = line.split()
                try:
                    _watch(dev, DEFAULT_KEYS, float(parts[1]) if len(parts) > 1 else 0.5, None, None)
                except KeyboardInterrupt:
                    print()
            elif line.startswith(":p"):
                parts = line.split()
                for p in dev.params.values():
                    if len(parts) < 2 or parts[1] in p.name:
                        print(p.describe())
            elif line.startswith(":k"):
                parts = line.split()
                sec = float(parts[1]) if len(parts) > 1 else 60.0
                dev.keepalive(sec)
                print(f"watchdog kept fed for {sec:g} s")
            elif line.startswith(":recover"):
                ev = dev.recover()
                print(f"recovered ({ev.raw if ev else 'no reset pending'}); wdt_ms re-armed, re-apply your settings")
            elif line.split()[0] == "set":
                toks = line.split()[1:]
                if not toks or len(toks) % 2:
                    raise EscError(2, "usage: set <name> <value> [<name> <value> ...]", local=True)
                stored = dev.set(dict(zip(toks[0::2], toks[1::2])))
                print("OK " + " ".join(f"{k}={fmt(v)}" for k, v in stored.items()))
            else:
                resp = dev.request(line, timeout=3.0)
                for d in resp.data:
                    print(d)
                print("OK" + (f" {resp.payload}" if resp.payload else ""))
                if line.split()[0] == "start":
                    dev.mark_setpoint_change()
        except KeyboardInterrupt:
            dev.emergency_stop()
            print(f"\n[stop] state={dev.stop()}")
        except EscError as e:
            print(f"ERR {e.code} ({e.name}) {e.message}")
        except (EscTimeoutError, ValueError) as e:
            print(f"error: {e}")


# --------------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="esc-tank", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default="auto", help="serial port (default: auto-detect ST-LINK VCP)")
    ap.add_argument("--baud", type=int, default=1_000_000)
    ap.add_argument("--mock", action="store_true", help="use the in-process simulator")
    ap.add_argument("--wdt-ms", type=int, default=1000, help="firmware watchdog / heartbeat (0 = off)")
    ap.add_argument("--lease", type=float, default=None,
                    help=f"heartbeat lease [s] (default {DEFAULT_LEASE_S:g}, shell 60; 0 = unlimited, NOT recommended)")
    ap.add_argument("--timeout", type=float, default=1.0, help="reply timeout [s]")
    ap.add_argument("-v", "--verbose", action="count", default=0)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name: str, fn: Any, help: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help, description=help)
        p.set_defaults(func=fn)
        return p

    add("info", cmd_info, "firmware/board info")
    p = add("ping", cmd_ping, "round-trip time")
    p.add_argument("-n", "--count", type=int, default=10)
    p = add("list", cmd_list, "list parameters")
    p.add_argument("filter", nargs="?", default="")
    p = add("get", cmd_get, "read parameters (all if none given)")
    p.add_argument("names", nargs="*")
    p = add("set", cmd_set, "set parameters: set freq=30000 dt_hs=300 (one atomic set line)")
    p.add_argument("assignments", nargs="+", metavar="name=value")
    p = add("t", cmd_t, "telemetry (one-shot or --watch)")
    p.add_argument("--watch", type=float, default=0.0, metavar="SEC", help="repeat every SEC seconds")
    p.add_argument("--keys", default="", help="comma separated keys")
    p.add_argument("-n", "--count", type=int, default=None)
    p = add("start", cmd_start, "start switching and watch telemetry until Ctrl-C/--duration, then stop")
    p.add_argument("--set", nargs="*", default=[], metavar="name=value", help="parameters to set first")
    p.add_argument("--watch", type=float, default=0.5, metavar="SEC")
    p.add_argument("--duration", type=float, default=None, metavar="SEC")
    p.add_argument("--keys", default="")
    add("stop", cmd_stop, "stop switching")
    p = add("topology", cmd_topology, "stop and apply a leg preset (esc_tank.sweep.TOPOLOGIES); start again afterwards")
    p.add_argument("name", choices=sorted(TOPOLOGIES))
    add("clear", cmd_clear, "clear latched faults")
    add("faults", cmd_faults, "fault table")
    add("stats", cmd_stats, "firmware statistics")
    add("cal", cmd_cal, "re-measure current-sense offsets (stopped only)")
    add("reset", cmd_reset, "reset the MCU")
    p = add("wave", cmd_wave, "dump the last equivalent-time sweep")
    p.add_argument("--raw", action="store_true", help="raw ADC codes + valid mask")
    p.add_argument("--run", action="store_true", help="start, wait 2 clean sweeps, capture, stop")
    p.add_argument("--set", nargs="*", default=[], metavar="name=value", help="with --run: parameters to set first")
    p.add_argument("--plot", action="store_true", help="show a plot window")
    p.add_argument("--png", default=None, help="save the plot to this file")
    p.add_argument("--csv", default=None, help="save the samples to this CSV")
    add("shell", cmd_shell, "interactive raw-protocol shell (Ctrl-C sends stop)")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.WARNING - 10 * min(a.verbose, 2), format="%(levelname)s %(name)s: %(message)s")
    try:
        lease = a.lease if a.lease is not None else (60.0 if a.cmd == "shell" else DEFAULT_LEASE_S)
        with EscTank.open(a.port, a.baud, mock=a.mock, wdt_ms=a.wdt_ms, timeout=a.timeout,
                          lease_s=lease if lease > 0 else None) as dev:
            return int(a.func(dev, a) or 0)
    except EscError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except (EscConnectionError, EscTimeoutError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        return 130


__all__ = ["ParamInfo", "build_parser", "main"]

if __name__ == "__main__":
    sys.exit(main())
