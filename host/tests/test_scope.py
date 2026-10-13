"""Scope helpers: single-bin DFT, SCPI parsing, command templates, factory."""
from __future__ import annotations

import math

import numpy as np
import pytest

from esc_tank.scope import (
    VENDOR_TEMPLATES,
    MockScope,
    NullScope,
    Scope,
    ScpiScope,
    make_scope,
    parse_ieee_block_ascii,
    parse_scpi_number,
    tone_phasor,
    transfer,
)


def test_tone_phasor_amplitude_and_phase() -> None:
    f = 14250.0
    t = np.arange(5000) / 2e6  # 2.5 ms at 2 MS/s, not an integer number of periods
    rng = np.random.default_rng(0)
    y = 0.7 + 3.0 * np.cos(2 * np.pi * f * t + math.radians(30)) + 0.3 * np.cos(2 * np.pi * 3 * f * t)
    y += rng.normal(0, 0.05, t.size)
    a = tone_phasor(t, y, f)
    assert abs(a) == pytest.approx(3.0, rel=0.01)
    assert math.degrees(np.angle(a)) == pytest.approx(30, abs=1)


def test_transfer() -> None:
    f = 20e3
    t = np.arange(4000) / 1e6
    x = np.sin(2 * np.pi * f * t)
    y = 2 * np.sin(2 * np.pi * f * t - math.radians(45))
    mag, ph = transfer(t, x, y, f)
    assert mag == pytest.approx(2, rel=1e-3) and ph == pytest.approx(-45, abs=0.2)


@pytest.mark.parametrize(
    "resp, val",
    [("1.23E+00", 1.23), ("C1:PAVA PKPK,1.23E+00V", 1.23), ("-45.5", -45.5), ("C1-C2:MEAD PHA,12.5degree", 12.5)],
)
def test_parse_scpi_number(resp: str, val: float) -> None:
    assert parse_scpi_number(resp) == pytest.approx(val)


@pytest.mark.parametrize("resp", ["9.9E37", "****", ""])
def test_parse_scpi_number_invalid(resp: str) -> None:
    assert math.isnan(parse_scpi_number(resp))


def test_parse_ieee_block() -> None:
    assert parse_ieee_block_ascii("#800000007" + "1.0,2.0").tolist() == [1.0, 2.0]
    assert parse_ieee_block_ascii("1e-3, 2e-3,3e-3\n").tolist() == [1e-3, 2e-3, 3e-3]


class FakeInstrument:
    def __init__(self) -> None:
        self.writes: list[str] = []
        self.queries: list[str] = []

    def write(self, s: str) -> None:
        self.writes.append(s)

    def query(self, s: str) -> str:
        self.queries.append(s)
        if s == "*IDN?":
            return "FAKE,SCOPE,0,1"
        if "WAVeform:DATA?" in s:
            t = np.arange(1000) * 1e-7
            return ",".join(f"{v:.6g}" for v in np.cos(2 * np.pi * 20e3 * t))
        if "XINC" in s:
            return "1e-7"
        if "XOR" in s:
            return "0"
        return "1.5E+00"

    def close(self) -> None:
        pass


@pytest.mark.parametrize("name", sorted(VENDOR_TEMPLATES))
def test_templates_format_and_measure(name: str) -> None:
    inst = FakeInstrument()
    s = ScpiScope(commands=name, instrument=inst, settle_s=0, scale={"ch2_vpp": 10.0})
    assert isinstance(s, Scope)
    s.setup(20000.0)
    assert any("{" not in w for w in inst.writes)
    assert all("{" not in w for w in inst.writes)
    out = s.measure()
    assert set(out) >= {"ch1_vpp", "ch2_vpp", "freq", "phase_12"}
    assert out["ch1_vpp"] == 1.5 and out["ch2_vpp"] == 15.0
    n = len(inst.writes)
    s.setup(20500.0)  # <20 % timebase change -> no re-setup
    assert len(inst.writes) == n


def test_waveform_mode() -> None:
    inst = FakeInstrument()
    s = ScpiScope(commands="keysight", instrument=inst, settle_s=0, waveform_channels={"v": 1, "i": 2})
    s.setup(20e3)
    out = s.measure()
    assert out["wf_v_amp"] == pytest.approx(1.0, rel=0.01)
    assert out["wf_i_deg"] == pytest.approx(0.0, abs=0.5)
    assert any("CHANnel2" in w for w in inst.writes)


