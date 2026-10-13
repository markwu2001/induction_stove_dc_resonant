"""Pluggable oscilloscope interface for the Bode / deadtime scripts.

Any object with ``setup(freq_hint)`` and ``measure() -> dict[str, float]`` works
(:class:`Scope` protocol; ``setup`` may also accept ``levels=`` for vertical autoranging).
Provided:

* :class:`NullScope` - measures nothing (device telemetry only).
* :class:`ScpiScope` - pyvisa + a :class:`ScpiCommandMap` of ``MEASure`` queries,
  optionally plus waveform download and single-bin DFT (:func:`tone_phasor`).
  :data:`VENDOR_TEMPLATES` has starting points for Rigol, Siglent, Keysight, Tektronix.
* :class:`MockScope` - derives "scope" readings from the simulator, for dry runs.

Measurement key convention used by the templates (all floats, ``nan`` if invalid):
``ch1_vpp``, ``ch2_vpp``, ``ch1_vrms``, ``ch2_vrms``, ``freq`` (of ch1) and ``phase_12``
(phase of ch2 relative to ch1 in degrees; sign convention is vendor specific - check it
once with a known RC network). Typical hookup: CH1 = switch node (or across the bridge),
CH2 = current probe on the coil.

Impedance: CH1 is a square wave, so ``ch1_vpp / ch2_vpp`` is NOT |Z| (for a half bridge it
is ``VBUS/(2*I1)`` versus ``v1/i1 = 2*VBUS/(pi*I1)``, 21 % low). With waveform download
(``waveform_channels={"v": 1, "i": 2}``, the scripts' default) the fundamentals are
computed by single-bin DFT (``wf_v_amp``, ``wf_i_amp``, ``wf_i_deg``), which is what
:func:`scope_impedance` uses.
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import numpy as np

log = logging.getLogger("esc_tank.scope")


@runtime_checkable
class Scope(Protocol):
    """What the sweep scripts need from a scope."""

    def setup(self, freq_hint: float) -> None:
        """Prepare for a measurement near ``freq_hint`` Hz (timebase, trigger...).

        Implementations may accept an optional ``levels: dict[str, float]`` keyword with
        the expected absolute peak per named channel (``"v"``, ``"i"``, in scope display
        units) for vertical autoranging; :func:`call_setup` passes it only if supported.
        """

    def measure(self) -> dict[str, float]:
        """Return named measurements (any keys; they become CSV columns ``scope_<key>``)."""


def call_setup(scope: Any, freq_hint: float, levels: Mapping[str, float] | None = None) -> None:
    """``scope.setup(freq_hint, levels=levels)`` if the scope supports ``levels``, else
    ``scope.setup(freq_hint)``."""
    import inspect

    try:
        params = dict(inspect.signature(scope.setup).parameters)
    except (TypeError, ValueError):
        params = {}
    if levels and ("levels" in params or any(p.kind is p.VAR_KEYWORD for p in params.values())):
        scope.setup(freq_hint, levels=dict(levels))
    else:
        scope.setup(freq_hint)


def scope_impedance(meas: Mapping[str, Any], i_scale: float = 1.0) -> dict[str, float]:
    """Tank impedance from scope readings.

    Returns ``z`` (|V1|/|I1| from the DFT fundamentals, ohm), ``lag`` (current lag
    behind the voltage fundamental, deg, + = inductive, same convention as telemetry) and
    ``z_vpp`` (``ch1_vpp / (ch2_vpp * i_scale)`` - only meaningful for a sinusoidal CH1;
    with CH1 on a square switch node it is biased, e.g. pi/4 of |Z| for a half bridge).
    ``i_scale`` is the current probe's A per displayed volt. Missing data -> ``nan``.
    """

    def num(k: str) -> float:
        v = meas.get(k)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else math.nan

    out = {"z": math.nan, "lag": math.nan, "z_vpp": math.nan}
    va, ia, ideg = num("wf_v_amp"), num("wf_i_amp"), num("wf_i_deg")
    if math.isfinite(va) and math.isfinite(ia) and ia * i_scale > 0:
        out["z"] = va / (ia * i_scale)
        if math.isfinite(ideg):
            out["lag"] = -ideg
    v, i = num("ch1_vpp"), num("ch2_vpp")
    if math.isfinite(v) and math.isfinite(i) and i * i_scale > 0:
        out["z_vpp"] = v / (i * i_scale)
    return out


class NullScope:
    """No scope attached."""

    keys: tuple[str, ...] = ()

    def setup(self, freq_hint: float, levels: Mapping[str, float] | None = None) -> None:
        pass

    def measure(self) -> dict[str, float]:
        return {}

    def close(self) -> None:
        pass


# --------------------------------------------------------------------------- DSP helpers


def tone_phasor(t: np.ndarray, y: np.ndarray, freq: float, *, integer_periods: bool = True) -> complex:
    """Single-bin DFT: complex amplitude ``A`` with ``y ~ Re(A * exp(j*2*pi*freq*t))``.

    ``abs(A)`` is the peak amplitude of the ``freq`` component and ``angle(A)`` its phase
    (cosine reference). The record is trimmed to an integer number of periods (if it
    spans at least one) so that rectangular windowing is leakage-free; the mean is
    removed. Samples need not be uniform, but should be dense.
    """
    t = np.asarray(t, float)
    y = np.asarray(y, float)
    m = np.isfinite(t) & np.isfinite(y)
    t, y = t[m], y[m]
    if t.size < 4 or not freq > 0:
        return complex(math.nan, math.nan)
    if integer_periods:
        span = t[-1] - t[0]
        n_per = math.floor(span * freq)
        if n_per >= 1:
            keep = t <= t[0] + n_per / freq
            t, y = t[keep], y[keep]
    y = y - y.mean()
    e = np.exp(-2j * np.pi * freq * t)
    # trapezoid weights handle (slightly) non-uniform sampling
    w = np.gradient(t)
    return complex(2 * np.sum(w * y * e) / np.sum(w))


def transfer(t: np.ndarray, x: np.ndarray, y: np.ndarray, freq: float) -> tuple[float, float]:
    """Magnitude ratio ``|Y/X|`` and phase of ``y`` relative to ``x`` (deg, + = y leads)."""
    px = tone_phasor(t, x, freq)
    py = tone_phasor(t, y, freq)
    if not abs(px) > 0:
        return math.nan, math.nan
    h = py / px
    return float(abs(h)), float(math.degrees(np.angle(h)))


def parse_ieee_block_ascii(resp: str) -> np.ndarray:
    """Parse comma-separated numbers, stripping an IEEE 488.2 ``#N<len>`` header if present."""
    s = resp.strip()
    if s.startswith("#") and len(s) > 2 and s[1].isdigit():
        nd = int(s[1])
        s = s[2 + nd:]
    vals = [v for v in re.split(r"[,\s]+", s) if v]
    return np.array([float(v) for v in vals], float)


