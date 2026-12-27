#!/usr/bin/env python3
"""DRC through pcbnew (kicad-cli 7 has no `pcb drc`).  usage: drc.py board.kicad_pcb [report.rpt]"""
import sys, re, collections, pcbnew
b = pcbnew.LoadBoard(sys.argv[1])
b.BuildConnectivity()
rpt = sys.argv[2] if len(sys.argv) > 2 else "/tmp/drc.rpt"
pcbnew.WriteDRCReport(b, rpt, pcbnew.EDA_UNITS_MILLIMETRES, True)
t = open(rpt).read()
sec = re.split(r"\*\* Found (\d+) (.*?) \*\*", t)
cnt = collections.Counter(re.findall(r"^\[(\w+)\]", t, re.M))
print({k: v for k, v in cnt.items()})
m = re.search(r"Found (\d+) unconnected", t)
print("unconnected:", m.group(1) if m else 0)
