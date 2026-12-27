"""ESC2-IH: 2-phase (full-bridge) 150 V GaN induction-heater development board.

Single source of truth for the netlist.  `gen_pcb.py` and `gen_sch.py` both read
`PARTS` (list of dicts) so schematic and board cannot drift apart.

Each part: ref, fp (KiCad lib:footprint or esc2:name), value, sym (symbol kind for the
schematic generator), pins {pad_number: net}, group (schematic sheet), mpn, note.
Pad numbers that are not listed are left unconnected (no-connect).
"""

PARTS = []
PINNAMES = {}   # sym -> {pad: pin name}


def add(ref, fp, value, sym, pins, group, mpn="", note="", dnp=False):
    PARTS.append(dict(ref=ref, fp=fp, value=value, sym=sym, pins={str(k): v for k, v in pins.items()},
                      group=group, mpn=mpn, note=note, dnp=dnp))


def R(ref, val, a, b, group, fp="R0603", mpn="", note="", dnp=False):
    add(ref, "Resistor_SMD:R_%s" % {"R0603": "0603_1608Metric", "R0805": "0805_2012Metric",
                                    "R1206": "1206_3216Metric", "R2512": "2512_6332Metric"}[fp],
        val, "R", {1: a, 2: b}, group, mpn, note, dnp)


def C(ref, val, a, b, group, fp="C0603", mpn="", note=""):
    add(ref, "Capacitor_SMD:C_%s" % {"C0603": "0603_1608Metric", "C0805": "0805_2012Metric",
                                     "C1210": "1210_3225Metric"}[fp],
        val, "C", {1: a, 2: b}, group, mpn, note)


# ---------------------------------------------------------------- symbol pin names
PINNAMES["FET"] = {1: "G", 2: "S", 3: "D", 4: "S", 5: "D", 6: "S", 7: "D"}
PINNAMES["HALL"] = {1: "IP+", 2: "IP-", 3: "GND", 4: "VREF", 5: "VIOUT", 6: "VDD"}
PINNAMES["DRV"] = {1: "LIN", 2: "SD_OD", 3: "HIN", 4: "VCC", 5: "PVCC", 6: "NC1", 7: "SGND", 8: "NC2",
                   9: "PGND", 10: "LOFF", 11: "LON", 12: "NC3", 13: "OUT", 14: "HOFF", 15: "HON", 16: "BOOT"}
PINNAMES["CT"] = {1: "S1", 2: "NC", 3: "S2", 4: "NC", 5: "NC", 6: "NC", 7: "P2", 8: "P1"}
PINNAMES["BUCK"] = {1: "GND", 2: "VIN", 3: "EN/UVLO", 4: "RON", 5: "FB", 6: "PGOOD", 7: "BST", 8: "SW", 9: "EP"}
PINNAMES["LDO"] = {1: "IN", 2: "GND", 3: "EN", 4: "NC", 5: "OUT"}
PINNAMES["OPA"] = {1: "OUT", 2: "V-", 3: "+IN", 4: "-IN", 5: "V+"}
PINNAMES["R"] = {1: "1", 2: "2"}
PINNAMES["C"] = {1: "1", 2: "2"}
PINNAMES["TB2"] = {1: "1", 2: "2"}
PINNAMES["CFILM"] = {1: "1", 2: "2"}
PINNAMES["CPOL"] = {1: "+", 2: "-"}
PINNAMES["MCU"] = {1: "VBAT", 2: "PC13", 3: "PC14", 4: "PC15", 5: "PF0", 6: "PF1", 7: "PG10/NRST", 8: "PA0",
                   9: "PA1", 10: "PA2", 11: "PA3", 12: "PA4", 13: "PA5", 14: "PA6", 15: "PA7", 16: "PC4",
                   17: "PB0", 18: "PB1", 19: "PB2", 20: "VREF+", 21: "VDDA", 22: "PB10", 23: "VDD",
                   24: "PB11", 25: "PB12", 26: "PB13", 27: "PB14", 28: "PB15", 29: "PC6", 30: "PA8",
                   31: "PA9", 32: "PA10", 33: "PA11", 34: "PA12", 35: "VDD", 36: "PA13", 37: "PA14",
                   38: "PA15", 39: "PC10", 40: "PC11", 41: "PB3", 42: "PB4", 43: "PB5", 44: "PB6",
                   45: "PB7", 46: "PB8/BOOT0", 47: "PB9", 48: "VDD", 49: "VSS"}
