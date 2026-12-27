"""Snap dangling track ends to the nearest same-net pad (fixes router/pad-offset leftovers)."""
import sys, pcbnew
from pcbnew import FromMM as mm, ToMM
src, dst = sys.argv[1], sys.argv[2]
b = pcbnew.LoadBoard(src); b.BuildConnectivity()
tracks = [t for t in b.GetTracks() if t.GetClass() == "PCB_TRACK"]
ends = {}
for t in tracks:
    for p in (t.GetStart(), t.GetEnd()):
        ends.setdefault((p.x, p.y, t.GetLayer(), t.GetNetCode()), []).append(t)
def touches(t, p):
    return any(pad.GetNetCode() == t.GetNetCode() and pad.IsOnLayer(t.GetLayer()) and pad.HitTest(p) for fp in b.GetFootprints() for pad in fp.Pads()) \
        or any(v.GetNetCode()==t.GetNetCode() and v.HitTest(p) for v in b.GetTracks() if v.GetClass()=="PCB_VIA")
n = 0
for (x, y, l, nc), ts in list(ends.items()):
    if len(ts) > 1: continue
    t = ts[0]; p = pcbnew.VECTOR2I(x, y)
    if touches(t, p): continue
    best = None
    for fp in b.GetFootprints():
        for pad in fp.Pads():
            if pad.GetNetCode() != nc or not pad.IsOnLayer(l): continue
            d = ToMM((pad.GetPosition() - p).EuclideanNorm())
            if d < 1.5 and (best is None or d < best[0]): best = (d, pad)
    if best:
        s = pcbnew.PCB_TRACK(b); s.SetStart(p); s.SetEnd(best[1].GetPosition())
        s.SetLayer(l); s.SetWidth(t.GetWidth()); s.SetNetCode(nc); b.Add(s); n += 1
print("snapped", n)
pcbnew.SaveBoard(dst, b)
import os; sys.path.insert(0, os.path.dirname(__file__)); import proj
proj.write_pro(dst.replace(".kicad_pcb", ".kicad_pro"))
