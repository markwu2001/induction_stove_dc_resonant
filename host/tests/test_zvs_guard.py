"""lag_ref (reference leg's current lag behind its own rising edge) and the controller's ZVS
guard on it, for the freq and ps_ab actuators (meas.c / control.c, mirrored by the mock).

All runs use the virtual clock (``MockConfig.virtual_dt``): every received line advances the
simulation by the same amount, so the loops behave the same on any machine.
"""
from __future__ import annotations

import math
from typing import Any

import pytest

from esc_tank import EscTank
from esc_tank.mock import MockConfig
from esc_tank.sweep import apply_topology

VDT = 0.002  # simulated seconds per received line


def _open() -> EscTank:
    return EscTank.open(mock=True, mock_config=MockConfig(virtual_dt=VDT), heartbeat=False)


def _bias(t: dict[str, Any]) -> float:
    """control.c: worst-case deadtime bias of the measured lag [deg]."""
    return 180.0 * t["f"] * (t["dt_hs"] + t["dt_ls"]) * 1e-9


def _run(d: EscTank, n: int) -> dict[str, Any]:
    t = d.telemetry()
    for _ in range(n - 1):
        t = d.telemetry()
    return t


def _run_ps_max(d: EscTank, n: int) -> tuple[dict[str, Any], float]:
    """_run, also returning the largest ps_ab seen."""
    ps_max = -math.inf
    t: dict[str, Any] = {}
    for _ in range(n):
        t = d.telemetry()
        ps_max = max(ps_max, d.get("ps_ab"))
    return t, ps_max


def _ps_pi(d: EscTank, ctrl_min: float = 0.0, ctrl_max: float = 0.0) -> None:
    """ps_ab current control, 2 A."""
    d.set(ctrl_meas="i1", ctrl_act="ps_ab", ctrl_sp=2.0, ctrl_kp=2.0, ctrl_ki=400.0, ctrl_min=ctrl_min,
          ctrl_max=ctrl_max, ctrl="pi")


@pytest.mark.parametrize("topo, ref_leg", [("half", 0), ("halflow", 0), ("full", 0), ("full", 1)])
def test_lag_ref_equals_lag_without_phase_shift(topo: str, ref_leg: int) -> None:
    with _open() as d:
        apply_topology(d, topo)
        d.set(freq=18000, ref_leg=ref_leg)
        d.start()
        t = d.wait_settled()
        assert t["lag"] > 30  # above resonance
        assert t["lag_ref"] == pytest.approx(t["lag"], abs=1e-3)


@pytest.mark.parametrize("ref_leg, sign", [(0, -1), (1, 1)])
def test_lag_ref_phase_shifted_full_bridge(ref_leg: int, sign: int) -> None:
    """Leg A's rising edge comes (180-ps)/2 after the bridge voltage's zero crossing, leg B's
    (180-ps)/2 before it: lag_ref = lag -/+ (180-ps)/2, and icomm_r = -i1*sin(lag_ref)."""
    ps = 90.0
    with _open() as d:
        apply_topology(d, "full")
        d.set(freq=18000, ps_ab=ps, ref_leg=ref_leg)
        d.start()
        t = d.wait_settled()
        assert t["lag_ref"] == pytest.approx(t["lag"] + sign * (180 - ps) / 2, abs=0.2)
        assert t["icomm_r"] == pytest.approx(-t["i1"] * math.sin(math.radians(t["lag_ref"])), abs=1e-3)


def test_lag_ref_nan_when_reference_leg_does_not_switch() -> None:
    with _open() as d:
        apply_topology(d, "halflow")
        d.set(freq=18000, ref_leg=1)  # leg B is held low
        d.start()
        t = d.wait_settled()
        assert math.isfinite(t["lag"])
        assert math.isnan(t["icomm_r"]) and math.isnan(t["lag_ref"])


