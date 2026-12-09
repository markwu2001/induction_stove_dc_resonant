#!/usr/bin/env python3
"""Induction heater platform - operating point, resonant cap, transformer and loss budget.
All inputs documented; run: python3 tank_and_losses.py
Fundamental-harmonic approximation (FHA) for the tank; full-bridge, 50 % duty, phase-shift ps.
"""
import math
pi = math.pi

# ---------------- Coil data (from 'Resonant Bridge Basics.html', ring-down fits, C nominal 0.39 uF) ---
C_meas = 0.39e-6
coil = {
    "empty":  dict(f0=25.87e3, Q=41.9, L=97.1e-6, R=0.38),
    "loaded": dict(f0=34.54e3, Q=2.06, L=54.5e-6, R=5.74),
}
print("== Coil data consistency check ==")
for k, c in coil.items():
    f0 = 1/(2*pi*math.sqrt(c["L"]*C_meas))
    R  = 2*pi*c["f0"]*c["L"]/c["Q"]
    print(f"{k:7s}: f0 from L,C = {f0/1e3:6.2f} kHz (doc {c['f0']/1e3}); R = w0L/Q = {R:5.2f} ohm (doc {c['R']})")
R_coil_self = 0.38        # coil's own AC resistance (empty), ohm
R_driven    = 8.25        # min driven |Z| in bode sweep (32.2 kHz) -> apparent R upper bound

# ---------------- Bus assumptions ---------------------------------------------------------
V_BUS = {"13s empty": 39.0, "48 V nom": 48.0, "72 V nom": 72.0, "20s full": 84.0}
k1 = 2*math.sqrt(2)/pi        # V1rms / Vbus for full-bridge square wave = 0.9003
print(f"\nV1rms/Vbus (full bridge, ps=180) = {k1:.4f}")

# ---------------- 1) Direct drive (no transformer): max power at resonance ------------------
print("\n== Direct drive, max power at resonance P = (0.9 Vbus)^2 / R  [W] ==")
Rs = [3.0, 5.74, 8.25, 10.0]
print("Vbus   " + "".join(f"R={r:5.2f}  " for r in Rs))
for name, V in V_BUS.items():
    print(f"{V:5.0f}  " + "".join(f"{(k1*V)**2/r:8.0f}  " for r in Rs))
print("Bus voltage needed for 1.5 kW at resonance, R=5.74: %.0f V; R=8.25: %.0f V"
      % (math.sqrt(1500*5.74)/k1, math.sqrt(1500*8.25)/k1))

# ---------------- 2) Transformer ratio selection --------------------------------------------
print("\n== Minimum turns ratio n = Nsec/Npri for P at Vbus=48 V (at resonance, zero margin) ==")
for P in (1000, 1500):
    print(f"P={P}: " + ", ".join(f"R={r}: n>={math.sqrt(P*r)/(k1*48):.2f}" for r in Rs))

# ---------------- 3) Operating points -----------------------------------------------------
def op_point(P, Vbus, R, L, C, n, Lm_pri=None, f_hint=None):
    """Return dict for full square-wave drive (ps=180), solve f above resonance so that P delivered.
    Tank (secondary side): R + j(wL - 1/wC). Bridge fundamental referred to secondary: n*k1*Vbus."""
    V1 = n*k1*Vbus
    I = math.sqrt(P/R)                 # secondary/tank current rms
    Zmag = V1/I
    if Zmag < R:                       # cannot reach P even at resonance
        return None
    X = math.sqrt(Zmag**2 - R**2)      # inductive (above resonance)
    # solve wL - 1/(wC) = X  ->  L C w^2 - X C w - 1 = 0
    a, b, c = L*C, -X*C, -1.0
    w = (-b + math.sqrt(b*b - 4*a*c))/(2*a)
    f = w/(2*pi)
    f0 = 1/(2*pi*math.sqrt(L*C))
    lag = math.degrees(math.atan2(X, R))
    Xc = 1/(w*C)
    Vc = I*Xc
    VL = I*w*L
    Ipk = I*math.sqrt(2)
    # magnetizing current of transformer (triangular, referred to primary), peak = Vbus/(4 f Lm)
    Im_pk = Vbus/(4*f*Lm_pri) if Lm_pri else 0.0
    Ipri_load = n*I
    Ipri_rms = math.sqrt(Ipri_load**2 + (Im_pk/math.sqrt(3))**2)
    # current at switching instant (leg A rising edge, ps=180): load part Ipk*sin(lag) + magnetizing peak
    i_comm = n*Ipk*math.sin(math.radians(lag)) + Im_pk
    return dict(P=P, Vbus=Vbus, R=R, n=n, f=f, f0=f0, lag=lag, I=I, Ipk=Ipk, Vc_rms=Vc, Vc_pk=Vc*math.sqrt(2),
                VL_pk=VL*math.sqrt(2), Ipri=Ipri_rms, Ipri_pk=n*Ipk+Im_pk, i_comm=i_comm, Im_pk=Im_pk, Iin=P/Vbus)

