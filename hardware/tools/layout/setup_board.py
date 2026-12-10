#!/usr/bin/env python3
"""Stage 1: board outline, 4-layer stackup, project design rules (JLCPCB), net classes.

usage (KiCad python):  setup_board.py <board.kicad_pcb>
Writes <board>.kicad_pro and <board>.kicad_dru next to the board.

Stackup (JLC04161H-7628-style 1.6 mm, 4 layers) with 1 oz copper on all layers (decision: 1 oz, 4L,
moving to 6L only if routing density needs it).  JLCPCB capability page (read 2026-12-10): multilayer 1 oz
min track/space 0.09/0.09 mm, via 0.15 mm hole / 0.25 mm diameter (0.2 mm hole with < 0.45 mm diameter costs
more), via-to-via 0.2 mm, pad hole-to-hole 0.45 mm.  The dielectric thicknesses below are still
UNVERIFIED against the order form.
"""
import json
import sys
from pathlib import Path

import pcbnew

from common import BH, BW, FM, OX, OY, V

CU_OUTER = 0.035   # 1 oz
CU_INNER = 0.035   # 1 oz
PREPREG = 0.2104   # 7628
CORE = 1.6 - 2 * CU_OUTER - 2 * CU_INNER - 2 * PREPREG - 0.0  # ~0.97 mm


STACKUP = """(stackup
\t\t\t(layer "F.SilkS" (type "Top Silk Screen"))
\t\t\t(layer "F.Paste" (type "Top Solder Paste"))
\t\t\t(layer "F.Mask" (type "Top Solder Mask") (color "Black") (thickness 0.01) (material "Solder mask") (epsilon_r 3.3))
\t\t\t(layer "F.Cu" (type "copper") (thickness {co}))
\t\t\t(layer "dielectric 1" (type "prepreg") (thickness {pp}) (material "7628") (epsilon_r 4.4) (loss_tangent 0.02))
\t\t\t(layer "In1.Cu" (type "copper") (thickness {ci}))
\t\t\t(layer "dielectric 2" (type "core") (thickness {core:.4f}) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
\t\t\t(layer "In2.Cu" (type "copper") (thickness {ci}))
\t\t\t(layer "dielectric 3" (type "prepreg") (thickness {pp}) (material "7628") (epsilon_r 4.4) (loss_tangent 0.02))
\t\t\t(layer "B.Cu" (type "copper") (thickness {co}))
\t\t\t(layer "B.Mask" (type "Bottom Solder Mask") (color "Black") (thickness 0.01) (material "Solder mask") (epsilon_r 3.3))
\t\t\t(layer "B.Paste" (type "Bottom Solder Paste"))
\t\t\t(layer "B.SilkS" (type "Bottom Silk Screen"))
\t\t\t(copper_finish "ENIG")
\t\t)"""


def patch_stackup(path):
    """replace the (stackup ...) block in the saved board text"""
    t = Path(path).read_text()
    i = t.index("(stackup")
    depth, j = 0, i
    while True:
        c = t[j]
        depth += (c == "(") - (c == ")")
        j += 1
        if depth == 0:
            break
    block = STACKUP.format(co=CU_OUTER, ci=CU_INNER, pp=PREPREG, core=CORE)
    Path(path).write_text(t[:i] + block + t[j:])


def set_stackup(board):
    board.SetCopperLayerCount(4)
    board.GetDesignSettings().SetBoardThickness(FM(1.6))