_NUM_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def parse_scpi_number(resp: str, invalid_above: float = 9e36) -> float:
    """Extract the (last) number from a SCPI reply.

    Handles plain numbers (``1.23E+00``) and Siglent style ``C1:PAVA PKPK,1.23E+00V``.
    Values above ``invalid_above`` (scopes report ``9.9E37`` for "no measurement") and
    replies like ``****`` become ``nan``.
    """
    s = resp.strip()
    if "," in s:
        s = s.rsplit(",", 1)[1]
    m = _NUM_RE.findall(s)
    if not m:
        return math.nan
    v = float(m[0])
    return math.nan if abs(v) >= invalid_above else v


# --------------------------------------------------------------------------- SCPI scope


@dataclass
class ScpiCommandMap:
    """Vendor command set. Strings may use ``{tdiv}`` (s/div), ``{freq}``, ``{period}``
    and, for waveform commands, ``{ch}`` (channel number).

    Attributes:
        init: sent once after connecting.
        setup: sent from :meth:`ScpiScope.setup` when the timebase changes noticeably.
        queries: result key -> query string (answer parsed by :func:`parse_scpi_number`).
        wf_setup / wf_data / wf_xincrement / wf_xorigin: optional waveform download
            (ASCII volts). When ``waveform_channels`` is configured on the scope these are
            used to compute ``wf_<name>_amp`` and ``wf_<name>_deg`` (relative to the first
            channel) by single-bin DFT at the switching frequency.
        vscale: commands that set one channel's vertical scale; ``{ch}`` and ``{vdiv}``
            (display units per division) are substituted. Used by autoranging.
        vdivisions: vertical divisions on screen (signals are assumed centred on 0 V).
        divisions: horizontal divisions on screen.
        periods_on_screen: how many switching periods to show.
        note: free text (where the template came from / caveats).
    """

    init: list[str] = field(default_factory=list)
    setup: list[str] = field(default_factory=list)
    queries: dict[str, str] = field(default_factory=dict)
    wf_setup: list[str] = field(default_factory=list)
    wf_data: str = ""
    wf_xincrement: str = ""
    wf_xorigin: str = ""
    vscale: list[str] = field(default_factory=list)
    vdivisions: float = 8.0
    divisions: float = 10.0
    periods_on_screen: float = 4.0
    note: str = ""

    @classmethod
    def from_json(cls, path: str | Path) -> ScpiCommandMap:
        """Load a custom map (JSON object with the attribute names above)."""
        data = json.loads(Path(path).read_text())
        base = VENDOR_TEMPLATES.get(data.pop("base", ""), cls())
        return replace(base, **data)