# Design values
L_load  = 54.5e-6          # loaded coil L (thin sheet)
L_leak  = 4e-6             # assumed transformer leakage referred to secondary (to be measured)
Ltank   = L_load + L_leak
N_PRI, N_SEC = 10, 22      # proposed: 10:22 -> n = 2.2 (taps 20/22/25 -> 2.0/2.2/2.5)
n = N_SEC/N_PRI
Lm_pri  = 300e-6           # assumed magnetizing inductance referred to primary (ungapped E65, 10 t, AL~3-6 uH)

print(f"\n== Proposed transformer {N_PRI}:{N_SEC} (n={n:.2f}); Ltank = {Ltank*1e6:.1f} uH incl. {L_leak*1e6:.0f} uH leakage ==")
for C in (0.27e-6, 0.33e-6, 0.39e-6, 0.47e-6, 0.68e-6):
    f0l = 1/(2*pi*math.sqrt(Ltank*C)); f0e = 1/(2*pi*math.sqrt((97.1e-6+L_leak)*C))
    Z0 = math.sqrt(Ltank/C)
    print(f"C={C*1e6:.2f} uF: f0 loaded {f0l/1e3:5.1f} kHz, empty {f0e/1e3:5.1f} kHz, Z0={Z0:5.1f} ohm")

C_SEL = 0.44e-6   # nominal; 0.40-0.47 uF acceptable (population option)
print(f"\n== Operating points, C = {C_SEL*1e6:.2f} uF, ps=180 (frequency control) ==")
hdr = "  P    Vbus   R     f[kHz] f0    lag   I_tank Vc_rms Vc_pk  VL_pk  Ipri_rms Ipri_pk i_comm  Iin"
print(hdr)
ops = []
for P in (1000, 1500):
    for V in (48.0, 72.0):
        for R in (3.0, 5.74, 8.25):
            o = op_point(P, V, R, Ltank, C_SEL, n, Lm_pri)
            if o is None:
                print(f"{P:5d} {V:5.0f} {R:5.2f}  -- not reachable at ps=180 (needs higher n)")
                continue
            ops.append(o)
            print(f"{P:5d} {V:5.0f} {R:5.2f}  {o['f']/1e3:6.1f} {o['f0']/1e3:5.1f} {o['lag']:5.1f} {o['I']:6.1f} {o['Vc_rms']:6.0f} "
                  f"{o['Vc_pk']:6.0f} {o['VL_pk']:6.0f} {o['Ipri']:8.1f} {o['Ipri_pk']:7.1f} {o['i_comm']:6.1f} {o['Iin']:5.1f}")

# Worst-case cap voltage: max power, lowest frequency -> evaluate also 84 V and power-limit cases
print("\nCap stress worst cases (C=%.2f uF):" % (C_SEL*1e6))
for (P, V, R) in [(1500, 84, 3.0), (1500, 48, 3.0), (1500, 48, 5.74), (1500, 84, 10.0)]:
    o = op_point(P, V, R, Ltank, C_SEL, n, Lm_pri)
    if o: print(f"  P={P} V={V} R={R}: f={o['f']/1e3:.1f} kHz Vc_pk={o['Vc_pk']:.0f} V, I={o['I']:.1f} A, Ipri={o['Ipri']:.1f} A")

