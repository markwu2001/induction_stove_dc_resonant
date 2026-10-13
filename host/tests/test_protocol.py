"""Framing, tag matching, error mapping, events, connect robustness, thread safety."""
from __future__ import annotations

import threading
import time

import pytest
from conftest import ScriptedTransport, split_tag

from esc_tank.protocol import (
    MAX_LINE,
    EscConnectionError,
    EscError,
    EscFaultError,
    EscProtocol,
    EscTimeoutError,
    SerialTransport,
    check_line,
    parse_kv,
    parse_status,
    tokenize,
)


def echo_responder(line: str) -> list[str]:
    """Minimal well-behaved firmware: ping, echo, multi-line, err, event."""
    tag, cmd = split_tag(line)
    sfx = f" @{tag}" if tag else ""
    parts = cmd.split()
    if not parts:
        return []
    if parts[0] == "ping":
        return [f"OK pong{sfx}"]
    if parts[0] == "echo":
        return [f"OK v={parts[1]}{sfx}"]
    if parts[0] == "multi":
        return ["P name=a", "P name=b", f"OK n=2{sfx}"]
    if parts[0] == "err":
        return [f"ERR {parts[1]} something failed{sfx}"]
    if parts[0] == "evt":
        return ['!FAULT name=ocp_sw info="ia=30 A"', f"OK{sfx}"]
    return [f"ERR 1 unknown command{sfx}"]


def make_proto(responder=echo_responder, **kw) -> EscProtocol:
    p = EscProtocol(ScriptedTransport(responder, **kw), timeout=0.5)
    p.connect(retries=3, ping_timeout=0.2)
    return p


def test_tokenize_and_kv_with_quotes() -> None:
    line = r'name=freq type=f desc="switching \"freq\" setpoint" unit= enum=a|b'
    assert tokenize(line)[2] == 'desc=switching "freq" setpoint'
    kv, bare = parse_kv("pong " + line)
    assert bare == ["pong"]
    assert kv["desc"] == 'switching "freq" setpoint'
    assert kv["unit"] == ""
    assert kv["enum"] == "a|b"


@pytest.mark.parametrize(
    "line, ok, payload, tag, code",
    [
        ("OK", True, "", None, 0),
        ("OK pong @h1", True, "pong", "h1", 0),
        ("OK n=3 @abc_DEF", True, "n=3", "abc_DEF", 0),
        ("ERR 4 value out of range @h2", False, "4 value out of range", "h2", 4),
        ("ERR 1 unknown command", False, "1 unknown command", None, 1),
    ],
)
def test_parse_status(line: str, ok: bool, payload: str, tag: str | None, code: int) -> None:
    st = parse_status(line)
    assert st is not None
    assert (st.ok, st.payload, st.tag, st.code) == (ok, payload, tag, code)


@pytest.mark.parametrize("line", ["OKAY", "ERRATIC", "P name=x", "!FAULT x=1", "0,1,2"])
def test_parse_status_rejects_data(line: str) -> None:
    assert parse_status(line) is None


def test_request_with_data_lines_and_tags() -> None:
    p = make_proto()
    try:
        assert p.tags_echoed is True
        r = p.request("multi")
        assert r.data == ["P name=a", "P name=b"]
        assert r.kv == {"n": "2"}
        assert r.tag and p.transport.written[-1].startswith(f"@{r.tag} multi")
    finally:
        p.close()


def test_error_mapping() -> None:
    p = make_proto()
    try:
        with pytest.raises(EscError) as ei:
            p.request("err 4")
        assert ei.value.code == 4 and ei.value.name == "value out of range" and not ei.value.local
        with pytest.raises(EscFaultError) as ei:
            p.request("err 7")
        assert ei.value.code == 7 and ei.value.name == "fault active"
        with pytest.raises(EscError) as ei:
            p.request("bogus")
        assert ei.value.code == 1
    finally:
        p.close()


