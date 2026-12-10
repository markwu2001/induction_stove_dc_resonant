#!/usr/bin/env python3
"""Stage 2: placement.  usage (KiCad python): place.py <board.kicad_pcb>

Power stage and connectors are placed explicitly (see the floorplan below); every other
part is a "satellite" placed next to the pad it connects to (decoupling caps next to the IC
power pins, series parts next to their neighbour), with overlap avoidance.  Idempotent:
re-running re-places everything.

Floorplan (board-local mm, board 170 x 120, origin top-left):
  x   3..45   input: M5 bolts, XT90, ATO fuse, 2 mOhm shunt + INA241      (y 3..66)
  x  50..110  bridge: bulk caps, leg A (y 3..30), leg B (y 31..58)         (y 3..60)
  x 112..168  resonant tank: film caps, C0G array, coil studs              (y 3..117)
  x   3..110  bottom: MCU, aux power, protection, sensing, fans, headers   (y 62..117)
"""
import math
import re
import os
import sys
from collections import defaultdict

import pcbnew

from common import BH, BW, FM, OX, OY, TM, V, fp_map, local

RAILS = {"GND", "3V3", "3V3A", "5V2_GATE", "12V", "VBUS", "VMID_1V65", "hv", "lv"}


# ----------------------------------------------------------------------------
def rect(fp):
    bb = fp.GetBoundingBox(False)
    return (TM(bb.GetX()) - OX, TM(bb.GetY()) - OY,
            TM(bb.GetX() + bb.GetWidth()) - OX, TM(bb.GetY() + bb.GetHeight()) - OY)


def overlap(a, b, m=0.35):
    return not (a[2] + m <= b[0] or b[2] + m <= a[0] or a[3] + m <= b[1] or b[3] + m <= a[1])


class Placer:
    def __init__(self, board):
        self.b = board
        self.fps = fp_map(board)
        self.placed = {}   # addr -> rect
        self.keepouts = []  # (x0,y0,x1,y1) hard no-go (HV tank corridor etc.)

    def put(self, addr, x, y, rot=0.0, by="center"):
        """place footprint so its bbox centre (by='center') or origin (by='origin') is at x,y"""
        fp = self.fps[addr]
        fp.SetOrientationDegrees(rot)
        fp.SetPosition(V(0, 0))
        if by == "origin":
            fp.SetPosition(V(x, y))
        else:
            r = rect(fp)
            cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
            fp.SetPosition(V(x - cx, y - cy))
        self.placed[addr] = rect(fp)
        return fp

    def free(self, addr, x, y, rot, margin=0.35):
        fp = self.fps[addr]
        old = (fp.GetPosition(), fp.GetOrientationDegrees())
        fp.SetOrientationDegrees(rot)
        fp.SetPosition(V(0, 0))
        r = rect(fp)
        cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        w, h = r[2] - r[0], r[3] - r[1]
        cand = (x - w / 2, y - h / 2, x + w / 2, y + h / 2)
        ok = cand[0] >= 2.0 and cand[1] >= 2.0 and cand[2] <= BW - 2.0 and cand[3] <= BH - 2.0
        if ok:
            for k, r2 in self.placed.items():
                if k != addr and overlap(cand, r2, margin):
                    ok = False
                    break
        if ok:
            for k in self.keepouts:
                if overlap(cand, k, 0.0):
                    ok = False
                    break
        if not ok:
            fp.SetOrientationDegrees(old[1])
            fp.SetPosition(old[0])
            return False
        fp.SetPosition(V(x - cx, y - cy))
        self.placed[addr] = rect(fp)
        return True


def addr_group(a):
    return a.split(".")[0]


# ----------------------------------------------------------------------------
def power_stage(p: Placer):
    """leg A / leg B + bus caps, EPC-style: HS above LS, drivers on the left, bus caps above."""
    legs = {"bridge.leg_a": (87.0, 17.0), "bridge.leg_b": (87.0, 44.5)}
    for leg, (sx, sy) in legs.items():
        p.put(f"{leg}.q_hs", sx, sy, 0, "origin")
        p.put(f"{leg}.q_ls", sx, sy + 7.4, 0, "origin")
        p.put(f"{leg}.driver.u", sx - 12.5, sy + 3.7, 0)
        # 4 loop caps (0805) in a row above the HS drain bar, vertical
        for i in range(4):
            p.put(f"{leg}.c_loop[{i}]", sx - 4.5 + 3.0 * i, sy - 5.4, 90)
    # bus MLCC: 6 per leg, 2 rows of 3, vertical, above the loop caps
    for k, (leg, (sx, sy)) in enumerate(legs.items()):
        for i in range(6):
            p.put(f"bridge.bank.mlcc[{6 * k + i}]", sx - 9.75 + 3.9 * i, sy - 11.6, 90)
    # bulk electrolytics, left of the legs
    p.put("bridge.bank.bulk[0]", 57.0, 22.0, 0)
    p.put("bridge.bank.bulk[1]", 57.0, 49.0, 0)


