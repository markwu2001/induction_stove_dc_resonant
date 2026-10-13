"""EscTank against the MockDevice: params, set/get, live rules, telemetry, wave, safety."""
from __future__ import annotations

import math
import time
from types import SimpleNamespace

import numpy as np
import pytest

from esc_tank import EscError, EscFaultError, EscMeasurementError, EscResetError, EscTank, Wave
from esc_tank.device import find_port, fit_fundamental, parse_telemetry_value
from esc_tank.mock import PARAM_TABLE, MockConfig
from esc_tank.protocol import EscConnectionError, Response

# ----------------------------------------------------------------------------- params


def test_list_parsing(dev: EscTank) -> None:
    assert set(dev.params) == {p.name for p in PARAM_TABLE}
    f = dev.params["freq"]
    assert (f.type, f.access, f.live, f.min, f.max, f.unit) == ("f", "rw", True, 3000.0, 150000.0, "Hz")
    assert f.desc
    m = dev.params["mode"]
    assert m.type == "e" and m.enum == ("phase", "duty") and not m.live and m.min is None
    assert dev.params["ia0"].access == "ro"
    assert dev.params["inv_b"].type == "b" and dev.params["inv_b"].live is False
    assert dev.params["samp_n"].unit == ""  # '-' maps to empty


def test_get_set_typed(dev: EscTank) -> None:
    stored = dev.set(freq=25e3, dt_hs=300)
    assert stored == {"freq": 25000.0, "dt_hs": 300.0}
    assert isinstance(dev.get("freq"), float)
    assert dev.get("wdt_ms") == 1000 and isinstance(dev.get("wdt_ms"), int)
    assert dev.get("inv_b") is False
    assert dev.get("leg_a") == "pwm"
    assert dev.get("freq", "dt_hs") == {"freq": 25000.0, "dt_hs": 300.0}
    dev.p.dt_ls = 250
    assert dev.p.dt_ls == 250.0
    dev.set(leg_b=2)  # enum by index
    assert dev.p.leg_b == "low"
    dev.set({"inv_b": True})
    assert dev.p.inv_b is True
    assert "freq" in dir(dev.p)
    with pytest.raises(AttributeError):
        _ = dev.p.no_such_param
    everything = dev.get()
    assert len(everything) == len(PARAM_TABLE)


@pytest.mark.parametrize(
    "kw, code",
    [
        ({"freq": 1.0}, 4),
        ({"freq": 1e9}, 4),
        ({"ia0": 1.6}, 5),
        ({"no_such": 1}, 3),
        ({"inv_a": "maybe"}, 2),
        ({"wdt_ms": 1.5}, 2),
        ({"mode": "triangle"}, 4),
        ({"freq": float("nan")}, 2),
        ({"freq": "abc"}, 2),
    ],
)
def test_client_side_validation(dev: EscTank, kw: dict, code: int) -> None:
    tx = dev.proto.stats["tx"]
    with pytest.raises(EscError) as ei:
        dev.set(**kw)
    assert ei.value.code == code and ei.value.local
    assert dev.proto.stats["tx"] == tx  # nothing sent


def test_all_or_nothing_on_device(dev: EscTank) -> None:
    dev.set(freq=30000)
    with pytest.raises(EscError) as ei:
        dev.set_many({"freq": 20000, "dt_hs": 99999}, validate=False)
    assert ei.value.code == 4 and not ei.value.local
    assert dev.get("freq") == 30000.0
    with pytest.raises(EscError) as ei:
        dev.set_many({"freq": 20000, "bogus": 1}, validate=False)
    assert ei.value.code == 3
    assert dev.get("freq") == 30000.0


def test_live_and_nonlive(dev: EscTank) -> None:
    dev.set(freq=30000)
    dev.start()
    dev.set(freq=31000, dt_hs=300, ph_a=10)  # live params are fine
    with pytest.raises(EscError) as ei:
        dev.set(mode="duty")
    assert ei.value.code == 6 and not ei.value.local
    with pytest.raises(EscError) as ei:
        dev.set(inv_b=1)
    assert ei.value.code == 6
    with pytest.raises(EscError) as ei:
        dev.set(leg_b="low")  # only off<->pwm is live
    assert ei.value.code == 6
    dev.set(leg_b="pwm")
    dev.set(leg_b="off")
    # nothing of the failed set was applied
    assert dev.get("mode") == "phase"
    dev.stop()
    dev.set(mode="duty", inv_b=1, leg_b="low")


