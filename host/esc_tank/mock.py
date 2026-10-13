"""In-process simulator of the esc-tank firmware driving a series R-L-C tank.

The :class:`MockDevice` speaks the line protocol of ``docs/protocol.md`` and mirrors the
rules of the firmware in ``fw/dev_B-G431B-ESC1/src`` (``params.c``, ``cli.c``, ``meas.c``,
``control.c``): all-or-nothing ``set`` with the cross checks (``vbus_min < vbus_max``,
``ctrl_min <= ctrl_max``, ``dt_hs/dt_ls >= dt_min``), ``ERR 6`` for non-live and
controller-owned parameters while running, ``ERR 9`` for ``start`` while running, the
configuration epoch / ``sweep_ok`` semantics, the measurement model (stacked per-leg
observations at their true sampling instants, ``dpos``), the PI controller writing its
actuator parameter, and the event format. It is wired to the host library through
:class:`~esc_tank.protocol.InProcessTransport`, so dry runs and tests exercise the real
parser, tag matching, error mapping, etc.

Physics (:class:`TankModel`): every leg is an ideal two-level switch node (0 / VBUS)
whose edges follow ``mode``/``leg_x``/``ph_x``/``inv_x``/``duty_x``. The tank (R, L, C in
series) is connected between the legs with ``itank_x = +1`` (side P) and the legs with
``itank_x = -1`` (side N); a missing side is the split-capacitor midpoint (AC ground).
The steady-state current is the superposition of the first ``harmonics`` Fourier
components. Deadtime is modelled per edge: if the tank current at the edge commutates
the node (ZVS direction) the node swings in ``C_node*VBUS/|i|`` (partially if that is
longer than the deadtime), otherwise it stays clamped by the body diode until the
opposite FET turns on (hard switching). This makes the measured impedance, lag and
commutation currents depend on ``dt_hs``/``dt_ls`` roughly like the real bridge.

Time: simulated time is wall-clock time times ``MockConfig.time_scale``; with
``MockConfig.virtual_dt`` set it instead advances by that amount per received line, which
makes runs independent of machine speed. The communication watchdog always uses the
wall clock.
"""
from __future__ import annotations

import collections
import math
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

TIM_CLK = 170e6  # TIM1 kernel clock [Hz]
T_DTS_NS = 1e9 / TIM_CLK
V_SAT_PHASE = 17.4  # BEMF divider saturation [V]
#: firmware fault bits (cfg.h) and names (protect.c), in bit order
FAULT_NAMES = ("ocp_hw", "ovp_hw", "brk", "ocp_sw", "uv", "ov_sw", "ot_ntc", "ot_mcu",
               "comm", "clock", "sysbrk", "estop", "internal")
#: ADC rank offsets in 170 MHz counts relative to the first rank (analog.c g_ch_offset_counts)
CH_OFFSET_COUNTS = {"ia": 0, "ib": 0, "ic": 100, "va": 248, "vb": 396, "vc": 248, "vbus": 100}
WAVE_COLS = ("pos_deg", "ia", "ib", "ic", "va", "vb", "vc", "vbus")
LINE_MAX = 255
ARGV_MAX = 48
FIT_MIN_N = 6
_TAG_RE = re.compile(r"^[0-9A-Za-z_]{1,12}$")


# --------------------------------------------------------------------------- parameter table


@dataclass(frozen=True)
class ParamDef:
    """Parameter definition (mirrors ``g_params[]`` in ``fw/dev_B-G431B-ESC1/src/params.c``)."""

    name: str
    type: str  # f i b e
    default: Any
    min: float | None = None
    max: float | None = None
    unit: str = ""
    live: bool = True
    access: str = "rw"
    enum: tuple[str, ...] = ()
    desc: str = ""
    group: str = "pwm"


def _legs(prefix: str, **kw: Any) -> list[ParamDef]:
    defaults = kw.pop("defaults", None)
    desc = kw.pop("desc", "")
    out = []
    for i, leg in enumerate("abc"):
        d = defaults[i] if defaults else kw["default"]
        k = {key: v for key, v in kw.items() if key != "default"}
        out.append(ParamDef(f"{prefix}_{leg}", default=d, desc=desc.format(leg=leg.upper()), **k))
    return out


PARAM_TABLE: tuple[ParamDef, ...] = (
        # modulator
        ParamDef("mode", "e", "phase", enum=("phase", "duty"), live=False,
                 desc="phase: 50% legs with per-leg phase; duty: center-aligned PWM with per-leg duty"),
        ParamDef("freq", "f", 40000.0, 3000, 150000, "Hz", desc="switching frequency setpoint"),
        ParamDef("freq_slew", "f", 0.0, 0, 1e6, "Hz/ms", desc="max rate of change of the applied frequency (0 = instant)"),
        ParamDef("fstart", "f", 0.0, 0, 150000, "Hz", desc="soft start frequency, ramps to freq at start_slew (0 = off)"),
        ParamDef("start_slew", "f", 100.0, 0.1, 1e6, "Hz/ms", desc="soft start ramp rate"),
        ParamDef("dt_hs", "f", 500.0, 0, 5900, "ns", desc="deadtime before each high-side turn-on (DTG)"),
        ParamDef("dt_ls", "f", 500.0, 0, 5900, "ns", desc="deadtime before each low-side turn-on (DTGF)"),
        ParamDef("dt_min", "f", 250.0, 0, 2000, "ns", desc="floor for dt_hs/dt_ls (shoot-through guard); lower deliberately"),
        *_legs("leg", type="e", defaults=("pwm", "off", "off"), enum=("off", "pwm", "low"),
               desc="leg {leg}: off / pwm / low (low side held on); off<->pwm live"),
        *_legs("inv", type="b", default=0, live=False, desc="invert leg {leg} (+180 deg)"),
        *_legs("ph", type="f", default=0.0, min=-90, max=90, unit="deg", desc="leg {leg} phase (phase mode)"),
        ParamDef("ps_ab", "f", 180.0, 0, 180, "deg",
                 desc="A-B phase shift (needs inv_b=1): sets ph_a=(180-ps)/2, ph_b=-(180-ps)/2"),
        ParamDef("ph_slew", "f", 0.0, 0, 1e6, "deg/ms", desc="max rate of change of applied phases (0 = instant)"),
        *_legs("duty", type="f", default=0.5, min=0, max=0.98, desc="leg {leg} duty (duty mode)"),
        ParamDef("precharge_us", "f", 100.0, 10, 10000, "us", desc="low sides on for this long before switching starts"),
        # protection
        ParamDef("ocp_hw", "f", 30.0, 5, 40, "A", desc="hardware over-current trip (into the node via low side)", group="prot"),
        ParamDef("ovp_hw", "f", 30.0, 10, 34, "V", desc="hardware VBUS over-voltage trip", group="prot"),
        ParamDef("ocp_sw", "f", 25.0, 1, 70, "A", desc="software trip on any valid current sample", group="prot"),
        ParamDef("vbus_min", "f", 9.0, 0, 30, "V", desc="start refused / fault 'uv' below this", group="prot"),
        ParamDef("vbus_max", "f", 28.0, 5, 34, "V", desc="fault 'ov_sw' above this", group="prot"),
        ParamDef("temp_max", "f", 80.0, 20, 120, "degC", desc="power stage NTC limit", group="prot"),
        ParamDef("wdt_ms", "i", 0, 0, 60000, "ms", desc="comm watchdog while running (0 = off)", group="prot"),
        # sampler
        ParamDef("samp_n", "i", 64, 8, 200, desc="points per equivalent-time sweep", group="samp"),
        ParamDef("samp_start", "f", 0.0, -360, 360, "deg", desc="sweep window start", group="samp"),
        ParamDef("samp_span", "f", 360.0, 1, 360, "deg", desc="sweep window span", group="samp"),
        ParamDef("samp_settle", "i", 60, 0, 100000, "periods", desc="wait after any change before sweeping", group="samp"),
        ParamDef("i_blank_ns", "f", 800.0, 0, 5000, "ns",
                 desc="current samples this close after low-side turn-on are invalid", group="samp"),
        *_legs("itank", type="i", defaults=(1, 0, 0), min=-1, max=1, desc="tank current coefficient of leg {leg}",
               group="samp"),
        ParamDef("ref_leg", "i", 0, 0, 2, desc="leg whose edges define icomm_r/icomm_f", group="samp"),
        ParamDef("adc_lat_ns", "f", 360.0, -1000, 2000, "ns", desc="trigger to first-rank sampling instant", group="samp"),
        # control
        ParamDef("ctrl", "e", "off", enum=("off", "pi"), desc="closed loop: off / pi", group="ctrl"),
        ParamDef("ctrl_meas", "e", "i1", enum=("i1", "irms", "lag", "icomm", "power"), desc="controlled quantity",
                 group="ctrl"),
        ParamDef("ctrl_act", "e", "freq", enum=("freq", "ps_ab", "duty_a"), desc="actuator", group="ctrl"),
        ParamDef("ctrl_sp", "f", 0.0, -1e6, 1e6, desc="setpoint (unit of ctrl_meas)", group="ctrl"),
        ParamDef("ctrl_kp", "f", 0.0, -1e9, 1e9, desc="u = u_i + kp*(sp - meas)", group="ctrl"),
        ParamDef("ctrl_ki", "f", 0.0, -1e9, 1e9, "1/s", desc="u_i += ki*(sp - meas)*dt", group="ctrl"),
        ParamDef("ctrl_min", "f", 0.0, -1e6, 1e6, desc="actuator lower limit (min=max=0: actuator range)", group="ctrl"),
        ParamDef("ctrl_max", "f", 0.0, -1e6, 1e6, desc="actuator upper limit", group="ctrl"),
        ParamDef("ctrl_slew", "f", 0.0, 0, 1e9, "1/s", desc="actuator rate limit, units per second (0 = none)",
                 group="ctrl"),
        ParamDef("zvs_lag_min", "f", 10.0, -90, 90, "deg",
                 desc="freq/ps_ab: push actuator up while lag_ref minus deadtime bias is below this (-90 = off)",
                 group="ctrl"),
        # calibration
        *(ParamDef(f"i{x}_gain", "f", 36.458, 1, 1000, "A/V", desc=f"leg {x.upper()} current per volt at the OPAMP output",
                   group="cal") for x in "abc"),
        *(ParamDef(f"i{x}0", "f", 1.65, 0, 3.3, "V", access="ro", desc=f"leg {x.upper()} zero-current OPAMP output (cal)",
                   group="cal") for x in "abc"),
        ParamDef("vbus_gain", "f", 10.389, 1, 100, "V/V", desc="VBUS per volt at PA0", group="cal"),
        ParamDef("vph_gain", "f", 5.545, 1, 100, "V/V", desc="switch node volts per volt at BEMF pin", group="cal"),
        ParamDef("vph_off", "f", 0.164, -1, 1, "V", desc="BEMF pin volts at 0 V switch node", group="cal"),
        ParamDef("ntc_beta", "f", 3380.0, 1000, 10000, "K", desc="NTC beta", group="cal"),
    )

