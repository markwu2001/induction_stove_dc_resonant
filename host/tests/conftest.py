"""Shared fixtures: an EscTank connected to the in-process MockDevice."""
from __future__ import annotations

import importlib.util
import os
import queue
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest

os.environ.setdefault("MPLBACKEND", "Agg")

HOST = Path(__file__).resolve().parents[1]
if str(HOST) not in sys.path:  # allow running without `pip install -e host`
    sys.path.insert(0, str(HOST))

from esc_tank import EscTank  # noqa: E402
from esc_tank.mock import MockConfig  # noqa: E402
from esc_tank.protocol import Transport  # noqa: E402


@pytest.fixture
def mock_cfg() -> MockConfig:
    return MockConfig(time_scale=5.0)


@pytest.fixture
def dev(mock_cfg: MockConfig) -> Iterator[EscTank]:
    with EscTank.open(mock=True, mock_config=mock_cfg) as d:
        yield d


def load_script(name: str) -> ModuleType:
    """Import host/scripts/<name>.py as a module."""
    path = HOST / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"script_{name}", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ScriptedTransport(Transport):
    """Transport whose replies come from ``responder(line) -> list[str]``.

    With ``delay`` > 0 replies are delivered from a background thread after that many
    seconds (to provoke interleaving if the protocol lock were missing).
    """

    def __init__(self, responder: Callable[[str], list[str]], delay: float = 0.0):
        self.responder = responder
        self.delay = delay
        self.q: queue.Queue[str] = queue.Queue()
        self.written: list[str] = []

    def write_line(self, line: str) -> None:
        self.written.append(line)
        out = self.responder(line)
        if self.delay:
            def later() -> None:
                time.sleep(self.delay)
                for ln in out:
                    self.q.put(ln)
            threading.Thread(target=later, daemon=True).start()
        else:
            for ln in out:
                self.q.put(ln)

    def read_line(self, timeout: float) -> str | None:
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None

    def flush_input(self) -> None:
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                return

    def close(self) -> None:
        pass


def split_tag(line: str) -> tuple[str | None, str]:
    if line.startswith("@"):
        tag, _, rest = line[1:].partition(" ")
        return tag, rest
    return None, line