def test_telemetry_typing(dev: EscTank) -> None:
    t = dev.telemetry()
    assert t["state"] == "idle"
    assert isinstance(t["faults"], int) and t["faults"] == 0
    assert isinstance(t["sweep"], int) and isinstance(t["ms"], int)
    assert isinstance(t["f"], float) and isinstance(t["vbus"], float)
    assert math.isfinite(t["ia"]) and math.isnan(t["i1"])  # idle: instantaneous reading (offset)
    dev.set(freq=18000)
    dev.start()
    t = dev.wait_settled()
    assert t["state"] == "run"
    assert isinstance(t["fit_n"], int) and t["fit_n"] > 10
    assert math.isfinite(t["i1"]) and t["i1"] > 0
    assert t["lag"] > 0  # above resonance -> inductive
    assert t["icomm_r"] < 0 < t["icomm_f"]  # ZVS on both edges
    assert abs(t["z"] - t["v1"] / t["i1"]) < 1e-3 * t["z"]


def test_unknown_and_odd_telemetry_values() -> None:
    assert parse_telemetry_value("faults", "0x1f") == 31
    assert parse_telemetry_value("f", "40000") == 40000.0 and isinstance(parse_telemetry_value("f", "40000"), float)
    assert parse_telemetry_value("sweep", "12") == 12
    assert math.isnan(parse_telemetry_value("i1", "nan"))
    assert math.isnan(parse_telemetry_value("i1", "-nan"))
    assert parse_telemetry_value("new_key", "1.5") == 1.5
    assert parse_telemetry_value("new_key", "hello") == "hello"
    assert parse_telemetry_value("state", "run") == "run"


def test_wave_parsing(dev: EscTank) -> None:
    dev.set(freq=16000, samp_n=96)
    dev.start()
    tel = dev.wait_settled()
    w = dev.wave()
    assert w.n == 96 and w.header["n"] == 96 and isinstance(w.sweep, int)
    assert w.cols == ["pos_deg", "ia", "ib", "ic", "va", "vb", "vc", "vbus"]
    assert np.all(np.diff(w.pos_deg) > 0)
    assert np.isnan(w.ia).any() and np.isfinite(w.ia).any()
    assert np.isnan(w.ib).all()  # leg B off -> never valid
    fit = w.fit(w.tank_current((1, 0, 0)))
    assert fit.amp == pytest.approx(tel["i1"], rel=0.05)
    raw = dev.wave(raw=True)
    assert raw.raw and "valid" in raw.cols and raw["valid"].dtype.kind == "i"
    assert raw.valid_mask("a").sum() == np.isfinite(w.ia).sum()
    assert w.valid_mask("a").sum() == np.isfinite(w.ia).sum()
    assert np.all((raw.ia >= 0) & (raw.ia <= 4095))


def test_wave_parse_from_text() -> None:
    resp = Response(
        command="wave",
        data=[
            "W n=3 period_counts=11930 freq=14249.8 sweep=7 transient=1 cols=pos_deg,ia,ib,ic,va,vb,vc,vbus,extra",
            "0,nan,nan,nan,0.1,0,0,24,1",
            "120,1.5,nan,nan,17,0,0,24,2",
            "240,-0.5,-nan,nan,0,0,0,24.1,3",
        ],
    )
    w = Wave.parse(resp)
    assert w.n == 3 and w.sweep == 7 and w.transient and w.freq == pytest.approx(14249.8)
    assert np.isnan(w.ia[0]) and w.ia[1] == 1.5 and np.isnan(w.ib).all()
    assert w["extra"].tolist() == [1, 2, 3]  # unknown columns are kept
    assert w.dpos["va"] == 0.0 and w.epoch_ok is None  # old firmware: no dpos / epoch_ok


