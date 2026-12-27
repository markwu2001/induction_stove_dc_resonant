"""Escape vias for hard U5 pins: tries candidate via spots per pin, keeps the first one that adds no DRC error.
usage: /usr/bin/python3 dogbone.py in.kicad_pcb out.kicad_pcb"""
import sys, os, re, shutil, pcbnew
from pcbnew import FromMM as mm, ToMM, VECTOR2I
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); import proj
src, dst = sys.argv[1], sys.argv[2]
W = "/tmp/db_work.kicad_pcb"
def score(path):
    d = src.replace(".kicad_pcb", ".kicad_dru"); e = path.replace(".kicad_pcb", ".kicad_dru")
    if os.path.exists(d) and os.path.abspath(d) != os.path.abspath(e): shutil.copy(d, e)
    b = pcbnew.LoadBoard(path); b.BuildConnectivity(); r = "/tmp/db_drc.rpt"
    if os.path.exists(r): os.remove(r)
    pcbnew.WriteDRCReport(b, r, pcbnew.EDA_UNITS_MILLIMETRES, True); t = open(r).read()
    return sum(len(re.findall(r"^\[%s\]" % k, t, re.M)) for k in ("clearance", "shorting_items", "hole_clearance", "copper_edge_clearance", "hole_to_hole", "via_dangling"))
# pin -> (net, direction unit vector, candidate stub lengths)
PINS = {"44": ("UART_TX", (0, -1)), "45": ("UART_RX", (0, -1)), "46": ("BOOT0", (0, -1)), "8": ("IS_HA", (-1, 0)), "9": ("IS_HB", (-1, 0)), "36": ("SWDIO", (1, 0))}
b0 = pcbnew.LoadBoard(src)
for t in list(b0.GetTracks()):
    if t.GetNetname() in {v[0] for v in PINS.values()}: b0.RemoveNative(t)
pcbnew.SaveBoard(W, b0); proj.write_pro(W.replace(".kicad_pcb", ".kicad_pro"))
cur = W; base = score(cur); print("base errors", base)
u = b0.FindFootprintByReference("U5")
for pn, (net, d) in PINS.items():
    p = u.FindPadByNumber(pn); px, py = ToMM(p.GetPosition().x), ToMM(p.GetPosition().y)
    placed = False
    for L in (0.7, 0.9, 1.1, 1.3, 1.6, 2.0, 2.5):
        for lat in (0, 0.25, -0.25, 0.5, -0.5):
            vx, vy = px + d[0] * L + (lat if d[0] == 0 else 0), py + d[1] * L + (lat if d[1] == 0 else 0)
            b = pcbnew.LoadBoard(cur); nt = b.FindNet(net)
            t = pcbnew.PCB_TRACK(b); t.SetStart(VECTOR2I(mm(px), mm(py))); t.SetEnd(VECTOR2I(mm(vx), mm(vy))); t.SetWidth(mm(0.2)); t.SetLayer(pcbnew.F_Cu); t.SetNet(nt); b.Add(t)
            v = pcbnew.PCB_VIA(b); v.SetPosition(VECTOR2I(mm(vx), mm(vy))); v.SetViaType(pcbnew.VIATYPE_THROUGH); v.SetWidth(mm(0.4)); v.SetDrill(mm(0.2)); v.SetNet(nt); v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu); b.Add(v)
            pcbnew.SaveBoard("/tmp/db_try.kicad_pcb", b); proj.write_pro("/tmp/db_try.kicad_pro")
            sc = score("/tmp/db_try.kicad_pcb")
            if sc <= base:
                shutil.copy("/tmp/db_try.kicad_pcb", "/tmp/db_ok.kicad_pcb"); proj.write_pro("/tmp/db_ok.kicad_pro"); cur = "/tmp/db_ok.kicad_pcb"; placed = True
                print("pin", pn, net, "via at", round(vx, 2), round(vy, 2)); break
        if placed: break
    if not placed: print("pin", pn, net, "NO free spot")
shutil.copy(cur, dst); proj.write_pro(dst.replace(".kicad_pcb", ".kicad_pro"))