def test_ps_ab_guard_restores_leg_a_zvs() -> None:
    """ps_ab current control on a full bridge: unguarded, 2 A at 18 kHz / 24 V settles near
    ps_ab ~ 29.5 deg where leg A hard-switches; with the guard the ps_ab floor ratchets up
    until leg A's lag_ref (minus the deadtime bias) is back above zvs_lag_min."""
    zmin = 10.0
    with _open() as d:
        apply_topology(d, "full")
        d.set(freq=18000, ps_ab=90, zvs_lag_min=-90)  # -90 = guard off
        d.start()
        d.wait_settled()
        _ps_pi(d)
        t = _run(d, 200)
        ps_hard = d.get("ps_ab")
        assert t["i1"] == pytest.approx(2.0, abs=0.1)
        assert 25 < ps_hard < 35
        assert t["lag"] - _bias(t) > zmin  # the bridge-voltage lag alone would not trigger a guard
        assert t["lag_ref"] < 0 and t["icomm_r"] > 0  # but leg A hard-switches

        d.set(zvs_lag_min=zmin)  # keeps the controller state: the floor starts from lo
        t = _run(d, 300)
        ps = d.get("ps_ab")
        assert t["lag_ref"] - _bias(t) >= zmin - 1.5
        assert t["icomm_r"] < 0
        assert ps == pytest.approx(d.mock.rt.ctrl_floor) and ps > ps_hard + 30  # held at the floor ...
        assert t["i1"] > 2.0 + 1.0  # ... above the current the PI asks for
        assert t["ctrl_u"] == pytest.approx(ps, abs=1e-3)


def test_freq_guard_uses_lag_ref_on_phase_shifted_full_bridge() -> None:
    """Frequency control at a fixed ps_ab = 60: lag stays far above zvs_lag_min, but leg A
    (lag_ref = lag - 60) hard-switches; the frequency floor must act on lag_ref."""
    zmin = 10.0
    with _open() as d:
        apply_topology(d, "full")
        d.set(freq=25000, ps_ab=60, zvs_lag_min=-90)  # -90 = guard off
        d.start()
        d.wait_settled()
        d.set(ctrl_meas="i1", ctrl_act="freq", ctrl_sp=5.0, ctrl_kp=-100.0, ctrl_ki=-10000.0, ctrl_min=15000,
              ctrl_max=40000, ctrl="pi")
        t = _run(d, 250)
        f_hard = t["f"]
        assert t["lag"] - _bias(t) > zmin + 30
        assert t["lag_ref"] - _bias(t) < zmin - 5

        d.set(zvs_lag_min=zmin)
        t = _run(d, 300)
        assert t["lag_ref"] - _bias(t) >= zmin - 1.5
        assert t["f"] > f_hard + 2000
        assert d.get("freq") == pytest.approx(d.mock.rt.ctrl_floor)  # held at the floor
        assert t["i1"] < 5.0 - 1.0


@pytest.mark.parametrize("f", [14500, 13000])
def test_ps_ab_guard_does_not_push_when_lag_is_below_limit(f: float) -> None:
    """Just above resonance (14.5 kHz, lag - bias ~ 8 deg) or below it (13 kHz, capacitive) leg A's
    lag_ref cannot clear zvs_lag_min even at ps_ab = 180 (lag_ref <= lag there). More ps_ab would
    only add current, so the guard leaves the PI alone and the current stays at its setpoint."""
    with _open() as d:
        apply_topology(d, "full")
        d.set(freq=f, ps_ab=30, zvs_lag_min=10)
        d.start()
        d.wait_settled()
        _ps_pi(d)
        t, ps_max = _run_ps_max(d, 400)
        assert t["lag"] - _bias(t) < 10
        assert ps_max <= 30 + 1e-3  # never above the start value
        assert t["i1"] == pytest.approx(2.0, abs=0.1)
        assert d.mock.rt.ctrl_floor == 0.0


def test_ps_ab_guard_needs_spare_lag_to_start() -> None:
    """At 14.6 kHz lag - bias clears zvs_lag_min by less than another bias. Leg A would need
    ps_ab ~ 180, and lag itself drops by up to about the bias once leg A stops hard-switching, so
    an idle guard does not start (no ratchet up and back down)."""
    zmin = 10.0
    with _open() as d:
        apply_topology(d, "full")
        d.set(freq=14600, ps_ab=30, zvs_lag_min=zmin)
        d.start()
        d.wait_settled()
        _ps_pi(d)
        t, ps_max = _run_ps_max(d, 400)
        assert 0 <= t["lag"] - _bias(t) - zmin < _bias(t)
        assert ps_max <= 30 + 1e-3
        assert d.mock.rt.ctrl_floor == 0.0
        assert t["i1"] == pytest.approx(2.0, abs=0.1)


