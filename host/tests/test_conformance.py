"""Protocol conformance of the simulator against the firmware rules.

Each case is a transcript step ``(request, expected reply prefix)`` derived from
``docs/protocol.md`` and ``fw/dev_B-G431B-ESC1/src`` (cli.c, params.c, control.c). The same table
can be replayed against the real board (``ESC_TANK_PORT=COM3 pytest -m hardware``,
bridge unpowered) to catch drift between the mock and the firmware.
"""
from __future__ import annotations

import os
import re

import pytest

from esc_tank.mock import MockConfig, MockDevice

#: (request, expected status-line regex) - run in order on a freshly booted device
TRANSCRIPT: list[tuple[str, str]] = [
    ("@t1 ping", r"^OK pong @t1$"),
    ("@t2 wave", r"^ERR 8 .* @t2$"),  # no sweep yet
    ("@t3 get", r"^ERR 2 .* @t3$"),
    ("@t4 get nosuch", r"^ERR 3 nosuch @t4$"),
    ("@t5 set freq", r"^ERR 2 .* @t5$"),
    ("@t6 set ia0 1.6", r"^ERR 5 ia0 @t6$"),
    ("@t7 set freq 1", r"^ERR 4 .* @t7$"),
    ("@t8 set freq abc", r"^ERR 2 .* @t8$"),
    ("@t9 set wdt_ms 1.5", r"^ERR 2 .* @t9$"),
    ("@t10 set inv_a 2", r"^ERR 2 .* @t10$"),
    ("@t11 set mode triangle", r"^ERR 4 .* @t11$"),
    ("@t12 set ctrl PI ctrl_act 1", r"^OK ctrl=pi ctrl_act=ps_ab @t12$"),  # enum by name (any case) or index
    ("@t13 set ctrl off ctrl_act freq", r"^OK ctrl=off ctrl_act=freq @t13$"),
    ("@t14 set inv_a on inv_a false", r"^OK inv_a=0 inv_a=0 @t14$"),
    ("@t15 set fstart 1000", r"^ERR 4 .* @t15$"),  # 0 or >= 3000
    ("@t16 set vbus_min 20 vbus_max 20", r"^ERR 4 .* @t16$"),  # vbus_min < vbus_max
    ("@t17 set ctrl_min 16000", r"^OK ctrl_min=16000 @t17$"),  # each side on its own: 0 = actuator bound
    ("@t17a set ctrl_min 20000 ctrl_max 16000", r"^ERR 4 .* @t17a$"),  # empty range
    ("@t17b set ctrl_act duty_a ctrl_min 0.6 ctrl_max 0", r"^ERR 4 .* @t17b$"),  # duty_a's own range is 0..0.5
    ("@t18 set ctrl_min 16000 ctrl_max 40000", r"^OK ctrl_min=16000 ctrl_max=40000 @t18$"),
    ("@t19 set dt_hs 100", r"^ERR 4 .* @t19$"),  # below dt_min
    ("@t20 set dt_min 100 dt_hs 150", r"^OK dt_min=100 dt_hs=150 @t20$"),
    ("@t21 set dt_min 250", r"^ERR 4 .* @t21$"),  # would leave dt_hs below the floor
    ("@t22 set dt_min 250 dt_hs 500", r"^OK dt_min=250 dt_hs=500 @t22$"),
    ("@t23 set ps_ab 120", r"^OK ps_ab=120 @t23$"),  # echoes only ps_ab ...
    ("@t24 get ph_a ph_b", r"^OK ph_a=30 ph_b=-30 @t24$"),  # ... but wrote the phases
    ("@t25 set ps_ab 180 freq 40000 ctrl_min 0 ctrl_max 0", r"^OK .* @t25$"),
    ("@t26 start", r"^OK state=run @t26$"),
    ("@t27 start", r"^ERR 9 .* @t27$"),  # already running
    ("@t28 set mode phase", r"^ERR 6 .* @t28$"),  # non-live, even if unchanged
    ("@t29 set leg_b low", r"^ERR 6 .* @t29$"),  # to/from low only while stopped
    ("@t30 set leg_b pwm", r"^OK leg_b=pwm @t30$"),  # off<->pwm is live
    ("@t31 set leg_b off", r"^OK leg_b=off @t31$"),
    ("@t32 cal", r"^ERR 6 .* @t32$"),
    ("@t33 set ctrl pi", r"^OK ctrl=pi @t33$"),
    ("@t34 set freq 30000", r"^ERR 6 .* @t34$"),  # owned by the controller while running
    ("@t35 set ctrl off", r"^OK ctrl=off @t35$"),
    ("@t36 set freq 30000", r"^OK freq=30000 @t36$"),
    ("@t37 stop", r"^OK state=idle @t37$"),
    ("@t38 set mode phase", r"^OK mode=phase @t38$"),
    ("@t39 fault", r"^OK faults=0x0 @t39$"),
    ("@t40 bogus", r"^ERR 1 .* @t40$"),
    ("@t41", r"^ERR 1 .* @t41$"),  # tag without command
    ("@bad-tag ping", r"^ERR 2 [^@]*$"),  # malformed tag: untagged reply
    ("@t42 " + "x" * 260, r"^ERR 2 [^@]*$"),  # too long: untagged
    ("@t43 get " + " ".join(["f"] * 50), r"^ERR 2 .* @t43$"),  # > 48 tokens
]


