"""Host library for the esc-tank firmware (B-G431B-ESC1 resonant-tank test rig).

Quick start::

    from esc_tank import EscTank
    with EscTank.open() as dev:          # or EscTank.open(mock=True)
        dev.apply_baseline()             # known-safe open-loop state
        dev.set(freq=30e3, dt_hs=300, dt_ls=300)
        dev.start()
        print(dev.wait_settled())

See ``host/README.md`` and ``docs/protocol.md``.
"""
from .device import (
    SAFE_BASELINE,
    EscMeasurementError,
    EscResetError,
    EscTank,
    Fundamental,
    ParamInfo,
    Wave,
    find_port,
    fit_fundamental,
)
from .protocol import (
    ERR_NAMES,
    EscConnectionError,
    EscError,
    EscFaultError,
    EscProtocol,
    EscTimeoutError,
    Event,
    InProcessTransport,
    Response,
    SerialTransport,
    Transport,
)

__version__ = "0.1.0"

__all__ = [
    "ERR_NAMES",
    "SAFE_BASELINE",
    "EscConnectionError",
    "EscError",
    "EscFaultError",
    "EscMeasurementError",
    "EscProtocol",
    "EscResetError",
    "EscTank",
    "EscTimeoutError",
    "Event",
    "Fundamental",
    "InProcessTransport",
    "ParamInfo",
    "Response",
    "SerialTransport",
    "Transport",
    "Wave",
    "__version__",
    "find_port",
    "fit_fundamental",
]