TELEMETRY_KEYS: tuple[tuple[str, str, str], ...] = (
    ("state", "", "idle|precharge|run|fault"),
    ("faults", "hex", "latched fault bitmask"),
    ("ms", "ms", "uptime"),
    ("vbus", "V", "DC bus"),
    ("t_ntc", "degC", "power stage NTC"),
    ("t_mcu", "degC", "MCU die"),
    ("vdda", "V", "analog supply"),
    ("pot", "", "potentiometer 0..1"),
    ("btn", "", "button pressed"),
    ("f", "Hz", "applied frequency"),
    ("period", "counts", "period in 170 MHz counts"),
    ("dt_hs", "ns", "applied high-side deadtime"),
    ("dt_ls", "ns", "applied low-side deadtime"),
    ("ph_a", "deg", "applied phase A"),
    ("ph_b", "deg", "applied phase B"),
    ("ph_c", "deg", "applied phase C"),
    ("ia", "A", "latest valid leg A current"),
    ("ib", "A", "latest valid leg B current"),
    ("ic", "A", "latest valid leg C current"),
    ("sweep", "", "completed sweep counter"),
    ("sweep_ok", "", "last sweep taken with the current settings"),
    ("i1", "A", "tank current fundamental (peak)"),
    ("lag", "deg", "impedance angle (current lag)"),
    ("lag_ref", "deg", "ref leg current lag behind its rising edge (0..180 = ZVS)"),
    ("irms", "A", "rms of valid tank current samples"),
    ("ipk", "A", "max abs valid tank current sample"),
    ("icomm_r", "A", "ref leg current at its rising edge"),
    ("icomm_f", "A", "ref leg current at its falling edge"),
    ("fit_rms", "A", "fit residual"),
    ("fit_n", "", "observations in fit"),
    ("v1", "V", "ideal tank voltage fundamental (peak)"),
    ("z", "ohm", "v1/i1"),
    ("power", "W", "0.5*v1*i1*cos(lag)"),
    ("ctrl_u", "", "controller output"),
    ("isr_us", "us", "worst-case ISR time since last read"),
)

MEAS_KEYS = ("ia", "ib", "ic", "i1", "lag", "lag_ref", "irms", "ipk", "icomm_r", "icomm_f", "fit_rms", "fit_n", "v1",
             "z", "power")
#: actuators' own ranges used by the controller (control.c act_native)
ACT_RANGE = {"freq": (3000.0, 150000.0), "ps_ab": (0.0, 180.0), "duty_a": (0.0, 0.5)}


def control_limits(act: str, cmin: float, cmax: float) -> tuple[float, float] | None:
    """control.c control_limits: each side on its own (0 = the actuator's own bound);
    None if the range is empty."""
    lo, hi = ACT_RANGE[act]
    if cmin != 0.0:
        lo = max(lo, cmin)
    if cmax != 0.0:
        hi = min(hi, cmax)
    return (lo, hi) if lo <= hi else None
#: parameters owned by the controller while ctrl=pi and running (control.c control_owns)
CTRL_OWNS = {"freq": ("freq",), "ps_ab": ("ps_ab", "ph_a", "ph_b"), "duty_a": ("duty_a",)}


def quantize_deadtime(ns: float) -> float:
    """Nearest deadtime representable by the TIM1 DTG/DTGF encoding at 170 MHz."""
    t = T_DTS_NS
    cands = np.concatenate(
        [np.arange(0, 128) * t, (64 + np.arange(64)) * 2 * t, (32 + np.arange(32)) * 8 * t, (32 + np.arange(32)) * 16 * t]
    )
    return float(cands[np.argmin(np.abs(cands - ns))])


def _g(v: Any) -> str:
    """Format like the firmware's ``%.6g``."""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, np.integer)):
        return str(int(v))
    v = float(v)
    if math.isnan(v):
        return "nan"
    return f"{v:.6g}"


def _wrap180(deg: float) -> float:
    """To (-180, 180] like meas.c wrap180."""
    d = (deg + 180.0) % 360.0 - 180.0
    return 180.0 if d == -180.0 else d


def square_fund(th_r: float, length: float) -> tuple[float, float]:
    """Fundamental ``(a, b)`` of a 0/1 square wave high on ``[th_r, th_r+length)`` [rad]
    (``meas.c square_fund``): ``y ~ a*cos(th) + b*sin(th)``."""
    th_f = th_r + length
    return (math.sin(th_f) - math.sin(th_r)) / math.pi, (math.cos(th_r) - math.cos(th_f)) / math.pi


# --------------------------------------------------------------------------- physics


@dataclass
class MockConfig:
    """Simulation settings (all SI units)."""

    L: float = 80e-6  #: tank inductance [H]
    C: float = 1.56e-6  #: tank capacitance [F] (two 0.78 uF split caps act in parallel)
    R: float = 1.5  #: series resistance incl. reflected pan load [ohm]
    r_exp: float = 0.0  #: R(f) = R * (f/f0)**r_exp (skin/proximity effect)
    vbus: float = 24.0  #: DC bus [V]
    c_node: float = 2e-9  #: total switch-node capacitance (2x Coss + parasitics) [F]
    harmonics: int = 31  #: highest harmonic used in the superposition
    noise_a: float = 0.03  #: current sample noise (1 sigma) [A]
    noise_v: float = 0.03  #: voltage sample noise [V]
    periods_per_point: float = 1.0  #: equivalent-time sampler cost per sweep point [periods]
    min_trigger_s: float = 7e-6  #: minimum spacing of two sampler triggers [s]
    time_scale: float = 1.0  #: simulated seconds per wall-clock second (watchdog stays real-time)
    #: if set: simulated seconds per received line instead of wall-clock time (deterministic)
    virtual_dt: float | None = None
    #: wall-clock budget per simulation step [s]; when the simulation falls behind, sweeps
    #: are skipped instead of making every command slow
    max_work_s: float = 0.02
    t_amb: float = 25.0  #: ambient temperature [degC]
    rth: float = 3.0  #: heatsink thermal resistance [K/W]
    tau_th: float = 30.0  #: thermal time constant [s]
    seed: int = 1234
    #: physical wiring override, e.g. ``(1, -1, 0)``; None = follow itank_a/b/c
    wiring: tuple[int, int, int] | None = None

    @property
    def f0(self) -> float:
        return 1.0 / (2 * math.pi * math.sqrt(self.L * self.C))


