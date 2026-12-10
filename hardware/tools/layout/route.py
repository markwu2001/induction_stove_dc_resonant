#!/usr/bin/env python3
"""Stage 3: copper.  usage (KiCad python): route.py <board.kicad_pcb> [--no-fill]

1. power copper by hand-placed rectangles (VBUS / SW_A / SW_B / BAT_* pours, GND vias to the
   solid In1 plane directly under the GaN legs),
2. GND stubs: every other SMD GND pad gets a short stub + via to the In1 / B.Cu GND planes,
3. a small grid autorouter (pure python: KiCad's python has no numpy) for everything else on
   F.Cu / In2.Cu / B.Cu, three track classes: thin (0.2 mm), wide (0.4 mm gate / rails) and
   tank (2 mm, 2.5 mm clearance),
4. zone fill.

Idempotent: tracks, vias and zones are deleted first.  Placement must have been run.
Nothing here is a substitute for review: see hardware/README.md "Layout status".
"""
import fnmatch
import heapq
import math
import os
import sys
import time
from array import array
from collections import defaultdict

import pcbnew

from common import BH, BW, FM, OX, OY, TM, V, add_zone, fp_map, net

F, IN1, IN2, B = pcbnew.F_Cu, pcbnew.In1_Cu, pcbnew.In2_Cu, pcbnew.B_Cu
LAYERS = [F, IN2, B]                      # routing layers (In1 is the GND plane)
BUS_NETS = {"VBUS", "SW_A", "SW_B", "BAT_RAW", "BAT_FUSED"}
TANK_NETS = {"CAP_HI", "CAP_LO_COIL1", "TANK_B", "TANK_A_HALL"}
GATE_PAT = ("HON", "HOFF", "LON", "LOFF", "*-G", "*-G-1", "G", "*driver-H*", "*driver-L*")
RAILS = {"12V", "5V2_GATE", "3V3", "3V3A"}
CLR = 0.2
VIA_SIG = (0.4, 0.2, 1)      # diameter, drill, via_ok clearance check in grid cells (0.1 mm)
VIA_PWR = (0.6, 0.3, 2)
POWER_VIA_NETS = BUS_NETS | TANK_NETS | {"12V", "5V2_GATE"}


def via_spec(name):
    return VIA_PWR if name in POWER_VIA_NETS else VIA_SIG


# GaN leg rule areas (also made into KiCad rule areas): inside them bus-net clearance is relaxed to 0.2 mm
LEG_OY = {"A": 0.0, "B": 27.5}
GAN_BOXES = {f"GaN_{k}": (81.0, 9.0 + oy, 93.0, 29.0 + oy) for k, oy in LEG_OY.items()}


def in_gan(r):
    return any(b[0] - 0.01 <= r[0] and r[2] <= b[2] + 0.01 and b[1] - 0.01 <= r[1] and r[3] <= b[3] + 0.01
               for b in GAN_BOXES.values())


def clr_of(name):
    if name in TANK_NETS:
        return 2.5
    if name in BUS_NETS:
        return 0.6
    return CLR


# ---------------------------------------------------------------------------- items
class Item:
    __slots__ = ("layers", "r", "net", "clr")

    def __init__(self, layers, r, net_id, clr):
        self.layers, self.r, self.net, self.clr = layers, r, net_id, clr