def test_wave_dpos_and_epoch_ok_from_text() -> None:
    resp = Response(
        command="wave",
        data=[
            "W n=2 period_counts=9444 freq=18000.4 sweep=9 transient=0 epoch_ok=0 "
            "cols=pos_deg,ia,ib,ic,va,vb,vc,vbus dpos=0,0,0,3.8119,9.4535,15.095,9.4535,3.8119",
            "10.0000,1,nan,nan,0,0,0,24",
            "190.0000,nan,nan,nan,24,0,0,24",
        ],
    )
    w = Wave.parse(resp)
    assert w.header["dpos"][4] == pytest.approx(9.4535)
    assert w.dpos == pytest.approx({"pos_deg": 0, "ia": 0, "ib": 0, "ic": 3.8119, "va": 9.4535, "vb": 15.095,
                                    "vc": 9.4535, "vbus": 3.8119})
    assert w.pos("va").tolist() == pytest.approx([19.4535, 199.4535])
    assert w.pos("ia").tolist() == [10.0, 190.0]
    assert w.epoch_ok is False and w.transient  # transient=0 but taken before the last set


def test_wave_true_instants_place_the_switch_node_edge(mock_cfg: MockConfig, tmp_path) -> None:
    """With dpos the fitted switch-node phase sits at the commanded edge (+ deadtime delay);
    ignoring dpos shifts it by the ADC rank offset (~9.5 deg at 18 kHz)."""
    with EscTank.open(mock=True, mock_config=mock_cfg) as d:
        d.set(freq=18000, samp_n=128)
        d.start()
        d.wait_settled()
        w = d.wave()
        assert w.epoch_ok is True and not w.transient
        d_va = w.dpos["va"]
        assert d_va == pytest.approx(248 * 360 * w.freq / 170e6, rel=1e-3)
        true_ph = w.fit("va").phase_deg  # square 0..180 deg -> phase ~0 minus a small delay
        naive_ph = fit_fundamental(w.pos_deg, w.va).phase_deg
        assert abs(true_ph) < 4.0
        assert naive_ph - true_ph == pytest.approx(d_va, abs=1.0)
        # host repeat of the firmware fit uses the same observations
        tel = d.telemetry()
        fit = w.fit_tank((1, 0, 0))
        assert fit.n == tel["fit_n"] and fit.amp == pytest.approx(tel["i1"], rel=0.05)
        w.to_csv(tmp_path / "w.csv")
        head = (tmp_path / "w.csv").read_text().splitlines()[0]
        assert "dpos=0," in head and "epoch_ok=1" in head


def test_wait_settled_counts_new_clean_sweeps(dev: EscTank) -> None:
    dev.set(freq=20000)
    dev.start()
    dev.wait_settled()
    dev.set(freq=22000)
    base = dev._sweep_baseline
    t = dev.wait_settled(n_sweeps=2)
    assert t["sweep_ok"] == 1 and t["sweep"] >= base + 3
    assert t["f"] == pytest.approx(22000, rel=1e-3)
    # slewing: sweeps during the ramp are not clean, so we only return once it is done
    dev.set(freq_slew=20.0)  # Hz/ms -> 2 kHz takes 100 ms (simulated)
    dev.set(freq=24000)
    t = dev.wait_settled(timeout=5)
    assert t["f"] == pytest.approx(24000, rel=1e-3)


def test_wait_settled_requires_running(dev: EscTank) -> None:
    with pytest.raises(EscError) as ei:
        dev.wait_settled(timeout=0.5)
    assert ei.value.code == 6


def test_context_manager_stops_on_exception(mock_cfg: MockConfig) -> None:
    holder = {}
    with pytest.raises(RuntimeError, match="boom"), EscTank.open(mock=True, mock_config=mock_cfg) as d:
        holder["mock"] = d.mock
        d.set(freq=30000)
        d.start()
        assert d.mock.rt.state == "run"
        raise RuntimeError("boom")
    assert holder["mock"].rt.state == "idle"
    assert d.closed


