"""Building blocks shared by the measurement scripts (``host/scripts``).

* :func:`parse_list` / :func:`freq_grid` - sweep axes from CLI strings.
* :data:`TOPOLOGIES` / :func:`apply_topology` / :func:`prepare_open_loop` - known-safe
  starting state and leg configuration presets.
* :class:`SafetyLimits` / :class:`SafetyAbort` - host-side abort conditions.
* :class:`CsvLog` - incremental CSV writer (partial runs are kept on disk).
* :func:`measure_point` - set, settle, read telemetry (+ scope), check limits.
* :class:`FreqStepper` - frequency stepping that refines near resonance and slows down
  (and finally stops the row) before the current reaches ``imax``.
"""
from __future__ import annotations

import csv
import logging
import math
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

import numpy as np

from .device import EscMeasurementError, EscTank
from .protocol import EscError, EscTimeoutError
from .scope import call_setup

log = logging.getLogger("esc_tank.sweep")

TIM_CLK = 170e6

#: Telemetry columns recorded per point (missing keys are written empty).
TELEMETRY_FIELDS: tuple[str, ...] = (
    "f", "i1", "lag", "lag_ref", "irms", "ipk", "v1", "z", "power", "icomm_r", "icomm_f",
    "vbus", "t_ntc", "dt_hs", "dt_ls", "ph_a", "ph_b", "fit_n", "fit_rms", "sweep", "sweep_ok", "state", "faults",
)
#: Columns from :meth:`esc_tank.device.Wave.actual_metrics` (measured switch-node voltage).
ACTUAL_FIELDS: tuple[str, ...] = ("v1_act", "lag_act", "z_act")

#: Leg configuration presets (only parameters the firmware actually has are sent).
TOPOLOGIES: dict[str, dict[str, Any]] = {
    # split-capacitor half bridge on leg A; tank current = leg A (valid while A's low side is on)
    "half": dict(mode="phase", leg_a="pwm", leg_b="off", leg_c="off", inv_a=0, ps_ab=180, ph_a=0,
                 itank_a=1, itank_b=0, itank_c=0, ref_leg=0),
    # tank between A and B, B held low: half-bridge drive; leg B's samples are valid all
    # period, leg A's while its low side conducts - each valid sample is one observation
    "halflow": dict(mode="phase", leg_a="pwm", leg_b="low", leg_c="off", inv_a=0, ps_ab=180, ph_a=0,
                    itank_a=1, itank_b=-1, itank_c=0, ref_leg=0),
    # split-capacitor half bridge on leg B (OUT2): leg A's low-side gate sits on the slow
    # PC13 pin, so leg B gives cleaner edges for deadtime studies
    "half_b": dict(mode="phase", leg_a="off", leg_b="pwm", leg_c="off", inv_b=0, ps_ab=180, ph_a=0, ph_b=0,
                   itank_a=0, itank_b=1, itank_c=0, ref_leg=1),
    # full bridge A-B, B inverted: full square wave across the tank
    "full": dict(mode="phase", leg_a="pwm", leg_b="pwm", leg_c="off", inv_a=0, inv_b=1, ps_ab=180, ph_a=0, ph_b=0,
                 itank_a=1, itank_b=-1, itank_c=0, ref_leg=0),
    "custom": {},
}


def apply_topology(dev: EscTank, name: str) -> dict[str, Any]:
    """Apply a :data:`TOPOLOGIES` preset (bridge must be stopped: mode/inv are not live)."""
    if name not in TOPOLOGIES:
        raise ValueError(f"unknown topology {name!r}; choose from {sorted(TOPOLOGIES)}")
    preset = {k: v for k, v in TOPOLOGIES[name].items() if k in dev.params}
    missing = set(TOPOLOGIES[name]) - set(preset)
    if missing:
        log.warning("firmware lacks parameters %s; skipped", sorted(missing))
    return dev.set(preset) if preset else {}


