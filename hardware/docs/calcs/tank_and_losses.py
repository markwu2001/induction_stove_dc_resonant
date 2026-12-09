#!/usr/bin/env python3
"""Induction heater platform - DIRECT DRIVE (no transformer, no LCC/L-match).
GaN full bridge drives the series LC (pancake coil + resonant cap) directly.
Run: python3 tank_and_losses.py   (previous transformer version: tank_and_losses_transformer.py)

Model: fundamental-harmonic approximation (FHA); full bridge, 50 % duty, ps = 180 deg,
frequency control above resonance. V1rms = (2*sqrt2/pi)*Vbus = 0.900*Vbus.
Bridge output current = tank current (series circuit), so I_bridge = I_tank.
"""
import math
pi = math.pi
SQ2 = math.sqrt(2)

# ---------------- Coil data ('Resonant Bridge Basics.html', ring-down fits, C nominal 0.39 uF) --------
C_meas = 0.39e-6
coil = {
    "empty":  dict(f0=25.87e3, Q=41.9, L=97.1e-6, R=0.38),
    "loaded": dict(f0=34.54e3, Q=2.06, L=54.5e-6, R=5.74),
}
print("== Coil data consistency check ==")
for k, c in coil.items():
    f0 = 1/(2*pi*math.sqrt(c["L"]*C_meas))
    R = 2*pi*c["f0"]*c["L"]/c["Q"]
    print(f"{k:7s}: f0 from L,C = {f0/1e3:6.2f} kHz (doc {c['f0']/1e3}); R = w0L/Q = {R:5.2f} ohm (doc {c['R']})")
L_LOAD = 54.5e-6        # loaded coil L (thin sheet); NO transformer leakage any more
L_EMPTY = 97.1e-6
R_COIL = 0.38           # coil self AC resistance (empty ring-down) - UPPER BOUND, includes old cap ESR/FETs/wiring
k1 = 2*SQ2/pi           # 0.9003
print(f"\nV1rms/Vbus (full bridge, ps=180) = {k1:.4f}")

V_LIST = [48.0, 72.0, 84.0]
R_LIST = [3.0, 5.74, 8.25, 10.0]
I_LIM = 20.0            # tank (= bridge) current limit, A rms: coil heating, CT rating, V_C
T_SWING_MAX = 100e-9    # ZVS criterion: node must swing within 100 ns (adaptive dead time 10-150 ns)

# EPC2305
Rds_hot = 3.0e-3*1.5    # max Rds x1.5 at Tj~100 C (pessimistic)
Rds_typ_hot = 2.2e-3*1.5
Qoss75 = 103e-9
Qg, Vg = 22e-9, 5.0
VSD_rev = 2.5
def Qoss(V):            # rough scaling used throughout (same as previous review)
    return Qoss75*(V/75)**0.5 if V < 75 else Qoss75*(V/75)
def i_zvs_min(V):       # current at the edge needed to swing the node (2 Coss) within T_SWING_MAX
    return 2*Qoss(V)/T_SWING_MAX

# ---------------- 1) Direct drive ceiling --------------------------------------------------
print("\n== Direct drive, max power at resonance P = (0.9 Vbus)^2 / R  [W]  (independent of C) ==")
print("Vbus   " + "".join(f"R={r:5.2f}  " for r in R_LIST))
for V in [39.0] + V_LIST:
    print(f"{V:5.0f}  " + "".join(f"{(k1*V)**2/r:8.0f}  " for r in R_LIST))
print(f"(Tank current at resonance I = 0.9 Vbus / R; e.g. 84 V, 5.74 ohm: {k1*84/5.74:.1f} A rms)")

# ---------------- 2) Operating point solver ------------------------------------------------
def f_for_lag(L, C, R, lag_deg):
    X = R*math.tan(math.radians(lag_deg))
    a, b, c = L*C, -X*C, -1.0
    w = (-b + math.sqrt(b*b - 4*a*c))/(2*a)
    return w/(2*pi)

def point(V, R, L, C, lag_deg):
    V1 = k1*V
    f = f_for_lag(L, C, R, lag_deg)
    w = 2*pi*f
    Z = complex(R, w*L - 1/(w*C))
    I = V1/abs(Z)
    lag = math.degrees(math.atan2(Z.imag, Z.real)) + 0.0
    if abs(lag) < 1e-9: lag = 0.0
    return dict(V=V, R=R, f=f, f0=1/(2*pi*math.sqrt(L*C)), lag=lag, I=I, Ipk=I*SQ2, P=I*I*R,
                Vc_rms=I/(w*C), Vc_pk=I*SQ2/(w*C), VL_pk=I*SQ2*w*L, i_comm=abs(I*SQ2*math.sin(math.radians(lag))) if lag else 0.0,
                Ifet=I/SQ2)