# Empty-coil (no pan) hazard: Q=42, if driven at f0_empty full power
Le = 97.1e-6 + L_leak
f0e = 1/(2*pi*math.sqrt(Le*C_SEL))
I_empty_res = n*k1*84/0.38
print(f"\nNo-pan hazard: f0_empty={f0e/1e3:.1f} kHz; if driven AT f0_empty at 84 V: I={I_empty_res:.0f} A, Vc={I_empty_res/(2*pi*f0e*C_SEL):.0f} V rms -> must never happen (pan detect + OVP/OCP).")
# no-pan at a typical operating frequency e.g. 40 kHz
for f in (40e3, 45e3):
    w = 2*pi*f; Z = complex(0.38, w*Le - 1/(w*C_SEL)); I = n*k1*84/abs(Z)
    print(f"  no pan at {f/1e3:.0f} kHz, 84 V: |Z|={abs(Z):.1f} ohm, I={I:.1f} A rms, Vc_pk={I*math.sqrt(2)/(w*C_SEL):.0f} V")

# ---------------- 4) Resonant capacitor technology comparison --------------------------------
print("\n== Resonant cap options at worst nominal point (1.5 kW, 48 V, R=5.74) ==")
o = op_point(1500, 48, 5.74, Ltank, C_SEL, n, Lm_pri)
I, f = o["I"], o["f"]; w = 2*pi*f
caps = [
  # name, unit C, count, V rating (DC), tan_delta at ~35-50 kHz (assumed), unit price USD
  ("C0G 1210 630V 22nF (TDK C3225C0G2J223J230AA) x20", 22e-9, 20, 630, 2e-4, 0.53),
  ("KEMET KC-LINK 3640 500V 220nF (CKC33C224KCGACAUTO) x2", 220e-9, 2, 500, 2e-4, 15.4),
  ("KEMET R76 PP 1kV 330nF (R76QR3330SE30J) x1 + 5x C0G 22nF trim", 330e-9, 1, 1000, 6e-4, 3.55),
  ("Generic MKPH induction cap 1200V 0.40uF (AliExpress/eBay) x1", 400e-9, 1, 1200, 1e-3, 0.60),
  ("Generic MKPH induction cap 1200V 0.22uF x2", 220e-9, 2, 1200, 1e-3, 0.40),
]
for name, Cu, N, Vr, tand, price in caps:
    Ceff = N*Cu
    Iu = I/N
    esr_u = tand/(w*Cu)
    Pu = Iu**2*esr_u
    print(f"{name}\n   -> {Ceff*1e6:.3f} uF, I/unit={Iu:.2f} A rms, ESR/unit(tan d)={esr_u*1e3:.1f} mohm, "
          f"P/unit={Pu*1e3:.0f} mW, P_total={N*Pu:.2f} W, Vc_pk={o['Vc_pk']:.0f} V vs {Vr} V DC rating, cost=${N*price:.2f}")
o3 = op_point(1500, 48, 3.0, Ltank, C_SEL, n, Lm_pri)
print(f"   worst-case (R=3, 1.5 kW, 48 V): I={o3['I']:.1f} A rms, Vc_pk={o3['Vc_pk']:.0f} V; with Ipri limited to 40 A: I={40/n:.1f} A, Vc_pk={40/n*math.sqrt(2)/(2*pi*o3['f']*C_SEL):.0f} V")

# ---------------- 5) Loss budget -------------------------------------------------------------
print("\n== Loss budget (EPC2305: Rds 2.2 typ/3.0 max mohm @25C; x1.5 at Tj=100C) ==")
Rds_hot = 3.0e-3*1.5        # worst-case max Rds at ~100 C
Rds_typ_hot = 2.2e-3*1.5
Qoss, Vq = 103e-9, 75.0     # EPC2305 Qoss at 75 V
Qg, Vg = 22e-9, 5.0
VSD_rev = 2.5               # GaN third-quadrant drop with Vgs=0 (approx, datasheet 1.4 V at 0.5 A; higher at 20 A)
t_dead = 25e-9
R_shunt_in = 0.5e-3
R_hall = 1.0e-3             # ACS37030 primary conductor resistance - ASSUMED, verify in datasheet
R_pcb  = 1.0e-3             # PCB copper per leg path (2 oz outer, 1 oz inner) - estimate
def losses(o, Rds):
    Ip = o["Ipri"]; f = o["f"]; V = o["Vbus"]
    cond = 4*(Ip/math.sqrt(2))**2*Rds                 # 4 FETs, each conducts half period
    # ZVS turn-off: most current diverted into Coss; estimate E_off = 0.5*V*I*t_f*k, t_f=3 ns, k=0.3
    I_off = max(o["i_comm"], 0)
    E_off = 0.5*V*I_off*3e-9*0.3
    sw = 4*E_off*f
    # node swing time and reverse-conduction time in dead time
    Qsw = 2*Qoss*(V/Vq)**0.5 if V < Vq else 2*Qoss*(V/Vq)  # rough scaling
    t_swing = Qsw/I_off if I_off > 0 else float('inf')
    t_rc = max(t_dead - t_swing, 0)
    rc = 4*VSD_rev*I_off*t_rc*f
    gate = 4*Qg*Vg*f + 2*0.15                         # gate charge + ~0.15 W per driver quiescent/LDO
    sense = (o["Iin"]**2*R_shunt_in) + 2*Ip**2*R_hall
    pcb = 2*Ip**2*R_pcb
    return dict(cond=cond, sw=sw, rc=rc, gate=gate, sense=sense, pcb=pcb, t_swing=t_swing, t_rc=t_rc)