def test_close_stops(mock_cfg: MockConfig) -> None:
    d = EscTank.open(mock=True, mock_config=mock_cfg)
    d.start()
    m = d.mock
    d.close()
    assert m.rt.state == "idle"


def test_heartbeat_sets_wdt_and_keeps_running() -> None:
    with EscTank.open(mock=True, wdt_ms=150) as d:
        assert d.get("wdt_ms") == 150
        d.set(freq=30000)
        d.start()
        time.sleep(0.6)  # 4x the watchdog without user traffic, but well within the lease
        assert d.mock.rt.state == "run"
        assert d._heartbeat is not None and d._heartbeat.pings > 0


def test_heartbeat_lease_expires_and_watchdog_stops_bridge() -> None:
    """A script that stops calling the API (hung, waiting on input()) must not keep the
    bridge running: the heartbeat only feeds the watchdog during the lease."""
    with EscTank.open(mock=True, wdt_ms=150, lease_s=0.4) as d:
        d.set(freq=30000)
        d.start()
        time.sleep(0.25)
        assert d.mock.rt.state == "run"  # lease still fresh
        time.sleep(1.0)  # no API call: lease (0.4 s) + wdt (0.15 s) elapse
        assert d.mock.rt.state == "idle" and d.mock.faults["comm"].latched
        assert d._heartbeat is not None and d._heartbeat.paused
        assert d.telemetry()["state"] == "fault"


def test_keepalive_extends_lease() -> None:
    with EscTank.open(mock=True, wdt_ms=150, lease_s=0.3) as d:
        d.set(freq=30000)
        d.start()
        d.keepalive(1.5)
        time.sleep(1.0)
        assert d.mock.rt.state == "run"
        assert d.lease.remaining() > 0


def test_heartbeat_stops_when_main_thread_ends(tmp_path) -> None:
    """Interpreter shutdown waits for non-daemon threads; the heartbeat must not keep the
    watchdog fed meanwhile (lease disabled here to isolate that check)."""
    import subprocess
    import sys
    from pathlib import Path

    script = tmp_path / "main_ends.py"
    script.write_text(
        "import sys, threading, time\n"
        f"sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})\n"
        "from esc_tank import EscTank\n"
        "d = EscTank.open(mock=True, wdt_ms=150, lease_s=None)\n"
        "d.set(freq=30000); d.start()\n"
        "m = d.mock\n"
        "def watcher():\n"
        "    time.sleep(1.0)\n"
        "    print('STATE', m.rt.state, m.faults['comm'].latched, flush=True)\n"
        "threading.Thread(target=watcher).start()\n"
    )
    out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=30)
    assert "STATE idle True" in out.stdout, out.stdout + out.stderr


def test_heartbeat_disabled_with_zero() -> None:
    with EscTank.open(mock=True, wdt_ms=0) as d:
        assert d.get("wdt_ms") == 0 and d._heartbeat is None


def test_watchdog_trips_without_heartbeat() -> None:
    with EscTank.open(mock=True, wdt_ms=100, heartbeat=False) as d:
        d.proto.drain_events()
        d.set(freq=30000)
        d.start()
        time.sleep(0.4)
        evs = list(d.proto.iter_events(timeout=0.5))
        ev = next(e for e in evs if e.name == "FAULT")
        assert ev.kv["name"] == "comm" and ev.kv["info"].startswith("0x") and "ms" in ev.kv
        assert any(e.name == "STATE" and e.kv["state"] == "run" for e in evs)
        assert any(e.name == "STATE" and e.kv["state"] == "fault" for e in evs)
        assert d.telemetry()["state"] == "fault"
        assert "comm" in d.active_faults()
        with pytest.raises(EscFaultError):
            d.start()
        assert d.clear() == 0
        assert d.telemetry()["state"] == "idle"
        assert d.last_fault_event is not None