def op(V, R, L, C, mode):
    """mode 'res': at resonance (ceiling). mode 'zvs': smallest lag with i_comm >= i_zvs_min(V).
    Both then apply the I_LIM current limit by raising f."""
    V1 = k1*V
    lag = 0.0
    if mode == "zvs":
        s = SQ2*i_zvs_min(V)*R/V1          # sin(2*lag)
        lag = 45.0 if s >= 1 else math.degrees(math.asin(s))/2
    if V1*math.cos(math.radians(lag))/R > I_LIM:   # current limit
        lag = math.degrees(math.acos(I_LIM*R/V1))
    o = point(V, R, L, C, lag)
    o["mode"] = mode
    o["limited"] = abs(o["I"] - I_LIM) < 1e-6 or o["I"] > I_LIM - 1e-3
    return o

# ---------------- 3) Choice of C -----------------------------------------------------------
print("\n== Resonant C for the bare coil (no leakage). Power at resonance does NOT depend on C; C sets f and V_C ==")
print("C[uF]  f0_loaded f0_empty f0(L=75uH*) Z0_loaded | Vc_pk 1kW-class (84V,5.74,res) | Vc_pk @I_LIM (84V,3ohm) f")
for C in (0.33e-6, 0.39e-6, 0.44e-6, 0.47e-6, 0.56e-6, 0.68e-6):
    f0l = 1/(2*pi*math.sqrt(L_LOAD*C)); f0e = 1/(2*pi*math.sqrt(L_EMPTY*C)); f075 = 1/(2*pi*math.sqrt(75e-6*C))
    o1 = op(84, 5.74, L_LOAD, C, "res"); o2 = op(84, 3.0, L_LOAD, C, "res")
    print(f"{C*1e6:4.2f}   {f0l/1e3:6.1f}    {f0e/1e3:6.1f}    {f075/1e3:6.1f}     {math.sqrt(L_LOAD/C):5.1f}    |"
          f"        {o1['Vc_pk']:4.0f} V                  |  {o2['Vc_pk']:4.0f} V at {o2['f']/1e3:4.1f} kHz")
print("* L = 75 uH: hypothetical heavier-ferrous / partly-covering pan (assumption, not measured)")
print("Audible limit: f0_empty must stay > 20 kHz -> C < %.2f uF" % (1/((2*pi*20e3)**2*L_EMPTY)*1e6))

C_SEL = 0.44e-6   # 2 x 0.22 uF; 0.39-0.47 uF acceptable (0.39 reproduces ESC1 data exactly)

# ---------------- 4) Operating points + losses ---------------------------------------------
R_shunt_in = 2.0e-3     # input shunt (raised from 0.5 mohm: input current now <= ~15 A)
R_hall = 0.7e-3         # ACS37030 primary resistance (Pololu carrier page: 0.7 mohm)
R_pcb = 1.0e-3          # per leg path
TAND_FILM = 6e-4
P_AUX = 4.0             # MCU, sensors, coil fan (~1.3 W)

def losses(o, Rds=Rds_hot, C=C_SEL):
    I, f, V = o["I"], o["f"], o["V"]
    cond = 4*(I/SQ2)**2*Rds                          # = 2 I^2 Rds
    i_off = max(o["i_comm"], 0.0)
    E_off = 0.5*V*i_off*3e-9*0.3
    sw = 4*E_off*f
    t_sw = 2*Qoss(V)/i_off if i_off > 0 else float("inf")
    if t_sw > 150e-9:                                # partial hard switching (no ZVS): Eoss-type loss, ~Qoss*V/2 per edge
        sw += 4*0.5*Qoss(V)*V*f
    rc = 4*VSD_rev*i_off*10e-9*f                     # adaptive dead time = t_swing + 10 ns
    gate = 4*Qg*Vg*f + 2*0.15
    Pcoil = I*I*R_COIL
    Pcap = I*I*TAND_FILM/(2*pi*f*C)
    sense_hall = 2*I*I*R_hall
    pcb = 2*I*I*R_pcb
    # input current needs Pin; iterate once
    other = cond + sw + rc + gate + Pcap + sense_hall + pcb + P_AUX
    Ppan = o["P"] - Pcoil                            # R (ring-down) includes coil self-R
    Pin = o["P"] + other
    Iin = Pin/V
    sh = Iin*Iin*R_shunt_in
    Pin += sh
    Iin = Pin/V
    total = other + sh + Pcoil
    return dict(cond=cond, sw=sw, rc=rc, gate=gate, sense=sense_hall+sh, pcb=pcb, cap=Pcap, coil=Pcoil,
                fets=cond+sw+rc+gate, total=total, Ppan=Ppan, Pin=Pin, Iin=Iin, eff=Ppan/Pin, t_sw=t_sw)