class Grid:
    """occupancy grid: per layer an array of net ids (0 free, -1 blocked for all)."""

    def __init__(self, res, clr, hw, name):
        self.res, self.clr, self.hw, self.name = res, clr, hw, name
        self.nx, self.ny = int(BW / res) + 1, int(BH / res) + 1
        self.cells = [array("h", [0]) * (self.nx * self.ny) for _ in LAYERS]
        self.w = 2 * hw

    def stamp(self, it):
        infl = max(it.clr, self.clr) + self.hw + self.res / 2 - 1e-6
        x0, y0, x1, y1 = it.r
        i0 = max(0, math.ceil((x0 - infl) / self.res))
        i1 = min(self.nx - 1, math.floor((x1 + infl) / self.res))
        j0 = max(0, math.ceil((y0 - infl) / self.res))
        j1 = min(self.ny - 1, math.floor((y1 + infl) / self.res))
        n = it.net
        for li in it.layers:
            c = self.cells[li]
            for j in range(j0, j1 + 1):
                base = j * self.nx
                for i in range(i0, i1 + 1):
                    v = c[base + i]
                    if v == 0 or v == n:
                        c[base + i] = n
                    elif v != -1:
                        c[base + i] = -1

    def cell_xy(self, i, j):
        return i * self.res, j * self.res

    def to_cell(self, x, y):
        return int(round(x / self.res)), int(round(y / self.res))

    def rect_cells(self, r, li):
        x0, y0, x1, y1 = r
        out = []
        for j in range(max(0, math.ceil(y0 / self.res - 1e-9)), min(self.ny - 1, math.floor(y1 / self.res + 1e-9)) + 1):
            for i in range(max(0, math.ceil(x0 / self.res - 1e-9)), min(self.nx - 1, math.floor(x1 / self.res + 1e-9)) + 1):
                out.append((li * self.ny + j) * self.nx + i)
        return out


