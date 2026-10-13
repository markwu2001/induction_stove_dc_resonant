"""Dry runs of the measurement scripts and the CLI against the mock."""
from __future__ import annotations

import builtins
import math
from pathlib import Path
from typing import Any

import pytest
from conftest import load_script

from esc_tank import EscTank, cli
from esc_tank.mock import MockConfig, MockDevice
from esc_tank.protocol import InProcessTransport
from esc_tank.sweep import CsvLog, SafetyAbort, SafetyLimits, check_limits, freq_grid, parse_list, read_csv

F0 = MockConfig().f0  # 1/(2 pi sqrt(80e-6 * 1.56e-6)) ~ 14.25 kHz


def test_parse_list_and_grid() -> None:
    assert parse_list("300,500") == [300, 500]
    assert parse_list("100:500:200") == [100, 300, 500]
    assert parse_list("100:300:100,1000") == [100, 200, 300, 1000]
    g = freq_grid(30000, 9000, 5)
    assert g[0] == 30000 and g[-1] == pytest.approx(9000) and all(g[:-1] > g[1:])


def test_check_limits() -> None:
    check_limits({"state": "run", "ipk": 1.0, "i1": 1.0}, SafetyLimits(imax=2))
    with pytest.raises(SafetyAbort):
        check_limits({"state": "run", "ipk": 3.0}, SafetyLimits(imax=2))
    with pytest.raises(SafetyAbort):
        check_limits({"state": "fault", "faults": 4}, SafetyLimits())
    with pytest.raises(SafetyAbort):
        check_limits({"state": "run", "t_ntc": 90.0}, SafetyLimits(tmax=70))


def test_check_limits_nan_current() -> None:
    nan = math.nan
    # invalid fit but some samples: ipk still checked
    check_limits({"state": "run", "i1": nan, "ipk": 1.0, "fit_n": 4}, SafetyLimits(imax=2))
    with pytest.raises(SafetyAbort):
        check_limits({"state": "run", "i1": nan, "ipk": 3.0, "fit_n": 4}, SafetyLimits(imax=2))
    # no observations at all while running: the current is unobservable
    with pytest.raises(SafetyAbort, match="not observable"):
        check_limits({"state": "run", "i1": nan, "ipk": 0.0, "fit_n": 0}, SafetyLimits(imax=2))
    with pytest.raises(SafetyAbort, match="not observable"):
        check_limits({"state": "run", "i1": nan, "ipk": nan}, SafetyLimits(imax=2))
    check_limits({"state": "idle", "i1": nan, "ipk": nan}, SafetyLimits(imax=2))  # idle: nan is normal


def test_csvlog_grows_columns(tmp_path: Path) -> None:
    p = tmp_path / "x.csv"
    with CsvLog(p) as log:
        log.write({"a": 1.5, "b": "run"})
        log.write({"a": float("nan"), "b": "idle", "c": 3})  # new column: header widened
        log.write({"a": 2.0, "c": 4})
    rows = read_csv(p)
    assert rows[0]["a"] == 1.5 and math.isnan(rows[0]["c"]) and rows[1]["c"] == 3 and rows[2]["c"] == 4
    assert math.isnan(rows[1]["a"]) and rows[2]["b"] != rows[2]["b"]  # nan for missing


def test_bode_sweep_dry_run_finds_resonance(tmp_path: Path) -> None:
    bode = load_script("bode_sweep")
    out = tmp_path / "bode.csv"
    rc = bode.main(["--mock", "--mock-speed", "5", "--points", "41", "--fstart", "25000", "--fstop", "9000",
                    "--out", str(out), "--no-plot", "--imax", "40"])
    assert rc == 0
    rows = read_csv(out)
    assert len(rows) > 41  # adaptive: refined around resonance
    fs = [r["f"] for r in rows]
    assert fs == sorted(fs, reverse=True)  # high -> low
    zmin, fmin = min((r["z"], r["f"]) for r in rows)
    assert fmin == pytest.approx(F0, rel=0.01)
    assert zmin == pytest.approx(1.5, rel=0.1)  # = R of the mock tank
    near = [r for r in rows if abs(r["lag"]) < 45]
    assert len(near) >= 5  # several points inside the -3 dB band
    for k in ("i1", "lag", "irms", "ipk", "v1", "z", "power", "icomm_r", "icomm_f", "vbus", "t_ntc",
              "meas_ok", "sp_ok", "z_act", "lag_act"):
        assert k in rows[0]
    assert all(r["meas_ok"] == 1 and r["sp_ok"] == 1 for r in rows)
    # 24 V > the BEMF clamp: no measured-node metrics
    assert all(math.isnan(r["z_act"]) for r in rows)


def test_bode_sweep_fixed_grid(tmp_path: Path) -> None:
    bode = load_script("bode_sweep")
    out = tmp_path / "bode_fixed.csv"
    rc = bode.main(["--mock", "--mock-speed", "5", "--points", "11", "--fstart", "25000", "--fstop", "16000",
                    "--no-adaptive", "--out", str(out), "--no-plot"])
    assert rc == 0
    assert len(read_csv(out)) == 11