def test_stale_reply_is_discarded() -> None:
    """A late reply to a timed-out request must not be taken for the next reply."""
    state = {"held": None}

    def responder(line: str) -> list[str]:
        tag, cmd = split_tag(line)
        if cmd == "slow":
            state["held"] = ["P late=1", f"OK late=1 @{tag}"]  # never answered in time
            return []
        if cmd.startswith("echo") and state["held"]:
            late, state["held"] = state["held"], None
            return [*late, f"OK v={cmd.split()[1]} @{tag}"]
        return echo_responder(line)

    p = make_proto(responder)
    try:
        with pytest.raises(EscTimeoutError):
            p.request("slow", timeout=0.1)
        r = p.request("echo 42")
        assert r.kv == {"v": "42"} and r.data == []
        assert p.stats["stale"] >= 2
    finally:
        p.close()


def test_connect_survives_garbage_and_silence() -> None:
    calls = {"ping": 0}

    def responder(line: str) -> list[str]:
        tag, cmd = split_tag(line)
        if cmd == "":
            return ["\x00\xff\x13garb", "ERR 1 unknown command", "OK po"]  # flushed
        if cmd == "ping":
            calls["ping"] += 1
            if calls["ping"] == 1:
                return []  # device busy: first ping lost
            return ["\x7fnoise", "ERR 1 unknown command", "OK state=idle", f"OK pong @{tag}"]
        return echo_responder(line)

    p = make_proto(responder)
    try:
        assert calls["ping"] == 2
        assert p.tags_echoed is True
        assert p.request("echo 7").kv["v"] == "7"
    finally:
        p.close()


def test_firmware_without_tag_echo() -> None:
    def responder(line: str) -> list[str]:
        _, cmd = split_tag(line)
        return [ln.rsplit(" @", 1)[0] if ln.startswith(("OK", "ERR")) else ln for ln in echo_responder(cmd)]

    p = make_proto(responder)
    try:
        assert p.tags_echoed is False
        assert p.request("echo 5").kv["v"] == "5"
    finally:
        p.close()


def test_timeout() -> None:
    p = make_proto(lambda line: [] if "ping" not in line else echo_responder(line))
    try:
        t0 = time.monotonic()
        with pytest.raises(EscTimeoutError):
            p.request("echo 1", timeout=0.1)
        assert time.monotonic() - t0 < 1.0
    finally:
        p.close()


def test_events_routed_to_queue_and_callbacks() -> None:
    p = make_proto()
    seen = []
    p.add_event_callback(seen.append)
    try:
        r = p.request("evt")
        assert r.payload == ""
        ev = p.events.get(timeout=1.0)
        assert ev.name == "FAULT" and ev.kv == {"name": "ocp_sw", "info": "ia=30 A"}
        deadline = time.monotonic() + 1
        while not seen and time.monotonic() < deadline:
            time.sleep(0.01)
        assert seen and seen[0].raw.startswith("!FAULT")
    finally:
        p.close()


def test_callback_cannot_issue_commands() -> None:
    p = make_proto()
    errors: list[BaseException] = []

    def cb(ev) -> None:
        try:
            p.request("ping")
        except RuntimeError as e:
            errors.append(e)

    p.add_event_callback(cb)
    try:
        p.request("evt")
        deadline = time.monotonic() + 1
        while not errors and time.monotonic() < deadline:
            time.sleep(0.01)
        assert errors
    finally:
        p.close()


def test_line_too_long() -> None:
    p = make_proto()
    try:
        with pytest.raises(ValueError):
            p.request("echo " + "x" * 300)
        # the limit is the spec's 255 characters INCLUDING the @tag prefix
        check_line("x" * MAX_LINE)
        with pytest.raises(ValueError):
            check_line("x" * (MAX_LINE + 1))
        with pytest.raises(ValueError):  # fits without the tag, too long with it
            p.request("echo " + "x" * (MAX_LINE - 6))
        assert p.request("echo " + "x" * 200).kv["v"] == "x" * 200
    finally:
        p.close()


@pytest.mark.parametrize("line", ["set freq 1\nstart", "get freq\r\nstop", "a\rb"])
def test_embedded_newlines_rejected(line: str) -> None:
    """"set freq 1\nstart" would send a second, untagged command."""
    p = make_proto()
    try:
        tx = len(p.transport.written)
        with pytest.raises(ValueError, match="CR/LF"):
            p.request(line)
        with pytest.raises(ValueError):
            p.write_unchecked(line)
        assert len(p.transport.written) == tx
    finally:
        p.close()


