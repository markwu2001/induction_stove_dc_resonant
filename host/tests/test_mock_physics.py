"""Sanity of the simulator's tank model (so dry runs mean something)."""
from __future__ import annotations

import math

import numpy as np
import pytest

from esc_tank import EscTank
from esc_tank.mock import MockConfig, MockDevice, quantize_deadtime
from esc_tank.sweep import apply_topology


def test_resonance_current_matches_v1_over_r() -> None:
    cfg = MockConfig()
    m = MockDevice(cfg)
    m.p["freq"] = cfg.f0
    m.rt.f_cont = cfg.f0
    tr = m.truth()
    assert cfg.f0 == pytest.approx(1 / (2 * math.pi * math.sqrt(80e-6 * 1.56e-6)))
    assert tr["v1"] == pytest.approx(2 * cfg.vbus / math.pi, rel=1e-6)
    assert tr["i1"] == pytest.approx(tr["v1"] / cfg.R, rel=0.03)
    assert abs(tr["lag"]) < 5


@pytest.mark.parametrize("f, sign", [(20000, 1), (10000, -1)])
def test_lag_and_commutation_sign(f: float, sign: int) -> None:
    with EscTank.open(mock=True, mock_config=MockConfig(time_scale=5)) as d:
        d.set(freq=f)
        d.start()
        t = d.wait_settled()
        assert math.copysign(1, t["lag"]) == sign
        assert math.copysign(1, t["icomm_r"]) == -sign  # ZVS (into node at rise) only above resonance


def test_deadtime_quantization() -> None:
    assert abs(quantize_deadtime(500) - 500) < 6
    assert abs(quantize_deadtime(1000) - 1000) < 12
    assert quantize_deadtime(5900) <= 5930
    assert quantize_deadtime(0) == 0


def test_full_bridge_doubles_drive_and_halflow_stacks_observations() -> None:
    with EscTank.open(mock=True, mock_config=MockConfig(time_scale=5)) as d:
        apply_topology(d, "full")
        d.set(freq=25000)
        d.start()
        t = d.wait_settled()
        assert t["v1"] == pytest.approx(4 * 24 / math.pi, rel=1e-3)
        d.stop()
        apply_topology(d, "halflow")
        d.start()
        t = d.wait_settled()
        assert t["v1"] == pytest.approx(2 * 24 / math.pi, rel=1e-3)
        # firmware model: every valid (leg, sample) is one observation - leg B (held low)
        # is valid all period, leg A while its low side conducts: ~1.5 * samp_n, not samp_n
        n = d.get("samp_n")
        w = d.wave()
        n_a = int(np.isfinite(w.ia).sum())
        assert t["fit_n"] == n + n_a and n_a > n // 4
        fit = w.fit_tank((1, -1, 0))
        assert fit.n == t["fit_n"] and fit.amp == pytest.approx(t["i1"], rel=0.05)


def test_ps_ab_writes_phases() -> None:
    with EscTank.open(mock=True, mock_config=MockConfig(time_scale=5)) as d:
        apply_topology(d, "full")
        d.set(ps_ab=120)
        assert d.get("ph_a") == pytest.approx(30) and d.get("ph_b") == pytest.approx(-30)
        d.set(freq=25000)
        d.start()
        t = d.wait_settled()
        assert t["v1"] == pytest.approx(4 * 24 / math.pi * math.sin(math.radians(60)), rel=1e-3)


@pytest.mark.parametrize("ps", [180, 120, 60])
def test_lag_and_power_refer_to_the_bridge_voltage(ps: float) -> None:
    """lag/power use the ideal tank voltage sum(itank_x * v_x), not the reference leg: on a
    phase-shifted full bridge the lag is the tank's impedance angle for any ps_ab."""
    cfg = MockConfig(time_scale=5)
    with EscTank.open(mock=True, mock_config=cfg) as d:
        apply_topology(d, "full")
        d.set(ps_ab=ps, freq=25000)
        d.start()
        t = d.wait_settled()
        tr = d.mock.truth()
        assert tr["z_tank_deg"] == pytest.approx(80.0, abs=0.5)
        assert t["lag"] == pytest.approx(tr["z_tank_deg"], abs=4.0)
        p_true = 0.5 * t["i1"] ** 2 * cfg.R
        assert t["power"] == pytest.approx(p_true, rel=0.25)


def test_icomm_sign_follows_itank_of_reference_leg() -> None:
    """icomm_r/f are the current OUT of the reference leg's node: itank_ref * i_tank."""
    with EscTank.open(mock=True, mock_config=MockConfig(time_scale=5)) as d:
        apply_topology(d, "full")
        d.set(freq=25000, ref_leg=1)  # leg B: itank_b = -1
        d.start()
        t_b = d.wait_settled()
        d.set(ref_leg=0)
        t_a = d.wait_settled()
        # B is inverted (rises at 180 deg) and carries -i_tank: same ZVS condition
        assert t_a["icomm_r"] < 0 and t_b["icomm_r"] < 0
        assert t_b["icomm_r"] == pytest.approx(t_a["icomm_r"], rel=0.1)