@dataclass(frozen=True)
class LegDrive:
    mode: str  #: off | pwm | low
    rise_deg: float  #: OCxREF rising edge (low side turns off)
    width_deg: float  #: OCxREF high interval (high side turns off at rise+width)


@dataclass(frozen=True)
class OperatingPoint:
    f: float
    vbus: float
    legs: tuple[LegDrive, LegDrive, LegDrive]
    side: tuple[int, int, int]  #: +1 = tank side P, -1 = side N, 0 = not connected
    dt_hs_ns: float
    dt_ls_ns: float


@dataclass
class Solution:
    """Steady state of one operating point."""

    op: OperatingPoint
    k: np.ndarray
    I: np.ndarray  #: complex tank current harmonics, i(th) = sum 2 Re(I_k e^{j k th})  # noqa: E741
    edges_eff: dict[int, tuple[float, float]]  #: per pwm leg: effective (rise, fall) [deg]
    hard: dict[int, tuple[bool, bool]]  #: per pwm leg: hard switched (rise, fall)
    i_edges: dict[int, tuple[float, float]]  #: per pwm leg: leg current at (rise, fall)
    v_ideal_c: np.ndarray  #: complex ideal (no deadtime) drive voltage harmonics
    open_circuit: bool

    @property
    def v1_ideal(self) -> float:
        return float(2 * abs(self.v_ideal_c[0]))

    def i_tank(self, pos_deg: np.ndarray | float) -> np.ndarray:
        kth = np.multiply.outer(np.deg2rad(np.asarray(pos_deg, float)), self.k)
        return np.asarray(2 * (np.cos(kth) @ self.I.real - np.sin(kth) @ self.I.imag))

    @property
    def dense(self) -> tuple[np.ndarray, np.ndarray]:
        """(pos_deg, i_tank) on a 0.5 deg grid, computed once per solution."""
        d = self.__dict__.get("_dense")
        if d is None:
            pos = np.arange(720) * 0.5
            d = (pos, self.i_tank(pos))
            self.__dict__["_dense"] = d
        return d

    def leg_scale(self, x: int) -> float:
        s = self.op.side[x]
        if s == 0:
            return 0.0
        n = sum(1 for v in self.op.side if v == s)
        return s / n

    def i_leg(self, x: int, pos_deg: np.ndarray | float) -> np.ndarray:
        return self.leg_scale(x) * self.i_tank(pos_deg)

    def v_leg(self, x: int, pos_deg: np.ndarray) -> np.ndarray:
        """Switch-node voltage of leg ``x`` (effective edges incl. deadtime behaviour)."""
        leg = self.op.legs[x]
        pos = np.asarray(pos_deg, float)
        if leg.mode == "pwm":
            a, b = self.edges_eff[x]
            rel = np.mod(pos - a, 360.0)
            return np.where(rel < (b - a), self.op.vbus, 0.0)
        return np.zeros_like(pos)

    def v_drive(self, pos_deg: np.ndarray) -> np.ndarray:
        """Voltage across the tank (mean of side-P nodes minus mean of side-N nodes); for
        a split-capacitor half bridge the node voltage itself (DC is irrelevant)."""
        pos = np.asarray(pos_deg, float)
        P = [x for x in range(3) if self.op.side[x] > 0]
        N = [x for x in range(3) if self.op.side[x] < 0]
        vp = np.mean([self.v_leg(x, pos) for x in P], axis=0) if P else np.zeros_like(pos)
        vn = np.mean([self.v_leg(x, pos) for x in N], axis=0) if N else np.zeros_like(pos)
        return np.asarray(vp - vn)

    @property
    def irms_true(self) -> float:
        return float(np.sqrt(2 * np.sum(np.abs(self.I) ** 2)))

    @property
    def i1_true(self) -> float:
        return float(2 * abs(self.I[0]))


class TankModel:
    """Harmonic-superposition steady-state model of bridge + series RLC tank."""

    def __init__(self, cfg: MockConfig):
        self.cfg = cfg
        self._cache: dict[OperatingPoint, Solution] = {}

    def impedance(self, f: float | np.ndarray) -> np.ndarray:
        c = self.cfg
        f = np.asarray(f, float)
        w = 2 * np.pi * f
        r = c.R * (f / c.f0) ** c.r_exp if c.r_exp else c.R
        return np.asarray(r + 1j * (w * c.L - 1 / (w * c.C)))

    @staticmethod
    def _edge(th0: float, dt: float, t_tr_base: float, scale: float, I: np.ndarray, k: np.ndarray,  # noqa: E741
              rising: bool) -> tuple[float, bool, float]:
        """Model one commanded edge at ``th0`` [rad] with deadtime ``dt`` [rad].

        Returns ``(shift, hard, i0)``: the volt-second equivalent delay of the node edge,
        whether the turning-on FET switches hard, and the leg current at ``th0``.

        * current in the wrong direction -> body diode clamps, edge at FET turn-on (hard).
        * right direction -> node slews in ``t_tr = C_node*V/|i|``; if that is longer than
          the deadtime the FET turns on part-way (partial ZVS).
        * if the current reverses inside the deadtime after the node reached the rail, the
          node swings back and the FET turns on hard (deadtime too long).
        """
        def i_at(th: np.ndarray) -> np.ndarray:
            kth = np.multiply.outer(th, k)
            return np.asarray(scale * 2 * (np.cos(kth) @ I.real - np.sin(kth) @ I.imag))

        i0 = float(i_at(np.array([th0]))[0])
        if dt <= 0:
            return 0.0, True, i0
        sgn = -1.0 if rising else 1.0  # ZVS needs current into the node on a rising edge
        if i0 * sgn <= 0 or scale == 0:
            return dt, True, i0
        t_tr = t_tr_base / abs(i0)
        grid = th0 + np.linspace(0.0, dt, 25)[1:]
        rev = np.flatnonzero(i_at(grid) * sgn <= 0)
        th_z = float(grid[rev[0]] - th0) if rev.size else math.inf
        if t_tr >= dt:  # node still moving when the FET turns on
            if th_z < dt:
                return dt, True, i0
            return dt * (1 - dt / (2 * t_tr)), False, i0
        if th_z <= t_tr:
            return dt, True, i0
        if th_z >= dt:
            return t_tr / 2, False, i0
        return t_tr / 2 + (dt - th_z), True, i0

    def solve(self, op: OperatingPoint) -> Solution:
        sol = self._cache.get(op)
        if sol is not None:
            return sol
        cfg = self.cfg
        K = cfg.harmonics
        k = np.arange(1, K + 1)
        w = 2 * np.pi * op.f
        Z = self.impedance(k * op.f)
        P = [x for x in range(3) if op.side[x] > 0]
        N = [x for x in range(3) if op.side[x] < 0]
        connected = P + N
        pwm = [x for x in range(3) if op.legs[x].mode == "pwm"]
        open_circuit = not connected or any(op.legs[x].mode == "off" for x in connected)
        dt_r = op.dt_hs_ns * 1e-9 * w
        dt_f = op.dt_ls_ns * 1e-9 * w

        def drive(shifts: dict[int, tuple[float, float]]) -> np.ndarray:
            c = {}
            for x in connected:
                leg = op.legs[x]
                if leg.mode != "pwm":
                    c[x] = np.zeros(K, complex)
                    continue
                a = math.radians(leg.rise_deg) + shifts[x][0]
                b = math.radians(leg.rise_deg + leg.width_deg) + shifts[x][1]
                c[x] = op.vbus * (np.exp(-1j * k * a) - np.exp(-1j * k * b)) / (1j * 2 * np.pi * k)
            vp = np.mean([c[x] for x in P], axis=0) if P else np.zeros(K, complex)
            vn = np.mean([c[x] for x in N], axis=0) if N else np.zeros(K, complex)
            return np.asarray(vp - vn)

        zero = dict.fromkeys(pwm, (0.0, 0.0))
        v_ideal = drive(zero) if connected else np.zeros(K, complex)
        shifts = dict.fromkeys(pwm, (dt_r / 2, dt_f / 2))
        I = np.zeros(K, complex)  # noqa: E741
        hard: dict[int, tuple[bool, bool]] = dict.fromkeys(pwm, (True, True))
        i_edges: dict[int, tuple[float, float]] = dict.fromkeys(pwm, (0.0, 0.0))
        t_tr_base = cfg.c_node * op.vbus * w  # [rad*A]
        for _ in range(12):
            I = np.zeros(K, complex) if open_circuit else drive(shifts) / Z  # noqa: E741
            new = {}
            for x in pwm:
                leg = op.legs[x]
                scale = 0.0
                if op.side[x]:
                    scale = op.side[x] / sum(1 for v in op.side if v == op.side[x])
                r0 = math.radians(leg.rise_deg)
                f0 = math.radians(leg.rise_deg + leg.width_deg)
                sr, hr, ir = self._edge(r0, dt_r, t_tr_base, scale, I, k, rising=True)
                sf, hf, if_ = self._edge(f0, dt_f, t_tr_base, scale, I, k, rising=False)
                i_edges[x] = (ir, if_)
                hard[x] = (hr, hf)
                new[x] = (sr, sf)
            shifts = {x: (0.5 * shifts[x][0] + 0.5 * new[x][0], 0.5 * shifts[x][1] + 0.5 * new[x][1]) for x in pwm}
        edges = {
            x: (op.legs[x].rise_deg + math.degrees(shifts[x][0]),
                op.legs[x].rise_deg + op.legs[x].width_deg + math.degrees(shifts[x][1]))
            for x in pwm
        }
        sol = Solution(op, k, I, edges, hard, i_edges, v_ideal, open_circuit)
        if len(self._cache) > 512:
            self._cache.clear()
        self._cache[op] = sol
        return sol