def replay(write_read) -> list[tuple[str, str, str]]:
    """Run :data:`TRANSCRIPT`; returns mismatches ``(request, expected, got)``."""
    bad = []
    for req, pattern in TRANSCRIPT:
        status = write_read(req)
        if status is None:  # not sendable through this client (refused before sending)
            continue
        if not re.match(pattern, status):
            bad.append((req[:60], pattern, status))
    return bad


def _mock_write_read() -> tuple[MockDevice, object]:
    m = MockDevice(MockConfig(time_scale=5))
    out: list[str] = []
    m.attach(out.append)

    def wr(line: str) -> str:
        out.clear()
        m.write_line(line)
        status = [ln for ln in out if ln.startswith(("OK", "ERR"))]
        assert len(status) == 1, out
        return status[0]

    return m, wr


def test_mock_conforms_to_firmware_rules() -> None:
    _, wr = _mock_write_read()
    assert replay(wr) == []


def test_mock_events_and_data_lines() -> None:
    m = MockDevice(MockConfig(time_scale=5))
    out: list[str] = []
    m.attach(out.append)
    m.write_line("@a start")
    assert out[0] == "OK state=run @a" and re.match(r"^!STATE state=run ms=\d+$", out[1])  # event after the reply
    out.clear()
    m.write_line("@b fault")
    assert all(re.match(r"^F name=\w+ active=[01] latched=[01] count=\d+ info=0x[0-9a-f]+$", ln) for ln in out[:-1])
    assert out[-1] == "OK faults=0x0 @b" and len(out) == 14
    out.clear()
    m.write_line("@c list")
    assert out[-1].startswith("OK n=") and all(ln.startswith("P name=") for ln in out[:-1])
    assert any("name=dt_min" in ln for ln in out)
    out.clear()
    m.write_line("@d stop")
    assert out[0] == "OK state=idle @d" and out[1].startswith("!STATE state=idle")
    m.simulate_reset("iwdg")
    out.clear()
    m.poll()
    assert re.match(r"^!BOOT fw=\S+ ver=\S+ git=\S+ reset=iwdg hse=[01] cal=[01] note=\S+$", out[0])


def test_mock_controller_leaves_actuator_on_ctrl_off() -> None:
    import time

    m = MockDevice(MockConfig(time_scale=5))
    m.attach(lambda s: None)
    for ln in ("set freq 25000", "start", "set ctrl_meas i1 ctrl_act freq ctrl_sp 4 ctrl_kp -100 ctrl_ki -10000 "
               "ctrl_min 16000 ctrl_max 40000 ctrl pi"):
        m.write_line(ln)
    t_end = time.monotonic() + 3
    while time.monotonic() < t_end and abs(m.p["freq"] - 25000) < 500:
        m.poll()
        time.sleep(0.01)
    m.write_line("set ctrl off")
    f_ctrl = m.p["freq"]
    assert f_ctrl < 24500  # the controller wrote its output into the freq parameter
    time.sleep(0.1)
    m.poll()
    assert m.p["freq"] == f_ctrl  # ... and turning it off leaves it there


@pytest.mark.skipif(not os.environ.get("ESC_TANK_PORT"), reason="set ESC_TANK_PORT=COM3 to replay on hardware")
def test_hardware_conforms() -> None:  # pragma: no cover - needs the board (VBUS off!)
    """Replay the transcript on the real board over raw serial (the protocol client would add
    its own tags and refuse some of the malformed lines on purpose)."""
    import time

    import serial

    ser = serial.Serial(os.environ["ESC_TANK_PORT"], 1_000_000, timeout=0.05)

    def wr(line: str) -> str | None:
        ser.reset_input_buffer()
        ser.write((line + "\n").encode("ascii"))
        buf, t_end = b"", time.monotonic() + 2.0
        while time.monotonic() < t_end:
            buf += ser.read(ser.in_waiting or 1)
            while b"\n" in buf:
                ln, buf = buf.split(b"\n", 1)
                text = ln.decode("ascii", errors="replace").strip()
                if text.startswith(("OK", "ERR")):
                    return text
        return "<timeout>"

    try:
        wr("stop")
        ser.write(b"reset\n")
        time.sleep(1.0)  # reboot, offset calibration, !BOOT
        assert wr("set vbus_min 0") == "OK vbus_min=0"  # unpowered bridge: start at USB back-feed VBUS
        assert replay(wr) == []
    finally:
        try:
            wr("stop")
        finally:
            ser.close()