for n in (1, 2, 3, 4, 5, 6):
    PINNAMES["HDR%d" % n] = {i: str(i) for i in range(1, n + 1)}
PINNAMES["TP"] = {1: "1"}
PINNAMES["LED"] = {1: "K", 2: "A"}
PINNAMES["D"] = {1: "K", 2: "A"}
PINNAMES["SW"] = {1: "1", 2: "2"}
PINNAMES["L"] = {1: "1", 2: "2"}
PINNAMES["FB"] = {1: "1", 2: "2"}

# ================================================================ 1. power stage
G = "Power stage"
add("J1", "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-3-2-5.08_1x02_P5.08mm_Horizontal",
    "VBUS in 36-84 V", "TB2", {1: "GND", 2: "VBUS"}, G, note="Temporary terminal block (XT90 later)")
add("J2", "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-3-2-5.08_1x02_P5.08mm_Horizontal",
    "Coil / tank", "TB2", {1: "TANK_A", 2: "TANK_B"}, G, note="Coil leads; series caps are on board")

FET = "esc2:EPC2305_D0606F"
for ref, g, s, d in (("Q1", "G_HA", "SW_A", "VD_HA"), ("Q2", "G_LA", "SRC_LA", "SW_A"),
                     ("Q3", "G_HB", "SW_B", "VD_HB"), ("Q4", "G_LB", "SRC_LB", "SW_B")):
    add(ref, FET, "EPC2305", "FET", {1: g, 2: s, 3: d, 4: s, 5: d, 6: s, 7: d}, G, mpn="EPC2305")

HALL = "esc2:ACS37030_LZ"
for ref, ipp, ipn, leg, pos in (("S1", "VBUS", "VD_HA", "A", "H"), ("S2", "SRC_LA", "GND", "A", "L"),
                                ("S3", "VBUS", "VD_HB", "B", "H"), ("S4", "SRC_LB", "GND", "B", "L")):
    tag = "%s%s" % (pos, leg)
    add(ref, HALL, "ACS37030-040B3", "HALL",
        {1: ipp, 2: ipn, 3: "GND", 5: "ISR_" + tag, 6: "3V3A"}, G, mpn="ACS37030LLZATR-040B3",
        note="%s-side FET %s current, +/-40 A, 33 mV/A, DC-5 MHz" % ("High" if pos == "H" else "Low", leg))
    R("R%s" % (ref[1:] + "F"), "100", "ISR_" + tag, "IS_" + tag, "Sensors")
    C("C%s" % (ref[1:] + "F"), "1n", "IS_" + tag, "GND", "Sensors")
    C("C%s" % (ref[1:] + "V"), "100n", "3V3A", "GND", "Sensors")

# high-side sense bypass (populate = high-side sense shorted out; DNP = data-capture mode)
R("RB1", "0R 2512", "VBUS", "VD_HA", G, fp="R2512", dnp=True, note="Populate to bypass S1 (leg A high-side sense)")
R("RB2", "0R 2512", "VBUS", "VD_HB", G, fp="R2512", dnp=True, note="Populate to bypass S3 (leg B high-side sense)")

# bus decoupling (loop caps sit on the VBUS side of the high-side sensors)
for i, ref in enumerate(("C1", "C2", "C3", "C4")):
    C(ref, "10u/100V", "VBUS", "GND", G, fp="C1210", mpn="X7R 100V 1210")
