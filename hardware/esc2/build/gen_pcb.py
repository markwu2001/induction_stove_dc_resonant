#!/usr/bin/env python3
"""Generate esc2.kicad_pcb from design.py (netlist) + placement + power copper.

Run with the system python that has pcbnew (KiCad 7):  /usr/bin/python3 gen_pcb.py
Outputs ../out/esc2.kicad_pcb (unrouted signals, filled power zones).
"""
import os, sys, json, math
import pcbnew
from pcbnew import FromMM as mm, ToMM
from shapely.geometry import box, Polygon, Point, MultiPolygon
from shapely.ops import unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import design
from placement import PLACE, ROT, FLIP, BOARD_W, BOARD_H, ZONES, STITCH, HOLES, TRACKS

OUT = os.path.join(HERE, "..", "out")
STOCK = "/usr/share/kicad/footprints"
LIB = os.path.join(HERE, "..", "lib")

board = pcbnew.BOARD()
ds = board.GetDesignSettings()
board.SetCopperLayerCount(4)
F, I1, I2, B = pcbnew.F_Cu, pcbnew.In1_Cu, pcbnew.In2_Cu, pcbnew.B_Cu
LAYERS = {"F": F, "L2": I1, "L3": I2, "B": B}
board.SetLayerName(I1, "In1.Cu")
board.SetLayerName(I2, "In2.Cu")

# ---- nets
nets = {}
for n in design.NETS:
    ni = pcbnew.NETINFO_ITEM(board, n)
    board.Add(ni)
    nets[n] = ni


def fp_load(fp):
    lib, name = fp.split(":")
    path = os.path.join(LIB, "esc2.pretty") if lib == "esc2" else os.path.join(STOCK, lib + ".pretty")
    f = pcbnew.FootprintLoad(path, name)
    if f is None:
        raise SystemExit("footprint not found: " + fp)
    return f


placed = {}
for p in design.PARTS:
    f = fp_load(p["fp"])
    f.SetReference(p["ref"])
    f.SetValue(p["value"])
    for pad in f.Pads():
        num = pad.GetNumber()
        if num in p["pins"]:
            pad.SetNet(nets[p["pins"][num]])
        elif num == "" or num is None:
            pass
    if p["sym"] == "MCU":
        pass
    x, y = PLACE[p["ref"]]
    f.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
    f.SetOrientationDegrees(ROT.get(p["ref"], 0))
    if p["ref"] in FLIP:
        f.Flip(f.GetPosition(), True)
    if p["dnp"]:
        f.SetDNP(True) if hasattr(f, "SetDNP") else None
    # tidy text
    for t in (f.Reference(), f.Value()):
        t.SetTextSize(pcbnew.VECTOR2I(mm(0.8), mm(0.8)))
        t.SetTextThickness(mm(0.12))
    f.Value().SetVisible(False)
    f.SetField("MPN", p["mpn"]) if hasattr(f, "SetField") else None
    board.Add(f)
    placed[p["ref"]] = f

# EP pad of the MCU / LM5164: single-net already via pins ("49"/"9"); unlisted pads stay netless


# ---- board outline
def edge(x0, y0, x1, y1):
    s = pcbnew.PCB_SHAPE(board)
    s.SetShape(pcbnew.SHAPE_T_SEGMENT)
    s.SetLayer(pcbnew.Edge_Cuts)
    s.SetStart(pcbnew.VECTOR2I(mm(x0), mm(y0)))
    s.SetEnd(pcbnew.VECTOR2I(mm(x1), mm(y1)))
    s.SetWidth(mm(0.1))
    board.Add(s)


R_ = 2.0


def arc(cx, cy, a0):
    s = pcbnew.PCB_SHAPE(board)
    s.SetShape(pcbnew.SHAPE_T_ARC)
    s.SetLayer(pcbnew.Edge_Cuts)
    a1 = a0 + 90
    start = (cx + R_ * math.cos(math.radians(a0)), cy + R_ * math.sin(math.radians(a0)))
    mid = (cx + R_ * math.cos(math.radians(a0 + 45)), cy + R_ * math.sin(math.radians(a0 + 45)))
    end = (cx + R_ * math.cos(math.radians(a1)), cy + R_ * math.sin(math.radians(a1)))
    s.SetArcGeometry(pcbnew.VECTOR2I(mm(start[0]), mm(start[1])), pcbnew.VECTOR2I(mm(mid[0]), mm(mid[1])),
                     pcbnew.VECTOR2I(mm(end[0]), mm(end[1])))
    s.SetWidth(mm(0.1))
    board.Add(s)


W, H = BOARD_W, BOARD_H
edge(R_, 0, W - R_, 0); edge(W, R_, W, H - R_); edge(W - R_, H, R_, H); edge(0, H - R_, 0, R_)
arc(W - R_, R_, 270); arc(W - R_, H - R_, 0); arc(R_, H - R_, 90); arc(R_, R_, 180)

for (hx, hy) in HOLES:
    f = pcbnew.FootprintLoad(os.path.join(STOCK, "MountingHole.pretty"), "MountingHole_3.2mm_M3_Pad_Via")
    f.SetReference("H%d" % (HOLES.index((hx, hy)) + 1))
    f.SetPosition(pcbnew.VECTOR2I(mm(hx), mm(hy)))
    for pad in f.Pads():
        pad.SetNet(nets["GND"])
    f.Reference().SetVisible(False)
    f.Value().SetVisible(False)
    board.Add(f)