# transformer loss (E65/32/27, PC40/N87-class) - estimate
Ve_E65 = 79e-6; Ae_E65 = 535e-6
def xfmr_loss(o):
    f = o["f"]; V = o["Vbus"]
    B = V/(4*f*N_PRI*Ae_E65)                       # peak flux density, square-wave primary
    # Steinmetz fit for PC40-class @100C: Pv[W/m3] = k f^a B^b, fitted to ~ 410 kW/m3 @100k/0.2T and ~ 75 kW/m3 @25k/0.2T
    a = math.log(410/75)/math.log(100/25)
    b = 2.6
    k = 410e3/((100e3**a)*(0.2**b))
    Pcore = k*(f**a)*(B**b)*Ve_E65
    # copper: Litz, MLT 0.13 m, pri 10 t 10 mm2, sec 22 t 4.5 mm2, Fr=1.3
    rho = 1.9e-8
    Rp = rho*N_PRI*0.13/10e-6*1.3; Rsec = rho*N_SEC*0.13/4.5e-6*1.3
    Pcu = o["Ipri"]**2*Rp + o["I"]**2*Rsec
    return B, Pcore, Pcu

print(" case                       | cond  sw   rc   gate sense pcb | FETs+drv | xfmr core cu (B)    | cap | coil_self | total loss | eff(DC->pan)")
for o in ops:
    if o["R"] not in (5.74, 3.0, 8.25): continue
    L = losses(o, Rds_hot)
    B, Pcore, Pcu = xfmr_loss(o)
    esr_cap = 6e-4/(2*pi*o["f"]*C_SEL)     # R76-class PP, tan d 6e-4
    Pcap = o["I"]**2*esr_cap
    Pcoil = o["I"]**2*R_coil_self
    semi = L["cond"]+L["sw"]+L["rc"]+L["gate"]
    total = semi + L["sense"] + L["pcb"] + Pcore + Pcu + Pcap + Pcoil + 4.0   # +4 W aux (MCU, sensors, fan)
    Pin = o["P"] + total - Pcoil           # o['P'] = I^2 R includes coil self-R; pan power = P - Pcoil
    Ppan = o["P"] - Pcoil
    eff = Ppan/(Ppan + total)
    print(f" {o['P']:4d} W {o['Vbus']:3.0f} V R={o['R']:4.2f}      | {L['cond']:4.1f} {L['sw']:4.2f} {L['rc']:4.2f} {L['gate']:4.2f} {L['sense']:4.1f} {L['pcb']:4.1f} |"
          f" {semi:6.1f}   | {Pcore:4.1f} {Pcu:4.1f} ({B*1000:3.0f} mT) | {Pcap:3.1f} | {Pcoil:6.1f}    | {total:6.1f}     | {eff*100:5.1f} %  (tswing {L['t_swing']*1e9:.0f} ns)")

