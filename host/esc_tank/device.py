"""High-level device API: :class:`EscTank`.

Example::

    from esc_tank import EscTank

    with EscTank.open() as dev:            # auto-detects the ST-LINK VCP, heartbeat on
        dev.apply_baseline()               # ctrl=off, no soft start/slew, dt_min=250 ...
        dev.set(freq=30e3, dt_hs=300, dt_ls=300)
        dev.start()
        dev.p.freq = 25e3                  # attribute proxy, changes on the fly
        t = dev.wait_settled()             # telemetry after 2 clean sweeps
        print(t["i1"], t["lag"], t["z"])
    # leaving the block always sends `stop`

Safety model (see README): leaving the ``with`` block / :meth:`EscTank.close` sends
``stop``; the firmware watchdog (``wdt_ms``) is fed by a heartbeat thread only while the
*lease* is fresh, i.e. while the program keeps calling the API (every call renews it for
``lease_s`` seconds, :meth:`EscTank.keepalive` extends it explicitly). A hung or idle
script therefore lets the firmware stop the bridge with fault ``comm``.
"""
from __future__ import annotations

import logging
import math
import queue
import re
import threading
import time
import weakref
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from .protocol import (
    EscConnectionError,
    EscError,
    EscFaultError,
    EscProtocol,
    EscTimeoutError,
    Event,
    EventCallback,
    InProcessTransport,
    Response,
    SerialTransport,
    Transport,
    make_error,
    parse_kv,
)

if TYPE_CHECKING:
    from .mock import MockConfig, MockDevice

log = logging.getLogger("esc_tank.device")

#: USB VID of STMicroelectronics and PIDs of ST-LINK probes exposing a VCP.
ST_VID = 0x0483
STLINK_VCP_PIDS = (0x374B, 0x3752, 0x374E, 0x374F, 0x3753, 0x3754)

#: Telemetry keys that are integers (everything else numeric is float).
TELEMETRY_INT_KEYS = frozenset({"ms", "period", "sweep", "sweep_ok", "fit_n", "btn"})
#: Telemetry keys that stay strings.
TELEMETRY_STR_KEYS = frozenset({"state"})
#: Telemetry keys printed as hex bitmasks.
TELEMETRY_HEX_KEYS = frozenset({"faults"})

#: Default lease [s]: the heartbeat feeds the firmware watchdog only while the last API call
#: is younger than this.
DEFAULT_LEASE_S = 10.0
#: Host-side deadtime floor [ns], used only when the firmware has no ``dt_min`` parameter.
DEFAULT_MIN_DEADTIME_NS = 250.0
#: The BEMF dividers saturate around 17 V; above this the measured node voltage is clipped.
VPH_SAT_V = 16.5
#: Minimum number of observations the firmware needs for a valid fit (meas.c).
FIT_MIN_N = 6

#: Known-safe open-loop starting point applied by :meth:`EscTank.apply_baseline` (only the
#: keys the firmware reports in ``list`` are sent). Parameters live in firmware RAM across
#: host sessions, so a previous session may have left e.g. ``ctrl=pi`` (the controller then
#: owns ``freq`` -> ``ERR 6``) or ``fstart`` below resonance (the soft start would ramp
#: through it).
SAFE_BASELINE: dict[str, Any] = {
    "ctrl": "off",
    "fstart": 0.0,
    "freq_slew": 0.0,
    "ph_slew": 0.0,
    "samp_start": 0.0,
    "samp_span": 360.0,
    "dt_min": 250.0,
    "dt_hs": 500.0,
    "dt_ls": 500.0,
}


# --------------------------------------------------------------------------- errors


class EscResetError(EscError):
    """The firmware rebooted (unexpected ``!BOOT``): every parameter is back at its default,
    including ``wdt_ms=0`` (no comms watchdog) and ``ocp_sw``. :meth:`EscTank.set` and
    :meth:`EscTank.start` raise this until :meth:`EscTank.recover` re-arms the session."""

    def __init__(self, message: str, boot: Event | None = None):
        super().__init__(8, message, local=True)
        self.boot = boot


class EscMeasurementError(EscError):
    """Sweeps keep completing but the tank-current fit is invalid (``sweep_ok=0``, ``i1=nan``).

    Typical causes: too few valid low-side samples (high frequency with long deadtime +
    ``i_blank_ns``), or ``itank_x`` pointing at a leg that is ``off``. ``telemetry`` holds
    the last snapshot.
    """

    def __init__(self, message: str, telemetry: dict[str, Any]):
        super().__init__(8, message, local=True)
        self.telemetry = telemetry


# --------------------------------------------------------------------------- helpers


def find_port(vid: int = ST_VID, pids: Sequence[int] = STLINK_VCP_PIDS) -> str:
    """Return the device name of the single attached ST-LINK virtual COM port.

    Raises :class:`EscConnectionError` if none or several are found.
    """
    from serial.tools import list_ports

    hits = [p for p in list_ports.comports() if p.vid == vid and p.pid in pids]
    if not hits:
        avail = ", ".join(f"{p.device} ({p.description})" for p in list_ports.comports()) or "none"
        raise EscConnectionError(f"no ST-LINK VCP found (VID {vid:04X}); available ports: {avail}")
    if len(hits) > 1:
        # prefer the V2-1 probe used on the B-G431B-ESC1
        preferred = [p for p in hits if p.pid == 0x374B]
        if len(preferred) == 1:
            return str(preferred[0].device)
        names = ", ".join(p.device for p in hits)
        raise EscConnectionError(f"several ST-LINK VCPs found ({names}); pass port= explicitly")
    return str(hits[0].device)


_INT_RE = re.compile(r"^[+-]?\d+$")


def parse_number(s: str) -> float | int | str:
    """Parse a protocol value: hex ``0x..`` and plain integers -> int, other numbers
    (incl. ``nan``/``inf``) -> float, anything else stays a string."""
    t = s.strip()
    if t[:2].lower() == "0x":
        try:
            return int(t, 16)
        except ValueError:
            return t
    if _INT_RE.match(t):
        return int(t)
    try:
        return float(t)
    except ValueError:
        return t


def _parse_int(s: str) -> int | float:
    v = parse_number(s)
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return int(v) if math.isfinite(v) else v
    raise ValueError(f"not an integer: {s!r}")


