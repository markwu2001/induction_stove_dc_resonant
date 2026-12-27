#!/usr/bin/env python3
"""Generate the KiCad 7 schematic (root sheet + one sheet per functional block) from design.py.

Connectivity is by global labels on every pin, so the netlist is exactly design.NETS / PARTS.
`verify_netlist.py` exports the netlist with kicad-cli and diffs it against design.py.
"""
import os, sys, uuid, math
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import design

OUT = os.path.join(HERE, "..", "out")
os.makedirs(OUT, exist_ok=True)
ROOT = str(uuid.uuid4())
GRID = 2.54


def u():
    return str(uuid.uuid4())


def q(s):
    return '"%s"' % str(s).replace('\\', '\\\\').replace('"', '\\"')


# ----------------------------------------------------------------- symbols
def sym_layout(kind, pinnames):
    """returns (width, height, pins[(num,name,x,y,angle)]) in mm, lib coords (y up)."""
    nums = sorted(pinnames, key=lambda k: int(k))
    n = len(nums)
    if n == 2 and kind in ("R", "C", "L", "D", "LED", "FB", "SW", "CPOL", "CFILM", "TB2", "HDR2"):
        w, h = 7.62, 2.54
        return w, h, [(str(nums[0]), pinnames[nums[0]], -(w / 2 + 2.54), 0, 0), (str(nums[1]), pinnames[nums[1]], w / 2 + 2.54, 0, 180)]
    if n == 1:
        w, h = 5.08, 2.54
        return w, h, [(str(nums[0]), pinnames[nums[0]], -(w / 2 + 2.54), 0, 0)]
    if kind == "MCU":
        # group by function: left = power+analog in, right = digital
        left = [k for k in nums if pinnames[k].startswith(("V", "PA0", "PA1", "PA2", "PA3", "PA4", "PA5", "PA6", "PA7", "PG10", "PB8"))]
        right = [k for k in nums if k not in left]
    elif kind == "DRV":
        left = [k for k in nums if int(k) <= 8]
        right = [k for k in nums if int(k) > 8]
    elif kind == "FET":
        left = [1]; right = [3, 5, 7, 2, 4, 6]
        nums = left + right
    else:
        half = (n + 1) // 2
        left, right = nums[:half], nums[half:]
    rows = max(len(left), len(right))
    h = rows * GRID + GRID
    w = 22.86 if kind in ("MCU", "DRV", "BUCK") else 15.24
    pins = []
    for i, k in enumerate(left):
        pins.append((str(k), pinnames[int(k)], -(w / 2 + 2.54), h / 2 - GRID - i * GRID, 0))
    for i, k in enumerate(right):
        pins.append((str(k), pinnames[int(k)], w / 2 + 2.54, h / 2 - GRID - i * GRID, 180))
    return w, h, pins


def lib_symbol(libname, kind, pinnames):
    w, h, pins = sym_layout(kind, pinnames)
    s = []
    s.append('(symbol %s (pin_names (offset 1.016)) (in_bom yes) (on_board yes)' % q("esc2:" + libname))
    for key, val, y, hide in (("Reference", "U", h / 2 + 1.5, False), ("Value", kind, -h / 2 - 1.5, False),
                              ("Footprint", "", 0, True), ("Datasheet", "", 0, True)):
        s.append('(property %s %s (at 0 %.2f 0) (effects (font (size 1.27 1.27))%s))' % (q(key), q(val), y, " hide" if hide else ""))
    s.append('(symbol %s' % q(libname + "_0_1"))
    s.append('(rectangle (start %.2f %.2f) (end %.2f %.2f) (stroke (width 0.254) (type default)) (fill (type background)))' % (-w / 2, h / 2, w / 2, -h / 2))
    s.append(')')
    s.append('(symbol %s' % q(libname + "_1_1"))
    for (num, name, x, y, ang) in pins:
        s.append('(pin passive line (at %.2f %.2f %d) (length 2.54) (name %s (effects (font (size 1.0 1.0)))) (number %s (effects (font (size 1.0 1.0)))))'
                 % (x, y, ang, q(name), q(num)))
    s.append(')')
    s.append(')')
    return "\n".join(s), (w, h, pins)


def libkey(p):
    return "%s_%d" % (p["sym"], len(design.PINNAMES[p["sym"]]))


# ----------------------------------------------------------------- sheets
LIBS = {}
for p in design.PARTS:
    k = libkey(p)
    if k not in LIBS:
        LIBS[k] = lib_symbol(k, p["sym"], design.PINNAMES[p["sym"]])