_VERIFY = "TEMPLATE - verify every command against your scope's programming manual."

#: Starting points for common scopes. VERIFY AGAINST YOUR SCOPE'S PROGRAMMING MANUAL:
#: syntax differs between series and firmware versions, and phase sign conventions vary.
VENDOR_TEMPLATES: dict[str, ScpiCommandMap] = {
    # Rigol DS1000Z / MSO5000 / DHO style
    "rigol": ScpiCommandMap(
        init=[":RUN", ":TRIGger:MODE EDGE", ":TRIGger:EDGE:SOURce CHANnel1", ":TRIGger:SWEep AUTO"],
        setup=[":TIMebase:MAIN:SCALe {tdiv:.6g}"],
        queries={
            "ch1_vpp": ":MEASure:ITEM? VPP,CHANnel1",
            "ch2_vpp": ":MEASure:ITEM? VPP,CHANnel2",
            "ch1_vrms": ":MEASure:ITEM? VRMS,CHANnel1",
            "ch2_vrms": ":MEASure:ITEM? VRMS,CHANnel2",
            "freq": ":MEASure:ITEM? FREQuency,CHANnel1",
            "phase_12": ":MEASure:ITEM? RPHase,CHANnel1,CHANnel2",
        },
        wf_setup=[":WAVeform:SOURce CHANnel{ch}", ":WAVeform:MODE NORMal", ":WAVeform:FORMat ASCii"],
        wf_data=":WAVeform:DATA?",
        wf_xincrement=":WAVeform:XINCrement?",
        wf_xorigin=":WAVeform:XORigin?",
        vscale=[":CHANnel{ch}:SCALe {vdiv:.4g}"],
        note=_VERIFY + " Rigol DS1000Z/MSO5000 syntax.",
    ),
    # Siglent SDS1000X-E / SDS2000X (legacy command set). SDS HD/X+ use :MEASure:... instead.
    "siglent": ScpiCommandMap(
        init=["CHDR OFF", "TRSE EDGE,SR,C1"],
        setup=["TDIV {tdiv:.6g}"],
        queries={
            "ch1_vpp": "C1:PAVA? PKPK",
            "ch2_vpp": "C2:PAVA? PKPK",
            "ch1_vrms": "C1:PAVA? RMS",
            "ch2_vrms": "C2:PAVA? RMS",
            "freq": "C1:PAVA? FREQ",
            "phase_12": "C1-C2:MEAD? PHA",
        },
        vscale=["C{ch}:VDIV {vdiv:.4g}"],
        note=_VERIFY + " Siglent legacy (SDS1000X-E/SDS2000X) syntax. No waveform download in this template "
                       "(binary WF? format): add wf_* via --scope json for fundamental-based |Z|.",
    ),
    # Keysight InfiniiVision 1000X/2000X/3000T/4000X
    "keysight": ScpiCommandMap(
        init=[":RUN", ":TRIGger:MODE EDGE", ":TRIGger:EDGE:SOURce CHANnel1", ":TRIGger:SWEep AUTO"],
        setup=[":TIMebase:SCALe {tdiv:.6g}"],
        queries={
            "ch1_vpp": ":MEASure:VPP? CHANnel1",
            "ch2_vpp": ":MEASure:VPP? CHANnel2",
            "ch1_vrms": ":MEASure:VRMS? CYCLe,AC,CHANnel1",
            "ch2_vrms": ":MEASure:VRMS? CYCLe,AC,CHANnel2",
            "freq": ":MEASure:FREQuency? CHANnel1",
            "phase_12": ":MEASure:PHASe? CHANnel1,CHANnel2",
        },
        wf_setup=[":WAVeform:SOURce CHANnel{ch}", ":WAVeform:POINts:MODE NORMal", ":WAVeform:FORMat ASCii"],
        wf_data=":WAVeform:DATA?",
        wf_xincrement=":WAVeform:XINCrement?",
        wf_xorigin=":WAVeform:XORigin?",
        vscale=[":CHANnel{ch}:SCALe {vdiv:.4g}"],
        note=_VERIFY + " Keysight InfiniiVision syntax.",
    ),
    # Tektronix 4/5/6 Series MSO (measurement slots MEAS1..MEAS6)
    "tek": ScpiCommandMap(
        init=[
            "HEADer OFF",
            "MEASUrement:MEAS1:TYPe PK2PK", "MEASUrement:MEAS1:SOUrce1 CH1",
            "MEASUrement:MEAS2:TYPe PK2PK", "MEASUrement:MEAS2:SOUrce1 CH2",
            "MEASUrement:MEAS3:TYPe RMS", "MEASUrement:MEAS3:SOUrce1 CH1",
            "MEASUrement:MEAS4:TYPe RMS", "MEASUrement:MEAS4:SOUrce1 CH2",
            "MEASUrement:MEAS5:TYPe FREQuency", "MEASUrement:MEAS5:SOUrce1 CH1",
            "MEASUrement:MEAS6:TYPe PHAse", "MEASUrement:MEAS6:SOUrce1 CH1", "MEASUrement:MEAS6:SOUrce2 CH2",
        ],
        setup=["HORizontal:SCAle {tdiv:.6g}"],
        vscale=["CH{ch}:SCAle {vdiv:.4g}"],
        queries={
            "ch1_vpp": "MEASUrement:MEAS1:RESUlts:CURRentacq:MEAN?",
            "ch2_vpp": "MEASUrement:MEAS2:RESUlts:CURRentacq:MEAN?",
            "ch1_vrms": "MEASUrement:MEAS3:RESUlts:CURRentacq:MEAN?",
            "ch2_vrms": "MEASUrement:MEAS4:RESUlts:CURRentacq:MEAN?",
            "freq": "MEASUrement:MEAS5:RESUlts:CURRentacq:MEAN?",
            "phase_12": "MEASUrement:MEAS6:RESUlts:CURRentacq:MEAN?",
        },
        note=_VERIFY + " Tektronix 4/5/6 Series MSO syntax; older TDS/DPO use MEASUrement:IMMed.",
    ),
}