print(f"\n== Operating points, C = {C_SEL*1e6:.2f} uF, L_loaded = {L_LOAD*1e6:.1f} uH, I_LIM = {I_LIM:.0f} A rms ==")
print("ZVS criterion: node swing <= %.0f ns -> i_edge >= %.2f A @48 V, %.2f A @72 V, %.2f A @84 V"
      % (T_SWING_MAX*1e9, i_zvs_min(48), i_zvs_min(72), i_zvs_min(84)))
hdr = (" mode Vbus  R     f[kHz] lag  P_tank  I_tank Ipk   I_FET  Vc_rms/pk   VL_pk i_edge |"
       " cond  sw   rc   gate sense pcb  cap  coil  | total  Ppan   Iin   eff")
print(hdr)
rows = []
for mode in ("res", "zvs"):
    for V in V_LIST:
        for R in R_LIST:
            o = op(V, R, L_LOAD, C_SEL, mode)
            Ls = losses(o)
            rows.append((o, Ls))
            print(f" {mode:4s} {V:4.0f} {R:5.2f}  {o['f']/1e3:5.1f} {o['lag']:5.1f} {o['P']:6.0f}  {o['I']:5.1f} {o['Ipk']:5.1f} {o['Ifet']:5.1f}"
                  f"  {o['Vc_rms']:4.0f}/{o['Vc_pk']:4.0f}  {o['VL_pk']:5.0f} {o['i_comm']:5.1f} |"
                  f" {Ls['cond']:4.2f} {Ls['sw']:4.2f} {Ls['rc']:4.2f} {Ls['gate']:4.2f} {Ls['sense']:4.2f} {Ls['pcb']:4.2f} {Ls['cap']:4.2f} {Ls['coil']:5.1f} |"
                  f" {Ls['total']:5.1f} {Ls['Ppan']:6.0f} {Ls['Iin']:5.1f} {Ls['eff']*100:5.1f}%" + ("  [I_LIM]" if o["limited"] else ""))

# ---------------- 5) Per-FET loss & thermal --------------------------------------------------
print("\n== Per-FET loss and Tj rise ==")
for (V, R) in ((84, 5.74), (84, 3.0), (48, 5.74)):
    o = op(V, R, L_LOAD, C_SEL, "res")
    Lmax = losses(o, Rds_hot); Ltyp = losses(o, Rds_typ_hot)
    pm = (Lmax["cond"]+Lmax["sw"]+Lmax["rc"])/4; pt = (Ltyp["cond"]+Ltyp["sw"]+Ltyp["rc"])/4
    print(f"  {V} V R={R}: I_tank={o['I']:.1f} A, I_FET={o['Ifet']:.1f} A rms -> {pm:.2f} W/FET (max Rds), {pt:.2f} W (typ); "
          f"Tj rise: no heatsink (21 C/W) {pm*21:.0f} C, heatsink still air (8 C/W) {pm*8:.0f} C")

# ---------------- 6) Coil self-loss vs power -------------------------------------------------
print("\n== Coil self-loss I^2 * 0.38 ohm (upper bound) ==")
for P, R in ((300, 5.74), (500, 5.74), (732, 5.74), (996, 5.74), (1000, 8.25), (1200, 3.0)):
    I = math.sqrt(P/R)
    print(f"  {P:5d} W into {R} ohm: I={I:.1f} A, coil loss {I*I*R_COIL:5.1f} W ({R_COIL/R*100:.1f} % of tank power)")
print("  Coil natural convection estimate: ~0.05 m^2 total surface x h~10 W/m2K -> ~0.5 W/K; 30 W -> ~60 K rise (rough)")

# ---------------- 7) Cap stress & hazards ----------------------------------------------------
print("\n== Cap stress, C = %.2f uF ==" % (C_SEL*1e6))
worst = max((r for r in rows), key=lambda t: t[0]["Vc_pk"])
print(f"  Max normal V_C: {worst[0]['Vc_pk']:.0f} V pk at {worst[0]['V']:.0f} V, R={worst[0]['R']}, I={worst[0]['I']:.1f} A, f={worst[0]['f']/1e3:.1f} kHz")
f0e = 1/(2*pi*math.sqrt(L_EMPTY*C_SEL))
I_empty = k1*84/R_COIL
print(f"  No-pan hazard: f0_empty={f0e/1e3:.1f} kHz; driven AT f0_empty from 84 V: I={I_empty:.0f} A, Vc={I_empty/(2*pi*f0e*C_SEL):.0f} V rms -> must never happen")
for f in (35e3, 40e3, 45e3):
    w = 2*pi*f; Z = complex(R_COIL, w*L_EMPTY - 1/(w*C_SEL)); I = k1*84/abs(Z)
    print(f"  no pan at {f/1e3:.0f} kHz, 84 V: |Z|={abs(Z):.1f} ohm, I={I:.1f} A rms, Vc_pk={I*SQ2/(w*C_SEL):.0f} V")