# ---------------------------------------------------------------------------- board model
class Model:
    def __init__(self, board):
        self.b = board
        self.fps = fp_map(board)
        self.nid = {}
        self.items = []
        self.grids = []
        self.pads = defaultdict(list)        # net name -> [dict]
        self.zrects = defaultdict(list)      # net name -> [(layers, rect)]
        self.new_tracks = 0
        self.new_vias = 0
        self.gnd_done = set()
        self.pending = {}
        self.holes = defaultdict(list)       # 3 mm bucket -> [(x, y, r)]
        self.load_pads()

    def nid_of(self, name):
        if name not in self.nid:
            self.nid[name] = len(self.nid) + 1
        return self.nid[name]

    def load_pads(self):
        for fp in self.b.GetFootprints():
            for p in fp.Pads():
                bb = p.GetBoundingBox()
                r = (TM(bb.GetX()) - OX, TM(bb.GetY()) - OY, TM(bb.GetRight()) - OX, TM(bb.GetBottom()) - OY)
                name = p.GetNetname()
                thru = p.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH) or p.HasHole()
                if thru:
                    ls = [0, 1, 2]
                else:
                    ls = [0] if p.IsOnLayer(F) else [2]
                npth = p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH
                if p.HasHole():
                    dr = p.GetDrillSize()
                    self.hole(TM(p.GetPosition().x) - OX, TM(p.GetPosition().y) - OY, max(TM(dr.x), TM(dr.y)) / 2)
                if not name or npth:
                    self.items.append(Item(ls, r, -1, 0.25 if npth else CLR))
                    continue
                d = dict(ref=fp.GetReference(), num=p.GetNumber(), r=r, ls=ls, net=name,
                         c=((r[0] + r[2]) / 2, (r[1] + r[3]) / 2), thru=thru, comp=None)
                self.pads[name].append(d)
                self.items.append(Item(ls, r, self.nid_of(name), CLR if in_gan(r) else clr_of(name)))
        # board edge and the (rounded-corner) outline keepout
        m = 0.5
        for r in [(-5, -5, BW + 5, m), (-5, BH - m, BW + 5, BH + 5), (-5, -5, m, BH + 5), (BW - m, -5, BW + 5, BH + 5)]:
            self.items.append(Item([0, 1, 2], r, -1, 0.0))
        sq = 3.0                          # rounded corners: block a small square at each corner
        for x0, y0 in [(0, 0), (BW - sq, 0), (0, BH - sq), (BW - sq, BH - sq)]:
            self.items.append(Item([0, 1, 2], (x0, y0, x0 + sq, y0 + sq), -1, 0.0))

    def add_grid(self, g):
        for it in self.items:
            g.stamp(it)
        self.grids.append(g)
        return g

    def hole(self, x, y, r):
        self.holes[(int(x // 3), int(y // 3))].append((x, y, r))

    def hole_ok(self, x, y, r=0.2, gap=0.5):
        bx, by = int(x // 3), int(y // 3)
        for i in (bx - 1, bx, bx + 1):
            for j in (by - 1, by, by + 1):
                for hx, hy, hr in self.holes.get((i, j), ()):
                    if math.hypot(hx - x, hy - y) < hr + r + gap:
                        return False
        return True

    def add_item(self, it):
        self.items.append(it)
        for g in self.grids:
            g.stamp(it)

    def flush_zones(self):
        """one zone per (net, layer) holding all its rectangles as separate outlines (KiCad unions them)"""
        for (name, li, thermal), rects in self.pending.items():
            x0, y0, x1, y1 = rects[0]
            z = add_zone(self.b, LAYERS[li], name, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], priority=5, thermal=thermal)
            ol = z.Outline()
            for x0, y0, x1, y1 in rects[1:]:
                k = ol.NewOutline()
                for x, y in [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]:
                    ol.Append(FM(OX + x), FM(OY + y), k)
        self.pending.clear()

    # ---- board objects
    def track(self, x0, y0, x1, y1, w, li, name):
        t = pcbnew.PCB_TRACK(self.b)
        t.SetStart(V(x0, y0))
        t.SetEnd(V(x1, y1))
        t.SetWidth(FM(w))
        t.SetLayer(LAYERS[li])
        t.SetNet(net(self.b, name))
        self.b.Add(t)
        self.new_tracks += 1
        h = w / 2
        self.add_item(Item([li], (min(x0, x1) - h, min(y0, y1) - h, max(x0, x1) + h, max(y0, y1) + h),
                           self.nid_of(name), clr_of(name)))

    def via(self, x, y, name, dia=None, drill=None):
        if dia is None:
            dia, drill = via_spec(name)[:2]
        if not self.hole_ok(x, y, drill / 2, 0.05):      # already a via/hole here
            return
        self.hole(x, y, drill / 2)
        v = pcbnew.PCB_VIA(self.b)
        v.SetPosition(V(x, y))
        v.SetWidth(FM(dia))
        v.SetDrill(FM(drill))
        v.SetViaType(pcbnew.VIATYPE_THROUGH)
        v.SetLayerPair(F, B)
        v.SetNet(net(self.b, name))
        self.b.Add(v)
        self.new_vias += 1
        h = dia / 2
        self.add_item(Item([0, 1, 2], (x - h, y - h, x + h, y + h), self.nid_of(name), clr_of(name)))

    def zone(self, layers, name, r, thermal=False, prio=5):
        """rectangular copper pour; layers = list of layer indices (0 F, 2 B)"""
        for li in layers:
            self.pending.setdefault((name, li, thermal), []).append(r)
        self.zrects[name].append((layers, r))
        self.add_item(Item(layers, r, self.nid_of(name), CLR if in_gan(r) else clr_of(name)))


# ---------------------------------------------------------------------------- power copper


def power_copper(m: Model):
    for leg, oy in LEG_OY.items():
        # VBUS: bus-cap row, corridor, bar over the loop caps, fingers into the HS drain strips
        m.zone([0], "VBUS", (93.6, 6.3 + oy, 98.1, 14.9 + oy))
        m.zone([0], "VBUS", (81.5, 11.9 + oy, 98.1, 14.9 + oy))
        for x0, x1 in [(85.50, 85.95), (87.20, 87.65), (88.90, 89.93)]:
            m.zone([0], "VBUS", (x0, 14.8 + oy, x1, 15.5 + oy))
        # switch node: bar between HS source and LS drain, fingers both ways, out to the Hall sensor
        sw = f"SW_{leg}"
        m.zone([0], sw, (83.9, 19.5 + oy, 102.2, 21.9 + oy))
        for x0, x1 in [(84.07, 85.10), (86.35, 86.80), (88.05, 88.50)]:
            m.zone([0], sw, (x0, 18.7 + oy, x1, 19.6 + oy))
        for x0, x1 in [(85.50, 85.95), (87.20, 87.65), (88.90, 89.93)]:
            m.zone([0], sw, (x0, 21.8 + oy, x1, 22.7 + oy))
        # LS source: GND bar + vias down to the In1 return plane (flux cancelling loop)
        m.zone([0], "GND", (83.9, 26.5 + oy, 89.6, 28.5 + oy), thermal=False)
        for x0, x1 in [(84.07, 85.10), (86.35, 86.80), (88.05, 88.50)]:
            m.zone([0], "GND", (x0, 26.0 + oy, x1, 26.6 + oy), thermal=False)
        for x in (84.4, 85.6, 86.8, 88.0, 89.2):
            m.via(x, 27.5 + oy, "GND", 0.6, 0.3)
        # loop caps: GND pad (top) -> stub up -> via
        for x in (82.5, 85.5, 88.5, 91.5):
            m.track(x, 10.65 + oy, x, 9.6 + oy, 0.6, 0, "GND")
            m.via(x, 9.6 + oy, "GND", 0.6, 0.3)
            m.gnd_done.add(("loop", round(x, 1), oy))
    # ---- 1 oz copper: widths from IPC-2221 external, dT = 20 K  (I = 0.048 dT^0.44 A^0.725, A in mil^2)
    #   17 A  single outer layer: 9.8 mm;   8.5 A (F + B paralleled): 3.8 mm each
    #   20 A rms tank:           12.3 mm;   10 A  (F + B paralleled): 4.7 mm each
    # VBUS trunk from the shunt to the bulk caps and both legs: F + B, 5.5 mm wide, stitched
    for r in [(49.35, 12.3, 57.0, 16.2), (51.5, 6.3, 57.0, 50.2)]:
        m.zone([0, 2], "VBUS", r)
    for oy in LEG_OY.values():
        m.zone([0, 2], "VBUS", (57.0, 5.0 + oy, 75.9, 10.5 + oy))        # feed row to the bus-cap strip
        m.zone([0], "VBUS", (75.9, 6.3 + oy, 98.1, 7.45 + oy))
        for x in (60.0, 66.0, 72.0):
            m.via(x, 7.7 + oy, "VBUS")
    for x in (52.2, 56.2):
        for y in (9, 12, 15, 18, 27, 30, 36, 39, 42, 45):
            m.via(float(x), float(y), "VBUS")
    # switch node bars: F + B (tank current), stitched
    for leg, oy in LEG_OY.items():
        m.zone([2], f"SW_{leg}", (83.9, 19.5 + oy, 102.2, 21.9 + oy))
        for x in (91.0, 93.5, 96.0, 98.5):
            m.via(x, 20.7 + oy, f"SW_{leg}")
    # BAT_FUSED: fuse -> shunt (F + B)
    m.zone([0, 2], "BAT_FUSED", (32.2, 11.9, 44.65, 16.6))
    for x in (39.0, 41.0):
        m.via(x, 14.25, "BAT_FUSED")
    # BAT_RAW: bolt -> fuse, and down the left side to the input terminal block (F + B, 3.3 mm)
    m.zone([0, 2], "BAT_RAW", (4.7, 11.9, 28.6, 16.6))
    m.zone([0, 2], "BAT_RAW", (18.4, 11.9, 21.7, 62.9))
    for y in range(18, 48, 4):
        m.via(20.05, float(y), "BAT_RAW")


def rule_areas(board):
    for name, (x0, y0, x1, y1) in GAN_BOXES.items():
        z = pcbnew.ZONE(board)
        z.SetIsRuleArea(True)
        z.SetDoNotAllowTracks(False)
        z.SetDoNotAllowVias(False)
        z.SetDoNotAllowPads(False)
        z.SetDoNotAllowFootprints(False)
        for fn in ("SetDoNotAllowZoneFills", "SetDoNotAllowCopperPour"):   # name differs between KiCad builds
            if hasattr(z, fn):
                getattr(z, fn)(False)
        z.SetZoneName(name)
        z.SetLayerSet(pcbnew.LSET.AllCuMask())
        ol = z.Outline()
        ol.NewOutline()
        for x, y in [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]:
            ol.Append(FM(OX + x), FM(OY + y))
        board.Add(z)


# ---------------------------------------------------------------------------- A*
class Router:
    def __init__(self, m: Model):
        self.m = m
        self.unrouted = []
        self.thin = m.add_grid(Grid(0.1, CLR, 0.1, "thin"))
        self.wide = m.add_grid(Grid(0.1, CLR, 0.2, "wide"))
        self.tank = m.add_grid(Grid(0.5, 2.5, 1.0, "tank"))
        self.bus = m.add_grid(Grid(0.1, 0.6, 0.1, "bus"))

    # -- connectivity components of a net: pads + pour rectangles
    def components(self, name):
        pads = self.m.pads[name]
        zr = self.m.zrects.get(name, [])
        n = len(pads) + len(zr)
        par = list(range(n))

        def find(a):
            while par[a] != a:
                par[a] = par[par[a]]
                a = par[a]
            return a

        def ov(r, s):
            return not (r[2] < s[0] - 1e-6 or s[2] < r[0] - 1e-6 or r[3] < s[1] - 1e-6 or s[3] < r[1] - 1e-6)

        objs = [(p["r"], p["ls"]) for p in pads] + [(r, ls) for ls, r in [(a, b) for a, b in zr]]
        for i in range(n):
            for j in range(i + 1, n):
                if set(objs[i][1]) & set(objs[j][1]) and ov(objs[i][0], objs[j][0]):
                    par[find(i)] = find(j)
        comps = defaultdict(list)
        for i in range(n):
            comps[find(i)].append(i)
        return list(comps.values()), objs

    def route_net(self, name, grid, allow_via=True):
        comps, objs = self.components(name)
        if len(comps) <= 1:
            return True
        # start from the component with most area; connect nearest others one at a time
        centers = []
        for comp in comps:
            xs = [(objs[i][0][0] + objs[i][0][2]) / 2 for i in comp]
            ys = [(objs[i][0][1] + objs[i][0][3]) / 2 for i in comp]
            centers.append((sum(xs) / len(xs), sum(ys) / len(ys)))
        order = sorted(range(len(comps)), key=lambda k: -len(comps[k]))
        done = [order[0]]
        todo = order[1:]
        ok = True
        tree = set()
        treeobjs = []
        self.add_comp(tree, treeobjs, comps[done[0]], objs, grid)
        while todo:
            k = min(todo, key=lambda t: min(abs(centers[t][0] - centers[d][0]) + abs(centers[t][1] - centers[d][1]) for d in done))
            todo.remove(k)
            res = self.connect(name, grid, comps[k], objs, tree, treeobjs, allow_via)
            if res is None:
                ok = False
            done.append(k)
            self.add_comp(tree, treeobjs, comps[k], objs, grid)
            if res:
                tree.update(res)
        return ok

    def add_comp(self, tree, treeobjs, comp, objs, grid):
        for i in comp:
            r, ls = objs[i]
            treeobjs.append(r)
            for li in ls:
                tree.update(grid.rect_cells(r, li))

    def connect(self, name, grid, comp, objs, tree, treeobjs, allow_via):
        nx, ny = grid.nx, grid.ny
        n = self.m.nid_of(name)
        starts = set()
        sc = None
        for i in comp:
            r, ls = objs[i]
            for li in ls:
                cs = grid.rect_cells(r, li)
                if not cs:                       # tiny pad between grid points: take the nearest cell
                    ci, cj = grid.to_cell((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
                    cs = [(li * ny + cj) * nx + ci]
                starts.update(cs)
            sc = ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
        targets = []
        for r in treeobjs:
            cx = min(max(sc[0], r[0]), r[2])
            cy = min(max(sc[1], r[1]), r[3])
            targets.append((cx, cy))
        targets.sort(key=lambda t: abs(t[0] - sc[0]) + abs(t[1] - sc[1]))
        targets = [(t[0] / grid.res, t[1] / grid.res) for t in targets[:6]]
        # window limit
        xs = [t[0] for t in targets] + [sc[0] / grid.res]
        ys = [t[1] for t in targets] + [sc[1] / grid.res]
        margin = 25 / grid.res
        wx0, wx1 = min(xs) - margin, max(xs) + margin
        wy0, wy1 = min(ys) - margin, max(ys) + margin
        cells = grid.cells
        plane = ny * nx
        via_cost = 40 if grid.name != "tank" else 10 ** 6
        wide_r = 1 if grid.name == "wide" else 0

        def free(idx):
            v = cells[idx // plane][idx % plane]
            return v == 0 or v == n

        def hfree(idx):
            if not free(idx):
                return False
            if wide_r:
                li = idx // plane
                r = idx % plane
                for d in (1, -1, nx, -nx):
                    rr = r + d
                    if 0 <= rr < plane:
                        v = cells[li][rr]
                        if v != 0 and v != n:
                            return False
            return True

        k = via_spec(name)[2]
        vo = ((0, 0), (k, 0), (-k, 0), (0, k), (0, -k), (k, k), (-k, k), (k, -k), (-k, -k))
        vr = via_spec(name)[1] / 2

        def via_ok(idx):
            li = idx // plane
            r = idx % plane
            j, i = divmod(r, nx)
            if i < 6 or j < 6 or i > nx - 7 or j > ny - 7:
                return False
            if not self.m.hole_ok(i * grid.res, j * grid.res, vr):
                return False
            for l2 in range(3):
                c = cells[l2]
                for di, dj in vo:
                    v = c[r + dj * nx + di]
                    if v != 0 and v != n:
                        return False
            return True

        def h(idx):
            r = idx % plane
            j, i = divmod(r, nx)
            return min(abs(tx - i) + abs(ty - j) for tx, ty in targets)

        openq = []
        g = {}
        came = {}
        for s in starts:
            g[s] = 0
            heapq.heappush(openq, (h(s), 0, s, 0))
        steps = (1, -1, nx, -nx)
        best = None
        expanded = 0
        limit = 600000 if grid.name != "tank" else 200000
        while openq:
            f, gc, cur, d = heapq.heappop(openq)
            if g.get(cur, 1e18) < gc:
                continue
            if cur in tree and cur not in starts:
                best = cur
                break
            expanded += 1
            if expanded > limit:
                break
            li = cur // plane
            r = cur % plane
            j, i = divmod(r, nx)
            for k, st in enumerate(steps):
                ni, nj = i + (1 if k == 0 else -1 if k == 1 else 0), j + (1 if k == 2 else -1 if k == 3 else 0)
                if ni < 0 or nj < 0 or ni >= nx or nj >= ny or ni < wx0 or ni > wx1 or nj < wy0 or nj > wy1:
                    continue
                nidx = cur + st
                if not hfree(nidx) and nidx not in tree:
                    continue
                cost = gc + 1 + (2 if (d and d != k + 1) else 0)
                if cost < g.get(nidx, 1e18):
                    g[nidx] = cost
                    came[nidx] = cur
                    heapq.heappush(openq, (cost + h(nidx), cost, nidx, k + 1))
            if allow_via and via_cost < 10 ** 5 and via_ok(cur):
                for l2 in range(3):
                    if l2 == li:
                        continue
                    nidx = l2 * plane + r
                    if not hfree(nidx) and nidx not in tree:
                        continue
                    cost = gc + via_cost
                    if cost < g.get(nidx, 1e18):
                        g[nidx] = cost
                        came[nidx] = cur
                        heapq.heappush(openq, (cost + h(nidx), cost, nidx, 0))
        if best is None:
            return None
        path = [best]
        while path[-1] in came and path[-1] not in starts:
            path.append(came[path[-1]])
        path.reverse()
        return self.emit(name, grid, path, plane, nx)

    def emit(self, name, grid, path, plane, nx):
        m = self.m
        res = grid.res
        w = grid.w

        def xyl(idx):
            li = idx // plane
            r = idx % plane
            j, i = divmod(r, nx)
            return i * res, j * res, li

        pts = [xyl(p) for p in path]
        # split into per-layer runs, collapsing collinear points
        i = 0
        cellset = set(path)
        while i < len(pts) - 1:
            x0, y0, l0 = pts[i]
            if pts[i + 1][2] != l0:
                m.via(x0, y0, name)
                i += 1
                continue
            j = i + 1
            dx, dy = pts[j][0] - x0, pts[j][1] - y0
            while j + 1 < len(pts) and pts[j + 1][2] == l0 and \
                    abs((pts[j + 1][0] - pts[j][0]) - dx) < 1e-9 and abs((pts[j + 1][1] - pts[j][1]) - dy) < 1e-9:
                j += 1
            m.track(x0, y0, pts[j][0], pts[j][1], w, l0, name)
            i = j
        return cellset


# ---------------------------------------------------------------------------- GND stubs
def gnd_stubs(m: Model, rt: Router):
    """short stub + via for every SMD GND pad that is not already tied to a plane"""
    miss = []
    grid = rt.thin
    plane = grid.nx * grid.ny
    n = m.nid_of("GND")
    for p in m.pads["GND"]:
        if p["thru"]:
            continue
        r = p["r"]
        if any(r[0] <= v.GetPosition().x / 1e6 - OX <= r[2] and r[1] <= v.GetPosition().y / 1e6 - OY <= r[3]
               for v in []):
            continue
        li = 0 if 0 in p["ls"] else 2
        cx, cy = p["c"]
        # skip pads that already sit in a GND pour (power_copper)
        if any(li in ls and not (r[2] < z[0] or z[2] < r[0] or r[3] < z[1] or z[3] < r[1]) for ls, z in m.zrects.get("GND", [])):
            continue
        if ("g", p["ref"], p["num"]) in m.gnd_done:
            continue
        # search the nearest via site (spiral on the 0.1 grid), straight Manhattan stub
        best = None
        for rad in range(1, 40):
            cand = []
            for dx in range(-rad, rad + 1):
                for dy in (-rad, rad):
                    cand.append((dx, dy))
            for dy in range(-rad + 1, rad):
                for dx in (-rad, rad):
                    cand.append((dx, dy))
            for dx, dy in cand:
                for (sx, sy) in ((cx + dx * 0.1, cy), ):
                    pass
                vx, vy = cx + dx * 0.1, cy + dy * 0.1
                # only axis-aligned L stubs: via must share x or y... use two-segment L
                ci, cj = grid.to_cell(vx, vy)
                if ci < 5 or cj < 5 or ci > grid.nx - 6 or cj > grid.ny - 6:
                    continue
                idx = cj * grid.nx + ci
                ok = True
                for l2 in range(3):
                    c = grid.cells[l2]
                    for di, dj in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, 1), (1, -1), (-1, -1)):
                        v = c[idx + dj * grid.nx + di]
                        if v != 0 and v != n:
                            ok = False
                            break
                    if not ok:
                        break
                if not ok or not m.hole_ok(cx + dx * 0.1, cy + dy * 0.1, 0.1):
                    continue
                # stub path: horizontal then vertical on the pad layer, must be free
                px, py = grid.cell_xy(ci, cj)
                if not seg_free(grid, li, cx, cy, px, cy, n) or not seg_free(grid, li, px, cy, px, py, n):
                    continue
                best = (px, py)
                break
            if best:
                break
        if not best:
            miss.append((p["ref"], p["num"]))
            continue
        px, py = best
        if abs(px - cx) > 1e-6:
            m.track(cx, cy, px, cy, 0.3, 0 if li == 0 else 2, "GND")
        if abs(py - cy) > 1e-6:
            m.track(px, cy, px, py, 0.3, 0 if li == 0 else 2, "GND")
        m.via(px, py, "GND")
    return miss


def seg_free(grid, li, x0, y0, x1, y1, n):
    li = 0 if li == 0 else 2
    c = grid.cells[0 if li == 0 else 2]
    ci0, cj0 = grid.to_cell(x0, y0)
    ci1, cj1 = grid.to_cell(x1, y1)
    for i in range(min(ci0, ci1), max(ci0, ci1) + 1):
        for j in range(min(cj0, cj1), max(cj0, cj1) + 1):
            v = c[j * grid.nx + i]
            if v != 0 and v != n:
                # pad cells of the pad being stubbed are fine: they are stamped with n anyway
                return False
    return True


# ---------------------------------------------------------------------------- main
def main():
    pcb = sys.argv[1]
    fill = "--no-fill" not in sys.argv
    board = pcbnew.LoadBoard(pcb)
    old = list(board.GetTracks()) + list(board.Zones())
    if old:                              # clear in a separate process: python wrappers dangle after Remove()
        for t in old:
            board.Remove(t)
        board.Save(pcb)
        os.execv(sys.executable, [sys.executable] + sys.argv)
    m = Model(board)
    t0 = time.time()
    rt = Router(m)
    print(f"grids built {time.time() - t0:.1f}s, {len(m.items)} items")
    power_copper(m)
    m.flush_zones()
    rule_areas(board)
    # planes
    add_zone(board, IN1, "GND", [(0.6, 0.6), (BW - 0.6, 0.6), (BW - 0.6, BH - 0.6), (0.6, BH - 0.6)], priority=0, thermal=True)
    add_zone(board, B, "GND", [(0.6, 0.6), (BW - 0.6, 0.6), (BW - 0.6, BH - 0.6), (0.6, BH - 0.6)], priority=0, thermal=True)
    miss = gnd_stubs(m, rt)
    print(f"GND stubs done {time.time() - t0:.1f}s; no site for {len(miss)}: {miss[:10]}")

    names = [n for n in m.pads if n != "GND" and len(m.pads[n]) > 1]

    def bbox_len(n):
        xs = [p["c"][0] for p in m.pads[n]]
        ys = [p["c"][1] for p in m.pads[n]]
        return (max(xs) - min(xs)) + (max(ys) - min(ys))

    def prio(n):
        if any(fnmatch.fnmatch(n, g) for g in GATE_PAT):
            return (0, bbox_len(n))
        if n in TANK_NETS:
            return (1, bbox_len(n))
        if n in RAILS:
            return (3, bbox_len(n))
        return (2, bbox_len(n))

    names.sort(key=prio)
    failed = []
    for n in names:
        if n in TANK_NETS:
            order = [rt.tank]
        elif n in BUS_NETS:
            order = [rt.bus]
        elif any(fnmatch.fnmatch(n, g) for g in GATE_PAT) or n in RAILS:
            order = [rt.wide, rt.thin]
        else:
            order = [rt.thin]
        ok = False
        for g in order:
            if rt.route_net(n, g):
                ok = True
                break
        if not ok:
            failed.append(n)
    print(f"routed in {time.time() - t0:.1f}s: tracks {m.new_tracks} vias {m.new_vias}; failed nets {len(failed)}: {failed}")
    if fill:
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.Save(pcb)
    print("saved")


if __name__ == "__main__":
    main()