class ScpiScope:
    """SCPI oscilloscope over pyvisa.

    Args:
        resource: VISA resource string, e.g. ``"TCPIP0::192.168.1.50::INSTR"`` or
            ``"USB0::0x1AB1::0x04CE::DS1ZA...::INSTR"``.
        commands: a :class:`ScpiCommandMap` or the name of a :data:`VENDOR_TEMPLATES` entry.
        settle_s: wait after a timebase change / before measuring (averaging, auto-measure).
        waveform_channels: e.g. ``{"v": 1, "i": 2}`` to also download waveforms and compute
            ``wf_v_amp``, ``wf_i_amp``, ``wf_i_deg`` (phase of i relative to v, + = leads).
            Ignored (with a warning) if the command map has no waveform commands.
        scale: per-key multipliers applied to results (e.g. ``{"ch2_vpp": 10.0}`` for a
            10 A/V current probe so ``ch2_vpp`` is in amperes).
        channels: channel number per name for vertical autoranging (default: the
            ``waveform_channels`` mapping, else ``{"v": 1, "i": 2}``).
        autorange: apply ``levels`` passed to :meth:`setup` with the ``vscale`` commands.
        instrument: an already-open pyvisa-like object (testing); skips pyvisa.
    """

    def __init__(
        self,
        resource: str = "",
        commands: ScpiCommandMap | str = "rigol",
        *,
        settle_s: float = 0.3,
        timeout_ms: int = 5000,
        waveform_channels: Mapping[str, int] | None = None,
        scale: Mapping[str, float] | None = None,
        channels: Mapping[str, int] | None = None,
        autorange: bool = True,
        instrument: Any = None,
    ):
        self.cmd = VENDOR_TEMPLATES[commands] if isinstance(commands, str) else commands
        self.settle_s = settle_s
        self.waveform_channels = dict(waveform_channels or {})
        if self.waveform_channels and not self.cmd.wf_data:
            log.warning(
                "scope command map has no waveform commands: no fundamental-based |Z| (scope_z will be nan; "
                "scope_z_vpp is biased for a square-wave CH1). Add wf_* commands via --scope json."
            )
            self.waveform_channels = {}
        self.channels = dict(channels or self.waveform_channels or {"v": 1, "i": 2})
        self.autorange = autorange
        self.scale = dict(scale or {})
        self._freq: float | None = None
        self._tdiv: float | None = None
        self._vdiv: dict[int, float] = {}
        if instrument is None:
            import pyvisa  # lazy: only needed with a real scope (pip install esc_tank[scope])

            self._rm = pyvisa.ResourceManager()
            instrument = self._rm.open_resource(resource)
            instrument.timeout = timeout_ms
            instrument.read_termination = "\n"
            instrument.write_termination = "\n"
        self.inst = instrument
        try:
            self.idn = str(self.inst.query("*IDN?")).strip()
        except Exception as e:  # noqa: BLE001
            self.idn = f"? ({e})"
        log.info("scope: %s", self.idn)
        for c in self.cmd.init:
            self.inst.write(c)

    def _fmt(self, template: str, **extra: Any) -> str:
        f = self._freq or 1.0
        return template.format(tdiv=self._tdiv or 1e-5, freq=f, period=1.0 / f, **extra)

    @property
    def keys(self) -> tuple[str, ...]:
        """Keys :meth:`measure` returns (for stable CSV columns)."""
        wf = [f"wf_{n}_amp" for n in self.waveform_channels]
        wf += [f"wf_{n}_deg" for n in list(self.waveform_channels)[1:]]
        return (*self.cmd.queries, *wf)

    def setup(self, freq_hint: float, levels: Mapping[str, float] | None = None) -> None:
        """Timebase for ``freq_hint``; with ``levels`` (expected absolute peak per channel
        name, display units) also the vertical scales so nothing clips and the signal
        fills ~85 % of the screen (re-scaled only when off by more than 25 %)."""
        changed = False
        self._freq = freq_hint
        tdiv = self.cmd.periods_on_screen / freq_hint / self.cmd.divisions
        if self._tdiv is None or abs(tdiv / self._tdiv - 1) > 0.2:
            self._tdiv = tdiv
            for c in self.cmd.setup:
                self.inst.write(self._fmt(c))
            changed = True
        if levels and self.autorange and self.cmd.vscale:
            for name, peak in levels.items():
                ch = self.channels.get(name)
                if ch is None or not (isinstance(peak, (int, float)) and math.isfinite(peak) and peak > 0):
                    continue
                vdiv = nice_vdiv(1.15 * peak / (self.cmd.vdivisions / 2))
                old = self._vdiv.get(ch)
                if old is None or abs(vdiv / old - 1) > 0.25:
                    self._vdiv[ch] = vdiv
                    for c in self.cmd.vscale:
                        self.inst.write(self._fmt(c, ch=ch, vdiv=vdiv))
                    changed = True
        if changed:
            time.sleep(self.settle_s)

    def fetch_waveform(self, ch: int) -> tuple[np.ndarray, np.ndarray]:
        """Download one channel as (t [s], y [V]) using the ``wf_*`` commands."""
        if not self.cmd.wf_data:
            raise NotImplementedError("this command map has no waveform commands")
        for c in self.cmd.wf_setup:
            self.inst.write(self._fmt(c, ch=ch))
        y = parse_ieee_block_ascii(str(self.inst.query(self.cmd.wf_data)))
        dx = parse_scpi_number(str(self.inst.query(self.cmd.wf_xincrement)))
        x0 = parse_scpi_number(str(self.inst.query(self.cmd.wf_xorigin))) if self.cmd.wf_xorigin else 0.0
        return x0 + dx * np.arange(y.size), y

    def measure(self) -> dict[str, float]:
        time.sleep(self.settle_s)
        out: dict[str, float] = {}
        for key, q in self.cmd.queries.items():
            try:
                out[key] = parse_scpi_number(str(self.inst.query(self._fmt(q))))
            except Exception as e:  # noqa: BLE001 - one failed query must not kill a sweep
                log.warning("scope query %s failed: %s", q, e)
                out[key] = math.nan
        if self.waveform_channels and self._freq:
            ref_name = next(iter(self.waveform_channels))
            ph: dict[str, complex] = {}
            for name, ch in self.waveform_channels.items():
                try:
                    t, y = self.fetch_waveform(ch)
                    ph[name] = tone_phasor(t, y, self._freq)
                except Exception as e:  # noqa: BLE001 - one failed download must not kill a sweep
                    log.warning("scope waveform CH%d failed: %s", ch, e)
                    ph[name] = complex(math.nan, math.nan)
                out[f"wf_{name}_amp"] = abs(ph[name])
            for name in self.waveform_channels:
                if name != ref_name:
                    out[f"wf_{name}_deg"] = float(math.degrees(np.angle(ph[name] / ph[ref_name])))
        for k, s in self.scale.items():
            if k in out:
                out[k] *= s
        return out

    def close(self) -> None:
        try:
            self.inst.close()
        except Exception:  # noqa: BLE001
            pass