print("\n== Resonant cap options at the 1 kW-class point (84 V, R=5.74, res) and at I_LIM (84 V, R=3) ==")
o = op(84, 5.74, L_LOAD, C_SEL, "res"); oL = op(84, 3.0, L_LOAD, C_SEL, "res")
caps = [
  ("C0G 1210 630V 22nF (TDK C3225C0G2J223J230AA) x20", 22e-9, 20, 630, 2e-4),
  ("KEMET KC-LINK 3640 500V 220nF (CKC33C224KCGACAUTO) x2", 220e-9, 2, 500, 2e-4),
  ("Generic MKPH induction PP film 1200V 0.22uF x2", 220e-9, 2, 1200, 1e-3),
  ("KEMET R76 PP 1kV 330nF (R76QR3330SE30J) x1 + 5x C0G 22nF", 330e-9, 1, 1000, 6e-4),
]
for name, Cu, N, Vr, tand in caps:
    out = []
    for oo in (o, oL):
        w = 2*pi*oo["f"]; Iu = oo["I"]/N; Pu = Iu**2*tand/(w*Cu)
        out.append(f"I/unit={Iu:5.2f} A, P_total={N*Pu:4.2f} W, Vc_pk={oo['Vc_pk']:.0f} V ({Vr/oo['Vc_pk']:.1f}x margin)")
    print(f"{name}\n   1 kW-class: {out[0]}\n   I_LIM     : {out[1]}")

# ---------------- 8) Sensors ----------------------------------------------------------------
print("\n== Sensor ranges ==")
print(f"  Peak tank/leg current: normal max {max(r[0]['Ipk'] for r in rows):.1f} A pk (I_LIM {I_LIM} A rms = {I_LIM*SQ2:.1f} A pk)")
print(f"  ACS37030-040B3 (+/-40 A, 33 mV/A): {I_LIM*SQ2:.1f} A pk -> {I_LIM*SQ2*33e-3:.2f} V of 1.32 V half-swing; OCP trip 36 A pk -> {36*33e-3:.2f} V")
print(f"  ACS37030-065B3 (+/-65 A, ~20 mV/A): 28 A pk uses {28.3/65*100:.0f} % of range")
print(f"  CT 1:100 rated 20 A: I_LIM {I_LIM} A rms = at rating; 4.7 ohm burden: {I_LIM*SQ2/100*4.7:.2f} V pk")
Iin_max = max(r[1]["Iin"] for r in rows)
print(f"  Input current max {Iin_max:.1f} A; 2 mohm shunt x INA241A2 (20 V/V): {Iin_max*2e-3*20:.2f} V, shunt loss {Iin_max**2*2e-3:.2f} W")

# ---------------- 9) Bus ripple, ZVS, hard switching, bandwidth ------------------------------
print("\n== Bus capacitor ripple (I_rip = sqrt(I_bridge^2 - I_dc^2)) ==")
for (V, R) in ((84, 5.74), (84, 3.0), (48, 5.74), (48, 3.0)):
    o = op(V, R, L_LOAD, C_SEL, "res"); Ls = losses(o)
    Irip = math.sqrt(max(o["I"]**2 - Ls["Iin"]**2, 0))
    dV = Irip/(2*pi*2*o["f"]*60e-6)*SQ2
    print(f"  {V} V R={R}: I_bridge={o['I']:.1f} A, Idc={Ls['Iin']:.1f} A, ripple={Irip:.1f} A rms, dV_pk~{dV:.2f} V (60 uF eff.)")

print("\n== ZVS transition: t = 2*Qoss(V)/i_edge ==")
for i_c in (1, 2, 5, 10, 20):
    print(f"  i_edge={i_c:3d} A: t_swing @84 V ~ {2*Qoss(84)/i_c*1e9:6.1f} ns, @48 V ~ {2*Qoss(48)/i_c*1e9:6.1f} ns")
print(f"  Hard switching at resonance costs ~4 x 0.5 Qoss V f: 84 V/33 kHz -> {4*0.5*Qoss(84)*84*33e3:.2f} W, 48 V -> {4*0.5*Qoss(48)*48*33e3:.2f} W")

print("\n== Sensor bandwidth targets ==")
for f in (30e3, 45e3, 60e3):
    print(f"  fsw={f/1e3:.0f} kHz: 15th harmonic = {15*f/1e6:.2f} MHz; 5 MHz 1st-order phase error {math.degrees(math.atan(f/5e6)):.2f} deg, 1 MHz {math.degrees(math.atan(f/1e6)):.2f} deg")
