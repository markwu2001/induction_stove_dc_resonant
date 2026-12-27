#!/usr/bin/env python3
"""Export the schematic netlist with kicad-cli and (a) diff it against design.py, (b) diff it against the PCB.
usage: verify_netlist.py [out_dir]   (PCB check needs /usr/bin/python3 with pcbnew: use --pcb flag via verify_pcb below)"""
import os, sys, subprocess, re, collections
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import design
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "out")


def sexp(t):
    tok = re.findall(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()]+', t)
    stack = [[]]
    for k in tok:
        if k == '(':
            stack.append([])
        elif k == ')':
            x = stack.pop(); stack[-1].append(x)
        else:
            stack[-1].append(k.strip('"'))
    return stack[0][0]


subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr", "-o", "/tmp/_esc2.net",
                os.path.join(OUT, "esc2.kicad_sch")], check=True, capture_output=True)
t = sexp(open("/tmp/_esc2.net").read())
nets = {}
for el in t:
    if isinstance(el, list) and el and el[0] == "nets":
        for n in el[1:]:
            name = [x for x in n if isinstance(x, list) and x[0] == "name"][0][1]
            nodes = {(x[1][1], x[2][1]) for x in n if isinstance(x, list) and x[0] == "node" for x in [x]}
            nets[name] = nodes
want = collections.defaultdict(set)
for p in design.PARTS:
    for pad, net in p["pins"].items():
        want[net].add((p["ref"], pad))
bad = 0
for n in sorted(set(want) | {k for k in nets if not k.startswith("unconnected-")}):
    nn = n if n in nets else "/" + n
    a, b = want.get(n, set()), nets.get(nn, nets.get(n, set()))
    if a != b:
        bad += 1
        print("MISMATCH", n, "design-only:", sorted(a - b)[:6], "sch-only:", sorted(b - a)[:6])
print("nets in design: %d  in schematic netlist: %d  mismatches: %d" % (len(want), len(nets), bad))
