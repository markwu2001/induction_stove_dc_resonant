#!/usr/bin/env python3
"""Full BOM from an atopile-generated .kicad_pcb.

atopile 0.15's own BOM groups by LCSC number, so every part without an LCSC
number (most parts here, see tools/gen_parts.py) collapses into one line.
This script reads the footprint properties written by `ato build` and groups
by (manufacturer, part number, value, footprint) instead.

Usage: python3 tools/pcb_bom.py elec/layout/default/default.kicad_pcb > elec/bom/default_bom.csv
"""

import csv
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from sexp import find, parse  # noqa: E402


def natural(s):
    import re

    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def main(path):
    pcb = parse(Path(path).read_text())
    groups = defaultdict(list)
    for fp in find(pcb, "footprint"):
        props = {p[1]: p[2] for p in find(fp, "property")}
        key = (
            props.get("Manufacturer", ""),
            props.get("Partnumber", ""),
            props.get("Value", ""),
            str(fp[1]).split(":")[-1],
            props.get("LCSC", ""),
        )
        groups[key].append((props.get("Reference", "?"), props.get("atopile_address", "")))
    w = csv.writer(sys.stdout)
    w.writerow(["Qty", "Designators", "Manufacturer", "Partnumber", "Value", "Footprint", "LCSC", "Example address"])
    for key in sorted(groups, key=lambda k: (k[1] == "DNP", k[0], k[1], k[2])):
        refs = sorted(groups[key], key=lambda r: natural(r[0]))
        w.writerow([len(refs), " ".join(r[0] for r in refs), *key[:4], key[4], refs[0][1]])


if __name__ == "__main__":
    main(sys.argv[1])