def _finite(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _wrap180(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


def parse_telemetry_value(key: str, s: str) -> Any:
    """Type one telemetry value (int / float incl. nan / hex -> int / str)."""
    if key in TELEMETRY_STR_KEYS:
        return s
    if key in TELEMETRY_HEX_KEYS:
        try:
            return int(s, 16) if s[:2].lower() == "0x" else int(s, 0)
        except ValueError:
            return parse_number(s)
    if key in TELEMETRY_INT_KEYS:
        try:
            return _parse_int(s)
        except ValueError:
            return s
    try:  # all other numeric telemetry is float, even when printed without decimals
        return float(s)
    except ValueError:
        return parse_number(s)


def _fmt_float(v: float) -> str:
    return f"{v:.9g}"


# --------------------------------------------------------------------------- parameters

_BOOL_TRUE = {"1", "true", "on", "yes"}
_BOOL_FALSE = {"0", "false", "off", "no"}


@dataclass(slots=True)
class ParamInfo:
    """One parameter as described by the ``list`` command.

    ``value`` is the last value seen (from ``list``, ``get`` or ``set`` replies) - a cache
    that firmware side effects (``ps_ab`` rewriting ``ph_a/ph_b``, the controller writing
    ``freq``, clamping, a reset) can make stale; use :meth:`EscTank.get` when it matters.
    The other fields are metadata. :meth:`format_value` validates and formats a Python
    value for a ``set`` line, raising a *local* :class:`EscError` with the same code the
    firmware would use.
    """

    name: str
    type: str  # 'f' float, 'i' int, 'b' bool, 'e' enum
    access: str = "rw"
    live: bool = True
    value: Any = None
    min: float | None = None
    max: float | None = None
    unit: str = ""
    enum: tuple[str, ...] = ()
    desc: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_list_line(cls, line: str) -> ParamInfo:
        """Parse a ``P name=... type=... ...`` line (unknown keys go to ``extra``)."""
        body = line[1:].strip() if line.startswith("P") else line
        kv, _ = parse_kv(body)
        known = {"name", "type", "access", "live", "value", "min", "max", "unit", "enum", "desc"}

        def bound(key: str) -> float | None:
            s = kv.get(key, "-")
            if s in ("-", ""):
                return None
            v = parse_number(s)
            return float(v) if isinstance(v, (int, float)) and not math.isnan(float(v)) else None

        enum = tuple(e for e in kv.get("enum", "").split("|") if e)
        unit = kv.get("unit", "")
        info = cls(
            name=kv["name"],
            type=kv.get("type", "f"),
            access=kv.get("access", "rw"),
            live=kv.get("live", "1") not in ("0", "no"),
            min=bound("min"),
            max=bound("max"),
            unit="" if unit == "-" else unit,
            enum=enum,
            desc=kv.get("desc", ""),
            extra={k: v for k, v in kv.items() if k not in known},
        )
        if "value" in kv:
            try:
                info.value = info.parse_value(kv["value"])
            except ValueError:
                info.value = kv["value"]
        return info

    @property
    def writable(self) -> bool:
        return self.access != "ro"

    def parse_value(self, s: str) -> Any:
        """Convert a value string from the device into a Python value.

        Booleans that are not 0/1 (e.g. ``nan``) come back as ``nan``; enum values that
        match neither a name nor an index stay strings.
        """
        if self.type == "f":
            return float(s)
        if self.type == "i":
            return _parse_int(s)
        if self.type == "b":
            try:
                f = float(s)
            except ValueError:
                return s
            return bool(f) if math.isfinite(f) else math.nan
        if self.type == "e":
            if s in self.enum or not self.enum:
                return s
            for e in self.enum:  # the firmware matches enum names case-insensitively
                if e.lower() == s.lower():
                    return e
            if s.isdigit() and int(s) < len(self.enum):
                return self.enum[int(s)]
            return s
        return parse_number(s)

    def _err(self, code: int, msg: str) -> EscError:
        return make_error(code, f"{self.name}: {msg}", local=True)

    def _check_range(self, v: float) -> None:
        tol = 1e-9
        if self.min is not None and v < self.min - tol * max(1.0, abs(self.min)):
            raise self._err(4, f"{v:g} < min {self.min:g}")
        if self.max is not None and v > self.max + tol * max(1.0, abs(self.max)):
            raise self._err(4, f"{v:g} > max {self.max:g}")

    def format_value(self, value: Any) -> str:
        """Validate ``value`` against type/range/access and return the wire string."""
        if not self.writable:
            raise self._err(5, "read-only parameter")
        t = self.type
        if t == "e":
            if isinstance(value, str):
                for e in self.enum:
                    if e.lower() == value.strip().lower():
                        return e
            if isinstance(value, str) and value.strip().isdigit():
                value = int(value.strip())
            is_int = isinstance(value, (int, np.integer)) and not isinstance(value, bool)
            if is_int and 0 <= int(value) < len(self.enum):
                return self.enum[int(value)]
            if not self.enum and isinstance(value, str) and value.strip() and " " not in value.strip():
                return value.strip()
            raise self._err(4, f"{value!r} not one of {'|'.join(self.enum)}")
        if t == "b":
            if isinstance(value, str):
                s = value.strip().lower()
                if s in _BOOL_TRUE:
                    return "1"
                if s in _BOOL_FALSE:
                    return "0"
                raise self._err(2, f"{value!r} is not a boolean")
            if isinstance(value, (bool, np.bool_)):
                return "1" if value else "0"
            if isinstance(value, (int, float, np.integer, np.floating)) and float(value) in (0.0, 1.0):
                return "1" if value else "0"
            raise self._err(4, f"{value!r} is not 0/1")
        # numeric
        if isinstance(value, str):
            try:
                num = float(value.strip())
            except ValueError:
                raise self._err(2, f"{value!r} is not a number") from None
        elif isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(value, bool):
            num = float(value)
        else:
            raise self._err(2, f"{value!r} is not a number")
        if not math.isfinite(num):
            raise self._err(2, f"{value!r} is not finite")
        if t == "i":
            if not float(num).is_integer():
                raise self._err(2, f"{value!r} is not an integer")
            self._check_range(num)
            return str(int(num))
        self._check_range(num)
        return _fmt_float(num)

    def describe(self) -> str:
        """One-line human readable summary."""
        rng = f"[{'|'.join(self.enum)}]" if self.enum else (
            f"[{self.min:g}..{self.max:g}]" if self.min is not None and self.max is not None else ""
        )
        flags = ("ro" if not self.writable else "rw") + (" live" if self.live else "")
        return f"{self.name}={self.value!r} {self.unit} {rng} ({flags}) {self.desc}".strip()


class ParamProxy:
    """Attribute access to device parameters: ``dev.p.freq`` / ``dev.p.freq = 25e3``.

    Reads always query the device (``get``); writes are one ``set`` each. Holds only a weak
    reference to the device, so ``dev.p`` does not keep a dropped device alive.
    """

    __slots__ = ("_dev",)

    def __init__(self, dev: EscTank):
        object.__setattr__(self, "_dev", weakref.proxy(dev))

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or name not in self._dev.params:
            raise AttributeError(f"no parameter {name!r}")
        return self._dev.get(name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name not in self._dev.params:
            raise AttributeError(f"no parameter {name!r}")
        self._dev.set(**{name: value})

    def __getitem__(self, name: str) -> Any:
        return self._dev.get(name)

    def __setitem__(self, name: str, value: Any) -> None:
        self._dev.set(**{name: value})

    def __dir__(self) -> list[str]:
        return sorted(self._dev.params)

    def __repr__(self) -> str:
        return f"<ParamProxy {len(self._dev.params)} params>"


# --------------------------------------------------------------------------- wave


@dataclass
class Fundamental:
    """Least-squares fit ``y ~ a*cos(theta) + b*sin(theta)`` over finite samples.

    ``amp`` is the peak amplitude; ``phase_deg`` is such that
    ``y ~ amp * sin(theta + phase_deg)`` (the firmware's convention: ``atan2(a, b)``);
    ``rms_resid`` is the RMS residual.
    """

    amp: float
    phase_deg: float
    a: float
    b: float
    rms_resid: float
    n: int

    def at(self, pos_deg: float | np.ndarray) -> float | np.ndarray:
        th = np.deg2rad(pos_deg)
        return self.a * np.cos(th) + self.b * np.sin(th)


def fit_fundamental(pos_deg: np.ndarray, y: np.ndarray) -> Fundamental:
    """Fit the switching-frequency fundamental to (possibly nan-containing) samples."""
    pos_deg = np.asarray(pos_deg, float)
    y = np.asarray(y, float)
    m = np.isfinite(y) & np.isfinite(pos_deg)
    n = int(m.sum())
    if n < 3:
        return Fundamental(math.nan, math.nan, math.nan, math.nan, math.nan, n)
    th = np.deg2rad(pos_deg[m])
    A = np.column_stack([np.cos(th), np.sin(th)])
    (a, b), *_ = np.linalg.lstsq(A, y[m], rcond=None)
    resid = y[m] - A @ np.array([a, b])
    return Fundamental(
        amp=float(math.hypot(a, b)),
        phase_deg=float(math.degrees(math.atan2(a, b))),
        a=float(a),
        b=float(b),
        rms_resid=float(np.sqrt(np.mean(resid**2))),
        n=n,
    )


@dataclass
class Wave:
    """Result of ``wave`` / ``wave raw``: header metadata plus one array per column.

    Columns are accessible as attributes (``w.ia``) or items (``w["ia"]``). In processed
    mode currents are ``nan`` where the leg's low-side FET was not conducting.

    ``pos_deg`` is the sampling instant of the first ADC rank; the other channels are
    converted later (header ``dpos``). Use :meth:`pos` for a column's TRUE instants - the
    fit helpers do. At 18 kHz the voltage ranks are 9-15 deg late, much more than a
    deadtime, so ignoring ``dpos`` misplaces every switching edge.
    """

    header: dict[str, Any]
    columns: dict[str, np.ndarray]
    raw: bool = False

    def __getattr__(self, name: str) -> np.ndarray:
        cols = self.__dict__.get("columns", {})
        if name in cols:
            return cols[name]
        raise AttributeError(name)

    def __getitem__(self, name: str) -> np.ndarray:
        return self.columns[name]

    @property
    def cols(self) -> list[str]:
        return list(self.columns)

    @property
    def n(self) -> int:
        return len(next(iter(self.columns.values()))) if self.columns else 0

    @property
    def freq(self) -> float:
        return float(self.header.get("freq", math.nan))

    @property
    def sweep(self) -> int | None:
        s = self.header.get("sweep")
        return int(s) if isinstance(s, (int, float)) and math.isfinite(s) else None

    @property
    def epoch_ok(self) -> bool | None:
        """True if the sweep was taken after the most recent successful ``set`` (None if the
        firmware does not report it)."""
        e = self.header.get("epoch_ok")
        return None if e is None else bool(e)

    @property
    def transient(self) -> bool:
        """True if the sweep may not reflect the present settings (``transient=1`` or
        ``epoch_ok=0``)."""
        return bool(self.header.get("transient", 0)) or self.epoch_ok is False

    @property
    def dpos(self) -> dict[str, float]:
        """Per-column sampling offset [deg] relative to ``pos_deg`` (0 where unknown)."""
        d = self.header.get("dpos")
        out = dict.fromkeys(self.cols, 0.0)
        if isinstance(d, (list, tuple)):
            for c, v in zip(self.header.get("cols", self.cols), d):
                if c in out and _finite(v):
                    out[c] = float(v)
        return out

    def pos(self, col: str | None = None) -> np.ndarray:
        """True sampling instants [deg] of column ``col`` (``pos_deg + dpos[col]``)."""
        p = self.columns["pos_deg"]
        if not col:
            return p
        return p + self.dpos.get(col, 0.0)

    def valid_mask(self, leg: str) -> np.ndarray:
        """Boolean mask of valid current samples for leg ``'a'``/``'b'``/``'c'``."""
        idx = "abc".index(leg)
        if "valid" in self.columns:
            return (self.columns["valid"].astype(int) >> idx & 1).astype(bool)
        return np.isfinite(self.columns[f"i{leg}"])

    def tank_observations(self, itank: Sequence[int] = (1, 0, 0)) -> tuple[np.ndarray, np.ndarray]:
        """The firmware's tank-current observations: every valid (leg x, sample) with
        ``itank_x != 0`` is one point ``(true instant, itank_x * i_x)``. Processed waves only."""
        ps: list[np.ndarray] = []
        ys: list[np.ndarray] = []
        for w, leg in zip(itank, "abc"):
            key = f"i{leg}"
            if not w or key not in self.columns:
                continue
            i = self.columns[key]
            m = np.isfinite(i)
            ps.append(self.pos(key)[m])
            ys.append(w * i[m])
        if not ps:
            return np.empty(0), np.empty(0)
        return np.concatenate(ps), np.concatenate(ys)

    def fit_tank(self, itank: Sequence[int] = (1, 0, 0)) -> Fundamental:
        """Host-side repeat of the firmware fit (same observations, true instants)."""
        return fit_fundamental(*self.tank_observations(itank))

    def tank_current(self, itank: Sequence[int] = (1, 0, 0)) -> np.ndarray:
        """Tank current per row for *display*: ``itank_x * i_x`` of the valid legs, averaged
        where several are valid. Note the legs' samples are not simultaneous (``dpos``);
        use :meth:`tank_observations` / :meth:`fit_tank` for numbers."""
        acc = np.zeros(self.n)
        cnt = np.zeros(self.n)
        for w, leg in zip(itank, "abc"):
            if not w:
                continue
            i = self.columns[f"i{leg}"]
            m = np.isfinite(i)
            acc[m] += w * i[m]
            cnt[m] += 1
        out = np.full(self.n, np.nan)
        nz = cnt > 0
        out[nz] = acc[nz] / cnt[nz]
        return out

    def fit(self, y: np.ndarray | str, col: str | None = None) -> Fundamental:
        """Fit the fundamental of a column (name, at its true instants) or of an array
        (at the instants of ``col`` if given, else ``pos_deg``)."""
        if isinstance(y, str):
            return fit_fundamental(self.pos(y), self.columns[y])
        return fit_fundamental(self.pos(col), y)

    def actual_metrics(self, itank: Sequence[int], legs: Sequence[str], vsat: float = VPH_SAT_V) -> dict[str, float]:
        """Impedance referred to the MEASURED switch-node voltages instead of the ideal command.

        ``v_act = sum(itank_x * v_x)`` over legs in ``pwm`` (each fitted at its true
        instants), current from :meth:`fit_tank`. Unlike telemetry ``v1``/``lag``/``z`` this
        includes the deadtime / hard-switching shift of the real edges. Returns
        ``v1_act, lag_act, z_act, i1_wave, vph_max``; nan when the BEMF dividers clip
        (node above ``vsat``, i.e. VBUS above ~17 V) or for raw waves.
        """
        out = dict.fromkeys(("v1_act", "lag_act", "z_act", "i1_wave", "vph_max"), math.nan)
        if self.raw or not self.columns:
            return out
        fi = self.fit_tank(itank)
        out["i1_wave"] = fi.amp
        a_v = b_v = 0.0
        used = False
        vmax = -math.inf
        for w, leg, mode in zip(itank, "abc", legs):
            key = f"v{leg}"
            if not w or mode != "pwm" or key not in self.columns:
                continue
            v = self.columns[key]
            if np.isfinite(v).any():
                vmax = max(vmax, float(np.nanmax(v)))
            fv = self.fit(key)
            a_v += w * fv.a
            b_v += w * fv.b
            used = True
        out["vph_max"] = vmax if math.isfinite(vmax) else math.nan
        vb = self.columns.get("vbus")
        vbus = float(np.nanmedian(vb)) if vb is not None and np.isfinite(vb).any() else math.nan
        if not used or not math.isfinite(vmax) or vmax > vsat or (math.isfinite(vbus) and vbus > vsat):
            return out
        v1 = math.hypot(a_v, b_v)
        out["v1_act"] = v1
        if _finite(fi.amp) and fi.amp > 1e-3:
            out["z_act"] = v1 / fi.amp
            out["lag_act"] = _wrap180(math.degrees(math.atan2(a_v, b_v)) - fi.phase_deg)
        return out

    def to_csv(self, path: str | Path) -> None:
        """Write a CSV with a ``# key=value`` header comment line (incl. ``dpos``)."""

        def fmt(v: Any) -> str:
            if isinstance(v, (list, tuple)):
                return ",".join(f"{x:.6g}" if isinstance(x, float) else str(x) for x in v)
            return str(v)

        hdr = " ".join(f"{k}={fmt(v)}" for k, v in self.header.items() if k != "cols")
        if "dpos" not in self.header:
            hdr += " dpos=" + ",".join(f"{self.dpos[c]:g}" for c in self.cols)
        data = np.column_stack([self.columns[c] for c in self.cols]) if self.columns else np.empty((0, 0))
        np.savetxt(path, data, delimiter=",", header=f"{hdr}\n" + ",".join(self.cols), comments="# ", fmt="%.6g")

    @classmethod
    def parse(cls, resp: Response, raw: bool = False) -> Wave:
        header: dict[str, Any] = {}
        cols: list[str] = []
        rows: list[list[float]] = []
        for ln in resp.data:
            if ln.startswith("W"):
                kv, _ = parse_kv(ln[1:])
                for k, v in kv.items():
                    if k == "cols":
                        header[k] = v.split(",")
                    elif k == "dpos":
                        header[k] = [float(x) if isinstance(parse_number(x), (int, float)) else math.nan
                                     for x in v.split(",")]
                    else:
                        header[k] = parse_number(v)
                cols = header.get("cols", [])
                continue
            parts = ln.split(",")
            try:
                rows.append([float(x) for x in parts])
            except ValueError:
                log.warning("wave: skipping malformed line %r", ln)
        if not cols:
            ncol = len(rows[0]) if rows else 0
            default = ["pos_deg", "ia", "ib", "ic", "va", "vb", "vc", "vbus", "valid"]
            cols = default[:ncol]
            header["cols"] = cols
        rows = [r for r in rows if len(r) == len(cols)]
        arr = np.array(rows, dtype=float).reshape(-1, len(cols)) if cols else np.empty((0, 0))
        columns = {c: arr[:, i].copy() for i, c in enumerate(cols)}
        if "valid" in columns:
            columns["valid"] = columns["valid"].astype(np.int64)
        n_hdr = header.get("n")
        if isinstance(n_hdr, (int, float)) and math.isfinite(n_hdr) and int(n_hdr) != arr.shape[0]:
            log.warning("wave: header n=%s but %d rows received", n_hdr, arr.shape[0])
        return cls(header=header, columns=columns, raw=raw)


# --------------------------------------------------------------------------- heartbeat


class _Lease:
    """Deadline until which the heartbeat may feed the firmware watchdog.

    Every API call renews it for ``lease_s``; :meth:`touch` with an explicit duration
    extends it. ``lease_s=None`` never expires (heartbeat as long as the process lives).
    """

    def __init__(self, lease_s: float | None):
        self.lease_s = lease_s
        self.until = time.monotonic() + (lease_s or 0.0)

    def touch(self, seconds: float | None = None) -> None:
        d = self.lease_s if seconds is None else seconds
        if d is None:
            return
        self.until = max(self.until, time.monotonic() + d)

    def active(self) -> bool:
        return self.lease_s is None or time.monotonic() < self.until

    def remaining(self) -> float:
        return math.inf if self.lease_s is None else self.until - time.monotonic()


class _Heartbeat:
    """Daemon thread that pings often enough to keep the firmware watchdog fed - but only
    while the lease is fresh and the main thread is alive, so a hung or finished program
    lets the firmware stop the bridge (fault ``comm``)."""

    def __init__(self, proto: EscProtocol, period_s: float, lease: _Lease):
        self.proto = proto
        self.period_s = period_s
        self.lease = lease
        self._stop = threading.Event()
        self.pings = 0
        self.failures = 0
        #: True while pings are suspended because the lease expired
        self.paused = False
        self.thread = threading.Thread(target=self._run, name="esc-tank-heartbeat", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        check = max(0.005, self.period_s / 4)
        while not self._stop.wait(check):
            if not threading.main_thread().is_alive():
                log.warning("main thread finished: heartbeat stops, firmware watchdog will stop the bridge")
                return
            if not self.lease.active():
                if not self.paused:
                    log.warning(
                        "no API call for %.3g s (lease): heartbeat paused, the firmware watchdog will stop "
                        "the bridge; call dev.keepalive(seconds) before long waits", self.lease.lease_s,
                    )
                self.paused = True
                continue
            self.paused = False
            if time.monotonic() - self.proto.last_tx < self.period_s:
                continue
            try:
                self.proto.request("ping", timeout=max(0.2, self.period_s))
                self.pings += 1
            except EscConnectionError:
                return
            except Exception as e:  # noqa: BLE001 - keep trying; the watchdog is the backstop
                self.failures += 1
                log.warning("heartbeat ping failed: %s", e)

    def stop(self) -> None:
        self._stop.set()
        if threading.current_thread() is not self.thread:
            self.thread.join(timeout=2.0)


# --------------------------------------------------------------------------- device


class EscTank:
    """Connection to the esc-tank firmware (real board or :class:`~esc_tank.mock.MockDevice`).

    Prefer :meth:`open`. The object is a context manager; leaving the ``with`` block
    (normally or by exception, including Ctrl-C) always sends ``stop``.

    Args:
        proto: a connected :class:`EscProtocol`.
        wdt_ms: firmware communication watchdog to configure (``wdt_ms`` parameter).
            A heartbeat thread pings every ``wdt_ms/3`` when the link is otherwise idle.
            0 disables both the watchdog and the heartbeat.
        heartbeat: set False to configure ``wdt_ms`` but not run the heartbeat
            (the caller must then talk to the device often enough itself).
        lease_s: the heartbeat only feeds the watchdog while the last API call is younger
            than this [s]; renewed by every call, extended by :meth:`keepalive`. ``None``
            = feed for as long as the process lives (NOT recommended: a hung script then
            keeps the bridge running).
        min_deadtime_ns: client-side deadtime floor used only if the firmware has no
            ``dt_min`` parameter (with ``dt_min`` the host mirrors the firmware's floor).
        track_sweeps: read the sweep counter after every ``set``/``start`` so that
            :meth:`wait_settled` can tell which sweeps are new.
        stop_on_open: send ``stop`` right after connecting (known-safe initial state).
        mock: the simulator instance when the transport is in-process (else None).
    """

    def __init__(
        self,
        proto: EscProtocol,
        *,
        wdt_ms: int = 1000,
        heartbeat: bool = True,
        lease_s: float | None = DEFAULT_LEASE_S,
        min_deadtime_ns: float = DEFAULT_MIN_DEADTIME_NS,
        track_sweeps: bool = True,
        stop_on_open: bool = True,
        mock: MockDevice | None = None,
    ):
        self.proto = proto
        self.mock = mock
        self.track_sweeps = track_sweeps
        self.params: dict[str, ParamInfo] = {}
        self.p = ParamProxy(self)
        self.last_telemetry: dict[str, Any] = {}
        self.last_fault_event: Event | None = None
        #: the unexpected ``!BOOT`` that made this session stale (None = session valid)
        self.boot_event: Event | None = None
        self._expect_boot = False
        self._initializing = True
        self._boot_during_init = False
        self._sweep_baseline: int | None = None
        self._heartbeat: _Heartbeat | None = None
        self._closed = False
        self.wdt_ms = int(wdt_ms)
        self.min_deadtime_ns = float(min_deadtime_ns)
        self.lease = _Lease(lease_s)
        # The reader thread must not keep `self` alive (so the finalizer can run): route
        # events through a weak reference.
        wself = weakref.ref(self)

        def _event_hook(ev: Event) -> None:
            obj = wself()
            if obj is not None:
                obj._on_event(ev)

        proto.add_event_callback(_event_hook)
        self._hb_box: list[_Heartbeat | None] = [None]
        #: runs stop + close when garbage collected or at interpreter exit
        self._finalizer = weakref.finalize(self, EscTank._finalize, proto, self._hb_box)
        if stop_on_open:
            self.stop()
        self.refresh_params()
        self._setup_watchdog(heartbeat)
        self._initializing = False
        if self._boot_during_init:  # the board reset while we were configuring it: redo
            log.warning("firmware reset during connect; re-reading parameters and re-arming wdt_ms")
            self._boot_during_init = False
            self.refresh_params()
            self._arm_wdt()

    # ------------------------------------------------------------------ construction
    @classmethod
    def open(
        cls,
        port: str = "auto",
        baud: int = 1_000_000,
        *,
        mock: bool = False,
        mock_config: MockConfig | None = None,
        wdt_ms: int = 1000,
        heartbeat: bool = True,
        lease_s: float | None = DEFAULT_LEASE_S,
        min_deadtime_ns: float = DEFAULT_MIN_DEADTIME_NS,
        timeout: float = 1.0,
        connect_retries: int = 5,
        track_sweeps: bool = True,
        stop_on_open: bool = True,
        transport: Transport | None = None,
    ) -> EscTank:
        """Open a connection.

        Args:
            port: ``"auto"`` (find the ST-LINK VCP by USB VID/PID), e.g. ``"COM3"``, or a
                pyserial URL (``"loop://"``, ``"socket://host:port"``).
            baud: UART baud rate (firmware default 2 000 000).
            mock: use the in-process simulator instead of hardware.
            mock_config: optional :class:`~esc_tank.mock.MockConfig` for the simulator.
            transport: use this transport instead (advanced / tests).
            Other args: see the class docstring.
        """
        mock_dev = None
        if transport is None:
            if mock:
                from .mock import MockConfig, MockDevice

                mock_dev = MockDevice(mock_config or MockConfig())
                transport = InProcessTransport(mock_dev)
            else:
                if port == "auto":
                    port = find_port()
                transport = SerialTransport(port, baud)
        elif isinstance(transport, InProcessTransport):
            mock_dev = transport.device  # type: ignore[assignment]
        proto = EscProtocol(transport, timeout=timeout)
        try:
            proto.connect(retries=connect_retries)
            return cls(
                proto,
                wdt_ms=wdt_ms,
                heartbeat=heartbeat,
                lease_s=lease_s,
                min_deadtime_ns=min_deadtime_ns,
                track_sweeps=track_sweeps,
                stop_on_open=stop_on_open,
                mock=mock_dev,
            )
        except BaseException:
            proto.close()
            raise

    def _arm_wdt(self) -> None:
        if "wdt_ms" in self.params:
            self.set(wdt_ms=self.wdt_ms)
        elif self.wdt_ms:
            log.warning("firmware has no wdt_ms parameter; heartbeat only")

    def _setup_watchdog(self, heartbeat: bool) -> None:
        self._arm_wdt()
        if heartbeat and self.wdt_ms > 0:
            self._heartbeat = _Heartbeat(self.proto, self.wdt_ms / 3000.0, self.lease)
            self._hb_box[0] = self._heartbeat

    def _on_event(self, ev: Event) -> None:
        """Runs on the reader thread: bookkeeping only, never commands."""
        name = ev.name.upper()
        if name == "BOOT":
            if self._expect_boot:
                self._expect_boot = False
            elif self._initializing:
                self._boot_during_init = True
            else:
                self.boot_event = ev
                log.error(
                    "firmware reset detected (%s): all parameters are back at their defaults "
                    "(wdt_ms=0, ocp_sw, legs, itank ...); set()/start() refuse until dev.recover()", ev.raw,
                )
        if name == "FAULT" or (name == "STATE" and ev.kv.get("state") == "fault"):
            self.last_fault_event = ev

    # ------------------------------------------------------------------ context manager
    def __enter__(self) -> EscTank:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if exc_type is not None:
            self.emergency_stop()
        self.close(stop=True)

    @staticmethod
    def _finalize(proto: EscProtocol, hb_box: list[_Heartbeat | None]) -> None:
        """Safety net if the object is dropped / the interpreter exits without close().

        The finalizer can run on ANY thread (cyclic GC), including the protocol's reader
        thread or the heartbeat thread, possibly while that thread holds locks. It therefore
        never waits for a reply: it writes a tagged ``stop`` without the request lock (the
        late reply is discarded as stale) and, when on an internal thread, hands the close
        over to a helper thread.
        """
        hb = hb_box[0]
        cur = threading.current_thread()
        if cur is proto.reader_thread or (hb is not None and cur is hb.thread):
            threading.Thread(
                target=EscTank._finalize_now, args=(proto, hb), name="esc-tank-finalizer", daemon=True
            ).start()
        else:
            EscTank._finalize_now(proto, hb)

    @staticmethod
    def _finalize_now(proto: EscProtocol, hb: _Heartbeat | None) -> None:
        if hb is not None:
            hb.stop()
        try:
            proto.write_unchecked("@fin stop")
        except Exception as e:  # noqa: BLE001
            log.error("finalizer could not send stop: %s", e)
        try:
            proto.close()
        except Exception as e:  # noqa: BLE001
            log.error("finalizer could not close the connection: %s", e)

    def close(self, stop: bool = True) -> None:
        """Stop the heartbeat, send ``stop`` (unless ``stop=False``) and close the port."""
        if self._closed:
            return
        self._finalizer.detach()
        if self._heartbeat:
            self._heartbeat.stop()
            self._heartbeat = None
            self._hb_box[0] = None
        if stop:
            try:
                self.stop()
            except Exception as e:  # noqa: BLE001
                log.error("stop on close failed: %s", e)
        self._closed = True
        self.proto.close()

    @property
    def closed(self) -> bool:
        return self._closed

    # ------------------------------------------------------------------ lease
    @property
    def lease_s(self) -> float | None:
        """Heartbeat lease [s] (None = unlimited). Settable."""
        return self.lease.lease_s

    @lease_s.setter
    def lease_s(self, v: float | None) -> None:
        self.lease.lease_s = v
        self.lease.touch()

    def keepalive(self, seconds: float) -> None:
        """Keep feeding the firmware watchdog for ``seconds`` without API calls (e.g. before
        a long ``time.sleep`` or a slow instrument read). The normal lease resumes after."""
        self.lease.touch(float(seconds))

    # ------------------------------------------------------------------ low level
    def request(self, line: str, timeout: float | None = None) -> Response:
        """Send a raw command line and return the :class:`Response` (raises on ERR).

        Raw lines bypass the client-side checks (ranges, deadtime floor, reset detection).
        """
        self.lease.touch()
        return self.proto.request(line, timeout=timeout)

    raw = request

    @property
    def events(self) -> queue.Queue[Event]:
        """Queue of asynchronous :class:`~esc_tank.protocol.Event` objects."""
        return self.proto.events

    def on_event(self, cb: EventCallback) -> None:
        """Register a callback for ``!`` events (runs on the reader thread)."""
        self.proto.add_event_callback(cb)

    def ping(self) -> float:
        """Round-trip time in seconds."""
        t0 = time.perf_counter()
        self.request("ping")
        return time.perf_counter() - t0

    # ------------------------------------------------------------------ session state
    @property
    def stale(self) -> bool:
        """True after an unexpected firmware reset until :meth:`recover`."""
        return self.boot_event is not None

    def _check_stale(self) -> None:
        if self.boot_event is not None:
            raise EscResetError(
                f"firmware reset since this session configured it ({self.boot_event.raw}); every parameter "
                "is back at its default (wdt_ms=0, ocp_sw, legs, itank ...). Call dev.recover() and re-apply "
                "your configuration.",
                self.boot_event,
            )

    def recover(self) -> Event | None:
        """Accept an unexpected firmware reset: re-discover parameters and re-arm ``wdt_ms``.

        The rest of the configuration (topology, protection, setpoints) is NOT restored -
        re-apply it. Returns the ``!BOOT`` event that caused it (or None).
        """
        ev, self.boot_event = self.boot_event, None
        self.refresh_params()
        self._arm_wdt()
        return ev

    # ------------------------------------------------------------------ parameters
    def refresh_params(self) -> dict[str, ParamInfo]:
        """(Re)discover parameters with ``list``."""
        resp = self.request("list", timeout=max(2.0, self.proto.timeout))
        params: dict[str, ParamInfo] = {}
        for ln in resp.data:
            if not ln.startswith("P"):
                continue
            try:
                info = ParamInfo.from_list_line(ln)
            except (KeyError, ValueError) as e:
                log.warning("cannot parse list line %r: %s", ln, e)
                continue
            params[info.name] = info
        n = resp.kv.get("n")
        if n is not None and n.isdigit() and int(n) != len(params):
            log.warning("list: OK n=%s but %d parameters parsed", n, len(params))
        self.params = params
        return params

    def param(self, name: str) -> ParamInfo:
        """Metadata of parameter ``name`` (local ``EscError(3)`` if unknown)."""
        try:
            return self.params[name]
        except KeyError:
            raise make_error(3, f"unknown parameter {name!r}", local=True) from None

    def get(self, *names: str) -> Any:
        """``get("freq")`` -> value; ``get("freq", "dt_hs")`` -> dict; ``get()`` -> all."""
        if not names:
            return dict(self.get_many(list(self.params)))
        vals = self.get_many(names)
        return vals[names[0]] if len(names) == 1 else vals

    def get_many(self, names: Iterable[str]) -> dict[str, Any]:
        """Query several parameters, split over multiple lines if needed."""
        from .protocol import MAX_LINE, MAX_TOKENS

        names = list(names)
        for n in names:
            self.param(n)
        batches: list[list[str]] = []
        cur: list[str] = []
        for n in names:  # keep each line below the firmware's length / token limits
            if cur and (len(" ".join(["@hffffff get", *cur, n])) > MAX_LINE - 10 or len(cur) + 3 > MAX_TOKENS):
                batches.append(cur)
                cur = []
            cur.append(n)
        if cur:
            batches.append(cur)
        out: dict[str, Any] = {}
        for batch in batches:
            resp = self.request("get " + " ".join(batch))
            for k, s in resp.kv.items():
                info = self.params.get(k)
                v = info.parse_value(s) if info else parse_number(s)
                if info:
                    info.value = v
                out[k] = v
        return out

    def set(self, values: Mapping[str, Any] | None = None, /, **kw: Any) -> dict[str, Any]:
        """Set one or more parameters in ONE ``set`` line (all-or-nothing on the device).

        ``dev.set(freq=25e3, dt_hs=300)`` or ``dev.set({"freq": 25e3})``. Values are
        validated client-side first (type, range, access, deadtime floor). Returns the
        values as stored. Raises :class:`EscResetError` after an unexpected firmware reset.
        """
        items: dict[str, Any] = dict(values or {})
        items.update(kw)
        return self.set_many(items)

    def deadtime_floor(self, pending: Mapping[str, Any] | None = None) -> float:
        """Lowest allowed ``dt_hs``/``dt_ls`` [ns]: the firmware's ``dt_min`` (taking a
        ``dt_min`` in ``pending`` into account) or, without it, :attr:`min_deadtime_ns`."""
        if "dt_min" in self.params:
            v = (pending or {}).get("dt_min", self.params["dt_min"].value)
            try:
                return float(v)
            except (TypeError, ValueError):
                return self.min_deadtime_ns
        return self.min_deadtime_ns

    def _check_deadtime(self, items: Mapping[str, Any]) -> None:
        floor = self.deadtime_floor(items)
        for k in ("dt_hs", "dt_ls"):
            if k not in items:
                continue
            try:
                v = float(items[k])
            except (TypeError, ValueError):
                continue  # format_value reports it
            if v < floor - 1e-9:
                how = "dt_min=... in the same set()" if "dt_min" in self.params else "dev.min_deadtime_ns = ..."
                raise make_error(
                    4, f"{k}={v:g} ns is below the deadtime floor {floor:g} ns (shoot-through guard; "
                    f"lower it deliberately with {how})", local=True,
                )

    def set_many(self, items: Mapping[str, Any], *, validate: bool = True) -> dict[str, Any]:
        """Like :meth:`set`; ``validate=False`` skips client-side checks (testing)."""
        if not items:
            return {}
        self._check_stale()
        parts: list[str] = []
        if validate:
            self._check_deadtime(items)
        for name, value in items.items():
            if validate:
                parts += [name, self.param(name).format_value(value)]
            else:
                if isinstance(value, bool):
                    s = "1" if value else "0"
                elif isinstance(value, float):
                    s = _fmt_float(value)
                else:
                    s = str(value)
                parts += [name, s]
        resp = self.request("set " + " ".join(parts))
        stored: dict[str, Any] = {}
        for k, s in resp.kv.items():
            info = self.params.get(k)
            v = info.parse_value(s) if info else parse_number(s)
            if info:
                info.value = v
            stored[k] = v
        if "ps_ab" in stored and "ps_ab" in self.params:  # firmware side effect, not echoed
            ps = float(stored["ps_ab"])
            for leg, v in (("ph_a", (180.0 - ps) / 2), ("ph_b", -(180.0 - ps) / 2)):
                if leg in self.params and leg not in stored:
                    self.params[leg].value = v
        self.mark_setpoint_change()
        return stored

    def apply_baseline(self, **overrides: Any) -> dict[str, Any]:
        """Put the open-loop settings into a known-safe state (:data:`SAFE_BASELINE` plus
        ``overrides``, only parameters the firmware has): controller off, no soft start, no
        slew limits, full-period sampling window, default deadtime floor and deadtimes.

        Use this (or :meth:`reset`) at the start of every script: parameters survive in
        firmware RAM between host sessions. Raises :class:`EscError` if ``ctrl`` is not
        ``off`` afterwards.
        """
        vals = {k: v for k, v in {**SAFE_BASELINE, **overrides}.items() if k in self.params}
        missing = sorted(set(SAFE_BASELINE) - set(vals))
        if missing:
            log.info("baseline: firmware has no %s", missing)
        stored = self.set(vals) if vals else {}
        self.assert_open_loop()
        return stored

    def assert_open_loop(self) -> None:
        """Raise :class:`EscError` (code 6, local) unless ``ctrl`` is ``off`` on the device."""
        if "ctrl" in self.params:
            c = self.get("ctrl")
            if c != "off":
                raise make_error(6, f"controller active (ctrl={c}); expected ctrl=off for open-loop work", local=True)

    def mark_setpoint_change(self) -> None:
        self._sweep_baseline = None
        if not self.track_sweeps:
            return
        try:
            sw = self.telemetry().get("sweep")
            self._sweep_baseline = sw if isinstance(sw, int) else None
        except (EscError, EscTimeoutError) as e:
            log.debug("could not read sweep baseline: %s", e)

    # ------------------------------------------------------------------ telemetry etc.
    def telemetry(self) -> dict[str, Any]:
        """Telemetry snapshot (``t``) with typed values; unknown keys are kept."""
        resp = self.request("t")
        tel = {k: parse_telemetry_value(k, v) for k, v in resp.kv.items()}
        self.last_telemetry = tel
        return tel

    t = telemetry

    def telemetry_keys(self) -> list[dict[str, str]]:
        """``tlist``: ``[{name, unit, desc}, ...]``."""
        resp = self.request("tlist")
        out = []
        for ln in resp.data:
            if ln.startswith("T"):
                kv, _ = parse_kv(ln[1:])
                if kv.get("unit") == "-":
                    kv["unit"] = ""
                out.append(kv)
        return out

    def info(self) -> dict[str, str]:
        """``info`` key/values as strings."""
        return dict(self.request("info").kv)

    def help(self) -> list[str]:
        return self.request("help").data

    def stats(self) -> dict[str, Any]:
        """``stats`` with auto-typed values."""
        return {k: parse_number(v) for k, v in self.request("stats").kv.items()}

    def faults(self) -> list[dict[str, Any]]:
        """``fault`` lines as dicts: ``name, active, latched, count, info`` (+extra keys)."""
        out = []
        for ln in self.request("fault").data:
            if not ln.startswith("F"):
                continue
            kv, _ = parse_kv(ln[1:])
            d: dict[str, Any] = {}
            for k, v in kv.items():
                if k in ("active", "latched"):
                    d[k] = v not in ("0", "")
                elif k == "count":
                    n = parse_number(v)
                    d[k] = int(n) if isinstance(n, (int, float)) and math.isfinite(n) else v
                elif k in ("name", "info"):
                    d[k] = v
                else:
                    d[k] = parse_number(v)
            out.append(d)
        return out

    def active_faults(self) -> list[str]:
        """Names of faults that are active or latched."""
        return [f["name"] for f in self.faults() if f.get("active") or f.get("latched")]

    def wave(self, raw: bool = False, timeout: float = 3.0) -> Wave:
        """Last completed equivalent-time sweep (``wave`` / ``wave raw``)."""
        resp = self.request("wave raw" if raw else "wave", timeout=timeout)
        return Wave.parse(resp, raw=raw)

    def leg_config(self) -> tuple[tuple[int, int, int], tuple[str, str, str]]:
        """``((itank_a, itank_b, itank_c), (leg_a, leg_b, leg_c))`` read from the device."""
        names = [n for n in ("itank_a", "itank_b", "itank_c", "leg_a", "leg_b", "leg_c") if n in self.params]
        got = self.get_many(names) if names else {}
        itank = tuple(int(got.get(f"itank_{x}", 1 if x == "a" else 0) or 0) for x in "abc")
        legs = tuple(str(got.get(f"leg_{x}", "pwm" if x == "a" else "off")) for x in "abc")
        return itank, legs  # type: ignore[return-value]

    # ------------------------------------------------------------------ state
    def start(self, timeout: float = 2.0) -> str:
        """Precharge and start switching. Raises ``EscFaultError`` (7) / ``EscError`` (8, 9),
        :class:`EscResetError` after an unexpected firmware reset."""
        self._check_stale()
        resp = self.request("start", timeout=timeout)
        self.mark_setpoint_change()
        return resp.kv.get("state", "")

    def stop(self) -> str:
        """Stop switching immediately. Retries once (unacknowledged) on timeout."""
        try:
            return self.request("stop").kv.get("state", "")
        except (EscTimeoutError, EscConnectionError):
            self.emergency_stop()
            return self.request("stop").kv.get("state", "")

    def emergency_stop(self) -> None:
        """Write a tagged ``stop`` immediately, without the request lock or waiting for the
        reply (the reply is later discarded as stale)."""
        try:
            self.proto.write_unchecked("@estop stop")
            self.proto.mark_desync()
        except Exception as e:  # noqa: BLE001
            log.error("emergency stop write failed: %s", e)

    def clear(self) -> int:
        """Clear latched faults whose cause is gone; returns the remaining bitmask."""
        s = self.request("clear").kv.get("faults", "0")
        v = parse_telemetry_value("faults", s)
        return v if isinstance(v, int) else 0

    def cal(self, timeout: float = 3.0) -> dict[str, float]:
        """Re-measure current-sense offsets (stopped only)."""
        out: dict[str, float] = {}
        for k, v in self.request("cal", timeout=timeout).kv.items():
            n = parse_number(v)
            out[k] = float(n) if isinstance(n, (int, float)) else math.nan
        return out

    def reset(self, timeout: float = 5.0) -> None:
        """Reset the MCU (all parameters to defaults), wait for ``!BOOT``, re-discover and
        re-arm the watchdog. Clears a stale session (:meth:`recover`)."""
        self.proto.drain_events()
        self._expect_boot = True
        try:
            try:
                self.request("reset")
            except EscTimeoutError:
                pass
            deadline = time.monotonic() + timeout
            booted = False
            while time.monotonic() < deadline and not booted:
                try:
                    ev = self.proto.events.get(timeout=0.1)
                    booted = ev.name.upper() == "BOOT"
                except queue.Empty:
                    pass
            if not booted:
                log.warning("reset: no !BOOT within %.3g s", timeout)
            self.proto.connect()
        finally:
            self._expect_boot = False
        self.boot_event = None
        self.refresh_params()
        self._arm_wdt()

    def wait_settled(
        self, n_sweeps: int = 2, timeout: float = 5.0, poll_s: float = 0.01, invalid_after: int = 3
    ) -> dict[str, Any]:
        """Wait until ``n_sweeps`` new clean sweeps completed after the last set()/start().

        The sweep that was in progress when the setpoint changed is never counted; a
        sweep reported with ``sweep_ok=0`` restarts the count. Returns the telemetry of
        the final poll.

        Raises:
            EscFaultError: the bridge faulted.
            EscError: code 6 if it is not running.
            EscMeasurementError: ``invalid_after`` new sweeps completed with an invalid fit
                (``sweep_ok=0`` and ``i1=nan``) - more waiting will not help (0 disables).
            EscTimeoutError: timeout.
        """
        deadline = time.monotonic() + timeout
        tel = self.telemetry()
        base = self._sweep_baseline
        if base is None:
            base = tel.get("sweep") if isinstance(tel.get("sweep"), int) else None
            self._sweep_baseline = base
        if base is None:  # firmware without a sweep counter: best effort
            time.sleep(0.05 * n_sweeps)
            return self.telemetry()
        eff = base + 1
        bad: set[int] = set()
        while True:
            state = tel.get("state")
            if state == "fault":
                raise EscFaultError(7, f"bridge faulted (faults=0x{tel.get('faults', 0):x})", local=True)
            if state not in ("run", "precharge"):
                raise make_error(6, f"bridge not running (state={state})", local=True)
            s, ok = tel.get("sweep"), tel.get("sweep_ok")
            if isinstance(s, int):
                if ok == 1 and s - eff >= n_sweeps:
                    return tel
                if ok != 1 and s > eff:
                    eff = s
                    if not _finite(tel.get("i1")):  # completed after the change, fit invalid
                        bad.add(s)
                        if invalid_after and len(bad) >= invalid_after:
                            raise EscMeasurementError(
                                f"{len(bad)} new sweeps with an invalid fit (fit_n={tel.get('fit_n')}, the firmware "
                                f"needs >= {FIT_MIN_N} valid samples): check itank_x / leg modes, or shorten "
                                "deadtime / i_blank_ns at this frequency",
                                tel,
                            )
            if time.monotonic() > deadline:
                raise EscTimeoutError(
                    f"not settled after {timeout:g} s (sweep={s} baseline={base} sweep_ok={ok} "
                    f"fit_n={tel.get('fit_n')})"
                )
            time.sleep(poll_s)
            tel = self.telemetry()

    # ------------------------------------------------------------------ control presets
    def _act_limits(self, act: str, lo: float | None, hi: float | None) -> tuple[float, float]:
        """Actuator limits for ``ctrl_min``/``ctrl_max``: both sent explicitly, a missing bound
        filled from the actuator parameter's own range. Never sends a single 0 bound: older
        firmware treated only "both 0" as "actuator range" and rejected ``ctrl_min >
        ctrl_max`` (so ``fmin=16000`` alone failed with ERR 4); current firmware reads 0 per
        side as "that side's own bound" - explicit values mean the same to both."""
        if lo is None and hi is None:
            return 0.0, 0.0
        info = self.params.get(act)
        amin = info.min if info is not None and info.min is not None else -1e6
        amax = info.max if info is not None and info.max is not None else 1e6
        lo_v = amin if lo is None else float(lo)
        hi_v = amax if hi is None else float(hi)
        if lo_v > hi_v:
            raise ValueError(f"{act} limits: min {lo_v:g} > max {hi_v:g}")
        if lo_v == 0.0 and hi_v == 0.0:
            raise ValueError(f"{act} limits 0..0 would mean 'actuator range' to the firmware")
        return lo_v, hi_v

    def _check_full_bridge(self) -> None:
        """Local ``EscError(8)`` unless the device runs the A-B full bridge that ``ps_ab``
        acts on (on a half bridge ps_ab only shifts leg A's phase: no amplitude control)."""
        need = {"leg_a": "pwm", "leg_b": "pwm", "inv_b": True}
        got = self.get_many([n for n in need if n in self.params])
        bad = [f"{k}={int(got[k]) if isinstance(got[k], bool) else got[k]}"
               for k, v in need.items() if k in got and got[k] != v]
        if bad:
            raise make_error(
                8, f"ps_ab control needs the A-B full bridge (leg_a=pwm leg_b=pwm inv_b=1), device has "
                f"{' '.join(bad)}; stop and apply the 'full' topology first", local=True,
            )

    def _ctrl_apply(self, values: dict[str, Any], enable: bool) -> dict[str, Any]:
        values = {k: v for k, v in values.items() if v is not None}
        values["ctrl"] = "pi" if enable else "off"  # last, so gains/limits land first
        return self.set(values)

    def pll(
        self,
        lag_deg: float = 20.0,
        kp: float = 5.0,
        ki: float = 1000.0,
        fmin: float | None = None,
        fmax: float | None = None,
        *,
        slew: float | None = None,
        zvs_lag_min: float | None = None,
        enable: bool = True,
    ) -> dict[str, Any]:
        """Phase-lock: regulate current lag (deg) with frequency. ``kp, ki >= 0`` (Hz/deg, Hz/(deg*s)).
        A missing ``fmin``/``fmax`` is the ``freq`` parameter's own limit."""
        if kp < 0 or ki < 0:
            raise ValueError("lag-by-frequency needs kp >= 0 and ki >= 0 (higher f -> more lag)")
        lo, hi = self._act_limits("freq", fmin, fmax)
        return self._ctrl_apply(
            dict(
                ctrl_meas="lag", ctrl_act="freq", ctrl_sp=lag_deg, ctrl_kp=kp, ctrl_ki=ki,
                ctrl_min=lo, ctrl_max=hi, ctrl_slew=slew, zvs_lag_min=zvs_lag_min,
            ),
            enable,
        )

    def current_by_freq(
        self,
        i_target: float,
        kp: float = -100.0,
        ki: float = -10000.0,
        fmin: float | None = None,
        fmax: float | None = None,
        *,
        meas: str = "i1",
        slew: float | None = None,
        zvs_lag_min: float | None = None,
        enable: bool = True,
    ) -> dict[str, Any]:
        """Current (or ``meas="power"``/``"irms"``) control by frequency, above resonance.

        ``kp, ki <= 0`` (raising f above resonance lowers current). ``fmin`` is required
        and must be above resonance; ``fmax`` defaults to the ``freq`` parameter's maximum.
        """
        if fmin is None:
            raise ValueError("fmin is required (choose it above the tank resonance)")
        if kp > 0 or ki > 0:
            raise ValueError("current-by-frequency needs kp <= 0 and ki <= 0")
        lo, hi = self._act_limits("freq", fmin, fmax)
        return self._ctrl_apply(
            dict(
                ctrl_meas=meas, ctrl_act="freq", ctrl_sp=i_target, ctrl_kp=kp, ctrl_ki=ki,
                ctrl_min=lo, ctrl_max=hi, ctrl_slew=slew, zvs_lag_min=zvs_lag_min,
            ),
            enable,
        )

    def ps_ab_control(
        self,
        i_target: float,
        kp: float = 2.0,
        ki: float = 400.0,
        psmin: float | None = None,
        psmax: float | None = None,
        *,
        meas: str = "i1",
        slew: float | None = None,
        zvs_lag_min: float | None = None,
        enable: bool = True,
    ) -> dict[str, Any]:
        """Phase-shift full bridge: regulate ``meas`` with ``ps_ab`` (deg). ``kp, ki >= 0``.
        A missing ``psmin``/``psmax`` is the ``ps_ab`` parameter's own limit; ``zvs_lag_min``
        tunes the firmware ZVS guard (it raises ``ps_ab`` while ``lag_ref`` is too small, but
        only while ``lag`` itself minus the deadtime bias clears ``zvs_lag_min``: near or below
        resonance only a higher frequency helps; ``-90`` switches the guard off).

        Needs the A-B full bridge on the device (``leg_a=pwm``, ``leg_b=pwm``, ``inv_b=1``,
        e.g. ``sweep.apply_topology(dev, "full")``); otherwise raises a local ``EscError(8)``.
        """
        if kp < 0 or ki < 0:
            raise ValueError("ps_ab control needs kp >= 0 and ki >= 0")
        self._check_full_bridge()
        lo, hi = self._act_limits("ps_ab", psmin, psmax)
        return self._ctrl_apply(
            dict(
                ctrl_meas=meas, ctrl_act="ps_ab", ctrl_sp=i_target, ctrl_kp=kp, ctrl_ki=ki,
                ctrl_min=lo, ctrl_max=hi, ctrl_slew=slew, zvs_lag_min=zvs_lag_min,
            ),
            enable,
        )

    def ctrl_off(self) -> dict[str, Any]:
        """Disable the closed loop (``ctrl=off``); the actuator stays where the loop left it."""
        return self.set(ctrl="off")

    # ------------------------------------------------------------------ misc
    def __repr__(self) -> str:
        return f"<EscTank {self.proto.transport.description} params={len(self.params)}>"
