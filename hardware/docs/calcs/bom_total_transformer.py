#!/usr/bin/env python3
"""BoM roll-up. FX used (approx., Dec 2026): GBP 1.27, CAD 0.72, EUR 1.08 USD. 'V' = price seen on distributor page; 'E' = estimate, not verified."""
GBP, CAD = 1.27, 0.72
bom = [
 # (block, part, MPN, source, qty, unit_usd, flag)
 ("Power stage","GaN FET 150 V 3 mohm","EPC2305","DigiKey",4,8.81,"V"),
 ("Power stage","Half-bridge GaN gate driver, SO-16","STDRIVEG600","DigiKey",2,6.33,"V"),
 ("Power stage","Bootstrap diode + 5.1 V clamp zener + gate R (per leg)","generic LCSC basic","LCSC",2,0.30,"E"),
 ("Power stage","Bus MLCC 4.7 uF 100 V X7S 1210","GRM32DC72A475KE01L","DigiKey/LCSC",12,0.55,"E"),
 ("Power stage","Bulk electrolytic 100 V ~220 uF low-ESR","MPN TBD","LCSC",2,1.50,"E"),
 ("Tank","Resonant cap PP film 0.22 uF 1200 V DC (induction 'MKPH'), 10-pack","generic","AliExpress",1,5.00,"E"),
 ("Tank","Transformer core E65/32/27 PC40/N87-class pair + bobbin","generic EE65 (or Ferroxcube E65/32/27-3C95)","AliExpress/Farnell",1,12.00,"E"),
 ("Tank","Litz wire ~0.1 mm x 300 strands, 10 m","generic","AliExpress",1,20.00,"E"),
 ("Sensing","Leg current sensor 5 MHz +/-65 A Hall","ACS37030LLZATR-065B3","LCSC/JLC",2,4.00,"E"),
 ("Sensing","Tank current transformer 1:100 20 A","PA1005.100NL (alt ECST1V0805-1100-R)","DigiKey",1,2.28,"V"),
 ("Sensing","Input current-sense amp 110 V CM","INA241A2IDDFR","LCSC/DigiKey",1,3.00,"E"),
 ("Sensing","Input shunt 0.5 mohm 3 W","generic 2512/2725","LCSC",1,1.00,"E"),
 ("Sensing","Op-amp 50 MHz dual (Vcap/Vtank diff amps, CT buffer)","OPA2365AIDR","LCSC",2,1.08,"V"),
 ("Sensing","HV divider resistors 1206 0.1-0.5 % + C-compensation","generic","LCSC",1,3.00,"E"),
 ("Sensing","NTC 10k 0603 x4 + 2 wired NTC leads","generic","LCSC/AliExpress",1,2.00,"E"),
 ("MCU","STM32G474RET6 (via NUCLEO-G474RE: harvest MCU, keep ST-LINK)","NUCLEO-G474RE","DigiKey",1,20.13,"V"),
 ("MCU","Crystal 24 MHz, decoupling, SWD/Tag-Connect footprint, LEDs","generic","LCSC",1,2.00,"E"),
 ("Comms","USB isolator 5 kV FS","ADUM4160BRWZ","DigiKey",1,26.47*CAD,"V"),
 ("Comms","USB-C receptacle + ESD + LDO (upstream side)","generic + TLV75533PDBVR","LCSC",1,1.20,"E"),
 ("Aux power","100 V sync buck 84 V->12 V","LM5164DDAT","DigiKey",1,5.85*CAD,"V"),
 ("Aux power","12 V->5 V buck 3 A","TPS62933DRLR","LCSC",1,0.60,"E"),
 ("Aux power","3.3 V LDO (digital + analog)","TLV75533PDBVR","LCSC",2,0.15,"E"),
 ("Aux power","Inductors/caps/diodes for aux","generic","LCSC",1,2.50,"E"),
 ("Protection","Fault latch/OR logic (74LVC1G74 + 74LVC1G32 class), TVS for logic","generic","LCSC",1,1.00,"E"),
 ("Mechanical","M5 brass bolts/nuts/ring lugs for input, coil, transformer (8 terminations)","hardware","Amazon",1,6.00,"E"),
 ("Mechanical","XT90-S anti-spark connector pair (cable side)","Amass XT90-S","Amazon/AliExpress",1,4.00,"E"),
 ("Mechanical","Inline fuse 40 A + holder","generic","Amazon",1,6.00,"E"),
 ("Thermal","Top-side heatsink ~60x60 mm + insulating gap pad","generic","AliExpress",1,6.00,"E"),
 ("Thermal","Fan 60 mm 12 V PWM (electronics + transformer)","Noctua NF-A6x25 PWM","Amazon",1,15.95,"E"),
 ("Misc","Passives, headers, test points, gate resistors, ferrites","generic","LCSC",1,8.00,"E"),
]
tot = 0
rows=[]
for b,p,m,s,q,u,f in bom:
    ext=q*u; tot+=ext
    rows.append(f"| {b} | {p} | {m} | {s} | {q} | {u:.2f}{'' if f=='V' else ' (est.)'} | {ext:.2f} |")
print("\n".join(rows))
print(f"TOTAL = {tot:.2f} USD")
opts = [("Option: SMD C0G resonant array 20x 22 nF 630 V","C3225C0G2J223J230AA",20,0.585*GBP),
        ("Option: KEMET KC-LINK 2x 0.22 uF 500 V","CKC33C224KCGACAUTO",2,21.10*CAD),
        ("Option: Wurth REDCUBE M5 power tap x4","7461103",4,6.45),
        ("Option: KEMET R76 0.33 uF 1 kV (branded TH)","R76QR3330SE30J",2,2.80*GBP),
        ("Coil fan (not electronics): 92 mm class Noctua","NF-A9x14 PWM (price unverified)",1,20.0)]
for n,m,q,u in opts: print(f"| {n} | {m} | {q} | {u:.2f} | {q*u:.2f} |")