for i, ref in enumerate(("C5", "C6", "C7", "C8")):
    C(ref, "100n/100V", "VBUS", "GND", G, fp="C0805", mpn="X7R 100V")
add("C9", "Capacitor_THT:CP_Radial_D10.0mm_P5.00mm", "220u/100V", "CPOL", {1: "VBUS", 2: "GND"}, G,
    note="Bulk electrolytic")

# gate drivers
for leg, u, sw, src, q_h, q_l in (("A", "U1", "SW_A", "SRC_LA", "G_HA", "G_LA"),
                                  ("B", "U2", "SW_B", "SRC_LB", "G_HB", "G_LB")):
    n = "1" if leg == "A" else "2"
    boot = "BOOT_" + leg
    bd = "BOOTD_" + leg
    hin, lin = "HIN_" + leg, "LIN_" + leg
    add(u, "Package_SO:SOIC-16_3.9x9.9mm_P1.27mm", "STDRIVEG600", "DRV",
        {1: lin, 2: "DRV_SD", 3: hin, 4: "5V2", 5: "5V2", 7: "GND", 9: src, 10: "GOFF_L" + leg,
         11: "GON_L" + leg, 13: sw, 14: "GOFF_H" + leg, 15: "GON_H" + leg, 16: boot}, G, mpn="STDRIVEG600",
        note="Half-bridge GaN driver, leg " + leg)
    R("R%sH1" % leg, "3.3", "GON_H" + leg, q_h, G)
    R("R%sH2" % leg, "1", "GOFF_H" + leg, q_h, G)
    R("R%sL1" % leg, "3.3", "GON_L" + leg, q_l, G)
    R("R%sL2" % leg, "1", "GOFF_L" + leg, q_l, G)
    C("C%sBT" % leg, "220n/25V", boot, sw, G)
    R("R%sBT" % leg, "2.2", "5V2", bd, G)
    add("D%sB" % leg, "Diode_SMD:D_SOD-123", "200V Schottky", "D", {1: boot, 2: bd}, G, mpn="e.g. BAS3010/ RB160 class 200V")
    add("D%sZ" % leg, "Diode_SMD:D_SOD-123", "5V6 zener", "D", {1: boot, 2: sw}, G, mpn="BZT52C5V6")
    C("C%sVC" % leg, "1u/16V", "5V2", "GND", G, fp="C0805")
    C("C%sVP" % leg, "100n/16V", "5V2", src, G)
    R("R%sP1" % leg, "10k", hin, "GND", G)
    R("R%sP2" % leg, "10k", lin, "GND", G)

# ================================================================ 2. resonant tank + coil current sense
G = "Tank"
for ref, a, b in (("CA1", "SW_A", "X_A"), ("CA2", "SW_A", "X_A"), ("CB1", "SW_B", "TANK_B"), ("CB2", "SW_B", "TANK_B")):
    add(ref, "Capacitor_THT:C_Rect_L31.5mm_W13.0mm_P27.50mm_MKS4", "0.47u/630V MKP", "CFILM", {1: a, 2: b}, G,
        mpn="MKP film 0.47uF 630VDC P27.5 (e.g. WIMA MKP10)", note="Two in parallel per side = 0.94uF; series total 0.47uF")
add("T1", "esc2:PA1005_100NL", "PA1005.100NL", "CT", {8: "X_A", 7: "TANK_A", 1: "CT_S1", 3: "GND"}, G, mpn="PA1005.100NL",
    note="1:100 coil-current transformer, in series with the coil")
R("R_BRD", "4.7", "CT_S1", "GND", G, fp="R1206", note="Burden, 1%")
R("R_CG", "10k", "CT_S1", "CT_N", G)
R("R_CF", "10k", "CT_N", "ICOIL_OP", G)
R("R_CB1", "30k", "3V3A", "CT_BIAS", G)
R("R_CB2", "10k", "CT_BIAS", "GND", G)
C("C_CB", "100n", "CT_BIAS", "GND", G)
add("U6", "Package_TO_SOT_SMD:SOT-23-5", "OPA365", "OPA", {1: "ICOIL_OP", 2: "GND", 3: "CT_BIAS", 4: "CT_N", 5: "3V3A"}, G,
    mpn="OPA365AIDBVR", note="Inverting stage: V = 1.65 V - Vs; +/-1.33 V at 28 A pk")