def test_ps_ab_floor_released_when_lag_drops_below_limit() -> None:
    """A floor raised at 16 kHz is released at once when the frequency is lowered below resonance."""
    with _open() as d:
        apply_topology(d, "full")
        d.set(freq=16000, ps_ab=30, zvs_lag_min=10)
        d.start()
        d.wait_settled()
        _ps_pi(d)
        t = _run(d, 300)
        assert d.mock.rt.ctrl_floor > 90 and t["i1"] > 8
        d.set(freq=14000)
        t = _run(d, 200)
        assert t["lag"] - _bias(t) < 10
        assert d.mock.rt.ctrl_floor == 0.0
        assert t["i1"] == pytest.approx(2.0, abs=0.1) and d.get("ps_ab") < 30


@pytest.mark.parametrize("zmin", [-90.0, -89.0])
def test_zvs_lag_min_minus_90_switches_guard_off(zmin: float) -> None:
    """At 13 kHz (capacitive) leg A's lag_ref is below -90 on a phase-shifted bridge, so a guard
    at -89 still pushes ps_ab; -90 (the bottom of the range) switches it off."""
    with _open() as d:
        apply_topology(d, "full")
        d.set(freq=13000, ps_ab=30, zvs_lag_min=zmin)
        d.start()
        d.wait_settled()
        _ps_pi(d)
        t = _run(d, 300)
        if zmin == -90:
            assert t["lag_ref"] - _bias(t) < -90
            assert d.mock.rt.ctrl_floor == 0.0
            assert t["i1"] == pytest.approx(2.0, abs=0.1)
        else:
            assert t["lag_ref"] - _bias(t) >= zmin - 1.5
            assert d.get("ps_ab") == pytest.approx(d.mock.rt.ctrl_floor) and t["i1"] > 2.0 + 1.0


def test_ps_ab_floor_decays_to_lower_limit() -> None:
    """Once lag_ref is comfortably above the limit the floor decays by 0.2 deg per controller
    step, down to ctrl_min and no further."""
    with _open() as d:
        apply_topology(d, "full")
        d.set(freq=18000, ps_ab=90, zvs_lag_min=10)
        d.start()
        d.wait_settled()
        _ps_pi(d, ctrl_min=40)  # 2 A would need ps_ab ~ 29.5
        _run(d, 300)
        d.set(zvs_lag_min=-60)
        rt = d.mock.rt
        floor0, n0 = rt.ctrl_floor, rt.ctrl_n
        assert floor0 > 60 and d.get("ps_ab") == pytest.approx(floor0)
        _run(d, 50)
        assert rt.ctrl_n - n0 > 5
        assert rt.ctrl_floor == pytest.approx(floor0 - 0.2 * (rt.ctrl_n - n0), abs=1e-6)
        assert d.get("ps_ab") == pytest.approx(rt.ctrl_floor)
        _run(d, 800)
        assert rt.ctrl_floor == 40.0 and d.get("ps_ab") == 40.0


def test_ps_ab_floor_capped_at_ctrl_max() -> None:
    with _open() as d:
        apply_topology(d, "full")
        d.set(freq=18000, ps_ab=30, zvs_lag_min=10)
        d.start()
        d.wait_settled()
        _ps_pi(d, ctrl_max=60)  # ZVS of leg A would need ps_ab ~ 75
        t, ps_max = _run_ps_max(d, 300)
        assert ps_max <= 60
        assert d.mock.rt.ctrl_floor == 60.0 and d.get("ps_ab") == 60.0
        assert t["lag_ref"] - _bias(t) < 10


def test_freq_guard_falls_back_to_lag_without_switching_reference_leg() -> None:
    """halflow with ref_leg=1 (leg B held low): lag_ref is nan and the guard judges on lag. A
    phase lock to lag = 0 runs into resonance; the frequency floor stops it at zvs_lag_min."""
    zmin = 10.0
    with _open() as d:
        apply_topology(d, "halflow")
        d.set(freq=18000, ref_leg=1, zvs_lag_min=-90)
        d.start()
        d.wait_settled()
        d.set(ctrl_meas="lag", ctrl_act="freq", ctrl_sp=0.0, ctrl_kp=20.0, ctrl_ki=2000.0, ctrl_min=10000,
              ctrl_max=40000, ctrl="pi")
        t = _run(d, 200)
        f_lock = t["f"]
        assert math.isnan(t["lag_ref"])
        assert t["lag"] == pytest.approx(0.0, abs=1.0)

        d.set(zvs_lag_min=zmin)
        t = _run(d, 300)
        assert math.isnan(t["lag_ref"])
        assert t["lag"] - _bias(t) >= zmin - 1.5
        assert t["f"] > f_lock + 200
        assert d.get("freq") == pytest.approx(d.mock.rt.ctrl_floor)  # held at the floor