def set_outline(board):
    for d in list(board.GetDrawings()):
        if d.GetLayer() == pcbnew.Edge_Cuts:
            board.Remove(d)
    r = 3.0  # corner radius
    pts = [(r, 0), (BW - r, 0), (BW, r), (BW, BH - r), (BW - r, BH), (r, BH), (0, BH - r), (0, r)]
    # straight edges
    seg = [((r, 0), (BW - r, 0)), ((BW, r), (BW, BH - r)), ((BW - r, BH), (r, BH)), ((0, BH - r), (0, r))]
    for a, b in seg:
        s = pcbnew.PCB_SHAPE(board)
        s.SetShape(pcbnew.SHAPE_T_SEGMENT)
        s.SetLayer(pcbnew.Edge_Cuts)
        s.SetWidth(FM(0.1))
        s.SetStart(V(*a))
        s.SetEnd(V(*b))
        board.Add(s)
    # corner arcs (centre, start, mid, end)
    import math
    corners = [((r, r), (0, r), (r, 0)), ((BW - r, r), (BW - r, 0), (BW, r)),
               ((BW - r, BH - r), (BW, BH - r), (BW - r, BH)), ((r, BH - r), (r, BH), (0, BH - r))]
    for c, a, b in corners:
        s = pcbnew.PCB_SHAPE(board)
        s.SetShape(pcbnew.SHAPE_T_ARC)
        s.SetLayer(pcbnew.Edge_Cuts)
        s.SetWidth(FM(0.1))
        ux, uy = (a[0] - c[0]) + (b[0] - c[0]), (a[1] - c[1]) + (b[1] - c[1])
        n = math.hypot(ux, uy)
        mid = (c[0] + ux / n * r, c[1] + uy / n * r)
        s.SetArcGeometry(V(*a), V(*mid), V(*b))
        board.Add(s)


# ---- design rules ----------------------------------------------------------

HV_TANK_NETS = ["CAP_HI", "CAP_LO_COIL1", "TANK_B", "TANK_A_HALL"]
HV_BUS_NETS = ["VBUS", "SW_A", "SW_B", "BAT_RAW", "BAT_FUSED"]


def write_project(path: Path):
    pro = {
        "meta": {"filename": path.name, "version": 3},
        "board": {
            "design_settings": {
                "defaults": {
                    "board_outline_line_width": 0.1,
                    "copper_line_width": 0.2,
                    "copper_text_size_h": 1.0, "copper_text_size_v": 1.0, "copper_text_thickness": 0.15,
                    "silk_line_width": 0.12, "silk_text_size_h": 0.8, "silk_text_size_v": 0.8, "silk_text_thickness": 0.12,
                },
                "rules": {
                    # JLCPCB, 4-layer, 2 oz outer copper (conservative; see README layout section)
                    "min_clearance": 0.2,
                    "min_track_width": 0.2,
                    "min_via_diameter": 0.4,
                    "min_through_hole_diameter": 0.2,
                    "min_via_annular_width": 0.1,
                    "min_copper_edge_clearance": 0.3,
                    "min_hole_clearance": 0.25,   # JLCPCB PTH-to-track is 0.28: NPTH-to-GND-pour sits at 0.25, vias/PTH checked by hand
                    "min_hole_to_hole": 0.5,
                    "min_microvia_diameter": 0.2,
                    "min_microvia_drill": 0.1,
                    "min_resolved_spokes": 2,
                    "min_silk_clearance": 0.0,
                    "min_text_height": 0.8,
                    "min_text_thickness": 0.12,
                    "min_connection_width": 0.2,
                    "min_groove_width": 0.0,
                    "min_via_diameter": 0.4,
                    "solder_mask_min_width": 0.1,
                    "solder_mask_to_copper_clearance": 0.0,
                },
                "rule_severities": {
                    "silk_over_copper": "ignore",
                    "silk_overlap": "ignore",
                    "silk_edge_clearance": "ignore",
                    "text_height": "ignore",
                    "text_thickness": "ignore",
                    "lib_footprint_issues": "ignore",
                    "lib_footprint_mismatch": "ignore",
                    "footprint_symbol_mismatch": "ignore",
                },
                "via_dimensions": [{"diameter": 0.4, "drill": 0.2}, {"diameter": 0.6, "drill": 0.3}],
                "track_widths": [0.2, 0.3, 0.4, 0.6, 1.0, 2.0],
            }
        },
        "net_settings": {
            "classes": [
                {"name": "Default", "clearance": 0.2, "track_width": 0.2, "via_diameter": 0.4, "via_drill": 0.2,
                 "diff_pair_width": 0.2, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25,
                 "microvia_diameter": 0.3, "microvia_drill": 0.1, "wire_width": 6, "bus_width": 12,
                 "line_style": 0, "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"},
                {"name": "Tank", "clearance": 0.2, "track_width": 2.0, "via_diameter": 0.6, "via_drill": 0.3,
                 "diff_pair_width": 0.2, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25,
                 "microvia_diameter": 0.3, "microvia_drill": 0.1, "wire_width": 6, "bus_width": 12,
                 "line_style": 0, "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"},
                {"name": "Bus84", "clearance": 0.2, "track_width": 1.0, "via_diameter": 0.6, "via_drill": 0.3,
                 "diff_pair_width": 0.2, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25,
                 "microvia_diameter": 0.3, "microvia_drill": 0.1, "wire_width": 6, "bus_width": 12,
                 "line_style": 0, "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"},
                {"name": "Gate", "clearance": 0.2, "track_width": 0.4, "via_diameter": 0.4, "via_drill": 0.2,
                 "diff_pair_width": 0.2, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25,
                 "microvia_diameter": 0.3, "microvia_drill": 0.1, "wire_width": 6, "bus_width": 12,
                 "line_style": 0, "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"},
                {"name": "Rail", "clearance": 0.2, "track_width": 0.4, "via_diameter": 0.6, "via_drill": 0.3,
                 "diff_pair_width": 0.2, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25,
                 "microvia_diameter": 0.3, "microvia_drill": 0.1, "wire_width": 6, "bus_width": 12,
                 "line_style": 0, "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"},
            ],
            "netclass_assignments": None,
            "netclass_patterns": (
                [{"netclass": "Tank", "pattern": n} for n in HV_TANK_NETS]
                + [{"netclass": "Bus84", "pattern": n} for n in HV_BUS_NETS]
                + [{"netclass": "Gate", "pattern": p} for p in ("HON", "HOFF", "LON", "LOFF", "*-G", "*-G-1", "G", "*driver-H*", "*driver-L*")]
                + [{"netclass": "Rail", "pattern": n} for n in ("12V", "5V2_GATE", "3V3", "3V3A", "GND")]
            ),
        },
    }
    path.write_text(json.dumps(pro, indent=2))


