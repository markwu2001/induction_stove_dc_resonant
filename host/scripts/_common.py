"""Argument groups and helpers shared by the measurement scripts in this directory."""
from __future__ import annotations

import argparse
import datetime as _dt
import logging
import math
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from esc_tank import EscTank
from esc_tank.device import DEFAULT_LEASE_S
from esc_tank.mock import MockConfig
from esc_tank.protocol import EscConnectionError, EscError, EscTimeoutError
from esc_tank.scope import make_scope, scope_impedance
from esc_tank.sweep import TOPOLOGIES, SafetyLimits, prepare_open_loop

#: Exceptions that end a script with a message instead of a traceback (the bridge is
#: stopped by the ``with`` block / ``finally`` either way).
DEVICE_ERRORS = (EscError, EscTimeoutError, EscConnectionError)

#: Firmware range of ``freq`` [Hz]; frequency defaults derived from --f0 are clamped to it.
FREQ_MIN, FREQ_MAX = 3000.0, 150000.0
#: Default --f0 [Hz]: 80 uH with the two 0.78 uF caps split (or in parallel), C = 1.56 uF.
F0_DEFAULT = 14250.0
#: The same tank with the two caps in series (C = 0.39 uF), the typical full-bridge wiring.
F0_SERIES = 28500.0
#: Topologies often wired with the caps in series: they print the --f0 hint.
SERIES_CAP_TOPOLOGIES = ("full", "halflow")


def add_device_args(ap: argparse.ArgumentParser) -> None:
    g = ap.add_argument_group("device")
    g.add_argument("--port", default="auto", help="serial port (default: auto-detect the ST-LINK VCP)")
    g.add_argument("--baud", type=int, default=1_000_000)
    g.add_argument("--wdt-ms", type=int, default=1000, help="firmware watchdog / heartbeat period basis (0 = off)")
    g.add_argument("--lease", type=float, default=DEFAULT_LEASE_S,
                   help="heartbeat lease [s]: the watchdog is fed only while the script made an API call "
                        "within this time, so a hung script stops the bridge")
    g.add_argument("--reset", action="store_true", help="reset the MCU first (every parameter to its default)")
    g.add_argument("--mock", action="store_true", help="dry run against the in-process simulator")
    g.add_argument("--mock-speed", type=float, default=1.0, help="simulator time scale (dry runs only)")
    g.add_argument("--mock-r", type=float, default=None, help="simulated tank resistance [ohm]")
    g.add_argument("--mock-vbus", type=float, default=None, help="simulated bus voltage [V]")
    g.add_argument("--mock-l", type=float, default=None, help="simulated tank inductance [H] (default 80e-6)")
    g.add_argument("--mock-c", type=float, default=None,
                   help="simulated tank capacitance [F] (default: resonant at --f0 with the inductance)")
    g.add_argument("--topology", choices=sorted(TOPOLOGIES), default="half",
                   help="leg preset: half (A pwm, split caps), half_b (B pwm, split caps), halflow (A pwm, B low), "
                        "full (A/B pwm, inv_b=1), custom (leave as is)")
    g.add_argument("--f0", type=float, default=None,
                   help="expected tank resonance [Hz]; every frequency default you do not set scales with it "
                        f"(default {F0_DEFAULT:g} = 80 uH with 2 x 0.78 uF split or in parallel; use {F0_SERIES:g} "
                        "when the two caps are in series, typical full-bridge wiring)")
    g.add_argument("--set", nargs="*", default=[], metavar="name=value",
                   help="extra parameters to set before starting (e.g. samp_n=128 i_blank_ns=300)")
    g.add_argument("-v", "--verbose", action="count", default=0)


def add_safety_args(ap: argparse.ArgumentParser, imax: float = 12.0) -> None:
    g = ap.add_argument_group("safety")
    g.add_argument("--imax", type=float, default=imax, help="abort if ipk or i1 exceed this [A]")
    g.add_argument("--tmax", type=float, default=70.0, help="abort if t_ntc exceeds this [degC]")
    g.add_argument("--ocp-sw", type=float, default=None,
                   help="firmware software OCP to program [A] (default 1.5*imax, max 70; 0 = leave)")
    g.add_argument("--ocp-hw", type=float, default=None,
                   help="firmware hardware OCP ocp_hw to program [A] (default: leave the firmware value; it only "
                        "senses current into the switch node via the low side)")
    g.add_argument("--vbus-max", type=float, default=None,
                   help="firmware bus over-voltage fault level vbus_max to program [V] "
                        "(default: leave the firmware value)")
    g.add_argument("--min-dt", type=float, default=None,
                   help="deadtime floor dt_min [ns] (firmware default 250; lower it deliberately to explore "
                        "short deadtimes - shoot-through risk)")
    g.add_argument("--settle-sweeps", type=int, default=2, help="clean sweeps to wait per point")
    g.add_argument("--settle-timeout", type=float, default=5.0, help="max wait per point [s]")