def test_ocp_sw_trip(dev: EscTank) -> None:
    dev.set(freq=14250, ocp_sw=3)  # at resonance the mock tank draws ~10 A
    dev.start()
    with pytest.raises(EscFaultError):
        dev.wait_settled(timeout=2)
    evs = dev.proto.drain_events()
    assert any(e.name == "FAULT" and e.kv.get("name") == "ocp_sw" for e in evs)
    f = {x["name"]: x for x in dev.faults()}
    assert f["ocp_sw"]["latched"] and f["ocp_sw"]["count"] == 1
    assert dev.clear() == 0


def test_start_preconditions(mock_cfg: MockConfig) -> None:
    mock_cfg.vbus = 5.0
    with EscTank.open(mock=True, mock_config=mock_cfg) as d:
        with pytest.raises(EscError) as ei:
            d.start()
        assert ei.value.code == 8


def test_presets(dev: EscTank) -> None:
    dev.current_by_freq(3.0, fmin=16000, fmax=40000)
    got = dev.get("ctrl", "ctrl_meas", "ctrl_act", "ctrl_sp", "ctrl_min", "ctrl_max", "ctrl_kp", "ctrl_ki")
    assert got["ctrl"] == "pi" and got["ctrl_meas"] == "i1" and got["ctrl_act"] == "freq"
    assert got["ctrl_sp"] == 3.0 and got["ctrl_min"] == 16000.0 and got["ctrl_kp"] < 0 and got["ctrl_ki"] < 0
    # one-sided limits: the missing bound comes from the actuator's own range (the firmware
    # rejects ctrl_min > ctrl_max, and only "both 0" means "actuator range")
    dev.current_by_freq(3.0, fmin=16000)
    assert dev.get("ctrl_min", "ctrl_max") == {"ctrl_min": 16000.0, "ctrl_max": dev.params["freq"].max}
    dev.pll(30.0, fmin=15000)
    assert dev.get("ctrl_max") == dev.params["freq"].max
    dev.pll(30.0, fmax=20000)
    assert dev.get("ctrl_min") == dev.params["freq"].min
    dev.set(leg_b="pwm", inv_b=1)  # ps_ab control needs the A-B full bridge
    dev.ps_ab_control(2.0, psmin=30)
    assert dev.get("ctrl_min", "ctrl_max") == {"ctrl_min": 30.0, "ctrl_max": dev.params["ps_ab"].max}
    assert not any("ctrl_max 0 " in ln or ln.endswith("ctrl_max 0") for ln in _sent(dev))
    with pytest.raises(ValueError):
        dev.pll(30.0, fmin=20000, fmax=15000)
    with pytest.raises(ValueError):
        dev.current_by_freq(3.0, kp=10, fmin=16000)
    with pytest.raises(ValueError):
        dev.current_by_freq(3.0)  # fmin required
    dev.pll(30.0, fmin=15000, fmax=40000, zvs_lag_min=5)
    assert dev.get("ctrl_meas") == "lag" and dev.get("zvs_lag_min") == 5.0
    with pytest.raises(ValueError):
        dev.pll(30.0, kp=-1)
    dev.ps_ab_control(2.0)
    assert dev.get("ctrl_act") == "ps_ab"
    dev.ctrl_off()
    assert dev.get("ctrl") == "off"


def test_closed_loop_current_converges(dev: EscTank) -> None:
    dev.set(freq=25000)
    dev.start()
    dev.wait_settled()
    dev.current_by_freq(4.0, fmin=16000, fmax=40000)
    deadline = time.monotonic() + 4.0
    t = dev.telemetry()
    while time.monotonic() < deadline:
        t = dev.telemetry()
        if abs(t["i1"] - 4.0) < 0.15 and math.isfinite(t["ctrl_u"]):
            break
        time.sleep(0.02)
    assert abs(t["i1"] - 4.0) < 0.15, t
    assert 16000 <= t["f"] < 25000
    # the controller owns freq while running (ERR 6), and writes its output into freq
    with pytest.raises(EscError) as ei:
        dev.set(freq=30000)
    assert ei.value.code == 6 and not ei.value.local
    f_ctrl = dev.get("freq")
    assert f_ctrl == pytest.approx(t["f"], rel=0.01)
    dev.ctrl_off()  # leaves the actuator where the loop put it
    assert dev.get("freq") == pytest.approx(f_ctrl, rel=0.02)
    dev.set(freq=30000)