def prepare_open_loop(
    dev: EscTank,
    topology: str = "half",
    extra: Mapping[str, Any] | None = None,
    *,
    reset: bool = False,
    dt_min: float | None = None,
) -> None:
    """Known-safe open-loop configuration for a measurement script (bridge stopped):

    optional ``reset`` (all firmware defaults), then :meth:`EscTank.apply_baseline`
    (``ctrl=off``, no soft start / slew, full sampling window, deadtime floor ``dt_min``
    or 250 ns), the leg ``topology`` and finally ``extra`` (``--set``). Verifies that the
    controller is off.
    """
    dev.stop()
    if reset:
        dev.reset()
    overrides: dict[str, Any] = {}
    if dt_min is not None:
        overrides["dt_min"] = dt_min
        if dt_min > 500:
            overrides["dt_hs"] = overrides["dt_ls"] = dt_min
    dev.apply_baseline(**overrides)
    apply_topology(dev, topology)
    if extra:
        dev.set(dict(extra))
    dev.assert_open_loop()


def parse_list(spec: str | float | Sequence[float] | None) -> list[float]:
    """``"300,500,800"`` / ``"100:1000:100"`` (inclusive, start:stop:step) / mixtures."""
    if spec is None or spec == "":
        return []
    if isinstance(spec, (int, float)):
        return [float(spec)]
    if not isinstance(spec, str):
        return [float(v) for v in spec]
    out: list[float] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if ":" in part:
            a, b, *rest = (float(x) for x in part.split(":"))
            step = rest[0] if rest else (b - a)
            if step == 0:
                raise ValueError(f"zero step in {part!r}")
            n = math.floor((b - a) / step + 1e-9) + 1
            out.extend(a + i * step for i in range(max(n, 0)))
        else:
            out.append(float(part))
    return out


def freq_grid(f_from: float, f_to: float, points: int, log_spacing: bool = True) -> np.ndarray:
    """Grid from ``f_from`` to ``f_to`` (either direction), log or linear spaced."""
    if points < 2:
        return np.array([float(f_from)])
    if log_spacing:
        return np.geomspace(f_from, f_to, points)
    return np.linspace(f_from, f_to, points)


# --------------------------------------------------------------------------- adaptive stepping


class FreqStepper:
    """Frequency points from ``f_start`` to ``f_stop`` with a nominal step of
    ``(f_stop - f_start)/(points - 1)`` (in log space unless ``log_spacing=False``) that

    * refines the step by ``refine`` while ``|lag| < lag_band`` deg or right after the lag
      changed sign (inside the resonance's -3 dB band the lag is within +/-45 deg), and
    * when ``imax`` is given and ``i1`` has exceeded ``approach * imax``, extrapolates
      ``ln(i1)`` linearly from the last two points and shortens the step so the next point
      is predicted to stay below ``margin * imax``; if even ``min_step_rel`` would exceed
      it, the row stops (:attr:`stopped` says why) instead of driving into the limit.

    Usage::

        st = FreqStepper(30e3, 9e3, 41, imax=8)
        for f in st:
            row = measure(f)
            st.report(f, row["i1"], row["lag"])
    """

    def __init__(
        self,
        f_start: float,
        f_stop: float,
        points: int,
        *,
        log_spacing: bool = True,
        imax: float | None = None,
        approach: float = 0.5,
        margin: float = 0.9,
        lag_band: float = 45.0,
        refine: int = 4,
        min_step_rel: float = 0.001,
    ):
        if f_start <= 0 or f_stop <= 0:
            raise ValueError("frequencies must be > 0")
        self.log = log_spacing
        self.u0, self.u1 = self._u(f_start), self._u(f_stop)
        self.du0 = (self.u1 - self.u0) / max(1, points - 1)
        self.imax = imax
        self.approach = approach
        self.margin = margin
        self.lag_band = lag_band
        self.refine = max(1, int(refine))
        self.min_step_rel = min_step_rel
        self.hist: list[tuple[float, float, float]] = []  # (u, i1, lag)
        self._next: float | None = self.u0
        self._reported = False
        #: why the row ended early (None = reached ``f_stop``)
        self.stopped: str | None = None

    def _u(self, f: float) -> float:
        return math.log(f) if self.log else f

    def _f(self, u: float) -> float:
        return math.exp(u) if self.log else u

    def __iter__(self) -> Iterator[float]:
        while self._next is not None:
            u = self._next
            self._next = None  # report() sets it
            self._reported = False
            yield self._f(u)
            if not self._reported:
                raise RuntimeError("FreqStepper: call report() after each point")

    def report(self, f: float, i1: float, lag: float) -> None:
        """Feed back the measurement at ``f`` (``nan`` allowed); decides the next point."""
        self._reported = True
        u = self._u(f)
        self.hist.append((u, float(i1), float(lag)))
        if self.du0 == 0 or (self.u1 - u) * self.du0 <= 1e-12 * max(1.0, abs(u)):
            self._next = None  # reached the end
            return
        du = self.du0
        prev = self.hist[-2] if len(self.hist) > 1 else None
        near = math.isfinite(lag) and abs(lag) < self.lag_band
        crossed = prev is not None and math.isfinite(prev[2]) and math.isfinite(lag) and prev[2] * lag < 0
        if near or crossed:
            du = self.du0 / self.refine
        min_du = abs(self._u(self._f(u) * (1 + self.min_step_rel)) - u) * (1 if du > 0 else -1)
        if self.imax and math.isfinite(i1) and i1 > self.approach * self.imax:
            limit = self.margin * self.imax
            if i1 >= 0.97 * limit:
                self.stopped = f"i1={i1:.3g} A reached {self.margin:g}*imax at {f:.6g} Hz"
                self._next = None
                return
            if prev is not None and math.isfinite(prev[1]) and prev[1] > 0 and u != prev[0]:
                slope = (math.log(i1) - math.log(prev[1])) / (u - prev[0])  # d ln(i1) / du
                if slope * du > 0:  # current rising in the step direction
                    # the slope steepens towards resonance: aim at 2/3 of the remaining gap
                    du_max = (math.log(limit) - math.log(i1)) / (1.5 * slope)
                    if abs(du_max) < abs(du):
                        du = du_max
            else:  # no slope yet: be careful
                du = du / self.refine
            if abs(du) < abs(min_du):
                self.stopped = (f"next point predicted above {self.margin:g}*imax={limit:.3g} A "
                                f"(i1={i1:.3g} A at {f:.6g} Hz)")
                self._next = None
                return
        nxt = u + du
        if (self.u1 - nxt) * self.du0 < 0:  # do not overshoot the end point
            nxt = self.u1
        self._next = nxt


