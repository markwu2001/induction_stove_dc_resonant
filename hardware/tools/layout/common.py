"""Shared helpers for the KiCad layout scripts (run with KiCad's bundled Python:
/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3).

Board-local coordinates: origin at the top-left corner of the board outline,
x right, y down, millimetres.  OX/OY put the board at a convenient place on the
KiCad sheet.
"""
import pcbnew

FM = pcbnew.FromMM
TM = pcbnew.ToMM

OX, OY = 30.0, 30.0          # board origin on the sheet (mm)
BW, BH = 170.0, 120.0        # board outline (mm)

F, B = pcbnew.F_Cu, pcbnew.B_Cu
IN1, IN2 = pcbnew.In1_Cu, pcbnew.In2_Cu


def V(x, y):
    """board-local mm -> sheet VECTOR2I"""
    return pcbnew.VECTOR2I(FM(OX + x), FM(OY + y))


def local(v):
    return TM(v.x) - OX, TM(v.y) - OY


def fp_map(board):
    """atopile_address -> footprint"""
    out = {}
    for f in list(board.GetFootprints()):
        if not hasattr(f, "GetFieldText"):
            f = pcbnew.Cast_to_FOOTPRINT(f)
        out[f.GetFieldText("atopile_address")] = f
    return out


def net(board, name):
    n = board.FindNet(name)
    if n is None:
        raise KeyError(f"net {name!r} not in board")
    return n


def pad_by_num(fp, num):
    for p in fp.Pads():
        if p.GetNumber() == str(num) and p.GetNetname() != "":
            return p
    for p in fp.Pads():
        if p.GetNumber() == str(num):
            return p
    raise KeyError(f"{fp.GetReference()} pad {num}")


def add_track(board, x0, y0, x1, y1, width, layer, netname):
    t = pcbnew.PCB_TRACK(board)
    t.SetStart(V(x0, y0))
    t.SetEnd(V(x1, y1))
    t.SetWidth(FM(width))
    t.SetLayer(layer)
    t.SetNet(net(board, netname))
    board.Add(t)
    return t


def add_via(board, x, y, netname, dia=0.8, drill=0.4):
    v = pcbnew.PCB_VIA(board)
    v.SetPosition(V(x, y))
    v.SetWidth(FM(dia))
    v.SetDrill(FM(drill))
    v.SetViaType(pcbnew.VIATYPE_THROUGH)
    v.SetLayerPair(F, B)
    v.SetNet(net(board, netname))
    board.Add(v)
    return v


def add_zone(board, layer, netname, pts, priority=0, clearance=None, min_w=0.25,
             thermal=True, island_removal=True):
    """polygon zone, pts in board-local mm"""
    z = pcbnew.ZONE(board)
    z.SetLayer(layer)
    z.SetNet(net(board, netname))
    z.SetAssignedPriority(priority)
    z.SetMinThickness(FM(min_w))
    if clearance is not None:
        z.SetLocalClearance(FM(clearance))
    z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL if thermal else pcbnew.ZONE_CONNECTION_FULL)
    z.SetThermalReliefGap(FM(0.3))
    z.SetThermalReliefSpokeWidth(FM(0.5))
    z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS if island_removal else pcbnew.ISLAND_REMOVAL_MODE_NEVER)
    ol = z.Outline()
    ol.NewOutline()
    for x, y in pts:
        ol.Append(FM(OX + x), FM(OY + y))
    board.Add(z)
    return z