def connectors(p: Placer):
    p.put("input.bolt_pos", 10.0, 12.0, 0)
    p.put("input.bolt_neg", 10.0, 32.0, 0)
    p.put("input.conn.j", 25.0, 56.0, 0, "center")
    p.put("input.fuse", 24.0, 13.0, 0, "origin")
    p.put("i_in.shunt", 47.0, 14.0, 0)
    p.put("i_in.u", 47.0, 22.0, 0)
    # coil studs
    p.put("tank.coil.stud1", 140.0, 106.0, 0)
    p.put("tank.coil.stud2", 160.0, 106.0, 0)
    # mounting holes (corners + middle)
    for i, (x, y) in enumerate([(4, 4), (166, 4), (4, 116), (166, 116), (108, 60), (108, 4)], 1):
        p.put(f"holes.h{i}", x, y, 0)


def sensors_and_tank(p: Placer):
    # Hall sensors on the leg outputs (IP pads at the bottom edge -> current flows left to right)
    p.put("hall_a.u", 102.5, 18.6, 0)
    p.put("hall_b.u", 102.5, 46.1, 0)
    p.put("ct.ct", 115.0, 25.0, 180)   # rotated 180: pin 8 (TANK_A_HALL in) faces Hall A, pin 7 (CAP_HI) faces the cap bank; docs/tank-replacement-proposal.md
    # film caps: 4 positions stacked, 32.5 mm wide (populated in `default`, DNP in `c0g`)
    nat = lambda k: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", k)]
    film = sorted((a for a in p.fps if a.startswith("tank.bank.film")), key=nat)
    for i, addr in enumerate(film):
        p.put(addr, 131.0, 9.0 + 14.0 * i, 0, "origin")
    # C0G array: 3 rows x 8, alternate orientation per row so neighbours share nets
    c0g = sorted((a for a in p.fps if a.startswith("tank.bank.c0g")), key=nat)
    for i, addr in enumerate(c0g):
        row, col = i // 8, i % 8
        p.put(addr, 131.5 + 4.4 * col, 68.0 + 5.9 * row, 90 if row % 2 == 0 else 270)


