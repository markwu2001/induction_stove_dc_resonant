"""Placement (mm, board origin top-left, y down) and power copper for ESC2-IH.

Layout idea (see ../README.md):
  top    : VBUS rail, two vertical half-bridge legs (sense -> HS GaN -> SW -> LS GaN -> sense -> GND)
  west   : tank caps CA1/CA2 (SW_A side), east: CB1/CB2 (SW_B side)  -> series C on BOTH sides of the coil
  south  : MCU, aux power, CT conditioning, headers, coil terminal
"""
BOARD_W, BOARD_H = 126, 86
HOLES = [(122.5, 4), (122.5, 82), (3.5, 82)]

xA, xB = 49.0, 90.0
yS_H, yQ_H, yQ_L, yS_L = 14.0, 24.0, 32.0, 41.0
PLACE, ROT, FLIP = {}, {}, set()


def P(ref, x, y, rot=0):
    PLACE[ref] = (x, y)
    if rot:
        ROT[ref] = rot


def row(refs, x, y, dx=0.0, dy=0.0, rot=0):
    for i, r in enumerate(refs):
        P(r, x + i * dx, y + i * dy, rot)


# ---------------------------------------------------------------- connectors
P("J1", 8.0, 7.0)                      # VBUS (pin1 GND at x=8, pin2 VBUS at x=13.08)
P("J2", 53.0, 80.0)                    # coil
P("C9", 104.0, 8.0)                     # bulk electrolytic (D10) north-east on the VBUS rail

# ---------------------------------------------------------------- half-bridge legs
for leg, xc, sh, sl, qh, ql, drv, tag in (("A", xA, "S1", "S2", "Q1", "Q2", "U1", "A"), ("B", xB, "S3", "S4", "Q3", "Q4", "U2", "B")):
    P(sh, xc, yS_H, 270)
    P(qh, xc, yQ_H)
    P(ql, xc, yQ_L)
    P(sl, xc, yS_L, 270)
    P(drv, xc - 16.0, 28.0)
    # gate resistors between driver and FET gates (gate pads at x-2.35)
    P("R%sH1" % tag, xc - 8.0, yQ_H - 2.6)
    P("R%sH2" % tag, xc - 8.0, yQ_H - 0.8)
    P("R%sL1" % tag, xc - 8.0, yQ_L + 0.8)
    P("R%sL2" % tag, xc - 8.0, yQ_L + 2.6)
    # bootstrap parts north-west of driver
    P("C%sBT" % tag, xc - 18.4, 21.0, 90)
    P("R%sBT" % tag, xc - 18.4, 18.0, 90)
    P("D%sB" % tag, xc - 14.6, 20.0, 90)
    P("D%sZ" % tag, xc - 14.6, 14.9, 90)
    P("C%sVC" % tag, xc - 19.5, 37.5)
    P("C%sVP" % tag, xc - 16.0, 37.5)
    P("R%sP1" % tag, xc - 12.5, 37.5)
    P("R%sP2" % tag, xc - 9.0, 37.5)

# hall sensor conditioning (east of each sensor's signal column)
P("R1F", xA + 5.5, yS_H - 1.5); P("C1F", xA + 5.5, yS_H + 0.2); P("C1V", xA + 5.5, yS_H + 1.9)
P("R2F", xA + 5.5, yS_L - 1.5); P("C2F", xA + 5.5, yS_L + 0.2); P("C2V", xA + 5.5, yS_L + 1.9)
P("R3F", xB + 5.5, yS_H - 1.5); P("C3F", xB + 5.5, yS_H + 0.2); P("C3V", xB + 5.5, yS_H + 1.9)
P("R4F", xB + 5.5, yS_L - 1.5); P("C4F", xB + 5.5, yS_L + 0.2); P("C4V", xB + 5.5, yS_L + 1.9)

# high-side sense bypass (2512), west of each HS sensor, vertical
P("RB1", xA - 7.0, yS_H + 0.5, 90)
P("RB2", xB - 7.0, yS_H + 0.5, 90)
# bus caps along the VBUS tabs
P("C1", xA - 11.0, 10.5, 270); P("C2", xA - 14.5, 10.5, 270)
P("C3", xB - 11.0, 10.5, 270); P("C4", xB - 14.5, 10.5, 270)
P("C5", xA - 4.0, 6.0); P("C6", xA + 3.0, 6.0)
P("C7", xB - 4.0, 6.0); P("C8", xB + 3.0, 6.0)

