"""Minimal Specctra SES importer for KiCad 7 python (ImportSpecctraSES needs a GUI board there).
Replaces ALL tracks/vias of the board by the SES wiring (Freerouting echoes existing copper)."""
import re, pcbnew
from pcbnew import FromMM as mm

LAYER = {"F.Cu": pcbnew.F_Cu, "In1.Cu": pcbnew.In1_Cu, "In2.Cu": pcbnew.In2_Cu, "B.Cu": pcbnew.B_Cu}


def tokens(t):
    return re.findall(r'\(|\)|"[^"]*"|[^\s()]+', t)


def parse(t):
    st = [[]]
    for k in tokens(t):
        if k == "(":
            st.append([])
        elif k == ")":
            x = st.pop(); st[-1].append(x)
        else:
            st[-1].append(k.strip('"'))
    return st[0][0]


def find(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def import_ses(board, path):
    root = parse(open(path).read())
    routes = find(root, "routes")[0]
    res = find(routes, "resolution")[0]
    unit_per_mm = float(res[2]) * 1000.0           # "um 10" -> 10 units per um
    netout = find(routes, "network_out")[0]
    for t in list(board.GetTracks()):
        board.RemoveNative(t)
    nets = {n.GetNetname(): n for n in board.GetNetInfo().NetsByName().values()}
    ntr = nvia = 0
    for net in find(netout, "net"):
        name = net[1]
        ni = nets[name]
        for w in find(net, "wire"):
            for pth in find(w, "path"):
                layer, width = pth[1], float(pth[2])
                pts = [float(v) for v in pth[3:]]
                xy = [(pts[i] / unit_per_mm, -pts[i + 1] / unit_per_mm) for i in range(0, len(pts), 2)]
                for a, b in zip(xy, xy[1:]):
                    if a == b:
                        continue
                    tr = pcbnew.PCB_TRACK(board)
                    tr.SetStart(pcbnew.VECTOR2I(mm(a[0]), mm(a[1]))); tr.SetEnd(pcbnew.VECTOR2I(mm(b[0]), mm(b[1])))
                    tr.SetWidth(int(round(width / unit_per_mm * 1e6))); tr.SetLayer(LAYER[layer]); tr.SetNet(ni)
                    board.Add(tr); ntr += 1
        for v in find(net, "via"):
            m = re.search(r"_(\d+):(\d+)_um", v[1])
            d, dr = int(m.group(1)) / 1000.0, int(m.group(2)) / 1000.0
            x, y = float(v[2]) / unit_per_mm, -float(v[3]) / unit_per_mm
            via = pcbnew.PCB_VIA(board)
            via.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y))); via.SetViaType(pcbnew.VIATYPE_THROUGH)
            via.SetWidth(mm(d)); via.SetDrill(mm(dr)); via.SetNet(ni); via.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
            board.Add(via); nvia += 1
    return ntr, nvia