# --------------------------------------------------------------------------- limits


@dataclass
class SafetyLimits:
    """Host-side abort limits checked after every point (``None`` = not checked)."""

    imax: float | None = None  #: abort if ipk or i1 exceed this [A]
    tmax: float | None = None  #: abort if t_ntc exceeds this [degC]
    vbus_min: float | None = None  #: abort if vbus drops below this [V]


class SafetyAbort(RuntimeError):
    """Raised when a limit is exceeded or the bridge faulted."""


def check_limits(tel: Mapping[str, Any], limits: SafetyLimits) -> None:
    """Raise :class:`SafetyAbort` if the telemetry violates ``limits`` or shows a fault.

    While running, a ``nan`` ``i1`` (invalid fit) means the current is only partly known:
    ``ipk`` (max of the few valid samples) is still checked with a warning; if there are no
    current observations at all (``fit_n == 0`` / ``ipk`` nan) the current is unobservable
    and the check aborts.
    """
    if tel.get("state") == "fault":
        raise SafetyAbort(f"bridge faulted (faults=0x{int(tel.get('faults', 0) or 0):x})")

    def num(k: str) -> float:
        v = tel.get(k)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else math.nan

    if limits.imax is not None:
        if tel.get("state") in ("run", "precharge") and not math.isfinite(num("i1")):
            fit_n = num("fit_n")
            if not math.isfinite(num("ipk")) or fit_n == 0:
                raise SafetyAbort(
                    f"tank current not observable (i1=nan, fit_n={tel.get('fit_n')}): check itank_x / leg modes"
                )
            log.warning("i1 unknown (invalid fit, fit_n=%s); checking ipk=%.3g A only", tel.get("fit_n"), num("ipk"))
        for k in ("ipk", "i1"):
            if num(k) > limits.imax:
                raise SafetyAbort(f"{k}={num(k):.3g} A exceeds --imax {limits.imax:g} A")
    if limits.tmax is not None and num("t_ntc") > limits.tmax:
        raise SafetyAbort(f"t_ntc={num('t_ntc'):.3g} degC exceeds --tmax {limits.tmax:g}")
    if limits.vbus_min is not None and num("vbus") < limits.vbus_min:
        raise SafetyAbort(f"vbus={num('vbus'):.3g} V below {limits.vbus_min:g} V")