# --------------------------------------------------------------------------- device


@dataclass
class _FaultState:
    latched: bool = False
    count: int = 0
    info: int = 0


@dataclass
class _Runtime:
    """Dynamic (non-parameter) state of the simulated firmware."""

    state: str = "idle"
    f_cont: float = 40000.0  # continuous (pre-quantization) applied frequency
    ph: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    soft_start: bool = False
    sweep: int = 0
    sweep_t0: float = 0.0  # simulated time at which the next sweep starts
    t_sim: float = 0.0
    epoch: int = 1  # configuration epoch (cli.c s_cfg_seq)
    meas: dict[str, float] = field(default_factory=dict)
    meas_valid: bool = False
    meas_epoch: int = 0
    have_meas: bool = False
    wave: dict[str, np.ndarray] | None = None
    wave_hdr: dict[str, Any] = field(default_factory=dict)
    ctrl_init: bool = False
    u: float = math.nan
    u_i: float = 0.0
    ctrl_t: float = 0.0
    ctrl_floor: float = 0.0  # ZVS-guard actuator floor (freq and ps_ab actuators)
    t_ntc: float = 25.0
    p_loss: float = 0.0
    periods: int = 0
    conversions: int = 0
    aborted: int = 0
    skipped: int = 0
    rx_lines: int = 0
    rx_err: int = 0
    ctrl_n: int = 0