def nice_vdiv(x: float) -> float:
    """Smallest 1-2-5 step >= ``x``."""
    if not x > 0:
        return 1.0
    e = math.floor(math.log10(x))
    for m in (1.0, 2.0, 5.0, 10.0):
        if m * 10**e >= x * (1 - 1e-9):
            return m * 10**e
    return 10.0 ** (e + 1)


class MockScope:
    """Fake scope for dry runs: CH1 = switch node / bridge voltage, CH2 = tank current (1 V/A).

    With ``waveforms`` (a callable returning ``(t, v, i)``, e.g.
    :meth:`esc_tank.mock.MockDevice.scope_waveforms`) it behaves like a real scope on the
    square-wave node: ``ch1_vpp`` is the square wave's peak-peak and the fundamentals come
    from a single-bin DFT (``wf_v_amp``, ``wf_i_amp``, ``wf_i_deg``). Without it, it
    reports the sinusoidal drive fundamental from ``truth`` (legacy behaviour).
    """

    def __init__(
        self,
        truth: Callable[[], dict[str, float]],
        noise: float = 0.002,
        seed: int = 7,
        waveforms: Callable[[], tuple[np.ndarray, np.ndarray, np.ndarray]] | None = None,
    ):
        self._truth = truth
        self._waveforms = waveforms
        self._rng = np.random.default_rng(seed)
        self.noise = noise
        self.levels: dict[str, float] = {}

    @property
    def keys(self) -> tuple[str, ...]:
        base = ("ch1_vpp", "ch2_vpp", "freq", "phase_12")
        return (*base, "wf_v_amp", "wf_i_amp", "wf_i_deg") if self._waveforms else base

    def setup(self, freq_hint: float, levels: Mapping[str, float] | None = None) -> None:
        if levels:
            self.levels = dict(levels)

    def measure(self) -> dict[str, float]:
        tr = self._truth()
        n = 1 + self._rng.normal(0, self.noise, 2)
        if self._waveforms is None:
            return {
                "ch1_vpp": 2 * tr["v1_drive_actual"] * n[0],
                "ch2_vpp": 2 * tr["i1"] * n[1],
                "freq": tr["f"],
                "phase_12": -tr["lag"],
            }
        t, v, i = self._waveforms()
        v = v * n[0]
        i = i * n[1]
        pv = tone_phasor(t, v, tr["f"])
        pi = tone_phasor(t, i, tr["f"])
        return {
            "ch1_vpp": float(np.ptp(v)),
            "ch2_vpp": float(np.ptp(i)),
            "freq": tr["f"],
            "phase_12": float(math.degrees(np.angle(pi / pv))),
            "wf_v_amp": abs(pv),
            "wf_i_amp": abs(pi),
            "wf_i_deg": float(math.degrees(np.angle(pi / pv))),
        }

    def close(self) -> None:
        pass