# ---------------------------------------------------------------- tank caps (vertical, pad1 north)
P("CA1", 7.0, 21.0, 270); P("CA2", 20.5, 21.0, 270)
CBX1, CBX2 = 105.0, 118.5
P("CB1", CBX1, 21.0, 270); P("CB2", CBX2, 21.0, 270)
P("T1", 14.0, 57.0)
row(["R_BRD"], 21.5, 55.0, rot=90)
P("R_CG", 25.5, 52.0); P("R_CF", 29.0, 52.0)
P("U6", 27.0, 57.0)
P("R_CB1", 24.0, 61.0); P("R_CB2", 27.0, 61.0); P("C_CB", 30.0, 61.0); P("C_U6", 31.5, 57.0)
P("R_COF", 32.0, 52.0); P("C_COF", 35.0, 52.0)

# ---------------------------------------------------------------- aux power (centre gap between the legs)
AX = 64.0
P("C_I1", AX - 2.8, 11.0, 270); P("C_I2", AX + 0.7, 11.0, 270); P("C_I3", AX + 4.2, 11.0, 270)
P("U3", AX - 1.5, 17.5, 0)
P("R_UV1", AX + 7.5, 11.0, 90); P("R_UV2", AX + 7.5, 14.4, 90); P("R_ON", AX - 6.8, 19.1)
P("C_BST", AX + 4.0, 14.5, 90)
P("L1", AX - 1.0, 29.0)
P("C_O1", AX - 5.0, 35.5, 90); P("C_O2", AX - 1.5, 35.5, 90)
P("R_FB1", AX + 3.8, 19.5); P("R_FB2", AX + 3.8, 21.3)
P("R_RP", AX - 6.8, 21.0); P("C_RP1", AX + 3.8, 23.1); P("C_RP2", AX + 3.8, 24.9)

# ---------------------------------------------------------------- LDO + MCU
P("U4", 40.0, 56.0); P("C_L1", 35.5, 56.0); P("C_L2", 44.5, 56.0)
P("FB1", 38.0, 60.0); P("C_A1", 42.5, 60.0)
P("U5", 62.0, 58.0)
P("C_M1", 68.0, 63.5); P("C_M2", 68.0, 52.5); P("C_M3", 56.0, 52.5); P("C_M4", 55.0, 63.5)
P("C_M5", 62.0, 64.5); P("C_M6", 59.0, 64.5)
P("C_M7", 55.5, 57.0, 90); P("R_BT0", 55.5, 60.5, 90)
P("J5", 76.0, 52.0, 90)
P("J3", 82.0, 66.0, 90); P("J4", 96.0, 66.0, 90)
P("R_LED", 74.0, 68.0); P("D1", 77.0, 68.0); P("SW1", 66.0, 70.0)
P("R_DEN", 69.0, 56.0); P("R_DPD", 69.0, 58.0)
P("TP_5V", 30.0, 69.0); P("TP_3V", 33.5, 69.0); P("TP_G1", 37.0, 69.0); P("TP_G2", 100.0, 59.0)
P("TP_VB", 100.0, 55.0); P("TP_AX", 96.0, 51.0)
# sensing of VBUS / temperature
P("R_VB1", 86.0, 50.0); P("R_VB2", 86.0, 52.0); P("R_VB3", 86.0, 54.0); P("R_VB4", 90.0, 54.0)
P("R_VBF", 90.0, 50.0); P("C_VBF", 93.0, 50.0)
P("R_NT1", 90.0, 57.0); P("RT1", 93.0, 57.0); P("C_NT", 96.0, 57.0)

# ---------------------------------------------------------------- power copper
# rectangles (x0, y0, x1, y1) in mm.
rail = [(13.0, 3.5, xB + 3.5, 8.5)]
ZONES = []


def Z(net, layer, rs, prio=2, **kw):
    d = dict(net=net, layer=layer, rects=rs, prio=prio)
    d.update(kw)
    ZONES.append(d)


