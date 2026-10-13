# induction_stove_dc_resonant

A DC-fed induction stove with a resonant-tank power stage: simulations, test firmware, and host
tools.

The test firmware drives the tank as a split-capacitor half bridge or a (phase-shifted) full
bridge; the topology is a runtime setting (`--topology` in the host scripts), not a reflash.

| Path | What |
|---|---|
| [sim/qspice-v1/](sim/qspice-v1/) | QSPICE model of the split-capacitor half-bridge induction heater |
| [fw/dev_B-G431B-ESC1/](fw/dev_B-G431B-ESC1/) | Test firmware for the ST **B-G431B-ESC1** board: live control of frequency, phase and deadtime, feedback, protection, and a PI loop |
| [host/](host/) | Python package `esc_tank`: serial client, CLI, simulator, and Bode / deadtime / closed-loop scripts |
| [docs/protocol.md](docs/protocol.md) | Serial protocol between firmware and host |
| [docs/research_notes.md](docs/research_notes.md) | Register-level STM32G431 / B-G431B-ESC1 fact sheet with citations, written for the firmware |

## Quick start

```
# firmware (xPack arm-none-eabi-gcc + OpenOCD, pip install cmake ninja)
cd fw/dev_B-G431B-ESC1 && python fw.py flash

# host
pip install -e host[plot]
python host/scripts/hw_selftest.py           # board check without VBUS (gate drivers unpowered)
python -m esc_tank shell                     # interactive
python host/scripts/bode_sweep.py --help     # frequency x deadtime sweeps (optionally with a SCPI scope)
```

Read [fw/dev_B-G431B-ESC1/README.md](fw/dev_B-G431B-ESC1/README.md) (half- and full-bridge wiring,
first power-up checklist, timing conventions, measurement limits) before you connect VBUS.