def test_closed_loop_deterministic_with_virtual_clock() -> None:
    """With MockConfig.virtual_dt the simulation advances per received line, so the loop
    behaves the same on any machine."""

    def run() -> list[float]:
        with EscTank.open(mock=True, mock_config=MockConfig(virtual_dt=0.002), heartbeat=False) as d:
            d.set(freq=25000)
            d.start()
            d.wait_settled()
            d.current_by_freq(4.0, fmin=16000, fmax=40000)
            return [d.telemetry()["f"] for _ in range(400)]

    a, b = run(), run()
    assert a == b
    assert a[-1] < 25000


def test_cal_info_stats_reset(dev: EscTank) -> None:
    dev.start()
    with pytest.raises(EscError) as ei:
        dev.cal()
    assert ei.value.code == 6
    dev.stop()
    c = dev.cal()
    assert set(c) == {"ia0", "ib0", "ic0"} and all(1.5 < v < 1.8 for v in c.values())
    assert dev.info()["fw"].startswith("esc-tank")
    assert isinstance(dev.stats()["sweeps"], int)
    assert any("set" in ln for ln in dev.help())
    assert {k["name"] for k in dev.telemetry_keys()} >= {"i1", "lag", "z"}
    dev.set(freq=12345)
    dev.reset()
    assert dev.get("freq") == 40000.0 and dev.get("wdt_ms") == 1000
    assert dev.info()["reset"] == "sw"


def test_find_port(monkeypatch: pytest.MonkeyPatch) -> None:
    from serial.tools import list_ports

    ports = [
        SimpleNamespace(device="COM7", vid=0x1234, pid=0x1, description="other"),
        SimpleNamespace(device="COM3", vid=0x0483, pid=0x374B, description="STLink Virtual COM Port"),
    ]
    monkeypatch.setattr(list_ports, "comports", lambda: ports)
    assert find_port() == "COM3"
    monkeypatch.setattr(list_ports, "comports", lambda: ports[:1])
    with pytest.raises(EscConnectionError):
        find_port()


def _sent(dev: EscTank) -> list[str]:
    return list(dev.mock.rx_log) if dev.mock is not None else []


def test_dropped_object_stops_bridge_without_gc(mock_cfg: MockConfig) -> None:
    """No reference cycle: dropping the last reference finalizes immediately (no cyclic GC
    needed), sends stop and releases the transport."""
    import gc
    import weakref

    gc.disable()
    try:
        d = EscTank.open(mock=True, mock_config=mock_cfg)
        m = d.mock
        proto = d.proto
        d.p.freq = 30000  # touch the proxy: it must not create a cycle
        d.start()
        ref = weakref.ref(d)
        del d
        assert ref() is None  # freed by reference counting alone
        assert m.rt.state == "idle"
        assert proto.closed and m._sink is None
    finally:
        gc.enable()


def test_finalizer_on_reader_thread_stops_and_closes(mock_cfg: MockConfig) -> None:
    """The finalizer may run on the protocol's reader thread (cyclic GC triggered there);
    it must still stop the bridge and close the port instead of raising."""
    from esc_tank.protocol import InProcessTransport

    d = EscTank.open(mock=True, mock_config=mock_cfg)
    m, proto, hb_box = d.mock, d.proto, d._hb_box
    d.start()
    ran = []

    def cb(ev) -> None:
        if ev.name == "TEST":
            EscTank._finalize(proto, hb_box)
            ran.append(True)

    proto.add_event_callback(cb)
    assert isinstance(proto.transport, InProcessTransport)
    proto.transport.inject("!TEST now=1")
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not (ran and proto.closed and m._sink is None):
        time.sleep(0.01)
    assert ran and m.rt.state == "idle" and proto.closed and m._sink is None
    d._finalizer.detach()