def add_scope_args(ap: argparse.ArgumentParser) -> None:
    g = ap.add_argument_group("oscilloscope (optional)")
    g.add_argument("--scope", default="none",
                   help="none | mock | rigol | siglent | keysight | tek | json")
    g.add_argument("--scope-resource", default="", help="VISA resource, e.g. TCPIP0::192.168.1.50::INSTR")
    g.add_argument("--scope-commands", default=None, help="JSON command map for --scope json")
    g.add_argument("--scope-i-scale", type=float, default=1.0,
                   help="current probe scale on CH2 [A per displayed V] (1 if the scope already shows amperes)")
    g.add_argument("--scope-wf", default="v=1,i=2",
                   help="channels downloaded for the fundamental-based |Z| ('' = MEASure queries only)")
    g.add_argument("--no-scope-autorange", action="store_true", help="do not set the vertical scales")
    g.add_argument("--scope-settle", type=float, default=0.3, help="wait before scope measurements [s]")


def add_output_args(ap: argparse.ArgumentParser, stem: str) -> None:
    g = ap.add_argument_group("output")
    g.add_argument("--out", default=None, help=f"CSV path (default data/{stem}_<timestamp>.csv)")
    g.add_argument("--no-plot", action="store_true", help="skip plotting")
    g.add_argument("--show", action="store_true", help="show plot windows (default: save PNG only)")


def setup_logging(verbose: int) -> None:
    logging.basicConfig(level=logging.WARNING - 10 * min(verbose, 2), format="%(levelname)s %(name)s: %(message)s")


def out_path(arg: str | None, stem: str) -> Path:
    if arg:
        return Path(arg)
    ts = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    return Path("data") / f"{stem}_{ts}.csv"


def freq_from_f0(f0: float, ratio: float) -> float:
    """``ratio * f0`` rounded to 1 Hz and clamped to the firmware range."""
    return float(min(max(round(ratio * f0), FREQ_MIN), FREQ_MAX))


def resolve_f0(a: argparse.Namespace, derived: Mapping[str, float] | None = None) -> None:
    """Post-parse --f0: ``a.f0`` gets the default when not given (``a.f0_given`` records
    which), then every option in ``derived`` (``{dest: ratio}``) that is still ``None``
    becomes ``ratio * f0`` - an explicit value always wins."""
    a.f0_given = a.f0 is not None
    if a.f0 is None:
        a.f0 = F0_DEFAULT
    if not (math.isfinite(a.f0) and a.f0 > 0):
        raise SystemExit(f"--f0 must be a positive frequency [Hz], got {a.f0:g}")
    for dest, ratio in (derived or {}).items():
        if getattr(a, dest) is None:
            setattr(a, dest, freq_from_f0(a.f0, ratio))


def print_tank_note(a: argparse.Namespace) -> None:
    """Bridges often wired with the caps in series: state the resonance the frequency
    defaults assume (only when --f0 was not given)."""
    if a.topology in SERIES_CAP_TOPOLOGIES and not getattr(a, "f0_given", False):
        print(f"assuming tank resonance f0={a.f0:g} Hz (caps in parallel); "
              f"pass --f0 {F0_SERIES:g} if the two caps are in series", flush=True)


def mock_capacitance(f0: float, inductance: float) -> float:
    """C that resonates with ``inductance`` at ``f0``: 1/((2 pi f0)^2 L)."""
    return 1.0 / ((2 * math.pi * f0) ** 2 * inductance)


def mock_config(a: argparse.Namespace) -> MockConfig:
    """Simulator settings from --mock-*; without --mock-c, C resonates with L at --f0."""
    cfg = MockConfig(time_scale=a.mock_speed)
    if a.mock_r is not None:
        cfg.R = a.mock_r
    if a.mock_vbus is not None:
        cfg.vbus = a.mock_vbus
    if a.mock_l is not None:
        cfg.L = a.mock_l
    if a.mock_c is not None:
        cfg.C = a.mock_c
    if not (cfg.L > 0 and cfg.C > 0):
        raise SystemExit(f"--mock-l/--mock-c must be > 0 (L={cfg.L:g} H, C={cfg.C:g} F)")
    if a.mock_c is None:
        cfg.C = mock_capacitance(a.f0 if a.f0 is not None else F0_DEFAULT, cfg.L)
    return cfg