BLOCKS = {
 "Power stage": [
  ("Input, bus decoupling, high-side sense bypass (RB1/RB2 DNP = data-capture mode)", ["J1", "C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "C9", "RB1", "RB2"]),
  ("Phase A: STDRIVEG600 + EPC2305 half bridge + magnetic current sense on each FET",
   ["U1", "Q1", "Q2", "S1", "S2", "R1F", "C1F", "C1V", "R2F", "C2F", "C2V", "RAH1", "RAH2", "RAL1", "RAL2", "CABT", "RABT", "DAB", "DAZ", "CAVC", "CAVP", "RAP1", "RAP2"]),
  ("Phase B: STDRIVEG600 + EPC2305 half bridge + magnetic current sense on each FET",
   ["U2", "Q3", "Q4", "S3", "S4", "R3F", "C3F", "C3V", "R4F", "C4F", "C4V", "RBH1", "RBH2", "RBL1", "RBL2", "CBBT", "RBBT", "DBB", "DBZ", "CBVC", "CBVP", "RBP1", "RBP2"]),
 ],
 "Tank": [
  ("Series resonant capacitors on BOTH sides of the coil (0.94 uF each side, 0.47 uF total)", ["J2", "CA1", "CA2", "CB1", "CB2"]),
  ("In-phase coil current sense: PA1005 CT, burden, level shift to 1.65 V", ["T1", "R_BRD", "R_CG", "R_CF", "R_CB1", "R_CB2", "C_CB", "U6", "C_U6", "R_COF", "C_COF"]),
 ],
 "Sensors": [("Bus voltage and temperature", ["R_VB1", "R_VB2", "R_VB3", "R_VB4", "R_VBF", "C_VBF", "R_NT1", "RT1", "C_NT"])],
 "Aux power": [
  ("VBUS -> 5.2 V buck (LM5164)", ["U3", "C_I1", "C_I2", "C_I3", "R_UV1", "R_UV2", "R_ON", "C_BST", "L1", "C_O1", "C_O2", "R_FB1", "R_FB2", "R_RP", "C_RP1", "C_RP2"]),
  ("5.2 V -> 3.3 V digital and filtered analog", ["U4", "C_L1", "C_L2", "FB1", "C_A1"]),
 ],
 "MCU": [
  ("STM32G431CBU6 (same MCU as B-G431B-ESC1)", ["U5", "C_M1", "C_M2", "C_M3", "C_M4", "C_M5", "C_M6", "C_M7", "R_BT0"]),
  ("Debug, UART, user I/O, driver enable and fault", ["J3", "J4", "J5", "R_LED", "D1", "SW1", "R_DEN", "R_DPD", "TP_5V", "TP_3V", "TP_G1", "TP_G2", "TP_VB", "TP_AX"]),
 ],
}
SHEET_OF = {r: sh for sh, bl in BLOCKS.items() for _, refs in bl for r in refs}
missing = [p["ref"] for p in design.PARTS if p["ref"] not in SHEET_OF]
assert not missing, missing
for p in design.PARTS:
    p["group"] = SHEET_OF[p["ref"]]

SHEET_UUID = {g: u() for g in design.GROUPS}


def build_sheet(group):
    body = []
    bx, by = 25.0, 40.0           # block origin
    maxw = 560.0
    rowh_blocks = 0.0
    for title, refs in BLOCKS[group]:
        parts = [next(p for p in design.PARTS if p["ref"] == r) for r in refs]
        # cell size: biggest symbol decides pitch
        cw = max(LIBS[libkey(p)][1][0] for p in parts) + 2 * 2.54 + 34
        ch = max(LIBS[libkey(p)][1][1] for p in parts) + 16
        big = max(LIBS[libkey(p)][1][1] for p in parts) > 30
        ncol = 3 if big else 5
        order = sorted(parts, key=lambda p: -LIBS[libkey(p)][1][1])
        # pack: rows of ncol cells, row height = tallest in row
        rows = [order[i:i + ncol] for i in range(0, len(order), ncol)]
        yy = by + 10
        maxx = 0
        for row in rows:
            rh = max(LIBS[libkey(p)][1][1] for p in row) + 16
            for i, p in enumerate(row):
                w, h, pins = LIBS[libkey(p)][1]
                cx = bx + 10 + i * cw + cw / 2
                cy = yy + rh / 2
                cx = round(cx / GRID) * GRID; cy = round(cy / GRID) * GRID
                emit_part(body, p, group, w, h, pins, cx, cy)
                maxx = max(maxx, cx + cw / 2)
            yy += rh
        # frame + title
        body.append('(rectangle (start %.2f %.2f) (end %.2f %.2f) (stroke (width 0.3) (type dash)) (fill (type none)) (uuid %s))'
                    % (bx, by, maxx + 4, yy + 2, u()))
        body.append('(text %s (at %.2f %.2f 0) (effects (font (size 2.5 2.5) bold) (justify left bottom)) (uuid %s))' % (q(title), bx + 1, by + 7, u()))
        by = yy + 14
    head = '(kicad_sch (version 20230121) (generator esc2_gen) (uuid %s) (paper "A2")\n' % SHEET_UUID[group]
    head += '(title_block (title %s) (rev "A0") (comment 1 "Generated by hardware/esc2/build/gen_sch.py from design.py"))\n' % q("ESC2-IH: " + group)
    head += "(lib_symbols\n" + "\n".join(LIBS[k][0] for k in sorted({libkey(p) for p in design.PARTS if p["group"] == group})) + "\n)\n"
    return head + "\n".join(body) + "\n(sheet_instances (path \"/\" (page \"1\")))\n)\n"


def emit_part(body, p, group, w, h, pins, cx, cy):
    su = u()
    lk = libkey(p)
    props = [("Reference", p["ref"], cx, cy - h / 2 - 3), ("Value", p["value"], cx, cy + h / 2 + 3),
             ("Footprint", p["fp"], cx, cy), ("Datasheet", "", cx, cy), ("MPN", p["mpn"], cx, cy), ("Note", p["note"], cx, cy)]
    s = ['(symbol (lib_id %s) (at %.2f %.2f 0) (unit 1) (in_bom yes) (on_board yes) (dnp %s) (fields_autoplaced) (uuid %s)'
         % (q("esc2:" + lk), cx, cy, "yes" if p["dnp"] else "no", su)]
    for k, v, px, py in props:
        hide = k in ("Footprint", "Datasheet", "MPN", "Note")
        s.append('(property %s %s (at %.2f %.2f 0) (effects (font (size 1.27 1.27))%s))' % (q(k), q(v), px, py, " hide" if hide else ""))
    for (num, name, px, py, ang) in pins:
        s.append('(pin %s (uuid %s))' % (q(num), u()))
    s.append('(instances (project "esc2" (path "/%s/%s" (reference %s) (unit 1))))' % (ROOT, SHEET_UUID[group], q(p["ref"])))
    s.append(')')
    body.append("\n".join(s))
    for (num, name, px, py, ang) in pins:
        net = p["pins"].get(num)
        ex, ey = cx + px, cy - py
        if net is None:
            body.append('(no_connect (at %.2f %.2f) (uuid %s))' % (ex, ey, u()))
            continue
        la = 180 if ang == 0 else 0
        body.append('(global_label %s (shape passive) (at %.2f %.2f %d) (effects (font (size 1.0 1.0)) (justify %s)) (uuid %s)'
                    '(property "Intersheet References" "${INTERSHEET_REFS}" (at 0 0 0) (effects (font (size 1.27 1.27)) hide)))'
                    % (q(net), ex, ey, la, "right" if la == 180 else "left", u()))


FILES = {"Power stage": "esc2_power_stage.kicad_sch", "Tank": "esc2_tank.kicad_sch", "Sensors": "esc2_sensors.kicad_sch",
         "Aux power": "esc2_aux_power.kicad_sch", "MCU": "esc2_mcu.kicad_sch"}
for g, fn in FILES.items():
    open(os.path.join(OUT, fn), "w").write(build_sheet(g))

# root
root = ['(kicad_sch (version 20230121) (generator esc2_gen) (uuid %s) (paper "A3")' % ROOT,
        '(title_block (title "ESC2-IH 2-phase 150 V GaN induction heater platform") (rev "A0")'
        ' (comment 1 "Re-creation of B-G431B-ESC1 with a 2-phase (full-bridge) GaN stage") (comment 2 "Nets are global labels; see sheets"))',
        "(lib_symbols)"]
for i, (g, fn) in enumerate(FILES.items()):
    sx, sy = 30 + (i % 3) * 100, 40 + (i // 3) * 60
    root.append('(sheet (at %d %d) (size 80 30) (fields_autoplaced) (stroke (width 0.1524) (type solid)) (fill (color 0 0 0 0.0000)) (uuid %s)'
                '(property "Sheetname" %s (at %d %d 0) (effects (font (size 1.27 1.27)) (justify left bottom)))'
                '(property "Sheetfile" %s (at %d %d 0) (effects (font (size 1.27 1.27)) (justify left top)))'
                '(instances (project "esc2" (path "/%s" (page "%d")))))'
                % (sx, sy, SHEET_UUID[g], q(g), sx, sy - 1, q(fn), sx, sy + 31, ROOT, i + 2))
root.append('(sheet_instances (path "/" (page "1")))\n)')
open(os.path.join(OUT, "esc2.kicad_sch"), "w").write("\n".join(root))
print("wrote", len(FILES) + 1, "schematic files,", len(LIBS), "lib symbols")