def test_too_many_tokens_rejected() -> None:
    with pytest.raises(ValueError, match="tokens"):
        check_line("set " + " ".join(["a 1"] * 24))  # 49 tokens
    check_line("set " + " ".join(["a 1"] * 23))  # 47 tokens


def test_close_from_reader_thread_and_wakes_waiters() -> None:
    """close() from an event callback (e.g. a finalizer running on the reader thread) must
    not try to join the current thread; a request waiting for a reply fails fast."""

    def responder(line: str) -> list[str]:
        tag, cmd = split_tag(line)
        if cmd == "hang":
            return []
        if cmd == "evt":
            return ["!CLOSE now=1", f"OK @{tag}"]
        return echo_responder(line)

    p = make_proto(responder)
    errors: list[BaseException] = []

    def cb(ev) -> None:
        if ev.name == "CLOSE":
            try:
                p.close()
            except BaseException as e:
                errors.append(e)

    p.request("ping")
    t0 = time.monotonic()
    waiter_err: list[BaseException] = []

    def waiter() -> None:
        try:
            p.request("hang", timeout=5.0)
        except BaseException as e:
            waiter_err.append(e)

    th = threading.Thread(target=waiter)
    th.start()
    time.sleep(0.1)
    p.add_event_callback(cb)
    p.transport.q.put("!CLOSE now=1")
    th.join(timeout=3)
    assert not errors and p.closed
    assert waiter_err and isinstance(waiter_err[0], EscConnectionError)
    assert time.monotonic() - t0 < 3


def test_serial_transport_loopback() -> None:
    """SerialTransport over pyserial's loop:// URL: line assembly, CR stripping, partial
    lines, garbage, and wrapped errors after close."""
    t = SerialTransport("loop://", 1_000_000)
    try:
        t.write_line("OK pong @h1")
        assert t.read_line(0.5) == "OK pong @h1"
        t._ser.write(b"par")
        assert t.read_line(0.05) is None  # incomplete line is kept
        t._ser.write(b"tial\r\nnext\n\xff\xfebad\n")
        assert t.read_line(0.5) == "partial"
        assert t.read_line(0.5) == "next"
        assert t.read_line(0.5).endswith("bad")  # undecodable bytes replaced, not fatal
        t._ser.write(b"garbage")
        t.flush_input()
        t.write_line("x")
        assert t.read_line(0.5) == "x"
    finally:
        t.close()
    with pytest.raises(EscConnectionError):
        t.write_line("after close")


def test_protocol_over_serial_loopback() -> None:
    """EscProtocol on a real SerialTransport: an echoed request is not a status line, so it
    times out cleanly; events and garbage are routed correctly."""
    t = SerialTransport("loop://", 1_000_000)
    p = EscProtocol(t, timeout=0.2)
    try:
        t._ser.write(b"!BOOT fw=x reset=por\n")
        ev = p.events.get(timeout=1.0)
        assert ev.name == "BOOT" and ev.kv["reset"] == "por"
        with pytest.raises(EscTimeoutError):
            p.request("ping")  # loopback echoes "@h1 ping": a data line, never a status
    finally:
        p.close()


def test_serial_open_failure_is_connection_error() -> None:
    with pytest.raises(EscConnectionError, match="cannot open"):
        SerialTransport("COM_DOES_NOT_EXIST_99")


def test_concurrent_requests_never_interleave() -> None:
    """Replies arrive asynchronously (delayed); each thread must get its own answer."""
    p = make_proto(delay=0.002)
    failures: list[str] = []

    def worker(k: int) -> None:
        for i in range(25):
            v = f"{k}x{i}"
            try:
                got = p.request(f"echo {v}").kv.get("v")
            except Exception as e:
                failures.append(repr(e))
                continue
            if got != v:
                failures.append(f"{v} != {got}")

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(4)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        assert failures == []
    finally:
        p.close()
