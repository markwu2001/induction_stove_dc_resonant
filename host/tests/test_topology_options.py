"""Half/full bridge options of the scripts and the CLI: --f0 derived defaults, the
simulated tank, the half_b preset, the ps_ab full-bridge check and `esc-tank topology`."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest
from conftest import load_script

from esc_tank import EscTank, cli
from esc_tank.mock import MockConfig, MockDevice
from esc_tank.protocol import EscError, InProcessTransport
from esc_tank.sweep import TELEMETRY_FIELDS, TOPOLOGIES, apply_topology, read_csv


def test_f0_derives_frequency_defaults() -> None:
    bode = load_script("bode_sweep")
    a = bode.parse_args([])
    assert (a.f0, a.f0_given, a.fstart, a.fstop) == (14250.0, False, 29925.0, 8978.0)  # ~ today's 30000/9000
    a = bode.parse_args(["--f0", "28500"])
    assert (a.f0_given, a.fstart, a.fstop) == (True, 59850.0, 17955.0)
    a = bode.parse_args(["--f0", "28500", "--fstart", "40000"])  # an explicit value always wins
    assert (a.fstart, a.fstop) == (40000.0, 17955.0)
    # clamped to the firmware range 3000..150000 Hz
    assert bode.parse_args(["--f0", "100000"]).fstart == 150000.0
    assert bode.parse_args(["--f0", "3000"]).fstop == 3000.0
    with pytest.raises(SystemExit, match="--f0"):
        bode.parse_args(["--f0", "0"])

    scan = load_script("deadtime_scan")
    assert scan.parse_args([]).freq == 17955.0
    assert scan.parse_args(["--f0", "28500"]).freq == 35910.0
    assert scan.parse_args(["--f0", "28500", "--freq", "16000"]).freq == 16000.0

    demo = load_script("closed_loop_demo")
    a = demo.parse_args([])
    assert (a.freq, a.fmin, a.fmax) == (pytest.approx(1.75 * 14250, abs=1), 15960.0, 59850.0)
    a = demo.parse_args(["--mode", "ps", "--f0", "28500"])
    assert (a.freq, a.fmin, a.fmax) == (35910.0, 31920.0, 119700.0)
    a = demo.parse_args(["--mode", "pll", "--f0", "28500", "--freq", "50000", "--fmin", "33000", "--fmax", "60000"])
    assert (a.freq, a.fmin, a.fmax) == (50000.0, 33000.0, 60000.0)
    # the open-loop start stays below the derived ceiling even for a high f0
    a = demo.parse_args(["--f0", "40000"])
    assert a.fmin < a.freq < a.fmax


def test_mock_capacitance_follows_f0() -> None:
    bode = load_script("bode_sweep")
    common = load_script("_common")
    cfg = common.mock_config(bode.parse_args(["--mock"]))
    assert cfg.L == 80e-6 and cfg.f0 == pytest.approx(14250) and math.isclose(cfg.C, 1.56e-6, rel_tol=0.01)
    cfg = common.mock_config(bode.parse_args(["--mock", "--f0", "28500"]))
    assert cfg.f0 == pytest.approx(28500) and math.isclose(cfg.C, 0.39e-6, rel_tol=0.01)  # caps in series
    cfg = common.mock_config(bode.parse_args(["--mock", "--f0", "28500", "--mock-l", "40e-6"]))
    assert cfg.L == 40e-6 and cfg.f0 == pytest.approx(28500)
    cfg = common.mock_config(bode.parse_args(["--mock", "--f0", "28500", "--mock-c", "1.56e-6", "--mock-r", "2"]))
    assert cfg.C == 1.56e-6 and cfg.R == 2.0 and cfg.f0 == pytest.approx(14245.6, rel=1e-3)  # explicit C wins
    with pytest.raises(SystemExit):
        common.mock_config(bode.parse_args(["--mock", "--mock-l", "0"]))


def test_bode_full_bridge_series_caps(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bode = load_script("bode_sweep")
    out = tmp_path / "full.csv"
    rc = bode.main(["--mock", "--mock-speed", "5", "--topology", "full", "--f0", "28500", "--points", "9",
                    "--imax", "40", "--out", str(out), "--no-plot"])
    assert rc == 0
    text = capsys.readouterr().out
    assert "59850->17955 Hz (f0 28500 Hz)" in text and "assuming tank resonance" not in text
    rows = read_csv(out)
    _, fmin = min((r["z"], r["f"]) for r in rows)
    assert fmin == pytest.approx(28500, rel=0.03)
    assert "lag_ref" in rows[0]  # nan unless the firmware reports it


def test_series_cap_hint(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bode = load_script("bode_sweep")
    for topo, hint in (("full", True), ("halflow", True), ("half", False), ("half_b", False)):
        rc = bode.main(["--mock", "--mock-speed", "5", "--topology", topo, "--fstart", "40000", "--fstop", "38000",
                        "--points", "2", "--no-adaptive", "--out", str(tmp_path / f"{topo}.csv"), "--no-plot"])
        assert rc == 0
        out = capsys.readouterr().out
        assert ("assuming tank resonance f0=14250 Hz" in out and "--f0 28500" in out) == hint, (topo, out)


def test_lag_ref_follows_lag() -> None:
    assert TELEMETRY_FIELDS.index("lag_ref") == TELEMETRY_FIELDS.index("lag") + 1


def test_half_b_preset(dev: EscTank) -> None:
    apply_topology(dev, "full")  # left over from a full-bridge session
    stored = apply_topology(dev, "half_b")
    assert set(stored) == set(TOPOLOGIES["half_b"])
    assert dev.get(*TOPOLOGIES["half_b"]) == TOPOLOGIES["half_b"]
    assert dev.leg_config() == ((0, 1, 0), ("off", "pwm", "off"))
    dev.set(freq=18000)
    dev.start()
    t = dev.wait_settled()
    # split-cap half bridge on leg B above resonance: inductive, ZVS at B's rising edge (ref_leg=1)
    assert t["i1"] > 0.5 and t["lag"] > 30 and t["icomm_r"] < 0 < t["icomm_f"]


def test_half_b_topology_choice(tmp_path: Path) -> None:
    scan = load_script("deadtime_scan")
    assert "half_b" in scan.build_parser().format_help()
    out = tmp_path / "hb.csv"
    rc = scan.main(["--mock", "--mock-speed", "5", "--mock-vbus", "12", "--topology", "half_b", "--dt-hs", "300,700",
                    "--symmetric", "--out", str(out), "--no-plot"])
    assert rc == 0
    rows = read_csv(out)
    assert len(rows) == 2 and all(r["meas_ok"] == 1 and math.isfinite(r["lag_act"]) for r in rows)


def test_ps_ab_control_needs_full_bridge(dev: EscTank) -> None:
    for name in ("half", "halflow", "half_b"):
        apply_topology(dev, name)
        with pytest.raises(EscError) as ei:
            dev.ps_ab_control(2.0)
        assert ei.value.code == 8 and ei.value.local and "full bridge" in ei.value.message
        assert dev.get("ctrl") == "off"  # nothing was sent
    apply_topology(dev, "full")
    dev.set(inv_b=0)
    with pytest.raises(EscError, match="inv_b=0"):
        dev.ps_ab_control(2.0)
    dev.set(inv_b=1)
    dev.ps_ab_control(2.0)
    assert dev.get("ctrl", "ctrl_act") == {"ctrl": "pi", "ctrl_act": "ps_ab"}


@pytest.mark.parametrize("topo", ["halflow", "half_b", "custom"])
def test_closed_loop_ps_rejects_non_full(topo: str, tmp_path: Path) -> None:
    demo = load_script("closed_loop_demo")
    out = tmp_path / "ps.csv"
    with pytest.raises(SystemExit, match="needs the A-B full bridge"):
        demo.main(["--mock", "--mode", "ps", "--topology", topo, "--out", str(out), "--no-plot"])
    assert not out.exists()  # refused before touching the device


def test_closed_loop_ps_switches_half_to_full(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    demo = load_script("closed_loop_demo")
    out = tmp_path / "ps.csv"
    rc = demo.main(["--mock", "--mock-speed", "3", "--mode", "ps", "--f0", "28500", "--duration", "0.3",
                    "--t-step", "0.1", "--out", str(out), "--no-plot"])
    assert rc == 0
    text = capsys.readouterr().out
    assert "using --topology full" in text and "open loop at 35910 Hz (f0 28500 Hz)" in text
    assert len(read_csv(out)) > 0


def test_program_protection_ocp_hw_vbus_max(dev: EscTank) -> None:
    bode = load_script("bode_sweep")
    common = load_script("_common")
    before = dev.get("ocp_hw", "vbus_max")
    common.program_protection(dev, bode.parse_args(["--imax", "8"]))
    assert dev.get("ocp_hw", "vbus_max") == before and dev.get("ocp_sw") == 12.0  # None: firmware value kept
    common.program_protection(dev, bode.parse_args(["--ocp-hw", "100", "--vbus-max", "20"]))
    assert dev.get("ocp_hw", "vbus_max") == {"ocp_hw": dev.params["ocp_hw"].max, "vbus_max": 20.0}  # clamped


def test_cli_topology(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    mock = MockDevice(MockConfig(time_scale=5))
    real_open = EscTank.open

    def open_running(*args: Any, **kw: Any) -> EscTank:
        d = real_open(transport=InProcessTransport(mock), wdt_ms=kw["wdt_ms"], timeout=kw["timeout"])
        d.start()  # mode/inv_b are not live: the command must stop first
        return d

    monkeypatch.setattr(EscTank, "open", open_running)
    assert cli.main(["--mock", "topology", "full"]) == 0
    out = capsys.readouterr().out
    assert "state=idle" in out and "inv_b" in out
    assert (mock.p["leg_a"], mock.p["leg_b"], int(mock.p["inv_b"]), mock.p["itank_b"]) == ("pwm", "pwm", 1, -1)
    assert cli.main(["--mock", "topology", "half_b"]) == 0
    assert (mock.p["leg_a"], mock.p["leg_b"], mock.p["ref_leg"]) == ("off", "pwm", 1)
    assert cli.main(["--mock", "topology", "custom"]) == 0
    assert "nothing changed" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["--mock", "topology", "bogus"])
    assert all(cli.build_parser().parse_args(["topology", name]).name == name for name in TOPOLOGIES)