def setpoint_mismatch(tel: Mapping[str, Any], setpoints: Mapping[str, Any]) -> dict[str, tuple[float, float]]:
    """Applied values (telemetry ``f``, ``dt_hs``, ``dt_ls``, ``ph_x``) that differ from the
    requested setpoints by more than the timer quantization: ``{key: (set, applied)}``."""
    out: dict[str, tuple[float, float]] = {}

    def num(v: Any) -> float:
        try:
            return float(v)
        except (TypeError, ValueError):
            return math.nan

    f_app = num(tel.get("f"))
    if "freq" in setpoints:
        fs, fa = num(setpoints["freq"]), f_app
        if math.isfinite(fs) and math.isfinite(fa) and abs(fa - fs) > max(2 * fs * fs / TIM_CLK, 1e-4 * fs):
            out["f"] = (fs, fa)
    for k in ("dt_hs", "dt_ls"):
        if k in setpoints and k in tel:
            s, a = num(setpoints[k]), num(tel[k])
            if math.isfinite(s) and math.isfinite(a) and abs(a - s) > max(6.0, 0.02 * s):
                out[k] = (s, a)
    f_ref = f_app if math.isfinite(f_app) and f_app > 0 else num(setpoints.get("freq"))
    for k in ("ph_a", "ph_b", "ph_c"):
        if k in setpoints and k in tel:
            s, a = num(setpoints[k]), num(tel[k])
            tol = 360.0 * f_ref / TIM_CLK + 0.05 if math.isfinite(f_ref) else 0.5
            if math.isfinite(s) and math.isfinite(a) and abs(a - s) > tol:
                out[k] = (s, a)
    return out


# --------------------------------------------------------------------------- CSV


class CsvLog:
    """Append rows to a CSV, flushing after each row. A row with new keys extends the
    header (the file is rewritten once with the wider header), so no data is dropped."""

    def __init__(self, path: str | Path, columns: Iterable[str] = ()):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh: TextIO | None = None
        self._writer: csv.DictWriter[str] | None = None
        self._columns: list[str] = list(columns)
        self.rows = 0

    @property
    def columns(self) -> list[str]:
        return list(self._columns)

    def _open(self) -> None:
        fh: TextIO = open(self.path, "w", newline="", encoding="utf-8")  # noqa: SIM115 - kept open across writes
        self._fh = fh
        self._writer = csv.DictWriter(fh, fieldnames=self._columns, extrasaction="ignore")

    def _widen(self, new: list[str]) -> None:
        log.info("CSV %s: adding columns %s", self.path.name, new)
        assert self._fh is not None
        self._fh.close()
        with open(self.path, newline="", encoding="utf-8") as fh:
            old_rows = list(csv.DictReader(fh))
        self._columns += new
        self._open()
        assert self._writer is not None
        self._writer.writeheader()
        for r in old_rows:
            self._writer.writerow(r)

    def write(self, row: Mapping[str, Any]) -> None:
        if self._writer is None:
            self._columns += [k for k in row if k not in self._columns]
            self._open()
            assert self._writer is not None
            self._writer.writeheader()
        new = [k for k in row if k not in self._columns]
        if new:
            self._widen(new)
        assert self._writer is not None and self._fh is not None
        self._writer.writerow({k: _csv_value(v) for k, v in row.items()})
        self._fh.flush()
        self.rows += 1

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None

    def __enter__(self) -> CsvLog:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _csv_value(v: Any) -> Any:
    if isinstance(v, float):
        return f"{v:.9g}"
    return v


def read_csv(path: str | Path) -> list[dict[str, Any]]:
    """Read a CSV written by :class:`CsvLog` back with numeric conversion."""
    out = []
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            conv: dict[str, Any] = {}
            for k, v in row.items():
                try:
                    conv[k] = float(v) if v not in ("", None) else math.nan
                except ValueError:
                    conv[k] = v
            out.append(conv)
    return out


# --------------------------------------------------------------------------- one point