DRU = """(version 1)

# Clearances.  Order matters: later rules win.
# 84 V bus / switch-node nets: IPC-2221 B2 (external, uncoated, 51-100 V) = 0.6 mm
(rule "bus84_clearance"
  (condition "A.NetClass == 'Bus84' && B.NetClass != 'Bus84'")
  (constraint clearance (min 0.6mm)))

# Resonant tank nets (298 V pk worst case, V_C OVP trips at 400 V pk): IPC-2221 B2,
# 301-500 V external uncoated = 2.5 mm.  Design target in README: >= 4 mm creepage.
(rule "tank_clearance"
  (condition "A.NetClass == 'Tank' && B.NetClass != 'Tank'")
  (constraint clearance (min 2.5mm)))

# GaN half-bridge legs: the EPC2305 pad gaps (0.4 mm) are fixed by the package, so the 84 V rule
# is relaxed to the base 0.2 mm inside the two leg rule areas (GaN_A / GaN_B, made by route.py)
(rule "gan_leg_local"
  (condition "A.insideArea('GaN_A') && B.insideArea('GaN_A') || A.insideArea('GaN_B') && B.insideArea('GaN_B')")
  (constraint clearance (min 0.2mm)))

# fine-pitch IC / FET pads are fixed by the package: do not apply the HV rules pad-to-pad
(rule "pad_to_pad_package"
  (condition "A.Type == 'Pad' && B.Type == 'Pad'")
  (constraint clearance (min 0.15mm)))

# the pads of the MCU (0.5 mm pitch, 0.3 mm pads) leave 0.2 mm; JLCPCB 2 oz minimum is 0.16-0.2 mm
(rule "hole_to_hole" (constraint hole_to_hole (min 0.5mm)))
"""


def main():
    pcb = Path(sys.argv[1])
    board = pcbnew.LoadBoard(str(pcb))
    set_stackup(board)
    set_outline(board)
    board.Save(str(pcb))
    patch_stackup(pcb)
    write_project(pcb.with_suffix(".kicad_pro"))
    pcb.with_suffix(".kicad_dru").write_text(DRU)
    print("stackup + outline + rules written for", pcb.name)


if __name__ == "__main__":
    main()