def test_factory_and_null() -> None:
    assert isinstance(make_scope("none"), NullScope)
    assert make_scope("none").measure() == {}
    with pytest.raises(ValueError):
        make_scope("nonexistent", "X")
    with pytest.raises(ValueError):
        make_scope("rigol", "")  # resource required
    m = make_scope("mock", mock_truth=lambda: {"v1_drive_actual": 15.0, "i1": 3.0, "f": 2e4, "lag": 30.0})
    assert isinstance(m, MockScope)
    out = m.measure()
    assert out["ch1_vpp"] / out["ch2_vpp"] == pytest.approx(5.0, rel=0.02)


def test_scope_impedance_from_fundamentals() -> None:
    from esc_tank.scope import scope_impedance

    z = scope_impedance({"wf_v_amp": 15.0, "wf_i_amp": 1.5, "wf_i_deg": -30.0, "ch1_vpp": 24.0, "ch2_vpp": 3.0}, 2.0)
    assert z["z"] == pytest.approx(5.0) and z["lag"] == pytest.approx(30.0) and z["z_vpp"] == pytest.approx(4.0)
    z = scope_impedance({"ch1_vpp": 24.0, "ch2_vpp": float("nan")})
    assert all(math.isnan(v) for v in z.values())


def test_mock_scope_square_wave_is_biased_but_fundamentals_are_not() -> None:
    from esc_tank.mock import MockConfig, MockDevice

    m = MockDevice(MockConfig())
    m.p["freq"] = 16000.0
    m.rt.f_cont = 16000.0
    s = MockScope(m.truth, waveforms=m.scope_waveforms, noise=0.0)
    out = s.measure()
    tr = m.truth()
    z_true = tr["v1_drive_actual"] / tr["i1"]
    assert out["wf_v_amp"] / out["wf_i_amp"] == pytest.approx(z_true, rel=0.01)
    assert -out["wf_i_deg"] == pytest.approx(tr["z_tank_deg"], abs=1.0)
    assert out["ch1_vpp"] == pytest.approx(24.0, rel=1e-3)  # square switch node
    # Vpp ratio: VBUS/(2*I1) vs 2*VBUS/(pi*I1) -> about pi/4 of |Z|
    assert (out["ch1_vpp"] / out["ch2_vpp"]) / z_true == pytest.approx(math.pi / 4, rel=0.1)


def test_vertical_autorange() -> None:
    from esc_tank.scope import nice_vdiv

    assert nice_vdiv(0.31) == pytest.approx(0.5) and nice_vdiv(2.0) == pytest.approx(2.0) and nice_vdiv(7) == 10
    inst = FakeInstrument()
    s = ScpiScope(commands="rigol", instrument=inst, settle_s=0)
    s.setup(20000.0, levels={"v": 24.0, "i": 3.0})
    assert ":CHANnel1:SCALe 10" in inst.writes and ":CHANnel2:SCALe 1" in inst.writes
    n = len(inst.writes)
    s.setup(20000.0, levels={"v": 24.5, "i": 3.1})  # small change: no re-scale
    assert len(inst.writes) == n
    s.setup(20000.0, levels={"v": 24.0, "i": 12.0})
    assert inst.writes[-1] == ":CHANnel2:SCALe 5"


def test_template_without_waveform_commands_falls_back(caplog: pytest.LogCaptureFixture) -> None:
    inst = FakeInstrument()
    s = ScpiScope(commands="siglent", instrument=inst, settle_s=0, waveform_channels={"v": 1, "i": 2})
    assert s.waveform_channels == {} and "no waveform commands" in caplog.text
    s.setup(20000.0)
    out = s.measure()
    assert "wf_v_amp" not in out and out["ch1_vpp"] == 1.5


def test_call_setup_with_legacy_scope() -> None:
    from esc_tank.scope import call_setup

    class Legacy:
        def __init__(self) -> None:
            self.f = 0.0

        def setup(self, freq_hint):
            self.f = freq_hint

    sc = Legacy()
    call_setup(sc, 1234.0, {"v": 1.0})
    assert sc.f == 1234.0