class MockDevice:
    """Simulated firmware + tank. Thread-safe; attach to an :class:`InProcessTransport`.

    Useful knobs for experiments/tests: ``dev.cfg.vbus = 12`` (bus voltage),
    ``dev.cfg.R`` (load), :meth:`truth` (exact model values at the current point),
    :meth:`scope_waveforms` (what a scope would see), :meth:`simulate_reset` (an
    unexpected MCU reset, e.g. the IWDG or a brown-out).
    """

    def __init__(self, cfg: MockConfig | None = None):
        self.cfg = cfg or MockConfig()
        self.model = TankModel(self.cfg)
        self.defs: dict[str, ParamDef] = {p.name: p for p in PARAM_TABLE}
        self._lock = threading.RLock()
        self._sink: Callable[[str], None] | None = None
        self._events: list[str] = []
        self._rng = np.random.default_rng(self.cfg.seed)
        self._wall0 = time.monotonic()
        self._vt = 0.0
        self._last_rx = time.monotonic()
        self._last_state = ""
        #: the last received lines (for tests / debugging)
        self.rx_log: collections.deque[str] = collections.deque(maxlen=2000)
        self._boot(reason="por")
        self._cmds: dict[str, Callable[[list[str]], tuple[list[str], str]]] = {
            "ping": self._c_ping, "info": self._c_info, "help": self._c_help, "list": self._c_list,
            "get": self._c_get, "set": self._c_set, "t": self._c_t, "tlist": self._c_tlist,
            "start": self._c_start, "stop": self._c_stop, "clear": self._c_clear, "fault": self._c_fault,
            "cal": self._c_cal, "wave": self._c_wave, "stats": self._c_stats, "reset": self._c_reset,
        }

    def _boot(self, reason: str) -> None:
        self.p: dict[str, Any] = {d.name: d.default for d in PARAM_TABLE}
        self.p["ia0"], self.p["ib0"], self.p["ic0"] = 1.6512, 1.6498, 1.6505
        self.rt = _Runtime(f_cont=self.p["freq"], t_ntc=self.cfg.t_amb)
        self.faults = {n: _FaultState() for n in FAULT_NAMES}
        self.reset_reason = reason
        self.rt.t_sim = self._now()
        self._last_state = ""

    def simulate_reset(self, reason: str = "iwdg") -> None:
        """An MCU reset the host did not ask for: defaults everywhere, then ``!BOOT``."""
        with self._lock:
            self._boot(reason=reason)
            self._events.append(self._boot_line())
            self._last_state = self._state_name()

    def _boot_line(self) -> str:
        return f"!BOOT fw=esc-tank-mock ver=0.1.0 git=mock reset={self.reset_reason} hse=1 cal=1 note=-"

    # ------------------------------------------------------------------ transport side
    def attach(self, sink: Callable[[str], None]) -> None:
        with self._lock:
            self._sink = sink

    def detach(self) -> None:
        with self._lock:
            self._sink = None

    def _emit(self, line: str) -> None:
        if self._sink is not None:
            self._sink(line)

    def _state_name(self) -> str:
        if self.rt.state in ("run", "precharge"):
            return self.rt.state
        return "fault" if self._fault_mask() else "idle"

    def _flush_events(self) -> None:
        st = self._state_name()
        if st != self._last_state:
            if self._last_state:
                self._events.append(f"!STATE state={st} ms={self._ms()}")
            self._last_state = st
        ev, self._events = self._events, []
        for e in ev:
            self._emit(e)

    def poll(self) -> None:
        """Advance simulated time; emits pending events."""
        with self._lock:
            self._advance()
            self._flush_events()

    def write_line(self, line: str) -> None:
        """Process one received line (as the firmware main loop would)."""
        with self._lock:
            self._last_rx = time.monotonic()  # every line (valid or not) feeds the watchdog
            self.rx_log.append(line)
            if self.cfg.virtual_dt:
                self._vt += self.cfg.virtual_dt
            self.rt.rx_lines += 1
            self._advance()
            self._flush_events()  # events only between responses
            for out in self._handle(line):
                self._emit(out)
            self._flush_events()

    # ------------------------------------------------------------------ time
    def _now(self) -> float:
        if self.cfg.virtual_dt:
            return self._vt
        return (time.monotonic() - self._wall0) * self.cfg.time_scale

    def _ms(self) -> int:
        return int((time.monotonic() - self._wall0) * 1000)

    @property
    def running(self) -> bool:
        return self.rt.state in ("run", "precharge")

    def _f_applied(self) -> float:
        period = max(1, round(TIM_CLK / self.rt.f_cont))
        return TIM_CLK / period

    def _sweep_dur(self) -> float:
        f = self._f_applied()
        return float(self.p["samp_n"]) * max(self.cfg.periods_per_point / f, self.cfg.min_trigger_s)

    def _settle_s(self) -> float:
        return float(self.p["samp_settle"]) / self._f_applied()

    def _restart_sweep(self, t: float) -> None:
        """Abort the sweep in progress; the next one starts after ``samp_settle`` periods."""
        self.rt.aborted += 1
        self.rt.sweep_t0 = t + self._settle_s()

    def _advance(self) -> None:
        now = self._now()
        wall = time.monotonic()
        wdt = self.p["wdt_ms"]
        if self.running and wdt > 0 and (wall - self._last_rx) * 1000.0 > wdt:
            self._trip("comm", int((wall - self._last_rx) * 1000))
        if not self.running:
            self._thermal(now)
            self.rt.t_sim = now
            return
        rt = self.rt
        w0 = time.perf_counter()
        while self.running:
            t_end = rt.sweep_t0 + self._sweep_dur()
            if t_end > now:
                if self._slew_to(now):
                    self._restart_sweep(now)
                break
            if self._slew_to(t_end):  # applied timing changed during this sweep: aborted
                self._restart_sweep(t_end)
                continue
            self._complete_sweep(t_end)
            if self.running and self._slew_to(t_end):  # e.g. the controller moved the actuator
                self._restart_sweep(t_end)
            if not self.cfg.virtual_dt and time.perf_counter() - w0 > self.cfg.max_work_s:  # behind: skip ahead
                dur = self._sweep_dur()
                skip = int((now - rt.sweep_t0) / dur) if dur > 0 else 0
                if skip > 0:
                    rt.sweep += skip
                    rt.skipped += skip
                    rt.sweep_t0 += skip * dur
                if self._slew_to(now):
                    self._restart_sweep(now)
                break

    def _slew_to(self, t: float) -> bool:
        """Move the applied frequency/phases towards their setpoints up to time ``t``.
        Instant changes (slew 0) apply even for ``t == t_sim``. Returns True if anything moved."""
        rt = self.rt
        dt_ms = max(0.0, t - rt.t_sim) * 1e3
        moved = False
        target = float(self.p["freq"])
        rate = self.p["start_slew"] if rt.soft_start else self.p["freq_slew"]
        if rate <= 0 or abs(target - rt.f_cont) <= rate * dt_ms:
            moved = rt.f_cont != target
            rt.f_cont = target
            rt.soft_start = False
        elif dt_ms > 0:
            moved = True
            rt.f_cont += math.copysign(rate * dt_ms, target - rt.f_cont)
        prate = self.p["ph_slew"]
        for i, leg in enumerate("abc"):
            tgt = float(self.p[f"ph_{leg}"])
            if prate <= 0 or abs(tgt - rt.ph[i]) <= prate * dt_ms:
                moved |= rt.ph[i] != tgt
                rt.ph[i] = tgt
            elif dt_ms > 0:
                moved = True
                rt.ph[i] += math.copysign(prate * dt_ms, tgt - rt.ph[i])
        if t > rt.t_sim:
            rt.periods += int((t - rt.t_sim) * rt.f_cont)
            self._thermal(t)
            rt.t_sim = t
        return moved

    def _slewing(self) -> bool:
        """pwm status ``slewing``: soft start or freq/phase not yet at their setpoints."""
        rt = self.rt
        if rt.soft_start or rt.f_cont != float(self.p["freq"]):
            return True
        return any(rt.ph[i] != float(self.p[f"ph_{x}"]) for i, x in enumerate("abc"))

    def _thermal(self, t: float) -> None:
        dt = t - self.rt.t_sim
        if dt <= 0:
            return
        target = self.cfg.t_amb + self.cfg.rth * (self.rt.p_loss if self.running else 0.0)
        a = 1 - math.exp(-dt / self.cfg.tau_th)
        self.rt.t_ntc += (target - self.rt.t_ntc) * a

    # ------------------------------------------------------------------ operating point
    def _wiring(self) -> tuple[int, int, int]:
        if self.cfg.wiring is not None:
            return tuple(int(v) for v in self.cfg.wiring)  # type: ignore[return-value]
        return (int(self.p["itank_a"]), int(self.p["itank_b"]), int(self.p["itank_c"]))

    def _itank(self) -> tuple[int, int, int]:
        return (int(self.p["itank_a"]), int(self.p["itank_b"]), int(self.p["itank_c"]))

    def operating_point(self) -> OperatingPoint:
        f = self._f_applied()
        period = TIM_CLK / f
        legs = []
        for i, leg in enumerate("abc"):
            mode = self.p[f"leg_{leg}"]
            inv = bool(self.p[f"inv_{leg}"])
            if self.p["mode"] == "duty":
                d = float(self.p[f"duty_{leg}"])
                rise = 90.0 - d * 180.0 + (180.0 if inv else 0.0)
                width = d * 360.0
            else:
                rise = self.rt.ph[i] + (180.0 if inv else 0.0)
                width = 180.0
            rise = round(rise / 360.0 * period) / period * 360.0  # timer quantization
            legs.append(LegDrive(mode, rise, width))
        dt_min = float(self.p["dt_min"])
        return OperatingPoint(
            f=f,
            vbus=self.cfg.vbus,
            legs=tuple(legs),  # type: ignore[arg-type]
            side=self._wiring(),
            dt_hs_ns=quantize_deadtime(max(float(self.p["dt_hs"]), dt_min)),
            dt_ls_ns=quantize_deadtime(max(float(self.p["dt_ls"]), dt_min)),
        )

    def _ideal_v(self, op: OperatingPoint, vbus: float) -> tuple[float, float]:
        """Firmware tank-voltage fundamental ``sum(itank_x * v_x)`` over pwm legs, ideal
        OCxREF edges (meas.c). Returns ``(a, b)`` with ``v ~ a*cos + b*sin``."""
        av = bv = 0.0
        for x, c in enumerate(self._itank()):
            leg = op.legs[x]
            if not c or leg.mode != "pwm":
                continue
            a, b = square_fund(math.radians(leg.rise_deg), math.radians(leg.width_deg))
            av += c * a
            bv += c * b
        return av * vbus, bv * vbus

    def truth(self) -> dict[str, float]:
        """Exact model values at the present operating point (not available on hardware).

        ``lag``/``v1`` use the firmware's definition (ideal ``sum(itank_x * v_x)``);
        ``z_tank``/``z_tank_deg`` are the tank's own impedance; ``v1_drive_actual`` is the
        fundamental of the real drive voltage (incl. deadtime effects).
        """
        with self._lock:
            op = self.operating_point()
            sol = self.model.solve(op)
            av, bv = self._ideal_v(op, op.vbus)
            a_i, b_i = 2 * sol.I[0].real, -2 * sol.I[0].imag
            lag = math.nan
            if sol.i1_true > 0 and math.hypot(av, bv) > 0:
                lag = _wrap180(math.degrees(math.atan2(av, bv) - math.atan2(a_i, b_i)))
            zt = self.model.impedance(op.f)
            return {
                "f": op.f,
                "f0": self.cfg.f0,
                "i1": sol.i1_true,
                "irms": sol.irms_true,
                "lag": lag,
                "v1": math.hypot(av, bv),
                "z_tank": float(abs(zt)),
                "z_tank_deg": float(math.degrees(np.angle(zt))),
                "v1_drive_actual": float(2 * abs(sol.I[0] * zt)),
            }

    def scope_waveforms(self, periods: float = 4.0, n: int = 4000) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``(t [s], v_drive [V], i_tank [A])`` as an ideal scope would record them (CH1 on
        the switch node / across the bridge, CH2 a current probe on the coil)."""
        with self._lock:
            op = self.operating_point()
            sol = self.model.solve(op)
            t = np.arange(n) * periods / op.f / n
            pos = np.mod(t * op.f * 360.0, 360.0)
            return t, sol.v_drive(pos), sol.i_tank(pos)

    # ------------------------------------------------------------------ measurement
    def _valid_mask(self, op: OperatingPoint, x: int, pos: np.ndarray) -> np.ndarray:
        """Leg ``x`` current valid at true instants ``pos``: low-side FET on (from OCxREF
        fall + dt_ls + i_blank_ns to the next OCxREF rise) - sampler.c rebuild_windows."""
        leg = op.legs[x]
        if leg.mode == "low":
            return np.ones(pos.shape, bool)
        if leg.mode != "pwm":
            return np.zeros(pos.shape, bool)
        to_deg = op.f * 360e-9
        skip = (op.dt_ls_ns + self.p["i_blank_ns"]) * to_deg
        start = leg.rise_deg + leg.width_deg + skip
        length = 360.0 - leg.width_deg - skip
        if length <= 0:
            return np.zeros(pos.shape, bool)
        rel = np.mod(pos - start, 360.0)
        return np.asarray(rel < length)

    def _complete_sweep(self, t_end: float) -> None:
        rt = self.rt
        op = self.operating_point()
        sol = self.model.solve(op)
        n = int(self.p["samp_n"])
        pos = self.p["samp_start"] + np.arange(n) * self.p["samp_span"] / n
        deg_per_count = 360.0 * op.f / TIM_CLK
        rng = self._rng
        cur, val, pos_i = {}, {}, {}
        for x, leg in enumerate("abc"):
            pi = pos + CH_OFFSET_COUNTS[f"i{leg}"] * deg_per_count
            pos_i[leg] = pi
            cur[leg] = sol.leg_scale(x) * sol.i_tank(pi) + rng.normal(0, self.cfg.noise_a, n)
            val[leg] = self._valid_mask(op, x, pi)
        volt = {}
        for x, leg in enumerate("abc"):
            pv = pos + CH_OFFSET_COUNTS[f"v{leg}"] * deg_per_count
            volt[leg] = np.minimum(sol.v_leg(x, pv), V_SAT_PHASE) + rng.normal(0, self.cfg.noise_v, n)
        vbus = op.vbus + rng.normal(0, self.cfg.noise_v, n)
        rt.conversions += n

        # tank current observations (meas.c): every valid (leg, sample) with itank != 0
        th_l, y_l = [], []
        for x, leg in enumerate("abc"):
            c = self._itank()[x]
            if c:
                m = val[leg]
                th_l.append(np.deg2rad(pos_i[leg][m]))
                y_l.append(c * cur[leg][m])
        th = np.concatenate(th_l) if th_l else np.empty(0)
        y = np.concatenate(y_l) if y_l else np.empty(0)
        nobs = int(y.size)
        meas: dict[str, float] = dict.fromkeys(MEAS_KEYS, math.nan)
        for leg in "abc":
            idx = np.flatnonzero(val[leg])
            meas[f"i{leg}"] = float(cur[leg][idx[-1]]) if idx.size else math.nan
        meas["fit_n"] = nobs
        meas["ipk"] = float(np.max(np.abs(y))) if nobs else 0.0
        meas["irms"] = float(np.sqrt(np.mean(y**2))) if nobs else math.nan
        vb_mean = float(np.mean(vbus))
        av, bv = self._ideal_v(op, vb_mean)
        v1 = math.hypot(av, bv)
        meas["v1"] = v1
        cs, sn = np.cos(th), np.sin(th)
        scc, scs, sss = float(cs @ cs), float(cs @ sn), float(sn @ sn)
        det = scc * sss - scs * scs
        # ~30 deg of angular coverage needed (meas.c: det >= 0.02 n^2)
        valid = nobs >= FIT_MIN_N and det >= 0.02 * nobs * nobs
        if valid:
            syc, sys_ = float(y @ cs), float(y @ sn)
            a = (syc * sss - sys_ * scs) / det
            b = (sys_ * scc - syc * scs) / det
            resid = y - (a * cs + b * sn)
            i1 = math.hypot(a, b)
            v_ok = v1 > 1e-3 * max(vb_mean, 1.0)  # no voltage reference: legs cancel / none switching
            lag = _wrap180(math.degrees(math.atan2(av, bv) - math.atan2(a, b))) if v_ok else math.nan
            r = int(self.p["ref_leg"]) if 0 <= int(self.p["ref_leg"]) < 3 else 0
            cr = float(self._itank()[r] or 1)
            ref = op.legs[r]
            th_r = math.radians(ref.rise_deg)
            th_f = math.radians(ref.rise_deg + ref.width_deg)
            sw = ref.mode == "pwm"  # icomm/lag_ref only for a switching reference leg
            meas.update(
                i1=i1, lag=lag, fit_rms=float(np.sqrt(np.mean(resid**2))),
                icomm_r=cr * (a * math.cos(th_r) + b * math.sin(th_r)) if sw else math.nan,
                icomm_f=cr * (a * math.cos(th_f) + b * math.sin(th_f)) if sw else math.nan,
                # ref leg current cr*i = I1*sin(th + a_r) lags its rising edge by -(th_r + a_r)
                lag_ref=_wrap180(-math.degrees(th_r + math.atan2(cr * a, cr * b))) if sw else math.nan,
                z=v1 / i1 if v_ok and i1 > 1e-3 else math.nan,
                power=0.5 * v1 * i1 * math.cos(math.radians(lag)) if v_ok else math.nan,
            )
        rt.meas = meas
        rt.meas_valid = valid
        rt.meas_epoch = rt.epoch
        rt.have_meas = True
        rt.sweep += 1
        rt.wave = {"pos_deg": pos, "ia": cur["a"], "ib": cur["b"], "ic": cur["c"],
                   "va": volt["a"], "vb": volt["b"], "vc": volt["c"], "vbus": vbus,
                   "valid": (val["a"].astype(int) | val["b"].astype(int) << 1 | val["c"].astype(int) << 2)}
        rt.wave_hdr = {"period_counts": round(TIM_CLK / op.f), "freq": op.f, "sweep": rt.sweep, "epoch": rt.epoch,
                       "dpos": [CH_OFFSET_COUNTS[c] * deg_per_count for c in WAVE_COLS[1:]]}
        # losses (for the NTC model)
        p_loss = sol.irms_true**2 * 0.004 * max(1, sum(1 for s in op.side if s))
        for x, (hr, hf) in sol.hard.items():
            ir, if_ = sol.i_edges[x]
            for hard, i_edge in ((hr, ir), (hf, if_)):
                if hard:
                    p_loss += op.f * (0.5 * self.cfg.c_node * op.vbus**2 + 0.5 * op.vbus * abs(i_edge) * 15e-9)
        rt.p_loss = p_loss
        rt.sweep_t0 = t_end
        self._check_faults(op, sol, cur, val)
        self._ctrl_step(t_end)

    def _check_faults(self, op: OperatingPoint, sol: Solution, cur: dict, val: dict) -> None:
        for x, leg in enumerate("abc"):
            m = val[leg]
            if m.any() and float(np.max(np.abs(cur[leg][m]))) > self.p["ocp_sw"]:
                self._trip("ocp_sw", x)
                return
        dense, i_dense = sol.dense
        for x in range(3):
            if op.legs[x].mode not in ("pwm", "low") or sol.leg_scale(x) == 0:
                continue
            into = -sol.leg_scale(x) * i_dense
            m = self._valid_mask(op, x, dense) if op.legs[x].mode == "pwm" else np.ones(dense.shape, bool)
            if m.any() and float(np.max(into[m])) > self.p["ocp_hw"]:
                self._trip("ocp_hw", 1 << [0, 1, 3][x])
                return
        if op.vbus > self.p["ovp_hw"]:
            self._trip("ovp_hw", 8)
        elif op.vbus < self.p["vbus_min"]:
            self._trip("uv", int(op.vbus * 1000))
        elif op.vbus > self.p["vbus_max"]:
            self._trip("ov_sw", int(op.vbus * 1000))
        elif self.rt.t_ntc > self.p["temp_max"]:
            self._trip("ot_ntc", int(self.rt.t_ntc * 10))

    def _trip(self, name: str, info: int) -> None:
        fs = self.faults[name]
        fs.latched = True
        fs.count += 1
        fs.info = int(info)
        self._halt()
        self._events.append(f"!FAULT name={name} info=0x{fs.info:x} faults=0x{self._fault_mask():x} ms={self._ms()}")

    def _halt(self) -> None:
        self.rt.state = "idle"
        self.rt.soft_start = False

    def _fault_mask(self) -> int:
        return sum(1 << i for i, n in enumerate(FAULT_NAMES) if self.faults[n].latched)

    def _fault_active(self, name: str) -> bool:
        v = self.cfg.vbus
        return {
            "uv": v < self.p["vbus_min"] and self.running,
            "ov_sw": v > self.p["vbus_max"],
            "ovp_hw": v > self.p["ovp_hw"],
            "ot_ntc": self.rt.t_ntc > self.p["temp_max"],
        }.get(name, False)

    # ------------------------------------------------------------------ controller (control.c)
    def _act_get(self, act: str) -> float:
        if act == "ps_ab":  # from the phases actually configured
            return min(max(180.0 - (float(self.p["ph_a"]) - float(self.p["ph_b"])), 0.0), 180.0)
        return float(self.p["duty_a"] if act == "duty_a" else self.p[act])

    def _act_set(self, act: str, u: float, t: float) -> None:
        if act == "freq":
            self.p["freq"] = u
            self.rt.f_cont = u  # controller writes bypass freq_slew (ctrl_slew rules)
        elif act == "ps_ab":
            self.p["ps_ab"] = u
            self.p["ph_a"], self.p["ph_b"] = (180.0 - u) * 0.5, -(180.0 - u) * 0.5
        else:
            self.p["duty_a"] = u
        self._restart_sweep(t)  # the sweep in progress was (partly) taken before this actuation

    def _ctrl_step(self, t: float) -> None:
        rt, p = self.rt, self.p
        if p["ctrl"] != "pi" or rt.state != "run" or rt.soft_start:
            rt.ctrl_init = False
            return
        act = p["ctrl_act"]
        lim = control_limits(act, p["ctrl_min"], p["ctrl_max"])
        if lim is None:
            rt.ctrl_init = False
            return
        lo, hi = lim
        if not rt.ctrl_init:  # bumpless start from the present actuator value
            rt.u = rt.u_i = self._act_get(act)
            rt.ctrl_floor = lo
            rt.ctrl_t = t
            rt.ctrl_init = True
            return
        if self._slewing():
            rt.ctrl_t = t
            return
        dt = t - rt.ctrl_t
        rt.ctrl_t = t
        if dt > 0.5:
            dt = 0.0
        if not rt.meas_valid or p["samp_span"] < 180.0:
            return
        key = {"icomm": "icomm_r"}.get(p["ctrl_meas"], p["ctrl_meas"])
        yv = rt.meas.get(key, math.nan)
        if math.isnan(yv):
            return
        rt.ctrl_n += 1
        e = p["ctrl_sp"] - yv
        lo_eff = lo
        if act in ("freq", "ps_ab") and p["zvs_lag_min"] > -90.0:
            # ZVS guard (-90 = off): actuator floor ratchet on lag_ref minus the deadtime bias
            op = self.operating_point()
            f = op.f if op.f > 0 else float(p["freq"])
            bias = 180.0 * f * (op.dt_hs_ns + op.dt_ls_ns) * 1e-9
            lag = rt.meas.get("lag_ref", math.nan)
            if math.isnan(lag):  # reference leg not switching
                lag = rt.meas.get("lag", math.nan)
            if not math.isnan(lag):
                lag_eff = lag - bias
                fr = act == "freq"
                # ps_ab lifts lag_ref at most up to lag (ps_ab = 180): release the floor while lag
                # minus the bias is below the limit (nan: no push/release); a released floor restarts
                # only with another bias to spare (lag drops by up to that once leg A stops hard-switching)
                room = math.inf if fr else rt.meas.get("lag", math.nan) - bias - p["zvs_lag_min"]
                if room < 0.0:
                    rt.ctrl_floor = lo
                elif lag_eff < p["zvs_lag_min"] and room >= (0.0 if rt.ctrl_floor > lo else bias):
                    # freq +1 %, ps_ab +2 deg per step
                    rt.ctrl_floor = max(rt.ctrl_floor, min(rt.u * 1.01 if fr else rt.u + 2.0, hi))
                elif lag_eff > p["zvs_lag_min"] + 5.0:
                    rt.ctrl_floor = max(lo, rt.ctrl_floor * 0.998 if fr else rt.ctrl_floor - 0.2)
            lo_eff = min(max(lo, rt.ctrl_floor), hi)
        else:
            rt.ctrl_floor = lo  # guard off: it restarts from the lower limit
        ui = rt.u_i + p["ctrl_ki"] * e * dt
        u_raw = ui + p["ctrl_kp"] * e
        u = min(max(u_raw, lo_eff), hi)
        if p["ctrl_slew"] > 0:
            step = p["ctrl_slew"] * dt
            u = min(max(u, rt.u - step), rt.u + step)
        rt.u_i = ui if u == u_raw else u - p["ctrl_kp"] * e  # back-calculation anti-windup
        if u != rt.u:
            self._act_set(act, u, t)
        rt.u = u

    # ------------------------------------------------------------------ command handling (cli.c)
    def _handle(self, line: str) -> list[str]:
        if len(line) > LINE_MAX:
            self.rt.rx_err += 1
            return ["ERR 2 line too long"]
        toks = line.split()
        if not toks:
            return []
        too_many = len(toks) > ARGV_MAX
        toks = toks[:ARGV_MAX]
        tag = None
        if toks[0].startswith("@"):
            tag = toks[0][1:]
            if not _TAG_RE.match(tag):
                return ["ERR 2 bad tag"]
            toks = toks[1:]
        sfx = f" @{tag}" if tag else ""
        if not toks:
            return [f"ERR 1 empty{sfx}"] if tag else []
        if too_many:
            return [f"ERR 2 too many arguments{sfx}"]
        fn = self._cmds.get(toks[0])
        if fn is None:
            self.rt.rx_err += 1
            return [f"ERR 1 {toks[0]}{sfx}"]
        try:
            data, payload = fn(toks[1:])
        except _Err as e:
            return [f"ERR {e.code} {e.msg}{sfx}"]
        status = "OK" + (f" {payload}" if payload else "") + sfx
        return [*data, status]

    def _c_ping(self, a: list[str]) -> tuple[list[str], str]:
        return [], "pong"

    def _c_info(self, a: list[str]) -> tuple[list[str], str]:
        return [], (f"fw=esc-tank-mock ver=0.1.0 git=mock build=sim mcu=STM32G431CB rev=0x2001 "
                    f"uid=000000000000000000000001 hse=1 sysclk=170000000 baud=1000000 reset={self.reset_reason} "
                    f"optr=0xfbeff8aa boot_from_flash=1 note=simulator")

    def _c_help(self, a: list[str]) -> tuple[list[str], str]:
        return [
            "ping | info | help | list | tlist | get <p>.. | set <p> <v>.. | t",
            "start | stop | clear | fault | cal | wave [raw] | stats | reset",
            "requests may be prefixed with @<tag>; see docs/protocol.md",
        ], ""

    def _list_line(self, d: ParamDef) -> str:
        v = self.p[d.name]
        mn = "-" if d.type in ("e", "b") or d.min is None else _g(d.min)
        mx = "-" if d.type in ("e", "b") or d.max is None else _g(d.max)
        s = (f"P name={d.name} type={d.type} access={d.access} live={int(d.live)} value={self._fmt(d, v)} "
             f"min={mn} max={mx} unit={d.unit or '-'}")
        if d.enum:
            s += f" enum={'|'.join(d.enum)}"
        return s + f' desc="{d.desc}"'

    def _c_list(self, a: list[str]) -> tuple[list[str], str]:
        return [self._list_line(d) for d in PARAM_TABLE], f"n={len(PARAM_TABLE)}"

    @staticmethod
    def _fmt(d: ParamDef, v: Any) -> str:
        if d.type == "e":
            return str(v)
        if d.type in ("b", "i"):
            return str(int(v))
        return _g(v)

    def _c_get(self, a: list[str]) -> tuple[list[str], str]:
        if not a:
            raise _Err(2, "usage: get <name> [<name> ...]")
        for name in a:
            if name not in self.defs:
                raise _Err(3, name)
        return [], " ".join(f"{n}={self._fmt(self.defs[n], self.p[n])}" for n in a)

    @staticmethod
    def _parse(d: ParamDef, s: str) -> Any:
        """params.c param_parse: strtof / strtol(base 0) / 0,1,true,false,on,off / enum."""
        if d.type == "e":
            for i, e in enumerate(d.enum):
                if s.lower() == e.lower():
                    return d.enum[i]
            if re.fullmatch(r"[+-]?\d+", s) and 0 <= int(s) < len(d.enum):
                return d.enum[int(s)]
            raise _Err(4, "unknown enum value")
        if d.type == "b":
            if s == "1" or s.lower() in ("true", "on"):
                return 1
            if s == "0" or s.lower() in ("false", "off"):
                return 0
            raise _Err(2, "expected 0/1")
        if d.type == "i":
            try:
                v: float = int(s, 0)
            except ValueError:
                raise _Err(2, "not an integer") from None
        else:
            try:
                v = float(s)
            except ValueError:
                raise _Err(2, "not a number") from None
            if not math.isfinite(v):
                raise _Err(2, "not a number")
        if (d.min is not None and v < d.min) or (d.max is not None and v > d.max):
            raise _Err(4, "out of range")
        return v

    def _c_set(self, a: list[str]) -> tuple[list[str], str]:
        if len(a) < 2 or len(a) % 2:
            raise _Err(2, "usage: set <name> <value> [<name> <value> ...]")
        tmp = dict(self.p)
        running = self.running
        owned = CTRL_OWNS.get(self.p["ctrl_act"], ()) if self.p["ctrl"] == "pi" else ()
        groups: set[str] = set()
        for name, s in zip(a[0::2], a[1::2]):
            d = self.defs.get(name)
            if d is None:
                raise _Err(3, name)
            if d.access == "ro":
                raise _Err(5, name)
            if running and not d.live:
                raise _Err(6, "only while stopped")
            if running and name in owned:
                raise _Err(6, "owned by the controller (ctrl=pi)")
            old = tmp[name]
            v = self._parse(d, s)
            if name.startswith("leg_") and running and v != old and "low" in (v, old):
                raise _Err(6, "'low' only while stopped")
            if name == "fstart" and v != 0 and v < 3000:
                raise _Err(4, "fstart must be 0 or >= 3000")
            tmp[name] = v
            if name == "ps_ab":
                tmp["ph_a"], tmp["ph_b"] = (180.0 - v) * 0.5, -(180.0 - v) * 0.5
            groups.add(d.group)
        if tmp["vbus_min"] >= tmp["vbus_max"]:
            raise _Err(4, "vbus_min must be < vbus_max")
        if tmp["dt_hs"] < tmp["dt_min"] or tmp["dt_ls"] < tmp["dt_min"]:
            raise _Err(4, "dt_hs/dt_ls below dt_min (shoot-through guard; lower dt_min deliberately)")
        if control_limits(tmp["ctrl_act"], tmp["ctrl_min"], tmp["ctrl_max"]) is None:
            raise _Err(4, "ctrl_min/ctrl_max leave no range for this actuator")
        # re-initialise the controller only when what it controls changes
        reinit = any(tmp[k] != self.p[k] for k in ("ctrl", "ctrl_act", "ctrl_meas"))
        self.p = tmp
        if reinit:
            self.rt.ctrl_init = False
        if groups - {"ctrl", "prot"}:  # controller/protection changes do not start a new epoch
            self.rt.epoch += 1
            if self.running:
                now = self._now()
                self._slew_to(now)
                self._restart_sweep(now)
        return [], " ".join(f"{n}={self._fmt(self.defs[n], self.p[n])}" for n in a[0::2])

    def _c_t(self, a: list[str]) -> tuple[list[str], str]:
        rt = self.rt
        op = self.operating_point()
        run = rt.state == "run"
        mv = rt.have_meas and run
        meas = rt.meas if mv else {}
        vals: dict[str, Any] = {
            "state": self._state_name(),
            "faults": f"0x{self._fault_mask():x}",
            "ms": self._ms(),
            "vbus": self.cfg.vbus + self._rng.normal(0, 0.01),
            "t_ntc": rt.t_ntc,
            "t_mcu": 31.5,
            "vdda": 3.301,
            "pot": 0.5,
            "btn": 0,
            "f": op.f if self.running else 0.0,
            "period": round(TIM_CLK / op.f) if self.running else 0,
            "dt_hs": op.dt_hs_ns,
            "dt_ls": op.dt_ls_ns,
            "ph_a": rt.ph[0], "ph_b": rt.ph[1], "ph_c": rt.ph[2],
            "sweep": rt.sweep,
            "sweep_ok": int(mv and rt.meas_valid and rt.meas_epoch == rt.epoch and not self._slewing()),
        }
        for k in MEAS_KEYS:
            if k in ("ia", "ib", "ic") and not self.running:
                vals[k] = self._rng.normal(0, 0.02)  # idle: instantaneous reading (offset)
            elif k == "fit_n":
                vals[k] = int(meas.get("fit_n", 0) or 0)
            else:
                vals[k] = meas.get(k, math.nan)
        vals["ctrl_u"] = rt.u if rt.ctrl_init and self.p["ctrl"] == "pi" and run else math.nan
        vals["isr_us"] = 4.2
        order = [k for k, _, _ in TELEMETRY_KEYS]
        return [], " ".join(f"{k}={vals[k] if isinstance(vals[k], str) else _g(vals[k])}" for k in order)

    def _c_tlist(self, a: list[str]) -> tuple[list[str], str]:
        return [f'T name={k} unit={u or "-"} desc="{d}"' for k, u, d in TELEMETRY_KEYS], f"n={len(TELEMETRY_KEYS)}"

    def _c_start(self, a: list[str]) -> tuple[list[str], str]:
        # protect_check_start, then pwm_start
        if self._fault_mask():
            raise _Err(7, "fault latched (use clear)")
        if self.cfg.vbus < self.p["vbus_min"]:
            raise _Err(8, "vbus below vbus_min")
        if self.cfg.vbus > self.p["vbus_max"]:
            raise _Err(8, "vbus above vbus_max")
        if self.rt.t_ntc > self.p["temp_max"]:
            raise _Err(8, "ntc over temperature")
        if self.running:
            raise _Err(9, "already running")
        if not any(self.p[f"leg_{x}"] != "off" for x in "abc"):
            raise _Err(8, "no leg enabled")
        rt = self.rt
        now = self._now()
        rt.state = "run"
        fstart = self.p["fstart"]
        rt.soft_start = fstart > 0
        rt.f_cont = fstart if fstart > 0 else float(self.p["freq"])
        rt.ph = [float(self.p[f"ph_{x}"]) for x in "abc"]
        rt.t_sim = now
        rt.sweep_t0 = now + self._settle_s()
        rt.ctrl_init = False  # control_reset()
        rt.have_meas = False  # new run: old measurements are not current
        rt.epoch += 1
        self._last_rx = time.monotonic()
        return [], "state=run"

    def _c_stop(self, a: list[str]) -> tuple[list[str], str]:
        self._halt()
        self.rt.ctrl_init = False
        return [], f"state={self._state_name()}"

    def _c_clear(self, a: list[str]) -> tuple[list[str], str]:
        for n, fs in self.faults.items():
            if fs.latched and not self._fault_active(n):
                fs.latched = False
        return [], f"faults=0x{self._fault_mask():x}"

    def _c_fault(self, a: list[str]) -> tuple[list[str], str]:
        out = []
        for n in FAULT_NAMES:
            fs = self.faults[n]
            out.append(f"F name={n} active={int(self._fault_active(n))} latched={int(fs.latched)} "
                       f"count={fs.count} info=0x{fs.info:x}")
        return out, f"faults=0x{self._fault_mask():x}"

    def _c_cal(self, a: list[str]) -> tuple[list[str], str]:
        if self.running:
            raise _Err(6, "only while stopped")
        for leg in "abc":
            self.p[f"i{leg}0"] = 1.65 + float(self._rng.normal(0, 0.002))
        return [], " ".join(f"i{x}0={self.p[f'i{x}0']:.5f}" for x in "abc")

    def _c_wave(self, a: list[str]) -> tuple[list[str], str]:
        w = self.rt.wave
        if w is None:
            raise _Err(8, "no sweep yet (bridge must be running)")
        raw = bool(a and a[0] == "raw")
        n = len(w["pos_deg"])
        h = self.rt.wave_hdr
        dpos = ",".join(f"{v:.5g}" for v in h["dpos"])
        lines = [f"W n={n} period_counts={h['period_counts']} freq={_g(h['freq'])} sweep={h['sweep']} "
                 f"transient={int(h['epoch'] != self.rt.epoch)} epoch_ok={int(h['epoch'] == self.rt.epoch)} "
                 f"cols={','.join(WAVE_COLS)}{',valid' if raw else ''} dpos=0,{dpos}"]
        valid = w["valid"]
        w0 = float(self.p["samp_start"])
        for i in range(n):
            pos = w0 + math.fmod(float(w["pos_deg"][i]) - w0 + 720.0, 360.0)
            if raw:
                row = [f"{pos:.4f}"]
                for leg in "abc":
                    v = self.p[f"i{leg}0"] + w[f"i{leg}"][i] / self.p[f"i{leg}_gain"]
                    row.append(str(int(np.clip(round(v / 3.3 * 4095), 0, 4095))))
                for leg in "abc":
                    v = w[f"v{leg}"][i] / self.p["vph_gain"] + self.p["vph_off"]
                    row.append(str(int(np.clip(round(v / 3.3 * 4095), 0, 4095))))
                row.append(str(int(np.clip(round(w["vbus"][i] / self.p["vbus_gain"] / 3.3 * 4095), 0, 4095))))
                row.append(str(int(valid[i])))
            else:
                row = [f"{pos:.4f}"]
                for k, leg in enumerate("abc"):
                    row.append(f"{w[f'i{leg}'][i]:.4g}" if valid[i] >> k & 1 else "nan")
                row += [f"{w[c][i]:.4g}" for c in ("va", "vb", "vc", "vbus")]
            lines.append(",".join(row))
        return lines, f"n={n}"

    def _c_stats(self, a: list[str]) -> tuple[list[str], str]:
        rt = self.rt
        return [], (f"periods={rt.periods} conversions={rt.conversions} sweeps={rt.sweep} aborted={rt.aborted} "
                    f"gaps=0 late=0 stalls=0 p=0/0/0/0 isr_up_us=1.20 isr_adc_us=3.10 rx_overruns=0 tx_free=4096 stack_free=2100 "
                    f"rx_lines={rt.rx_lines} rx_err={rt.rx_err} ctrl_n={rt.ctrl_n} skipped={rt.skipped}")

    def _c_reset(self, a: list[str]) -> tuple[list[str], str]:
        self._boot(reason="sw")
        self._events.append(self._boot_line())
        self._last_state = self._state_name()
        return [], ""


class _Err(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code
        self.msg = msg