def test_bode_sweep_deadtimes_scope_and_plots(tmp_path: Path) -> None:
    bode = load_script("bode_sweep")
    out = tmp_path / "bode_dt.csv"
    rc = bode.main(["--mock", "--mock-speed", "5", "--points", "9", "--fstart", "20000", "--fstop", "11000",
                    "--dt", "300,2000", "--scope", "mock", "--mock-vbus", "12", "--out", str(out)])
    assert rc == 0
    rows = read_csv(out)
    assert {r["dt_hs_set"] for r in rows} == {300.0, 2000.0}
    for k in ("scope_ch1_vpp", "scope_z", "scope_lag", "scope_z_vpp", "scope_wf_v_amp"):
        assert k in rows[0]
    for r in rows:
        # fundamentals-based scope |Z| agrees with the measured-node impedance; the Vpp ratio
        # of the square switch node is biased (pi/4 for a half bridge)
        assert r["scope_z"] == pytest.approx(r["z_act"], rel=0.08)
        assert r["scope_z_vpp"] / r["scope_z"] == pytest.approx(math.pi / 4, rel=0.15)
        assert r["scope_lag"] == pytest.approx(r["lag_act"], abs=4)
    assert out.with_suffix(".bode.png").exists() and out.with_suffix(".icomm.png").exists()


def test_bode_sweep_stops_row_before_imax(tmp_path: Path) -> None:
    """Adaptive stepping slows down as i1 approaches imax and ends the row before it."""
    bode = load_script("bode_sweep")
    out = tmp_path / "pred.csv"
    rc = bode.main(["--mock", "--mock-speed", "5", "--points", "30", "--fstart", "30000", "--fstop", "9000",
                    "--imax", "4", "--dt", "400,800", "--out", str(out), "--no-plot"])
    assert rc == 0
    rows = read_csv(out)
    assert {r["row"] for r in rows} == {0.0, 1.0}  # both deadtime rows ran
    assert all(r["f"] > F0 for r in rows)
    assert max(r["ipk"] for r in rows) < 4.0
    assert max(r["i1"] for r in rows) > 0.6 * 4.0  # got reasonably close


def test_bode_sweep_aborts_on_imax_and_keeps_partial_data(tmp_path: Path) -> None:
    bode = load_script("bode_sweep")
    out = tmp_path / "abort.csv"
    rc = bode.main(["--mock", "--mock-speed", "5", "--points", "30", "--fstart", "30000", "--fstop", "9000",
                    "--imax", "4", "--no-adaptive", "--out", str(out), "--no-plot"])
    assert rc == 1
    rows = read_csv(out)
    assert 0 < len(rows) < 30
    assert all(r["f"] > F0 for r in rows)  # stopped on the way down, before resonance


def test_bode_rejects_deadtime_below_floor(tmp_path: Path) -> None:
    bode = load_script("bode_sweep")
    with pytest.raises(SystemExit, match="below the floor"):
        bode.main(["--mock", "--dt", "0,500", "--out", str(tmp_path / "x.csv"), "--no-plot"])


def _patch_open_device(monkeypatch: pytest.MonkeyPatch, mod: Any, mock: MockDevice) -> dict:
    """Make a script use a pre-configured MockDevice (e.g. with state left over from an
    earlier session)."""
    holder: dict[str, Any] = {}

    def open_device(a: Any) -> EscTank:
        d = EscTank.open(transport=InProcessTransport(mock), wdt_ms=a.wdt_ms)
        holder["dev"] = d
        return d

    monkeypatch.setattr(mod, "open_device", open_device)
    return holder