def satellites(p: Placer, board):
    """place everything else next to the pad it is connected to"""
    nets = defaultdict(list)           # net -> [(addr, pad)]
    addr_of = {}
    for a, fp in p.fps.items():
        addr_of[fp.GetReference()] = a
        for pad in fp.Pads():
            n = pad.GetNetname()
            if n and not pad.GetNumber() == "":
                nets[n].append((a, pad))
    rest = [a for a in p.fps if a not in p.placed]
    groups = defaultdict(list)
    for a in rest:
        groups[addr_group(a)].append(a)

    # group anchor regions: where to start for parts that have no connection to a placed part
    region = {"mcu": (30, 92), "aux": (75, 80), "prot": (55, 108), "vs_cap": (120, 90), "vs_coil": (120, 100),
              "vs_bus": (38, 36), "vs_sw_a": (66, 10), "vs_sw_b": (66, 38), "temps": (95, 112), "fans": (140, 85),
              "ct": (118, 25), "hall_a": (100, 12), "hall_b": (100, 40), "i_in": (47, 22), "input": (30, 30)}

    # explicit anchors for ICs / bulky parts that must exist before satellites are found
    anchors = {
        "mcu.u": (30, 93, 0), "mcu.swd": (8, 78, 90), "mcu.uart": (8, 98, 90),
        "aux.buck12.u": (62, 72, 0), "aux.buck12.l": (80, 70, 0), "aux.buck12.r_in": (56, 64, 0),
        "aux.buck5.u": (92, 70, 0), "aux.buck5.l": (104, 72, 0),
        "aux.ldo_d.u": (62, 88, 0), "aux.ldo_a.u": (74, 88, 0),
        "vs_cap.amp": (121, 92, 0), "vs_coil.amp": (121, 104, 0),
        "temps.j.0": None,
    }
    for a, spec in anchors.items():
        if spec and a in p.fps and a not in p.placed:
            p.put(a, *spec[:2], spec[2])
    # the remaining ICs / connectors that are not satellites of anything
    for a in ["prot.or_ab", "prot.or_cd", "prot.or_all", "prot.ff", "prot.gate_and",
              "fans.ch1.j", "fans.ch2.j", "temps.ntc_coil.j", "temps.ntc_spare.j", "fans.ch1.q", "fans.ch2.q",
              "mcu.xtal", "mcu.led"]:
        pass
    fixed_extra = {
        "fans.ch1.j": (140, 90, 0), "fans.ch2.j": (158, 90, 0),
        "temps.ntc_coil.j": (112, 112, 0), "temps.ntc_spare.j": (121, 112, 0),
    }
    for a, spec in fixed_extra.items():
        if a in p.fps and a not in p.placed:
            p.put(a, *spec[:2], spec[2])

    placed_list = set(p.placed)

    def neighbours(addr):
        """(placed_addr, pad_xy) for every non-rail net connection to something already placed"""
        fp = p.fps[addr]
        out = []
        for pad in fp.Pads():
            n = pad.GetNetname()
            if not n:
                continue
            for a2, pad2 in nets[n]:
                if a2 == addr or a2 not in p.placed:
                    continue
                npads = len(nets[n])
                if n in RAILS or npads > 8:
                    continue
                out.append((a2, local(pad2.GetPosition()), npads))
        return out

    def rail_neighbours(addr):
        """for decoupling-type parts: nearest IC pad on a power rail net"""
        fp = p.fps[addr]
        out = []
        g = addr_group(addr)
        for pad in fp.Pads():
            n = pad.GetNetname()
            if n in RAILS and n != "GND":
                for a2, pad2 in nets[n]:
                    if a2 != addr and a2 in p.placed and addr_group(a2) == g:
                        out.append((a2, local(pad2.GetPosition()), len(nets[n])))
        return out

    def try_around(addr, cx, cy, rots=(0, 90)):
        # spiral search around (cx,cy)
        for ring in range(0, 40):
            d = 0.7 * ring + 1.2
            for k in range(0, 16 if ring else 1):
                ang = 2 * math.pi * k / 16 + 0.3
                x, y = cx + d * math.cos(ang) * (1.0), cy + d * math.sin(ang)
                for rot in rots:
                    if p.free(addr, x, y, rot):
                        return True
        return False

    remaining = [a for a in rest if a not in p.placed]
    passes = 0
    while remaining and passes < 12:
        passes += 1
        progress = False
        # order: parts with most placed neighbours first
        remaining.sort(key=lambda a: (-len(neighbours(a)), a))
        for a in list(remaining):
            nb = neighbours(a) or rail_neighbours(a)
            if not nb:
                continue
            nb.sort(key=lambda t: t[2])   # prefer small nets (signal) over bigger ones
            a2, (px, py), _ = nb[0]
            if try_around(a, px, py):
                remaining.remove(a)
                progress = True
        if not progress:
            # seed the first unplaced of each group at the group region
            seeded = False
            for a in list(remaining):
                gx, gy = region.get(addr_group(a), (60, 100))
                if try_around(a, gx, gy):
                    remaining.remove(a)
                    seeded = True
                    break
            if not seeded:
                break
    return remaining


def main():
    pcb = sys.argv[1]
    board = pcbnew.LoadBoard(pcb)
    # clear any previous routing in a separate process step: python wrappers dangle after Remove()
    old = list(board.GetTracks()) + list(board.Zones())
    if old:
        for t in old:
            board.Remove(t)
        board.Save(pcb)
        os.execv(sys.executable, [sys.executable] + sys.argv)
    p = Placer(board)
    for fp in board.GetFootprints():
        fp.SetOrientationDegrees(0)
        if fp.GetLayer() != pcbnew.F_Cu:
            fp.Flip(fp.GetPosition(), False)
    power_stage(p)
    connectors(p)
    sensors_and_tank(p)
    left = satellites(p, board)
    if left:
        print("UNPLACED:", [(a, p.fps[a].GetReference()) for a in left])
    board.Save(pcb)
    print("placed", len(p.placed), "of", len(p.fps))


if __name__ == "__main__":
    main()