def open_device(a: argparse.Namespace) -> EscTank:
    cfg = mock_config(a) if a.mock else None
    lease = a.lease if a.lease and a.lease > 0 else None
    return EscTank.open(a.port, a.baud, mock=a.mock, mock_config=cfg, wdt_ms=a.wdt_ms, lease_s=lease)


def parse_assignments(items: list[str]) -> dict[str, str]:
    out = {}
    for it in items:
        k, sep, v = it.partition("=")
        if not sep:
            raise SystemExit(f"expected name=value, got {it!r}")
        out[k.strip()] = v.strip()
    return out


def check_deadtimes(values: Iterable[float | None], a: argparse.Namespace) -> None:
    """Fail fast (before touching the hardware) on deadtimes below the floor."""
    floor = a.min_dt if a.min_dt is not None else 250.0
    bad = sorted({v for v in values if v is not None and v < floor})
    if bad:
        raise SystemExit(f"deadtime(s) {bad} ns below the floor {floor:g} ns; pass --min-dt deliberately "
                         "to explore shorter deadtimes (shoot-through risk)")


def prepare(dev: EscTank, a: argparse.Namespace, topology: str | None = None) -> None:
    """Known-safe open-loop state + topology + --set + protection (bridge stopped)."""
    prepare_open_loop(dev, topology or a.topology, parse_assignments(a.set), reset=a.reset, dt_min=a.min_dt)
    program_protection(dev, a)


def limits_from(a: argparse.Namespace) -> SafetyLimits:
    return SafetyLimits(imax=a.imax, tmax=a.tmax)


def program_protection(dev: EscTank, a: argparse.Namespace) -> None:
    """Program the firmware software OCP from --ocp-sw / --imax (fast, independent backstop)
    and, when given, --ocp-hw / --vbus-max; each clamped to the device's ``list`` range."""
    ocp = a.ocp_sw if a.ocp_sw is not None else min(70.0, 1.5 * a.imax)
    vals: dict[str, float] = {}
    for name, v in (("ocp_sw", ocp or None), ("ocp_hw", a.ocp_hw), ("vbus_max", a.vbus_max)):
        if v is None or name not in dev.params:
            continue
        info = dev.params[name]
        lo = info.min if info.min is not None else v
        hi = info.max if info.max is not None else v
        vals[name] = min(max(v, lo), hi)
        if vals[name] != v:
            print(f"{name}={v:g} clamped to {vals[name]:g} (device range {lo:g}..{hi:g} {info.unit})")
    if vals:
        dev.set(vals)


def scope_from(a: argparse.Namespace, dev: EscTank) -> Any:
    wf = {}
    for part in filter(None, (p.strip() for p in a.scope_wf.split(","))):
        name, _, ch = part.partition("=")
        wf[name] = int(ch)
    return make_scope(
        a.scope,
        a.scope_resource,
        command_file=a.scope_commands,
        mock_truth=dev.mock.truth if dev.mock is not None else None,
        mock_waveforms=dev.mock.scope_waveforms if dev.mock is not None and wf else None,
        waveform_channels=wf or None,
        settle_s=a.scope_settle,
        autorange=not a.no_scope_autorange,
    )


def add_scope_z(row: dict[str, Any], i_scale: float) -> None:
    """Add ``scope_z`` / ``scope_lag`` (from the DFT fundamentals) and ``scope_z_vpp`` (the
    peak-peak ratio, biased for a square-wave CH1) - always, ``nan`` when unavailable, so
    the CSV columns do not depend on the first point."""
    if not any(k.startswith("scope_") for k in row):
        return
    meas = {k[len("scope_"):]: v for k, v in row.items() if k.startswith("scope_")}
    z = scope_impedance(meas, i_scale)
    row["scope_z"] = z["z"]
    row["scope_lag"] = z["lag"]
    row["scope_z_vpp"] = z["z_vpp"]


def fmt_row(row: dict[str, Any], keys: tuple[str, ...]) -> str:
    parts = []
    for k in keys:
        v = row.get(k)
        parts.append(f"{k}={v:.4g}" if isinstance(v, float) else f"{k}={v}")
    return " ".join(parts)