def make_scope(
    kind: str,
    resource: str = "",
    *,
    command_file: str | None = None,
    mock_truth: Callable[[], dict[str, float]] | None = None,
    mock_waveforms: Callable[[], tuple[np.ndarray, np.ndarray, np.ndarray]] | None = None,
    waveform_channels: Mapping[str, int] | None = None,
    scale: Mapping[str, float] | None = None,
    settle_s: float = 0.3,
    autorange: bool = True,
) -> Any:
    """Factory used by the scripts: ``none``, ``mock``, a template name, or ``json``."""
    kind = (kind or "none").lower()
    if kind == "none":
        return NullScope()
    if kind == "mock":
        if mock_truth is None:
            raise ValueError("--scope mock needs the mock device (--mock)")
        return MockScope(mock_truth, waveforms=mock_waveforms)
    if kind == "json":
        if not command_file:
            raise ValueError("--scope json needs --scope-commands FILE")
        cmap: ScpiCommandMap | str = ScpiCommandMap.from_json(command_file)
    elif kind in VENDOR_TEMPLATES:
        cmap = kind
    else:
        raise ValueError(f"unknown scope kind {kind!r}; use none, mock, json or one of {sorted(VENDOR_TEMPLATES)}")
    if not resource:
        raise ValueError("a VISA resource string is required (--scope-resource)")
    return ScpiScope(resource, cmap, waveform_channels=waveform_channels, scale=scale, settle_s=settle_s,
                     autorange=autorange)


__all__: Sequence[str] = (
    "VENDOR_TEMPLATES", "MockScope", "NullScope", "Scope", "ScpiCommandMap", "ScpiScope", "call_setup",
    "make_scope", "nice_vdiv", "parse_ieee_block_ascii", "parse_scpi_number", "scope_impedance", "tone_phasor",
    "transfer",
)