# per-FET dissipation & temperature
o = op_point(1500, 48, 3.0, Ltank, C_SEL, n, Lm_pri)
L = losses(o, Rds_hot)
Pfet = (L["cond"]+L["sw"]+L["rc"])/4
print(f"\nWorst case per-FET loss (1.5 kW, 48 V, R=3 -> Ipri={o['Ipri']:.1f} A rms): {Pfet:.2f} W")
o = op_point(1500, 48, 5.74, Ltank, C_SEL, n, Lm_pri)
L = losses(o, Rds_hot); Pfet_nom = (L["cond"]+L["sw"]+L["rc"])/4
L2 = losses(o, Rds_typ_hot); Pfet_typ = (L2["cond"]+L2["sw"]+L2["rc"])/4
print(f"Nominal per-FET loss (1.5 kW, 48 V, R=5.74 -> Ipri={o['Ipri']:.1f} A): {Pfet_nom:.2f} W (max Rds), {Pfet_typ:.2f} W (typ Rds)")
for Rth, label in ((21, "EPC EVB-like 4-layer, no heatsink (RthJA 21 C/W)"), (8, "top-side heatsink + TIM, still air (~8 C/W per FET)"), (4, "top-side heatsink + Noctua 40-60 mm fan (~4 C/W per FET)")):
    print(f"  Tj rise @ {Pfet_nom:.2f} W, {label}: {Pfet_nom*Rth:.0f} C")

print("\n== Secondary taps 17/22/27 turns (n=1.7/2.2/2.7): primary current at 1.5 kW, R=5.74 ==")
for nt in (1.7, 2.2, 2.7):
    for V in (48, 72, 84):
        oo = op_point(1500, V, 5.74, Ltank, C_SEL, nt, Lm_pri)
        print(f"  n={nt}: V={V}: " + ("unreachable" if oo is None else f"f={oo['f']/1e3:.1f} kHz lag={oo['lag']:.0f} deg Ipri={oo['Ipri']:.1f} A rms, cond loss(4 FETs, hot max Rds)={4*(oo['Ipri']/math.sqrt(2))**2*Rds_hot:.1f} W"))

# Input capacitor ripple: rectified sinusoid of primary current
print("\n== Bus capacitor ripple ==")
for (P, V, R) in ((1500, 48, 5.74), (1500, 48, 3.0), (1000, 72, 5.74)):
    o = op_point(P, V, R, Ltank, C_SEL, n, Lm_pri)
    Irms = o["Ipri"]; Idc = o["Iin"]
    Irip = math.sqrt(max(Irms**2 - Idc**2, 0))
    Cbus = 60e-6
    dV = Irip/(2*pi*2*o["f"]*Cbus)*math.sqrt(2)
    print(f"  {P} W {V} V R={R}: Ibridge_rms={Irms:.1f} A, Idc={Idc:.1f} A, cap ripple={Irip:.1f} A rms, dV_pk~{dV:.2f} V with 60 uF effective")

# ZVS commutation time vs dead time
print("\n== ZVS transition: t = 2*Qoss(V)/i_comm (Qoss EPC2305 103 nC @75 V) ==")
for i_c in (2, 5, 10, 20, 40):
    print(f"  i_comm={i_c:3d} A: t_swing @84 V ~ {2*103e-9*(84/75)/i_c*1e9:6.1f} ns, @48 V ~ {2*103e-9*(48/75)**0.5/i_c*1e9:6.1f} ns")
print("  Lm_pri=300 uH adds Im_pk = Vbus/(4 f Lm) = %.1f A at 48 V/40 kHz (helps ZVS at light load)" % (48/(4*40e3*300e-6)))

# Hard-switching penalty (fault case, below resonance)
Eoss = 0.5*1053e-12*84**2
print(f"\nHard switching (below resonance) per edge >= Eoss-ish {Eoss*1e6:.1f} uJ (Coss(er)) + overlap; 4 edges @40 kHz -> >= {4*Eoss*40e3:.2f} W + V*I overlap (~{0.5*84*40*5e-9*4*40e3:.1f} W at 40 A, 5 ns)")

# ---------------- 6) Sensor bandwidth -------------------------------------------------------
print("\n== Sensor bandwidth targets ==")
for f in (30e3, 60e3, 100e3):
    print(f"  fsw={f/1e3:.0f} kHz: 15th harmonic = {15*f/1e6:.2f} MHz; phase error of 1st-order sensor with BW 5 MHz at fsw = {math.degrees(math.atan(f/5e6)):.2f} deg, at 1 MHz BW = {math.degrees(math.atan(f/1e6)):.2f} deg; 1 deg phase at fsw = {1/360/f*1e9:.0f} ns")