C("C_U6", "100n", "3V3A", "GND", G)
R("R_COF", "100", "ICOIL_OP", "I_COIL", G)
C("C_COF", "1n", "I_COIL", "GND", G)

# ================================================================ 3. aux power
G = "Aux power"
add("U3", "Package_SO:HSOP-8-1EP_3.9x4.9mm_P1.27mm_EP2.41x3.1mm", "LM5164", "BUCK",
    {1: "GND", 2: "VBUS", 3: "UVLO", 4: "RON", 5: "FB", 7: "BST", 8: "SW_AUX", 9: "GND"}, G, mpn="LM5164DDAT",
    note="100 V buck, VBUS -> 5.2 V (gate rail), 300 kHz")
C("C_I1", "2.2u/100V", "VBUS", "GND", G, fp="C1210")
C("C_I2", "2.2u/100V", "VBUS", "GND", G, fp="C1210")
C("C_I3", "100n/100V", "VBUS", "GND", G, fp="C0805")
R("R_UV1", "1M", "VBUS", "UVLO", G, fp="R1206")
R("R_UV2", "56k", "UVLO", "GND", G)
R("R_ON", "43.2k", "RON", "GND", G)
C("C_BST", "100n/25V", "BST", "SW_AUX", G)
add("L1", "Inductor_SMD:L_Bourns_SRN6045TA", "33u", "L", {1: "SW_AUX", 2: "5V2"}, G, mpn=">=1.5 A Isat, 33 uH")
C("C_O1", "22u/10V", "5V2", "GND", G, fp="C1210")
C("C_O2", "22u/10V", "5V2", "GND", G, fp="C1210")
R("R_FB1", "100k", "5V2", "FB", G)
R("R_FB2", "30.1k", "FB", "GND", G)
R("R_RP", "270k", "SW_AUX", "RPL", G)
C("C_RP1", "3.3n", "RPL", "5V2", G)
C("C_RP2", "56p", "RPL", "FB", G)
add("U4", "Package_TO_SOT_SMD:SOT-23-5", "TLV75533", "LDO", {1: "5V2", 2: "GND", 3: "5V2", 5: "3V3"}, G, mpn="TLV75533PDBVR")
C("C_L1", "1u", "5V2", "GND", G)
C("C_L2", "1u", "3V3", "GND", G)
add("FB1", "Inductor_SMD:L_0603_1608Metric", "Ferrite 600R", "FB", {1: "3V3", 2: "3V3A"}, G, mpn="BLM18 class")
C("C_A1", "4.7u", "3V3A", "GND", G, fp="C0805")

# ================================================================ 4. MCU (reuses ESC1 MCU: STM32G431CB)
G = "MCU"
mcu = {1: "3V3", 2: "BTN", 7: "NRST", 8: "IS_HA", 9: "IS_HB", 10: "I_COIL", 11: "AUX_ADC", 12: "IS_LA", 13: "IS_LB",
       14: "TEMP", 15: "VBUS_SENSE", 20: "3V3A", 21: "3V3A", 22: "DRV_EN", 23: "3V3", 25: "DRV_SD", 26: "LIN_A",
       30: "HIN_A", 31: "HIN_B", 34: "LIN_B", 35: "3V3", 36: "SWDIO", 37: "SWCLK", 43: "LED_K", 44: "UART_TX",
       45: "UART_RX", 46: "BOOT0", 48: "3V3", 49: "GND"}
