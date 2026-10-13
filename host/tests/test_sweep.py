"""Sweep helpers: adaptive stepping, measure_point bookkeeping, setpoint checks."""
from __future__ import annotations

import itertools
import math

import numpy as np
import pytest

from esc_tank import EscTank
from esc_tank.scope import MockScope
from esc_tank.sweep import (
    FreqStepper,
    SafetyLimits,
    apply_topology,
    measure_point,
    prepare_open_loop,
    setpoint_mismatch,
)


def _resonance(f: float, f0: float = 14250.0, q: float = 24.0, i0: float = 50.0) -> tuple[float, float]:
    """i1 and lag of a series RLC driven by a constant voltage (normalised)."""
    x = q * (f / f0 - f0 / f)
    return i0 / math.hypot(1.0, x), math.degrees(math.atan(x))


def test_stepper_fixed_grid() -> None:
    st = FreqStepper(30000, 9000, 5, refine=1, lag_band=0)
    fs = []
    for f in st:
        fs.append(f)
        st.report(f, 1.0, 50.0)
    assert fs == pytest.approx(list(np.geomspace(30000, 9000, 5)))
    assert st.stopped is None


def test_stepper_refines_near_resonance() -> None:
    st = FreqStepper(20000, 10000, 41)
    fs = []
    for f in st:
        fs.append(f)
        st.report(f, *_resonance(f))
    lo, hi = 14250 * (1 - 1 / 48), 14250 * (1 + 1 / 48)  # -3 dB band at Q = 24
    inside = [f for f in fs if lo < f < hi]
    assert len(inside) >= 5  # coarse steps (1.7 %) would put ~2 points in the 4 % band
    assert fs[-1] == pytest.approx(10000)
    assert all(a > b for a, b in itertools.pairwise(fs))


def test_stepper_predictive_stop_before_imax() -> None:
    st = FreqStepper(30000, 9000, 41, imax=12.0)
    fs, i1s = [], []
    for f in st:
        i1, lag = _resonance(f)
        fs.append(f)
        i1s.append(i1)
        st.report(f, i1, lag)
    assert st.stopped and "imax" in st.stopped
    assert max(i1s) < 0.9 * 12.0 + 1e-9  # never above the margin
    assert max(i1s) > 0.8 * 12.0  # but got close
    assert min(fs) > 14250  # stayed above resonance
    assert len(fs) < 80


def test_stepper_requires_report() -> None:
    st = FreqStepper(30000, 9000, 5)
    it = iter(st)
    next(it)
    with pytest.raises(RuntimeError):
        next(it)


def test_setpoint_mismatch() -> None:
    tel = {"f": 25000.0, "dt_hs": 500.0, "dt_ls": 300.0, "ph_a": 0.0}
    assert setpoint_mismatch(tel, {"freq": 25001, "dt_hs": 503, "dt_ls": 300, "ph_a": 0.1}) == {}
    mm = setpoint_mismatch(tel, {"freq": 26000, "dt_ls": 500, "ph_a": 30})
    assert set(mm) == {"f", "dt_ls", "ph_a"}


def test_measure_point_always_sends_setpoints(dev: EscTank) -> None:
    """The host cache does not see firmware side effects (ps_ab rewrites ph_a/ph_b and only
    echoes ps_ab): a setpoint equal to the cached value must still be sent."""
    apply_topology(dev, "full")
    dev.set(freq=25000)
    dev.start()
    dev.request("set ps_ab 120")  # raw: the host cache still says ph_a=0
    assert dev.params["ph_a"].value == 0.0
    row = measure_point(dev, {"ph_a": 0, "ph_b": 0})
    assert dev.get("ph_a") == 0.0 and dev.get("ph_b") == 0.0
    assert row["ph_a"] == 0.0 and row["sp_ok"] == 1 and row["meas_ok"] == 1


def test_measure_point_timeout_row_and_setpoint_flag(dev: EscTank) -> None:
    dev.set(freq=25000, freq_slew=1.0)  # 1 Hz/ms: the applied f lags far behind, no clean sweep
    dev.start()
    row = measure_point(dev, {"freq": 35000}, timeout=0.5)  # EscTimeoutError -> logged row, no exception
    assert row["meas_ok"] == 0 and row["note"] == "timeout" and row["sp_ok"] == 0


def test_measure_point_invalid_fit_row(dev: EscTank) -> None:
    dev.set(itank_a=0, itank_c=1)  # leg C off: no observations
    dev.start()
    row = measure_point(dev, {"freq": 30000}, limits=SafetyLimits())
    assert row["meas_ok"] == 0 and row["note"] == "fit invalid" and math.isnan(row["i1"])


def test_measure_point_scope_columns_stable(dev: EscTank) -> None:
    class FlakyScope(MockScope):
        n = 0

        def measure(self) -> dict[str, float]:
            self.n += 1
            if self.n == 1:
                raise TimeoutError("VISA timeout")
            return super().measure()

    scope = FlakyScope(dev.mock.truth, waveforms=dev.mock.scope_waveforms)
    dev.set(freq=25000)
    dev.start()
    r1 = measure_point(dev, {"freq": 25000}, scope=scope)
    r2 = measure_point(dev, {"freq": 24000}, scope=scope)
    assert {k for k in r1 if k.startswith("scope_")} == {k for k in r2 if k.startswith("scope_")}
    assert math.isnan(r1["scope_wf_v_amp"]) and math.isfinite(r2["scope_wf_v_amp"])
    assert scope.levels["v"] == pytest.approx(24, rel=0.05) and scope.levels["i"] > 0  # autorange hints


def test_prepare_open_loop_with_min_dt(dev: EscTank) -> None:
    prepare_open_loop(dev, "half", {"samp_n": 96}, dt_min=100)
    assert dev.get("dt_min") == 100.0 and dev.get("samp_n") == 96 and dev.get("ctrl") == "off"
    dev.set(dt_hs=150)