def test_unexpected_reset_marks_session_stale(dev: EscTank) -> None:
    dev.set(freq=30000, ocp_sw=9)
    dev.mock.simulate_reset("iwdg")
    deadline = time.monotonic() + 2
    while not dev.stale and time.monotonic() < deadline:
        time.sleep(0.01)
    assert dev.stale and dev.boot_event is not None and dev.boot_event.kv["reset"] == "iwdg"
    with pytest.raises(EscResetError):
        dev.start()
    with pytest.raises(EscResetError):
        dev.set(freq=25000)
    assert dev.mock.p["wdt_ms"] == 0 and dev.mock.rt.state == "idle"
    assert dev.telemetry()["state"] == "idle"  # reads still work
    ev = dev.recover()
    assert ev is not None and not dev.stale
    assert dev.get("wdt_ms") == 1000 and dev.get("ocp_sw") == 25.0  # wdt re-armed; the rest is default
    dev.set(freq=25000)
    dev.start()


def test_deliberate_reset_is_not_stale(dev: EscTank) -> None:
    dev.reset()
    assert not dev.stale and dev.get("wdt_ms") == 1000


def test_deadtime_floor(dev: EscTank) -> None:
    tx = dev.proto.stats["tx"]
    with pytest.raises(EscError) as ei:
        dev.set(dt_hs=100)
    assert ei.value.code == 4 and ei.value.local and "dt_min" in ei.value.message
    assert dev.proto.stats["tx"] == tx
    with pytest.raises(EscError) as ei:  # the firmware enforces it too
        dev.set_many({"dt_ls": 100}, validate=False)
    assert ei.value.code == 4 and not ei.value.local
    dev.set(dt_min=100, dt_hs=150, dt_ls=150)  # deliberate, atomic
    assert dev.get("dt_hs") == 150.0
    assert dev.deadtime_floor() == 100.0


def test_deadtime_floor_without_firmware_dt_min(dev: EscTank) -> None:
    del dev.params["dt_min"]
    with pytest.raises(EscError):
        dev.set(dt_hs=200)
    dev.min_deadtime_ns = 0
    dev.set_many({"dt_min": 0}, validate=False)
    dev.set(dt_hs=200)


def test_apply_baseline_clears_leftover_state(dev: EscTank) -> None:
    dev.set(ctrl="pi", fstart=5000, freq_slew=10, ph_slew=5, samp_start=-20, samp_span=40,
            dt_min=100, dt_hs=150, dt_ls=150)
    dev.apply_baseline()
    got = dev.get("ctrl", "fstart", "freq_slew", "ph_slew", "samp_start", "samp_span", "dt_min", "dt_hs")
    assert got == {"ctrl": "off", "fstart": 0.0, "freq_slew": 0.0, "ph_slew": 0.0, "samp_start": 0.0,
                   "samp_span": 360.0, "dt_min": 250.0, "dt_hs": 500.0}
    dev.assert_open_loop()


def test_wait_settled_detects_invalid_fit_quickly(dev: EscTank) -> None:
    dev.set(itank_a=0, itank_c=1)  # leg C is off: no current observations at all
    dev.start()
    t0 = time.monotonic()
    with pytest.raises(EscMeasurementError) as ei:
        dev.wait_settled(timeout=5)
    assert time.monotonic() - t0 < 3
    assert ei.value.telemetry["fit_n"] == 0 and math.isnan(ei.value.telemetry["i1"])


def test_emergency_stop_is_tagged(dev: EscTank) -> None:
    dev.start()
    dev.emergency_stop()
    assert dev.mock.rt.state == "idle"
    assert dev.ping() > 0  # the late "OK state=idle @estop" is discarded, not taken as a reply
    assert dev.proto.stats["stale"] >= 1


def test_parse_value_bool_nan() -> None:
    from esc_tank.device import ParamInfo

    info = ParamInfo(name="inv_a", type="b")
    assert info.parse_value("1") is True and info.parse_value("0") is False
    assert math.isnan(info.parse_value("nan"))
    e = ParamInfo(name="ctrl", type="e", enum=("off", "pi"))
    assert e.parse_value("PI") == "pi" and e.parse_value("1") == "pi"
    assert e.format_value("PI") == "pi"