add("U5", "Package_DFN_QFN:QFN-48-1EP_7x7mm_P0.5mm_EP5.6x5.6mm", "STM32G431CBU6", "MCU", mcu, G, mpn="STM32G431CBU6",
    note="Same MCU as B-G431B-ESC1. TIM1 CH1/CH1N + CH2/CH2N = full bridge")
for i, p in enumerate(("U5a", "U5b", "U5c", "U5d")):
    pass
for ref in ("C_M1", "C_M2", "C_M3"):
    C(ref, "100n", "3V3", "GND", G)
C("C_M4", "4.7u", "3V3", "GND", G, fp="C0805")
C("C_M5", "100n", "3V3A", "GND", G)
C("C_M6", "1u", "3V3A", "GND", G)
C("C_M7", "100n", "NRST", "GND", G)
R("R_BT0", "10k", "BOOT0", "GND", G)
add("J5", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", "BOOT0 jumper", "HDR2", {1: "BOOT0", 2: "3V3"}, G)
add("J3", "Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical", "SWD", "HDR5",
    {1: "3V3", 2: "SWDIO", 3: "SWCLK", 4: "NRST", 5: "GND"}, G)
add("J4", "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical", "UART", "HDR3",
    {1: "GND", 2: "UART_TX", 3: "UART_RX"}, G)
R("R_LED", "1k", "3V3", "LED_A", G)
add("D1", "LED_SMD:LED_0603_1608Metric", "green", "LED", {1: "LED_K", 2: "LED_A"}, G)
add("SW1", "Button_Switch_SMD:SW_SPST_PTS810", "USER", "SW", {1: "BTN", 2: "GND"}, G)
R("R_DEN", "1k", "DRV_EN", "DRV_SD", G, note="PB10 drives shared SD_OD; PB12 reads it (driver OT pulls it low)")
R("R_DPD", "10k", "DRV_SD", "GND", G)
add("TP_5V", "TestPoint:TestPoint_Pad_D1.5mm", "5V2", "TP", {1: "5V2"}, G)
add("TP_3V", "TestPoint:TestPoint_Pad_D1.5mm", "3V3", "TP", {1: "3V3"}, G)
add("TP_G1", "TestPoint:TestPoint_Pad_D1.5mm", "GND", "TP", {1: "GND"}, G)
add("TP_G2", "TestPoint:TestPoint_Pad_D1.5mm", "GND", "TP", {1: "GND"}, G)
add("TP_VB", "TestPoint:TestPoint_Pad_D1.5mm", "VBUS", "TP", {1: "VBUS"}, G)
add("TP_AX", "TestPoint:TestPoint_Pad_D1.0mm", "AUX_ADC", "TP", {1: "AUX_ADC"}, G)

G = "Sensors"
R("R_VB1", "100k", "VBUS", "VB_1", G)
R("R_VB2", "100k", "VB_1", "VB_2", G)
R("R_VB3", "100k", "VB_2", "VB_3", G)
R("R_VB4", "12.1k", "VB_3", "GND", G)
R("R_VBF", "1k", "VB_3", "VBUS_SENSE", G)
C("C_VBF", "10n", "VBUS_SENSE", "GND", G)
R("R_NT1", "10k", "3V3A", "TEMP", G)
add("RT1", "Resistor_SMD:R_0603_1608Metric", "NTC 10k", "R", {1: "TEMP", 2: "GND"}, G, mpn="NTC 10k B3950", note="Place near Q2")
C("C_NT", "100n", "TEMP", "GND", G)

NETS = sorted({n for p in PARTS for n in p["pins"].values()})
GROUPS = ["Power stage", "Tank", "Sensors", "Aux power", "MCU"]

if __name__ == "__main__":
    print(len(PARTS), "parts", len(NETS), "nets")
    refs = [p["ref"] for p in PARTS]
    assert len(refs) == len(set(refs)), "duplicate ref"
    from collections import Counter
    cnt = Counter(n for p in PARTS for n in p["pins"].values())
    print("single-pin nets:", [n for n, c in cnt.items() if c == 1])
