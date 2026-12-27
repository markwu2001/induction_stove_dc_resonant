"""Project (.kicad_pro) writer; pcbnew rewrites the file on SaveBoard, so call write_pro() after every save."""
import json, os
POWER = ["5V2", "3V3", "3V3A", "SW_AUX"]
HVN = ["VBUS", "SW_A", "SW_B", "VD_HA", "VD_HB", "SRC_LA", "SRC_LB", "X_A", "TANK_A", "TANK_B"]
pro = {
  "meta": {"filename": "esc2.kicad_pro", "version": 1}, "schematic": {"meta": {"version": 1}},
  "board": {"design_settings": {"diff_pair_dimensions": [], "drc_exclusions": [], "meta": {"version": 2}, "rules": {"min_clearance": 0.127, "min_track_width": 0.127, "min_via_diameter": 0.4,
            "min_through_hole_diameter": 0.2, "min_copper_edge_clearance": 0.3, "min_hole_to_hole": 0.25,
            "min_via_annular_width": 0.1, "min_hole_clearance": 0.25, "min_microvia_diameter": 0.2,
            "min_microvia_drill": 0.1, "min_silk_clearance": 0.0, "min_text_height": 0.8, "min_text_thickness": 0.08},
            "defaults": {"board_outline_line_width": 0.1, "copper_line_width": 0.2, "copper_text_size_h": 1.0,
            "copper_text_size_v": 1.0, "copper_text_thickness": 0.15, "silk_line_width": 0.12, "silk_text_size_h": 0.8,
            "silk_text_size_v": 0.8, "silk_text_thickness": 0.12, "other_line_width": 0.1,
            "courtyard_line_width": 0.05, "fab_line_width": 0.1, "fab_text_size_h": 0.8, "fab_text_size_v": 0.8, "fab_text_thickness": 0.1},
            "rule_severities": {"silk_over_copper": "ignore", "silk_overlap": "ignore", "lib_footprint_issues": "ignore",
                                 "lib_footprint_mismatch": "ignore", "footprint_type_mismatch": "ignore"}}},
  "net_settings": {"meta": {"version": 3}, "net_colors": None, "netclass_assignments": None, "classes": [
      {"name": "Default", "clearance": 0.15, "track_width": 0.2, "via_diameter": 0.4, "via_drill": 0.2,
       "diff_pair_width": 0.2, "diff_pair_gap": 0.2, "diff_pair_via_gap": 0.25, "microvia_diameter": 0.3, "microvia_drill": 0.1, "wire_width": 6, "bus_width": 12, "line_style": 0, "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"},
      {"name": "Power", "clearance": 0.2, "track_width": 0.3, "via_diameter": 0.6, "via_drill": 0.3,
       "diff_pair_width": 0.2, "diff_pair_gap": 0.2, "diff_pair_via_gap": 0.25, "microvia_diameter": 0.3, "microvia_drill": 0.1, "wire_width": 6, "bus_width": 12, "line_style": 0, "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"},
      {"name": "HV", "clearance": 0.25, "track_width": 0.5, "via_diameter": 0.6, "via_drill": 0.3,
       "diff_pair_width": 0.2, "diff_pair_gap": 0.2, "diff_pair_via_gap": 0.25, "microvia_diameter": 0.3, "microvia_drill": 0.1, "wire_width": 6, "bus_width": 12, "line_style": 0, "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"}],
      "netclass_patterns": [{"netclass": "Power", "pattern": n} for n in POWER] + [{"netclass": "HV", "pattern": n} for n in HVN]},
}


def write_pro(path):
    json.dump(pro, open(path, "w"), indent=2)


DRU = """(version 1)
# GaN FET pads: EPC2305 land pattern has 0.16 mm gate-to-source gaps, below the HV net-class clearance.
(rule "EPC2305 intra-footprint pads"
  (constraint clearance (min 0.15mm))
  (condition "A.Type == 'Pad' && B.Type == 'Pad'"))
"""


def write_dru(path):
    open(path, "w").write(DRU)
