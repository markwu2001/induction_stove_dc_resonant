import sys, pcbnew
from pcbnew import ToMM
b = pcbnew.LoadBoard(sys.argv[1])
POW = {"VBUS","SW_A","SW_B","VD_HA","VD_HB","SRC_LA","SRC_LB","X_A","TANK_A","TANK_B"}
for z in b.Zones():
    if z.GetNetname() not in POW: continue
    l = z.GetLayer(); bb = z.GetBoundingBox()
    ncut = {}
    for t in b.GetTracks():
        if t.GetNetname() == z.GetNetname() or t.GetNetname() in ("GND",): continue
        if t.GetClass()=="PCB_TRACK" and t.GetLayer()!=l: continue
        if t.GetClass()=="PCB_VIA" and not t.IsOnLayer(l): continue
        if z.Outline().Collide(t.GetPosition() if t.GetClass()=="PCB_VIA" else t.GetStart(), 0) or (t.GetClass()=="PCB_TRACK" and z.Outline().Collide(t.GetEnd(),0)):
            ncut[t.GetNetname()] = ncut.get(t.GetNetname(),0)+1
    fa = z.GetFilledPolysList(l); print(z.GetNetname(), b.GetLayerName(l), "islands", fa.OutlineCount(), "cutters", ncut)