def test_scripts_reset_leftover_firmware_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ctrl=pi, a soft start below resonance, slew limits and a zoomed sampler window left by
    an earlier session must not leak into a sweep."""
    mock = MockDevice(MockConfig(time_scale=5))
    for k, v in dict(ctrl="pi", ctrl_act="freq", fstart=9000.0, freq_slew=5.0, ph_slew=1.0, samp_start=-20.0,
                     samp_span=40.0, dt_min=100.0, dt_hs=150.0, dt_ls=150.0).items():
        mock.p[k] = v
    bode = load_script("bode_sweep")
    _patch_open_device(monkeypatch, bode, mock)
    out = tmp_path / "left.csv"
    rc = bode.main(["--points", "5", "--fstart", "25000", "--fstop", "20000", "--no-adaptive",
                    "--out", str(out), "--no-plot"])
    assert rc == 0
    rows = read_csv(out)
    assert len(rows) == 5 and all(r["sp_ok"] == 1 for r in rows)
    assert all(r["f"] == pytest.approx(r["freq_set"], rel=1e-3) for r in rows)
    p = mock.p
    assert (p["ctrl"], p["fstart"], p["freq_slew"], p["ph_slew"], p["samp_start"], p["samp_span"], p["dt_min"]) == (
        "off", 0.0, 0.0, 0.0, 0.0, 360.0, 250.0)


def test_bode_ctrl_c_stops_bridge_and_keeps_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mock = MockDevice(MockConfig(time_scale=5))
    bode = load_script("bode_sweep")
    _patch_open_device(monkeypatch, bode, mock)
    real = bode.measure_point
    calls = {"n": 0}

    def measure_point(*args: Any, **kw: Any) -> dict:
        calls["n"] += 1
        if calls["n"] == 3:
            assert mock.rt.state == "run"
            raise KeyboardInterrupt
        return real(*args, **kw)

    monkeypatch.setattr(bode, "measure_point", measure_point)
    out = tmp_path / "ctrlc.csv"
    rc = bode.main(["--points", "9", "--fstart", "25000", "--fstop", "16000", "--out", str(out), "--no-plot"])
    assert rc == 130
    assert len(read_csv(out)) == 2
    assert mock.rt.state == "idle"


def test_deadtime_scan_ctrl_c(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mock = MockDevice(MockConfig(time_scale=5))
    scan = load_script("deadtime_scan")
    _patch_open_device(monkeypatch, scan, mock)
    real = scan.measure_point
    calls = {"n": 0}

    def measure_point(*args: Any, **kw: Any) -> dict:
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
        return real(*args, **kw)

    monkeypatch.setattr(scan, "measure_point", measure_point)
    out = tmp_path / "dctrlc.csv"
    rc = scan.main(["--freq", "18000", "--dt-hs", "300,500,700", "--symmetric", "--out", str(out), "--no-plot"])
    assert rc == 130 and len(read_csv(out)) == 1 and mock.rt.state == "idle"


def test_closed_loop_demo_ctrl_c(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mock = MockDevice(MockConfig(time_scale=3))
    demo = load_script("closed_loop_demo")
    _patch_open_device(monkeypatch, demo, mock)
    real = demo.check_limits
    calls = {"n": 0}

    def check_limits(*args: Any, **kw: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 5:
            raise KeyboardInterrupt
        real(*args, **kw)

    monkeypatch.setattr(demo, "check_limits", check_limits)
    rc = demo.main(["--duration", "2", "--out", str(tmp_path / "c.csv"), "--no-plot"])
    assert rc == 130 and mock.rt.state == "idle" and mock.p["ctrl"] == "off"


def test_deadtime_scan_dry_run(tmp_path: Path) -> None:
    scan = load_script("deadtime_scan")
    out = tmp_path / "dts.csv"
    rc = scan.main(["--mock", "--mock-speed", "5", "--mock-vbus", "12", "--freq", "16000", "--dt-hs", "300:700:200",
                    "--dt-ls", "300,900", "--out", str(out)])
    assert rc == 0
    rows = read_csv(out)
    assert len(rows) == 6
    waves = list((tmp_path / "dts_waves").glob("wave_*.csv"))
    assert len(waves) == 6
    assert "dpos=0," in waves[0].read_text().splitlines()[0]
    assert all(math.isfinite(r["lag_act"]) and math.isfinite(r["z_act"]) for r in rows)
    assert out.with_suffix(".png").exists()


def test_closed_loop_demo_dry_run(tmp_path: Path) -> None:
    demo = load_script("closed_loop_demo")
    out = tmp_path / "cl.csv"
    rc = demo.main(["--mock", "--mock-speed", "3", "--duration", "1.2", "--t-step", "0.6", "--out", str(out)])
    assert rc == 0
    rows = read_csv(out)
    assert len(rows) > 20
    assert rows[-1]["ctrl_sp"] == 5.0
    assert out.with_suffix(".png").exists()


@pytest.mark.parametrize(
    "argv",
    [
        ["info"], ["list", "freq"], ["get", "freq", "dt_hs"], ["set", "freq=30000", "dt_hs=300", "leg_b=off"],
        ["t"], ["t", "--watch", "0.01", "-n", "3"], ["stop"], ["clear"], ["faults"], ["stats"], ["cal"],
        ["ping", "-n", "3"], ["start", "--duration", "0.2", "--watch", "0.05"],
    ],
)
def test_cli_commands(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--mock", *argv]) == 0
    assert capsys.readouterr().out


def test_cli_wave_run_csv_png(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    csv = tmp_path / "w.csv"
    png = tmp_path / "w.png"
    assert cli.main(["--mock", "wave", "--run", "--set", "freq=16000", "--csv", str(csv), "--png", str(png)]) == 0
    assert csv.exists() and png.exists()
    out = capsys.readouterr().out
    assert "host fit" in out and "dpos=0," in out


def test_cli_error_exit_code(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--mock", "set", "freq=1"]) == 2
    assert "out of range" in capsys.readouterr().err


def test_cli_busy_port_is_a_clean_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--port", "COM_DOES_NOT_EXIST_99", "info"]) == 3
    err = capsys.readouterr().err
    assert "cannot open" in err and "Traceback" not in err


def test_cli_shell(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    lines = iter(["ping", "set freq 1", "set dt_hs 100", "get freq", ":t", ":p freq", ":k 5", "start", ":q"])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(lines))
    assert cli.main(["--mock", "shell"]) == 0
    out = capsys.readouterr().out
    assert "OK pong" in out and "ERR 4" in out and "freq=40000" in out and "state=run" in out
    assert "dt_min" in out  # deadtime floor checked for raw set lines too