AX = 64.0
# VBUS: rail + tabs west of each HS sensor + aux tab (L1), full copy on L3
vb = rail + [(xA - 15.5, 3.5, xA - 1.9, 13.9), (xB - 15.5, 3.5, xB - 1.9, 13.9), (AX - 8.0, 3.5, AX + 8.0, 10.2)]
Z("VBUS", "F", vb, prio=3)
Z("VBUS", "L3", vb, prio=3)

for leg, xc, ya in (("A", xA, "VD_HA"), ("B", xB, "VD_HB")):
    sw, vd, src = "SW_" + leg, "VD_H" + leg, "SRC_L" + leg
    # drain of HS FET: from the HS sensor IP- pad down to the FET drain edge
    Z(vd, "F", [(xc - 9.0, 14.4, xc + 3.2, yQ_H - 1.8 + 0.3), (xc - 3.0, yQ_H - 1.8, xc + 3.1, yQ_H + 0.0)], prio=3)
    # switch node, HS source (south of HS FET) to LS drain (north of LS FET)
    Z(sw, "F", [(xc - 2.9, yQ_H + 0.0, xc + 3.1, yQ_L + 0.0)], prio=3)
    # LS source to sensor IP+ pad (north pad of S_L)
    Z(src, "F", [(xc - 2.9, yQ_L + 0.0, xc + 3.1, yQ_L + 1.8 + 1.6), (xc - 3.0, yQ_L + 3.4, xc - 1.8, yS_L - 1.0)], prio=3)

# SW_A / SW_B inner-layer pours up to the tank caps (top pads at y=21)
Z("SW_A", "L3", [(xA - 3.0, yQ_H + 1.0, xA + 3.5, yQ_L - 1.0), (13.0, 25.0, xA - 3.0, 27.0), (4.5, 19.0, 22.5, 27.0)], prio=3)
Z("SW_B", "L3", [(xB - 3.0, yQ_H + 1.0, xB + 3.5, yQ_L - 1.0), (xB + 3.5, 25.0, CBX2 + 1.0, 27.0), (CBX1 - 2.0, 19.0, CBX2 + 2.0, 27.0)], prio=3)
# local SW reference for the bootstrap parts (L3 pour lets FR drop vias to SW)
Z("SW_A", "L3", [(xA - 18.5, 14.6, xA - 3.0, 24.4)], prio=3)
Z("SW_B", "L3", [(xB - 18.5, 14.6, xB - 3.0, 24.4)], prio=3)
# tank caps: bottom pads (y=48.5) X_A / TANK_B bus on L1+L3
XA = [(4.5, 46.5, 22.5, 51.5), (17.5, 51.5, 21.5, 55.2), (16.6, 55.2, 21.5, 58.8)]
Z("X_A", "F", XA, prio=3)
Z("X_A", "L3", XA, prio=3)
TB = [(CBX1 - 2.0, 46.5, CBX2 + 2.0, 51.5), (CBX1 - 2.0, 51.5, CBX1 + 6.0, 77.5), (56.5, 72.5, CBX1 + 6.0, 77.5), (56.5, 72.5, 59.5, 81.5)]
TA = [(4.0, 55.0, 12.6, 77.5), (4.0, 72.5, 55.5, 77.5), (50.5, 72.5, 55.5, 81.5)]
Z("TANK_B", "F", TB, prio=3)
Z("TANK_B", "L3", TB, prio=3)
Z("TANK_A", "F", TA, prio=3)
Z("TANK_A", "L3", TA, prio=3)

# stitching vias
STITCH = [
    dict(net="VBUS", rects=vb, pitch=2.4),
    dict(net="SW_A", rects=[(xA - 2.9, yQ_H + 2.2, xA + 3.1, yQ_L - 2.2)], pitch=1.4),
    dict(net="SW_B", rects=[(xB - 2.9, yQ_H + 2.2, xB + 3.1, yQ_L - 2.2)], pitch=1.4),
    dict(net="X_A", rects=[(4.5, 46.5, 22.5, 51.5)], pitch=2.4),
    dict(net="TANK_B", rects=TB, pitch=2.4),
    dict(net="TANK_A", rects=TA, pitch=2.4),
]

# manual copper: (net, layer, width, [points]); a point is (x, y) or (ref, pad)
TRACKS = [
    ("VBUS", "F", 0.6, [(AX - 6.0, 9.0), (AX - 6.0, 16.9), ("U3", "2")]),
]
