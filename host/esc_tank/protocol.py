"""Line protocol layer for the esc-tank firmware (see ``docs/protocol.md``).

This module knows about *framing* only: request lines, ``OK``/``ERR`` status lines,
optional ``@tag`` matching, data lines and asynchronous ``!`` events. It knows
nothing about parameters or telemetry; that lives in :mod:`esc_tank.device`.

Layering::

    Transport          raw line I/O (SerialTransport / InProcessTransport)
      EscProtocol      reader thread, event routing, request/response matching, lock
        EscTank        parameters, telemetry, wave, heartbeat, presets  (device.py)
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Protocol

log = logging.getLogger("esc_tank.protocol")

#: Maximum request line length accepted by the firmware (including the ``@tag`` prefix,
#: excluding the newline).
MAX_LINE = 255
#: Maximum number of whitespace-separated tokens per line (including the ``@tag``).
MAX_TOKENS = 48

#: Error code meanings from the protocol spec.
ERR_NAMES: dict[int, str] = {
    1: "unknown command",
    2: "bad arguments",
    3: "unknown parameter",
    4: "value out of range",
    5: "read-only parameter",
    6: "not allowed in current state",
    7: "fault active",
    8: "precondition failed",
    9: "busy",
}

_TAG_RE = re.compile(r"^[0-9A-Za-z_]{1,12}$")
_STATUS_TAG_RE = re.compile(r"\s@([0-9A-Za-z_]{1,12})\s*$")


# --------------------------------------------------------------------------- errors


class EscError(Exception):
    """An ``ERR <code> <message>`` reply, or the same check failing client-side.

    Attributes:
        code: numeric error code (see :data:`ERR_NAMES`).
        message: human-readable message from the device (or the client).
        command: the request line that caused it (without tag), if known.
        local: True if raised by client-side validation without contacting the device.
    """

    def __init__(self, code: int, message: str = "", command: str | None = None, local: bool = False):
        self.code = int(code)
        self.message = message
        self.command = command
        self.local = local
        where = " (client-side)" if local else ""
        cmd = f" [{command}]" if command else ""
        super().__init__(f"ERR {self.code} {self.name}: {message}{where}{cmd}")

    @property
    def name(self) -> str:
        """Spec meaning of :attr:`code` (``"unknown"`` for codes not in the spec)."""
        return ERR_NAMES.get(self.code, "unknown")


class EscFaultError(EscError):
    """Error code 7 (fault active), also raised when the bridge trips while waiting."""


class EscTimeoutError(TimeoutError):
    """No (matching) status line arrived within the timeout."""


class EscConnectionError(ConnectionError):
    """The transport failed or the device did not answer ``ping`` at connect."""


def make_error(code: int, message: str, command: str | None = None, local: bool = False) -> EscError:
    """Build the most specific :class:`EscError` subclass for ``code``."""
    cls = EscFaultError if code == 7 else EscError
    return cls(code, message, command=command, local=local)


# --------------------------------------------------------------------------- parsing


def tokenize(payload: str) -> list[str]:
    """Split a payload on spaces, keeping ``key="quoted value"`` tokens intact.

    Backslash escapes inside quotes (``\\"``) are honoured.
    """
    tokens: list[str] = []
    cur: list[str] = []
    in_q = False
    i = 0
    while i < len(payload):
        c = payload[i]
        if in_q:
            if c == "\\" and i + 1 < len(payload):
                cur.append(payload[i + 1])
                i += 2
                continue
            if c == '"':
                in_q = False
            else:
                cur.append(c)
        elif c == '"':
            in_q = True
        elif c in " \t":
            if cur:
                tokens.append("".join(cur))
                cur = []
        else:
            cur.append(c)
        i += 1
    if cur:
        tokens.append("".join(cur))
    return tokens


def parse_kv(payload: str) -> tuple[dict[str, str], list[str]]:
    """Parse ``key=value`` pairs (quotes removed) and bare tokens from a payload.

    Returns ``(kv, bare)``; e.g. ``'pong'`` -> ``({}, ['pong'])``.
    """
    kv: dict[str, str] = {}
    bare: list[str] = []
    for tok in tokenize(payload):
        k, sep, v = tok.partition("=")
        if sep and k:
            kv[k] = v
        else:
            bare.append(tok)
    return kv, bare


@dataclass
class Response:
    """A complete reply: data lines plus the final ``OK`` status line."""

    command: str
    payload: str = ""
    data: list[str] = field(default_factory=list)
    tag: str | None = None
    kv: dict[str, str] = field(default_factory=dict)
    args: list[str] = field(default_factory=list)


@dataclass
class Event:
    """An asynchronous ``!<name> key=value ...`` line from the device."""

    name: str
    kv: dict[str, str]
    raw: str
    time: float = field(default_factory=time.time)


@dataclass
class StatusLine:
    """Parsed ``OK``/``ERR`` line."""

    ok: bool
    payload: str
    tag: str | None
    code: int = 0
    message: str = ""


def parse_status(line: str) -> StatusLine | None:
    """Parse an ``OK``/``ERR`` status line; return None for any other line."""
    if line == "OK" or line.startswith("OK "):
        ok = True
        rest = line[2:]
    elif line == "ERR" or line.startswith("ERR "):
        ok = False
        rest = line[3:]
    else:
        return None
    tag = None
    m = _STATUS_TAG_RE.search(" " + rest)
    if m:
        tag = m.group(1)
        rest = (" " + rest)[: m.start()]
    rest = rest.strip()
    if ok:
        return StatusLine(True, rest, tag)
    code_s, _, msg = rest.partition(" ")
    try:
        code = int(code_s)
    except ValueError:
        code, msg = 0, rest
    return StatusLine(False, rest, tag, code=code, message=msg.strip())


def check_line(line: str) -> None:
    """Raise ``ValueError`` if ``line`` cannot be sent as ONE protocol line.

    Rejects embedded CR/LF (they would split it into several commands, the later ones
    untagged), lines longer than :data:`MAX_LINE` and more than :data:`MAX_TOKENS` tokens.
    """
    if "\n" in line or "\r" in line:
        raise ValueError(f"line contains CR/LF (would be sent as several commands): {line[:60]!r}")
    if len(line) > MAX_LINE:
        raise ValueError(f"line too long ({len(line)} > {MAX_LINE} chars): {line[:60]}...")
    if len(line.split()) > MAX_TOKENS:
        raise ValueError(f"too many tokens ({len(line.split())} > {MAX_TOKENS}): {line[:60]}...")


# --------------------------------------------------------------------------- transports


class Transport(ABC):
    """Raw line transport. Only the protocol's reader thread calls :meth:`read_line`."""

    @abstractmethod
    def write_line(self, line: str) -> None:
        """Send one line; the transport appends the ``\\n``."""

    @abstractmethod
    def read_line(self, timeout: float) -> str | None:
        """Return the next complete line (without ``\\r\\n``), or None on timeout."""

    @abstractmethod
    def flush_input(self) -> None:
        """Discard everything received but not yet returned (incl. partial lines)."""

    @abstractmethod
    def close(self) -> None:
        """Release the underlying resource. Further calls may raise."""

    @property
    def description(self) -> str:
        return type(self).__name__


class SerialTransport(Transport):
    """pyserial transport (ST-LINK VCP). Bytes are assembled into lines here.

    Partial lines and undecodable bytes are tolerated: invalid bytes are replaced,
    over-long garbage without a newline is dropped.
    """

    def __init__(self, port: str, baud: int = 1_000_000, *, max_garbage: int = 4096):
        import serial  # pyserial; imported lazily so the mock works without it

        self.port = port
        self.baud = baud
        self._max_garbage = max_garbage
        try:  # serial_for_url also accepts plain port names ("COM3", "/dev/ttyACM0")
            self._ser = serial.serial_for_url(port, baudrate=baud, timeout=0.02, write_timeout=1.0)
        except (serial.SerialException, OSError, ValueError) as e:
            raise EscConnectionError(
                f"cannot open {port}: {e} (is another program - a terminal, STM32CubeIDE, "
                "another Python session - using the port?)"
            ) from e
        try:  # Windows only; larger driver buffers avoid overruns on long `wave` dumps
            self._ser.set_buffer_size(rx_size=1 << 18, tx_size=1 << 14)
        except Exception:  # noqa: BLE001 - not supported on all platforms / URL handlers
            pass
        self._buf = bytearray()
        self._wlock = threading.Lock()

    @property
    def description(self) -> str:
        return f"serial {self.port} @ {self.baud}"

    def write_line(self, line: str) -> None:
        data = (line + "\n").encode("ascii", errors="replace")
        with self._wlock:
            try:
                self._ser.write(data)
            except Exception as e:
                raise EscConnectionError(f"serial write to {self.port} failed: {e}") from e

    def _pop_line(self) -> str | None:
        idx = self._buf.find(b"\n")
        if idx < 0:
            if len(self._buf) > self._max_garbage:
                log.warning("dropping %d bytes of garbage without newline", len(self._buf))
                self._buf.clear()
            return None
        raw = bytes(self._buf[:idx])
        del self._buf[: idx + 1]
        return raw.replace(b"\r", b"").decode("ascii", errors="replace")

    def read_line(self, timeout: float) -> str | None:
        deadline = time.monotonic() + timeout
        while True:
            line = self._pop_line()
            if line is not None:
                return line
            try:
                n = self._ser.in_waiting
                chunk = self._ser.read(n if n > 0 else 1)
            except Exception as e:
                raise EscConnectionError(f"serial read failed: {e}") from e
            if chunk:
                self._buf += chunk
                continue
            if time.monotonic() >= deadline:
                return None

    def flush_input(self) -> None:
        self._buf.clear()
        try:
            self._ser.reset_input_buffer()
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        try:  # make sure a final `stop` written just before closing leaves the PC
            self._ser.flush()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._ser.close()
        except Exception:  # noqa: BLE001
            pass


class LineDevice(Protocol):
    """Interface of an in-process device simulator (see :class:`esc_tank.mock.MockDevice`)."""

    def attach(self, sink: Callable[[str], None]) -> None: ...

    def detach(self) -> None: ...

    def write_line(self, line: str) -> None: ...

    def poll(self) -> None: ...


class InProcessTransport(Transport):
    """Connects the protocol to an in-process :class:`LineDevice` (the mock).

    The device pushes output lines into a queue via the sink callback; when no line is
    pending, :meth:`read_line` calls ``device.poll()`` so time-driven behaviour
    (sweeps, watchdog, faults, events) advances even when the host is silent.
    """

    def __init__(self, device: LineDevice, poll_interval: float = 0.005):
        self.device = device
        self._q: queue.Queue[str] = queue.Queue()
        self._poll_interval = poll_interval
        device.attach(self._q.put)

    def inject(self, text: str) -> None:
        """Push raw text as if received (split on newlines; trailing partial kept as a line)."""
        for ln in text.replace("\r", "").split("\n"):
            if ln:
                self._q.put(ln)

    def write_line(self, line: str) -> None:
        self.device.write_line(line)

    def read_line(self, timeout: float) -> str | None:
        deadline = time.monotonic() + timeout
        while True:
            try:
                return self._q.get_nowait()
            except queue.Empty:
                pass
            self.device.poll()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                try:
                    return self._q.get_nowait()
                except queue.Empty:
                    return None
            try:
                return self._q.get(timeout=min(remaining, self._poll_interval))
            except queue.Empty:
                continue

    def flush_input(self) -> None:
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                return

    def close(self) -> None:
        self.device.detach()

    @property
    def description(self) -> str:
        return f"in-process {type(self.device).__name__}"


# --------------------------------------------------------------------------- protocol

EventCallback = Callable[[Event], None]
_CLOSED = "\x00__closed__"


class EscProtocol:
    """Request/response engine on top of a :class:`Transport`.

    * A daemon reader thread pulls lines from the transport. ``!`` events go to
      :attr:`events` (bounded queue, oldest dropped) and to registered callbacks;
      everything else goes to an internal response queue.
    * :meth:`request` is serialised by a re-entrant lock, so the heartbeat thread and
      user threads never interleave a request/response.
    * Every request carries an ``@tag``; status lines with a different tag (late replies
      to an earlier, timed-out request) are discarded together with their data lines.
      If the firmware does not echo tags (detected at connect) untagged status lines are
      accepted instead and the input is flushed after any timeout.

    Event callbacks run on the reader thread: keep them short and never issue commands
    from inside one (that raises ``RuntimeError``); use :attr:`events` instead.
    """

    def __init__(
        self,
        transport: Transport,
        *,
        timeout: float = 1.0,
        use_tags: bool = True,
        event_queue_size: int = 1000,
    ):
        self.transport = transport
        self.timeout = timeout
        self.use_tags = use_tags
        #: True once a tagged status line came back; None until known.
        self.tags_echoed: bool | None = None
        self.events: queue.Queue[Event] = queue.Queue(maxsize=event_queue_size)
        self._callbacks: list[EventCallback] = []
        self._rx: queue.Queue[str] = queue.Queue()
        self._lock = threading.RLock()
        self._tag_n = 0
        self._desync = False
        self._closed = False
        self._error: BaseException | None = None
        #: ``time.monotonic()`` of the last line written (used by the heartbeat).
        self.last_tx = 0.0
        self.stats = {"tx": 0, "rx": 0, "stale": 0, "events": 0, "garbage": 0}
        self._reader = threading.Thread(target=self._read_loop, name="esc-tank-reader", daemon=True)
        self._reader.start()

    # ------------------------------------------------------------------ reader thread
    def _read_loop(self) -> None:
        while not self._closed:
            try:
                line = self.transport.read_line(0.05)
            except BaseException as e:  # noqa: BLE001 - surface to the waiting request
                if not self._closed:
                    log.error("transport failed: %s", e)
                    self._error = e
                    self._rx.put(_CLOSED)
                return
            if line is None:
                continue
            line = line.strip("\r\n")
            if not line.strip():
                continue
            self.stats["rx"] += 1
            if line.startswith("!"):
                self._dispatch_event(line)
            else:
                self._rx.put(line)

    def _dispatch_event(self, line: str) -> None:
        name, _, rest = line[1:].partition(" ")
        kv, _ = parse_kv(rest)
        ev = Event(name=name, kv=kv, raw=line)
        self.stats["events"] += 1
        log.info("event: %s", line)
        while True:
            try:
                self.events.put_nowait(ev)
                break
            except queue.Full:
                try:
                    self.events.get_nowait()
                except queue.Empty:
                    pass
        for cb in list(self._callbacks):
            try:
                cb(ev)
            except Exception:
                log.exception("event callback failed")

    # ------------------------------------------------------------------ public API
    def add_event_callback(self, cb: EventCallback) -> None:
        """Call ``cb(event)`` (on the reader thread) for every ``!`` event."""
        self._callbacks.append(cb)

    def remove_event_callback(self, cb: EventCallback) -> None:
        try:
            self._callbacks.remove(cb)
        except ValueError:
            pass

    def drain_events(self) -> list[Event]:
        """Return and remove all queued events."""
        out: list[Event] = []
        while True:
            try:
                out.append(self.events.get_nowait())
            except queue.Empty:
                return out

    def iter_events(self, timeout: float) -> Iterator[Event]:
        """Yield events as they arrive until ``timeout`` seconds pass without one."""
        while True:
            try:
                yield self.events.get(timeout=timeout)
            except queue.Empty:
                return

    def _next_tag(self) -> str:
        self._tag_n = (self._tag_n + 1) % 0xFFFFFF
        return f"h{self._tag_n:x}"

    def _write(self, line: str) -> None:
        if self._closed:
            raise EscConnectionError("connection closed")
        check_line(line)
        self.transport.write_line(line)
        self.last_tx = time.monotonic()
        self.stats["tx"] += 1

    def _discard_pending(self) -> None:
        while True:
            try:
                ln = self._rx.get_nowait()
            except queue.Empty:
                return
            if ln == _CLOSED:
                self._rx.put(_CLOSED)
                return
            self.stats["stale"] += 1
            log.debug("discarding stale line: %r", ln)

    def write_unchecked(self, line: str) -> None:
        """Write a line without taking the request lock or waiting for a reply.

        Used for emergency ``stop``: the reply is later discarded as stale. Safe to call
        from any thread (the transport serialises writes).
        """
        self._write(line)

    def mark_desync(self) -> None:
        """Note that an unmatched reply may arrive (e.g. after :meth:`write_unchecked`).

        With echoed tags it is filtered by tag anyway; without tag support the input is
        flushed before the next request.
        """
        self._desync = True

    def request(self, line: str, *, timeout: float | None = None) -> Response:
        """Send ``line`` and wait for its status line.

        ``timeout`` is an inactivity timeout: it is restarted by every data line that
        belongs to the reply (so long ``wave``/``list`` dumps don't time out), with an
        overall cap of 10x. Raises :class:`EscError` on ``ERR``,
        :class:`EscTimeoutError` on timeout.
        """
        if threading.current_thread() is self._reader:
            raise RuntimeError("commands cannot be issued from an event callback")
        timeout = self.timeout if timeout is None else timeout
        line = line.strip()  # surrounding whitespace incl. a trailing newline is fine; embedded CR/LF is not
        check_line(line)
        user_tag = None
        if line.startswith("@"):
            user_tag, _, line = line[1:].partition(" ")
            if not _TAG_RE.match(user_tag):
                raise ValueError(f"invalid tag {user_tag!r}")
        command = line
        with self._lock:
            if self._desync:
                # With echoed tags, late replies are filtered by tag (and pending events
                # survive); without tags the only defence is to drop everything pending.
                if not self.tags_echoed:
                    self.transport.flush_input()
                self._desync = False
            self._discard_pending()
            tag = user_tag or (self._next_tag() if self.use_tags else None)
            self._write(f"@{tag} {command}" if tag else command)
            return self._collect(command, tag, timeout)

    def _collect(self, command: str, tag: str | None, timeout: float) -> Response:
        data: list[str] = []
        t0 = time.monotonic()
        deadline = t0 + timeout
        hard_deadline = t0 + 10 * timeout
        while True:
            remaining = min(deadline, hard_deadline) - time.monotonic()
            if remaining <= 0:
                self._desync = True
                raise EscTimeoutError(f"no reply to {command!r} within {timeout:.3g} s")
            try:
                ln = self._rx.get(timeout=remaining)
            except queue.Empty:
                continue
            if ln == _CLOSED:
                self._rx.put(_CLOSED)
                raise EscConnectionError(f"transport closed: {self._error}")
            st = parse_status(ln)
            if st is None:
                data.append(ln)
                deadline = time.monotonic() + timeout
                continue
            if tag is not None:
                if st.tag == tag:
                    self.tags_echoed = True
                elif st.tag is None and not self.tags_echoed:
                    # firmware without tag support: accept, but stay careful
                    if self.tags_echoed is None:
                        log.warning("firmware does not echo @tags; using untagged matching")
                    self.tags_echoed = False
                else:
                    self.stats["stale"] += 1 + len(data)
                    log.debug("discarding stale status %r (+%d data lines)", ln, len(data))
                    data = []
                    continue
            if not st.ok:
                raise make_error(st.code, st.message, command=command)
            kv, bare = parse_kv(st.payload)
            return Response(command=command, payload=st.payload, data=data, tag=st.tag, kv=kv, args=bare)

    def connect(self, *, retries: int = 5, ping_timeout: float = 0.3) -> None:
        """Synchronise with the device: flush garbage, then ``ping`` until ``OK pong``.

        An empty line is sent first so a partial command left in the firmware's line
        buffer is terminated; whatever it answers is flushed.
        """
        with self._lock:
            try:
                self._write("")
            except ValueError:
                pass
            time.sleep(0.05)
            self.transport.flush_input()
            self._discard_pending()
            for attempt in range(1, retries + 1):
                tag = self._next_tag()
                self._write(f"@{tag} ping")
                deadline = time.monotonic() + ping_timeout
                while time.monotonic() < deadline:
                    try:
                        ln = self._rx.get(timeout=max(0.0, deadline - time.monotonic()))
                    except queue.Empty:
                        break
                    if ln == _CLOSED:
                        self._rx.put(_CLOSED)
                        raise EscConnectionError(f"transport closed: {self._error}")
                    st = parse_status(ln)
                    if st is None or not st.ok or "pong" not in st.payload.split():
                        self.stats["garbage"] += 1
                        log.debug("connect: ignoring %r", ln)
                        continue
                    if st.tag == tag:
                        self.tags_echoed = True
                        return
                    if st.tag is None:
                        self.tags_echoed = False
                        log.warning("firmware does not echo @tags; using untagged matching")
                        return
                log.debug("connect: no pong (attempt %d/%d)", attempt, retries)
                time.sleep(0.02 * attempt)
                self.transport.flush_input()
                self._discard_pending()
        raise EscConnectionError(
            f"no 'OK pong' from {self.transport.description} after {retries} attempts "
            "(firmware flashed? correct baud rate? port used by another program?)"
        )

    @property
    def reader_thread(self) -> threading.Thread:
        return self._reader

    def close(self) -> None:
        """Stop the reader thread and close the transport (idempotent).

        Safe to call from any thread, including the reader thread itself (an event
        callback or a finalizer that runs there): the join is skipped in that case.
        Requests still waiting for a reply fail with :class:`EscConnectionError`.
        """
        if self._closed:
            return
        self._closed = True
        if self._error is None:
            self._error = EscConnectionError("connection closed")
        self._rx.put(_CLOSED)  # wake a request waiting in _collect
        if threading.current_thread() is not self._reader:
            self._reader.join(timeout=1.0)
        self.transport.close()

    @property
    def closed(self) -> bool:
        return self._closed