# ---- net classes live in the .kicad_pro written at the end (KiCad 7 python cannot set them)
ds.m_MinClearance = mm(0.127)
ds.m_TrackMinWidth = mm(0.127)
ds.m_ViasMinSize = mm(0.4)
ds.m_MinThroughDrill = mm(0.2)
ds.m_CopperEdgeClearance = mm(0.3)
ds.m_HoleToHoleMin = mm(0.25)
ds.m_ViasMinAnnulus = mm(0.1)
ds.m_MinResolvedSpokes = 2


# ---- copper zones / pours
def poly_of(geom):
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    return [geom]


def make_zone(net, layer, geom, prio=1, min_w=0.2, clr=None, conn_full=True):
    for g in poly_of(geom):
        z = pcbnew.ZONE(board)
        z.SetLayer(LAYERS[layer])
        z.SetNet(nets[net])
        z.SetAssignedPriority(prio)
        z.SetMinThickness(mm(min_w))
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL if conn_full else pcbnew.ZONE_CONNECTION_THERMAL)
        z.SetThermalReliefGap(mm(0.2)); z.SetThermalReliefSpokeWidth(mm(0.3))
        if clr is not None:
            z.SetLocalClearance(mm(clr))
        ol = z.Outline()
        ol.NewOutline()
        for (x, y) in list(g.exterior.coords)[:-1]:
            ol.Append(mm(x), mm(y))
        z.SetIsFilled(False)
        board.Add(z)


def rects(lst):
    return unary_union([box(*r) for r in lst])


for zd in ZONES:
    make_zone(zd["net"], zd["layer"], rects(zd["rects"]), zd.get("prio", 2), zd.get("min_w", 0.2), zd.get("clr"))

# full planes
full = box(0.5, 0.5, W - 0.5, H - 0.5)
make_zone("GND", "L2", full, prio=0, min_w=0.2)
make_zone("GND", "B", full, prio=0, min_w=0.2)
# (no GND fill on L3: leaves the layer free for signal routing)


# ---- manual tracks
def pt(p):
    if isinstance(p[0], str):
        pad = [x for x in placed[p[0]].Pads() if x.GetNumber() == p[1]][0]
        return ToMM(pad.GetPosition().x), ToMM(pad.GetPosition().y)
    return p


for net, lay, w, pts in TRACKS:
    pp = [pt(p) for p in pts]
    for a, b2 in zip(pp, pp[1:]):
        t = pcbnew.PCB_TRACK(board)
        t.SetStart(pcbnew.VECTOR2I(mm(a[0]), mm(a[1]))); t.SetEnd(pcbnew.VECTOR2I(mm(b2[0]), mm(b2[1])))
        t.SetWidth(mm(w)); t.SetLayer(LAYERS[lay]); t.SetNet(nets[net])
        board.Add(t)

# ---- stitching vias (power nets between layers)
def pad_keepouts():
    shapes = []
    for ref, f in placed.items():
        for pad in f.Pads():
            bb = pad.GetBoundingBox()
            shapes.append((pad.GetNetname(), box(ToMM(bb.GetLeft()), ToMM(bb.GetTop()), ToMM(bb.GetRight()), ToMM(bb.GetBottom())),
                           pad.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH)))
    return shapes


KO = pad_keepouts()
vias_added = []


def add_via(net, x, y, d=0.6, drill=0.3):
    v = pcbnew.PCB_VIA(board)
    v.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
    v.SetViaType(pcbnew.VIATYPE_THROUGH)
    v.SetWidth(mm(d)); v.SetDrill(mm(drill))
    v.SetNet(nets[net])
    v.SetLayerPair(F, B)
    board.Add(v)
    vias_added.append((net, x, y, d))


for st in STITCH:
    # st: net, rects (area), pitch, margin
    area = rects(st["rects"])
    pitch = st.get("pitch", 2.0)
    x0, y0, x1, y1 = area.bounds
    xs = x0 + 0.5 * pitch
    gx = xs
    cand = []
    while gx < x1:
        gy = y0 + 0.5 * pitch
        while gy < y1:
            p = Point(gx, gy)
            if area.contains(p.buffer(0.45)):
                ok = True
                for (net, shp, th) in KO:
                    if th and shp.distance(p) < 1.0:
                        ok = False
                        break
                    if net == st["net"] and not th:
                        continue
                    if net == st["net"]:
                        continue
                    if shp.distance(p) < 0.30 + 0.3 + 0.15:
                        ok = False
                        break
                for (n2, x, y, d) in vias_added:
                    if (n2 != st["net"]) and math.hypot(x - gx, y - gy) < 1.2:
                        ok = False
                    elif math.hypot(x - gx, y - gy) < 0.9:
                        ok = False
                if ok:
                    add_via(st["net"], gx, gy)
            gy += pitch
        gx += pitch

# ---- save unfilled, write project, reload (gives the board a project), then fill
os.makedirs(OUT, exist_ok=True)
pcb = os.path.join(OUT, "esc2.kicad_pcb")
pcbnew.SaveBoard(pcb, board)
board = pcbnew.LoadBoard(pcb)
board.BuildConnectivity()
filler = pcbnew.ZONE_FILLER(board)
filler.Fill(board.Zones())
pcbnew.SaveBoard(pcb, board)
import proj
proj.write_pro(os.path.join(OUT, "esc2.kicad_pro"))
proj.write_dru(os.path.join(OUT, "esc2.kicad_dru"))
print("saved", pcb, "footprints", len(placed), "vias", len(vias_added))
