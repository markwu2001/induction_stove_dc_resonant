#!/usr/bin/env python3
"""Transactional hand fixes on the routed board: each step is kept only if DRC (opens + errors) does not get worse.
usage: /usr/bin/python3 fix.py in.kicad_pcb out.kicad_pcb"""
import sys, os, re, shutil, pcbnew
from pcbnew import FromMM as mm, ToMM, VECTOR2I
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); import proj
src, dst = sys.argv[1], sys.argv[2]
TMP = "/tmp/fix_work.kicad_pcb"
def score(path):
    d = src.replace(".kicad_pcb", ".kicad_dru"); e = path.replace(".kicad_pcb", ".kicad_dru")
    if os.path.exists(d) and os.path.abspath(d) != os.path.abspath(e): shutil.copy(d, e)
    b = pcbnew.LoadBoard(path); b.BuildConnectivity()
    r = "/tmp/fix_drc.rpt"
    if os.path.exists(r): os.remove(r)
    pcbnew.WriteDRCReport(b, r, pcbnew.EDA_UNITS_MILLIMETRES, True)
    t = open(r).read()
    m = re.search(r"Found (\d+) unconnected", t); un = int(m.group(1)) if m else 0
    bad = sum(len(re.findall(r"^\[%s\]" % k, t, re.M)) for k in ("clearance", "shorting_items", "hole_clearance", "via_dangling", "track_dangling", "copper_edge_clearance", "annular_width", "hole_to_hole", "solder_mask_bridge"))
    return un, bad
def net(b, n): return b.FindNet(n)
def track(b, n, layer, pts, w=0.2):
    for a, c in zip(pts, pts[1:]):
        t = pcbnew.PCB_TRACK(b); t.SetStart(VECTOR2I(mm(a[0]), mm(a[1]))); t.SetEnd(VECTOR2I(mm(c[0]), mm(c[1])))
        t.SetWidth(mm(w)); t.SetLayer(layer); t.SetNet(net(b, n)); b.Add(t)
def via(b, n, x, y, d=0.6, dr=0.3):
    v = pcbnew.PCB_VIA(b); v.SetPosition(VECTOR2I(mm(x), mm(y))); v.SetViaType(pcbnew.VIATYPE_THROUGH)
    v.SetWidth(mm(d)); v.SetDrill(mm(dr)); v.SetNet(net(b, n)); v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu); b.Add(v)
def rect_zone(b, n, layer, r, prio=3):
    z = pcbnew.ZONE(b); z.SetLayer(layer); z.SetNet(net(b, n)); z.SetAssignedPriority(prio)
    z.SetLocalClearance(mm(0.25)); z.SetMinThickness(mm(0.2)); z.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
    o = z.Outline(); o.NewOutline()
    for x, y in ((r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])): o.Append(mm(x), mm(y))
    b.Add(z)
def remove(b, pred):
    n = 0
    for t in list(b.GetTracks()):
        if pred(t): b.RemoveNative(t); n += 1
    return n
def seg(t): return [round(ToMM(v), 2) for v in (t.GetStart().x, t.GetStart().y, t.GetEnd().x, t.GetEnd().y)]
def isseg(t, nm, layer, c): return t.GetClass() == "PCB_TRACK" and t.GetNetname() == nm and t.GetLayer() == layer and all(abs(a - b_) < 0.02 for a, b_ in zip(seg(t), c))
def refill(b):
    b.BuildConnectivity(); pcbnew.ZONE_FILLER(b).Fill(b.Zones())

def s_islands(b):
    for z in b.Zones(): z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
def s_swa_bridge(b):
    rect_zone(b, "SW_A", pcbnew.In2_Cu, (30.5, 23.5, 46.0, 25.6)); rect_zone(b, "SW_B", pcbnew.In2_Cu, (71.5, 23.5, 87.0, 25.6))
def s_xa_via(b): via(b, "X_A", 19.5, 57.8)
def s_vd_ha(b):
    remove(b, lambda t: isseg(t, "VBUS", pcbnew.F_Cu, (45.24, 13.28, 45.24, 14.22)) or isseg(t, "VBUS", pcbnew.F_Cu, (45.24, 14.22, 42.0, 17.46)))
    via(b, "VBUS", 41.2, 17.46); via(b, "VBUS", 46.2, 12.73); track(b, "VBUS", pcbnew.B_Cu, [(41.2, 17.46), (46.2, 12.73)], 0.5)
def s_uv(b):
    remove(b, lambda t: t.GetClass() == "PCB_TRACK" and t.GetNetname() == "UVLO" and t.GetLayer() == pcbnew.F_Cu and 69.5 < ToMM(t.GetStart().x) <= 71.6 and 9 < ToMM(t.GetStart().y) < 16)
    track(b, "UVLO", pcbnew.F_Cu, [(71.5, 9.54), (70.15, 9.54), (70.15, 11.0), (64.01, 11.0)])
    track(b, "UVLO", pcbnew.F_Cu, [(71.5, 15.225), (70.15, 15.225), (70.15, 11.0)])
    track(b, "VBUS", pcbnew.F_Cu, [(71.5, 12.4625), (73.6, 12.4625), (73.6, 7.0)], 0.5)
def s_vbus_frag(b): via(b, "VBUS", 81.1, 13.15)
STEPS = [("VBUS fragment via", s_vbus_frag), ("islands", s_islands), ("SW_A/SW_B inner bridge", s_swa_bridge), ("X_A via", s_xa_via), ("VD_HA VBUS feed on B.Cu", s_vd_ha), ("R_UV1/UVLO", s_uv)]
if len(sys.argv) > 3: STEPS = [s for s in STEPS if s[0] in sys.argv[3:]]
cur = src
base = score(cur); print("start", base)
for name, fn in STEPS:
    b = pcbnew.LoadBoard(cur); fn(b); refill(b)
    pcbnew.SaveBoard(TMP, b); proj.write_pro(TMP.replace(".kicad_pcb", ".kicad_pro"))
    sc = score(TMP)
    if sum(sc) <= sum(base) and sc[0] <= base[0]:
        print("KEEP ", name, base, "->", sc); shutil.copy(TMP, "/tmp/fix_ok.kicad_pcb"); proj.write_pro("/tmp/fix_ok.kicad_pro"); cur = "/tmp/fix_ok.kicad_pcb"; base = sc
        if os.path.exists(src.replace(".kicad_pcb", ".kicad_dru")): shutil.copy(src.replace(".kicad_pcb", ".kicad_dru"), "/tmp/fix_ok.kicad_dru")
    else: print("REVERT", name, base, "->", sc)
shutil.copy(cur, dst); proj.write_pro(dst.replace(".kicad_pcb", ".kicad_pro"))
print("final", base)