def scope_levels(tel: Mapping[str, Any], i_scale: float = 1.0) -> dict[str, float]:
    """Expected absolute peaks for scope autoranging: ``v`` = VBUS (switch node, DC
    coupled), ``i`` = ``ipk`` (or ``1.3*i1``) divided by the probe's A/V."""

    def num(k: str) -> float:
        v = tel.get(k)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else math.nan

    out: dict[str, float] = {}
    if math.isfinite(num("vbus")):
        out["v"] = num("vbus")
    ipk = num("ipk") if math.isfinite(num("ipk")) and num("ipk") > 0 else 1.3 * num("i1")
    if math.isfinite(ipk) and ipk > 0 and i_scale > 0:
        out["i"] = ipk / i_scale
    return out


def measure_point(
    dev: EscTank,
    setpoints: Mapping[str, Any],
    *,
    n_sweeps: int = 2,
    timeout: float = 5.0,
    limits: SafetyLimits | None = None,
    scope: Any = None,
    scope_i_scale: float = 1.0,
    actual: bool | str = "auto",
    extra: Mapping[str, Any] | None = None,
    t0: float | None = None,
) -> dict[str, Any]:
    """Apply ``setpoints`` (always sent - the host's parameter cache can be stale), wait for
    settled sweeps, read telemetry (and the scope), check limits. Returns one CSV row.

    Row extras: ``meas_ok`` (0 if the fit stayed invalid or settling timed out - the row is
    then mostly ``nan`` and ``note`` says why), ``sp_ok`` (0 if the applied ``f``/``dt``/
    ``ph`` differ from the setpoints), ``v1_act``/``lag_act``/``z_act`` (impedance referred
    to the measured switch-node voltage, see :meth:`Wave.actual_metrics`; ``actual="auto"``
    computes them while VBUS is below the BEMF divider clamp) and ``scope_*`` columns.

    Raises :class:`SafetyAbort` on limit violation or fault.
    """
    limits = limits or SafetyLimits()
    if setpoints:
        dev.set(dict(setpoints))
    meas_ok, note = 1, ""
    try:
        tel = dev.wait_settled(n_sweeps=n_sweeps, timeout=timeout)
    except EscMeasurementError as e:
        tel, meas_ok, note = e.telemetry, 0, "fit invalid"
        log.warning("point %s: %s", dict(setpoints), e.message)
    except EscTimeoutError as e:
        tel, meas_ok, note = dev.telemetry(), 0, "timeout"
        log.warning("point %s: %s", dict(setpoints), e)
    except EscError as e:  # fault (7), not running (6)
        tel = dev.telemetry()
        check_limits(tel, limits)
        raise SafetyAbort(f"wait_settled failed: {e}") from e
    row: dict[str, Any] = {"time_s": time.monotonic() - (t0 or 0.0)}
    row.update({f"{k}_set": v for k, v in setpoints.items()})
    if extra:
        row.update(extra)
    for k in TELEMETRY_FIELDS:
        row[k] = tel.get(k, math.nan)
    if isinstance(row.get("faults"), int):
        row["faults"] = f"0x{row['faults']:x}"
    row["meas_ok"] = meas_ok
    row["note"] = note
    mism = setpoint_mismatch(tel, setpoints)
    row["sp_ok"] = int(not mism)
    if mism:
        log.warning("applied values differ from setpoints: %s",
                    ", ".join(f"{k} set {s:g} applied {a:g}" for k, (s, a) in mism.items()))
    check_limits(tel, limits)
    for k in ACTUAL_FIELDS:
        row[k] = math.nan
    vbus = tel.get("vbus")
    want_actual = actual is True or (actual == "auto" and isinstance(vbus, float) and vbus < 16.5)
    if want_actual and meas_ok:
        try:
            itank, legs = dev.leg_config()
            m = dev.wave().actual_metrics(itank, legs)
            for k in ACTUAL_FIELDS:
                row[k] = m[k]
        except (EscError, EscTimeoutError) as e:
            log.warning("wave for actual metrics failed: %s", e)
    if scope is not None:
        for k in getattr(scope, "keys", ()):
            row[f"scope_{k}"] = math.nan
        try:
            call_setup(scope, float(tel.get("f") or setpoints.get("freq") or 0.0), scope_levels(tel, scope_i_scale))
            for k, v in scope.measure().items():
                row[f"scope_{k}"] = v
        except Exception as e:  # noqa: BLE001 - keep sweeping; scope data is optional
            log.warning("scope measurement failed: %s", e)
    return row
