#!/usr/bin/env python3
"""Generate the local atopile part library in hardware/parts/.

Why this exists: atopile 0.15.x part picking (and `ato create part`) needs an
atopile sign-in and LCSC/EasyEDA access, neither of which is available here.
So every physical part in this project is a local *atomic part*:

    parts/<Name>/<Name>.ato        component definition (pins -> signals)
    parts/<Name>/<footprint>.kicad_mod
    parts/<Name>/<Name>.kicad_sym  symbol (from KiCad lib where possible,
                                   otherwise a generated box symbol)

Footprints come from the official KiCad library, pinned to tag 9.0.9, except
the few marked CUSTOM below, which are generated here and are PLACEHOLDERS
unless noted otherwise (see hardware/README.md, "Parts without a verified
footprint").

Run from anywhere:  python3 hardware/tools/gen_parts.py
Needs network access to gitlab.com (KiCad libraries) on first run; downloads
are cached in hardware/tools/.cache/.
"""

from __future__ import annotations

import re
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from sexp import Sym, dump, find, parse  # noqa: E402

HW = Path(__file__).resolve().parent.parent
PARTS = HW / "parts"
CACHE = Path(__file__).resolve().parent / ".cache"
KICAD_TAG = "9.0.9"
FP_URL = "https://gitlab.com/kicad/libraries/kicad-footprints/-/raw/{tag}/{lib}.pretty/{name}.kicad_mod"
SYM_URL = "https://gitlab.com/kicad/libraries/kicad-symbols/-/raw/{tag}/{lib}.kicad_sym"


def fetch(url: str, dest: Path) -> str:
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"  fetch {url}")
        with urllib.request.urlopen(url, timeout=60) as r:
            dest.write_bytes(r.read())
    return dest.read_text()


# ---------------------------------------------------------------------------
# Part specification
# ---------------------------------------------------------------------------


@dataclass
class Part:
    name: str  # atopile component name == directory name
    mfr: str
    mpn: str
    descr: str
    prefix: str
    fp: str  # "Lib:Name" (KiCad) or "CUSTOM:<generator>"
    lcsc: str = "NONE"  # LCSC number from the design review, or NONE
    base: str | None = None  # stdlib base class (Resistor/Capacitor/Inductor)
    pins: list[tuple[str, str]] = field(default_factory=list)  # (number, signal)
    sym: str | None = None  # "Lib:Symbol" to copy from KiCad
    params: list[str] = field(default_factory=list)  # extra ato lines
    todo: str = ""  # shown in docstring + README


GEN = "generic"

P: list[Part] = []

# ---- generic passives (stdlib base class, pads auto-matched) ---------------
for size, metric, vmax, pmax in [
    ("0603", "1608", "75V", "0.1W"),
    ("0805", "2012", "150V", "0.125W"),
    ("1206", "3216", "200V", "0.25W"),
    ("2512", "6332", "200V", "1W"),
]:
    P.append(
        Part(
            f"R{size}", GEN, f"R{size}", f"Generic {size} thick/thin-film chip resistor",
            "R", f"Resistor_SMD:R_{size}_{metric}Metric", base="Resistor",
            params=[f"max_voltage = {vmax}", f"max_power = {pmax}"],
            todo="Generic: choose MPN per value/tolerance at BOM time.",
        )
    )
P.append(
    Part(
        "R2512_Shunt3W", GEN, "R2512_SHUNT_3W",
        "Current-sense shunt, 2512, 3 W class (review: 2 mOhm / 3 W generic 2512/2725)",
        "R", "Resistor_SMD:R_2512_6332Metric", base="Resistor",
        params=["max_power = 3W"],
        todo="Generic 2512 3 W shunt; pick MPN (e.g. 4-terminal Kelvin type) and Kelvin-route the INA241 inputs.",
    )
)
for size, metric in [("0603", "1608"), ("0805", "2012"), ("1206", "3216"), ("1210", "3225")]:
    P.append(
        Part(
            f"C{size}", GEN, f"C{size}", f"Generic {size} MLCC", "C",
            f"Capacitor_SMD:C_{size}_{metric}Metric", base="Capacitor",
            todo="Generic: dielectric/voltage set at the use site (max_voltage).",
        )
    )
P.append(
    Part(
        "C1210_DNP", GEN, "DNP", "Unpopulated 1210 position (C0G resonant-array option)",
        "C", "Capacitor_SMD:C_1210_3225Metric", base="Capacitor",
        todo="Footprint-only position (do not populate in this variant).",
    )
)
P.append(
    Part(
        "GRM32DC72A475KE01L", "Murata", "GRM32DC72A475KE01L",
        "4.7 uF 100 V X7S 1210 MLCC (HV bus bank)", "C",
        "Capacitor_SMD:C_1210_3225Metric", base="Capacitor",
        params=["max_voltage = 100V"],  # 4.7 uF +/- 10 %: set at use site
    )
)
P.append(
    Part(
        "C3225C0G2J223J230AA", "TDK", "C3225C0G2J223J230AA",
        "22 nF 630 V C0G 1210 MLCC (resonant SMD array option)", "C",
        "Capacitor_SMD:C_1210_3225Metric", base="Capacitor",
        params=["max_voltage = 630V"],  # 22 nF +/- 5 %: set at use site
    )
)
P.append(
    Part(
        "C_Film_MKPH_0u22_1200V", GEN, "MKPH 0.22uF 1200VDC",
        "PP film induction resonant capacitor 0.22 uF / 1200 V DC, TH, 22.5/27.5 mm multi-pitch",
        "C", "CUSTOM:film_multipitch", base="Capacitor",
        params=["max_voltage = 1200V"],  # 0.22 uF: set at use site
        todo="Unbranded AliExpress/eBay part (review D2); body size and pitch of the actual cap must be checked. Footprint is a generated multi-pitch pattern.",
    )
)
P.append(
    Part(
        "C_Film_DNP", GEN, "DNP", "Unpopulated TH film position (22.5/27.5 mm)",
        "C", "CUSTOM:film_multipitch", base="Capacitor",
        todo="Footprint-only position (do not populate in this variant).",
    )
)
P.append(
    Part(
        "CP_Radial_220uF_100V", GEN, "TBD 220uF 100V low-ESR",
        "Bulk electrolytic 220 uF / 100 V low ESR, radial D12.5 mm",
        "C", "Capacitor_THT:CP_Radial_D12.5mm_P5.00mm",
        pins=[("1", "pos"), ("2", "neg")],
        params=["capacitance: F", "max_voltage: V", "capacitance = 220uF +/- 20%", "max_voltage = 100V"],
        todo="Review BoM: 'MPN TBD'. Check can diameter (12.5 vs 16 mm) for the chosen MPN.",
    )
)
P.append(
    Part(
        "NTC_0603_10k", GEN, "NTC 10k 0603 B~3435", "10 kOhm NTC thermistor, 0603",
        "TH", "Resistor_SMD:R_0603_1608Metric", base="Resistor",
        todo="Generic NTC (review: 'NTC 10 k, generic'); pick MPN and B value.",
    )
)
for nm, fp, val in [
    ("L_SRN8040", "Inductor_SMD:L_Bourns_SRN8040TA", "8x8 mm shielded power inductor"),
    ("L_SRN6045", "Inductor_SMD:L_Bourns_SRN6045TA", "6x6 mm shielded power inductor"),
]:
    P.append(
        Part(
            nm, GEN, nm, f"Generic {val} (Bourns SRN footprint)", "L", fp, base="Inductor",
            todo="Generic inductor: value set at use site; pick MPN (Isat, DCR) per buck design.",
        )
    )
P.append(
    Part(
        "FerriteBead_0603", GEN, "FB0603", "Generic 0603 ferrite bead", "FB",
        "Inductor_SMD:L_0603_1608Metric", pins=[("1", "a"), ("2", "b")],
        todo="Generic ferrite bead.",
    )
)

# ---- semiconductors --------------------------------------------------------
P.append(
    Part(
        "EPC2305", "EPC", "EPC2305", "150 V 2.2/3.0 mOhm eGaN FET, 3x5 mm QFN",
        "Q", "FILE:EPC_D0606F_200V",
        pins=[("1", "G"), ("2", "S"), ("3", "D"), ("4", "S"), ("5", "D"), ("6", "S"), ("7", "D")],
        params=["max_drain_source_voltage: V", "max_drain_source_voltage = 150V"],
        todo="Pinout from EPC2305 datasheet v1.3: 7 pads, 1=G, 2/4/6=S, 3/5/7=D, NO Kelvin pad (Kelvin = via next to source pad 2). Footprint = EPC official KiCad library D0606F_200V (the footprint EPC's own EPC2305 symbol points to) + EPC D0606F STEP. NOTE: EPC copper strips are 0.70 mm wide at 0.85 mm pitch (0.15 mm gap), tighter than JLCPCB 2 oz outer (0.2 mm) allows: ask JLCPCB / use 1 oz outer under the GaN pair",
    )
)
P.append(
    Part(
        "STDRIVEG600", "STMicroelectronics", "STDRIVEG600",
        "600 V half-bridge gate driver for GaN, SO-16", "U",
        "FILE:STDRIVEG600_SO16",
        pins=[
            ("1", "LIN"), ("2", "SD_OD"), ("3", "HIN"), ("4", "VCC"), ("5", "PVCC"),
            ("6", "NC1"), ("7", "SGND"), ("8", "NC2"), ("9", "PGND"), ("10", "LOFF"),
            ("11", "LON"), ("12", "NC3"), ("13", "OUT"), ("14", "HOFF"),
            ("15", "HON"), ("16", "BOOT"),
        ],
        todo="Pinout verified against DS13548 Rev 1 (June 2021) Table 1, SO-16. SD_OD is active LOW and is also an open-drain over-temperature output (10 ohm, ~40 mA sink). VCC and PVCC are separate pins (tie both to 5.2 V). Internal bootstrap diode (140 ohm).",
    )
)
P.append(
    Part(
        "ACS37030LLZATR_040B3", "Allegro MicroSystems", "ACS37030LLZATR-040B3",
        "+/-40 A 5 MHz Hall current sensor, 33 mV/A, 3.3 V", "U",
        "CUSTOM:acs37030_lz", lcsc="C22406095",
        pins=[("1", "IP_POS"), ("2", "IP_NEG"), ("3", "GND"), ("4", "VREF"), ("5", "VIOUT"), ("6", "VCC")],
        params=["transimpedance: ohm", "transimpedance = 33mohm", "max_current: A", "max_current = 40A"],
        todo="Pinout (ACS37030-32 datasheet terminal list: 1 IP+, 2 IP-, 3 GND, 4 VREF/FAULT, 5 VOUT, 6 VDD) and LZ 'PCB Layout Reference View' land pattern from the Allegro datasheet (preliminary drawing DWG-0000385; 'for reference only'). 065B3 (LCSC C24075908) is pin-compatible.",
    )
)
P.append(
    Part(
        "PA1005_100NL", "Pulse Electronics", "PA1005.100NL",
        "1:100 current-sense transformer, 20 A", "T", "FILE:LCSC_C428625_PA1005",
        pins=[("1", "S1"), ("2", "NC1"), ("3", "S2"), ("4", "NC2"), ("5", "NC3"), ("6", "NC4"), ("7", "P2"), ("8", "P1")],
        params=["max_current: A", "max_current = 20A"],
        todo="Pins from Pulse SPM2007_58 (02/19): primary 8-7, secondary 1-3 (dots on 8 and 1); pins 2,4,5,6 unused. 1:100, 20 A, 2 mH min, 0.75 mOhm primary, 5500 Vrms hipot. Footprint = LCSC/EasyEDA C428625 (production-tested land pattern, pad pitch 1.85 mm) replacing my hand-drawn one; pin numbering 8/7 primary, 1/3 secondary assumed to match; verify against the Pulse drawing and polarity dots before ordering",
    )
)
P.append(
    Part(
        "INA241A2IDDFR", "Texas Instruments", "INA241A2IDDFR",
        "Current-sense amplifier, -5..110 V CM, gain 20, SOT-23-8", "U",
        "FILE:INA241A2_SOT23THIN8", lcsc="C5240853", sym="Amplifier_Current:INA241A2xDDF",
        pins=[("8", "INP"), ("1", "INN"), ("6", "VS"), ("2", "GND"), ("4", "GND"), ("3", "REF2"), ("7", "REF1"), ("5", "OUT")],
    )
)
P.append(
    Part(
        "OPA2365AIDR", "Texas Instruments", "OPA2365AIDR",
        "Dual 50 MHz RRIO op-amp, SOIC-8", "U", "FILE:OPA2365_SOIC8",
        lcsc="C130011",
        pins=[("1", "OUTA"), ("2", "INA_N"), ("3", "INA_P"), ("4", "VN"), ("5", "INB_P"), ("6", "INB_N"), ("7", "OUTB"), ("8", "VP")],
        todo="Pinout verified against TI OPA2365 datasheet (D0008A). Footprint from the TI recommended land (fpgen: parts_review_footprints), STEP rotated 90 deg",
    )
)
P.append(
    Part(
        "LM5164DDAT", "Texas Instruments", "LM5164DDAT",
        "100 V 1 A synchronous buck (COT), HSOP-8", "U",
        "Package_SO:HSOP-8-1EP_3.9x4.9mm_P1.27mm_EP2.41x3.1mm_ThermalVias",
        sym="Regulator_Switching:LM5164DDA",
        pins=[("1", "GND"), ("2", "VIN"), ("3", "EN_UVLO"), ("4", "RON"), ("5", "FB"), ("6", "PGOOD"), ("7", "BST"), ("8", "SW"), ("9", "GND")],
    )
)
P.append(
    Part(
        "TPS62933DRLR", "Texas Instruments", "TPS62933DRLR",
        "3.8-30 V 3 A synchronous buck, SOT-583", "U", "FILE:TPS62933_SOT5X3",
        lcsc="C3200405", sym="Regulator_Switching:TPS62933",
        pins=[("1", "RT"), ("2", "EN"), ("3", "VIN"), ("4", "GND"), ("5", "SW"), ("6", "BST"), ("7", "SS"), ("8", "FB")],
    )
)
P.append(
    Part(
        "TLV75533PDBVR", "Texas Instruments", "TLV75533PDBVR",
        "3.3 V 500 mA LDO, SOT-23-5", "U", "FILE:TLV75533_SOT23_5",
        lcsc="C404027", sym="Regulator_Linear:TLV75533PDBV",
        pins=[("1", "IN"), ("2", "GND"), ("3", "EN"), ("4", "NC"), ("5", "OUT")],
    )
)
stm_pins = (
    "1:PE2 2:PE3 3:PE4 4:PE5 5:PE6 6:VBAT 7:PC13 8:PC14 9:PC15 10:PF9 11:PF10 12:PF0 "
    "13:PF1 14:NRST 15:PC0 16:PC1 17:PC2 18:PC3 19:PF2 20:PA0 21:PA1 22:PA2 23:VSS 24:VDD "
    "25:PA3 26:PA4 27:PA5 28:PA6 29:PA7 30:PC4 31:PC5 32:PB0 33:PB1 34:PB2 35:VSSA 36:VREFP "
    "37:VDDA 38:PE7 39:PE8 40:PE9 41:PE10 42:PE11 43:PE12 44:PE13 45:PE14 46:PE15 47:PB10 "
    "48:VSS 49:VDD 50:PB11 51:PB12 52:PB13 53:PB14 54:PB15 55:PD8 56:PD9 57:PD10 58:PD11 "
    "59:PD12 60:PD13 61:PD14 62:PD15 63:VSS 64:VDD 65:PC6 66:PC7 67:PC8 68:PC9 69:PA8 70:PA9 "
    "71:PA10 72:PA11 73:PA12 74:VSS 75:VDD 76:PA13 77:PA14 78:PA15 79:PC10 80:PC11 81:PC12 "
    "82:PD0 83:PD1 84:PD2 85:PD3 86:PD4 87:PD5 88:PD6 89:PD7 90:PB3 91:PB4 92:PB5 93:PB6 "
    "94:PB7 95:PB8_BOOT0 96:PB9 97:PE0 98:PE1 99:VSS 100:VDD"
)
P.append(
    Part(
        "STM32G474VBT6", "STMicroelectronics", "STM32G474VBT6",
        "Cortex-M4F 170 MHz MCU with HRTIM, 5x ADC, 7x COMP, LQFP-100", "U",
        "FILE:STM32G474VBT6_LQFP100", sym="MCU_ST_STM32G4:STM32G474VBTx",
        pins=[tuple(x.split(":")) for x in stm_pins.split()],
        todo="Pin numbers from KiCad symbol STM32G474VBTx, cross-checked with ST STM32_open_pin_data STM32G474V(B-C-E)Tx.xml.",
    )
)
P.append(
    Part(
        "SN74LVC1G74", "Texas Instruments / Nexperia", "74LVC1G74 (VSSOP-8, suffix TBD)",
        "Single D flip-flop with set/reset (fault latch)", "U",
        "Package_SO:VSSOP-8_2.3x2mm_P0.5mm", sym="74xGxx:74AUC1G74",
        pins=[("1", "CLK"), ("2", "D"), ("3", "Q_N"), ("4", "GND"), ("5", "Q"), ("6", "CLR_N"), ("7", "PRE_N"), ("8", "VCC")],
        todo="Review: '74LVC1G74-class'. Pinout taken from KiCad 74AUC1G74 (same JEDEC DCU pinout); choose exact MPN/suffix.",
    )
)
for gate, what in [("32", "2-input OR"), ("08", "2-input AND")]:
    P.append(
        Part(
            f"SN74LVC1G{gate}", "Texas Instruments / Nexperia", f"74LVC1G{gate} (SOT-23-5, suffix TBD)",
            f"Single {what} gate", "U", "Package_TO_SOT_SMD:SOT-23-5", sym=f"74xGxx:74LVC1G{gate}",
            pins=[("1", "A"), ("2", "B"), ("3", "GND"), ("4", "Y"), ("5", "VCC")],
            todo=f"Review: '74LVC1G-class logic'; choose exact 74LVC1G{gate} MPN/suffix.",
        )
    )
P.append(
    Part(
        "Crystal_24MHz_3225", GEN, "24 MHz crystal 3225 4-pin", "24 MHz HSE crystal, 3.2x2.5 mm",
        "Y", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm",
        pins=[("1", "X1"), ("2", "GND"), ("3", "X2"), ("4", "GND")],
        todo="Generic (review BoM 'Crystal 24 MHz, generic'); load caps depend on chosen CL.",
    )
)
P.append(
    Part(
        "D_Schottky_200V_SOD123", GEN, "Schottky 200 V 1 A SOD-123", "200 V Schottky (bootstrap)",
        "D", "Diode_SMD:D_SOD-123", pins=[("1", "K"), ("2", "A")],
        todo="Generic (review: '200 V Schottky'); choose MPN with low Cj.",
    )
)
P.append(
    Part(
        "D_Schottky_40V_SOD123", GEN, "Schottky 40 V 1 A SOD-123", "40 V Schottky (fan flyback, arm pump)",
        "D", "Diode_SMD:D_SOD-123", pins=[("1", "K"), ("2", "A")], todo="Generic.",
    )
)
P.append(
    Part(
        "D_Zener_5V6_SOD323", GEN, "Zener 5.6 V SOD-323", "5.6 V zener (bootstrap clamp)",
        "D", "Diode_SMD:D_SOD-323", pins=[("1", "K"), ("2", "A")], todo="Generic (review: '5.6 V zener clamp').",
    )
)
P.append(
    Part(
        "NMOS_SOT23_30V", GEN, "N-MOSFET 30 V logic-level SOT-23", "Logic-level N-MOSFET (fan low-side switch)",
        "Q", "Package_TO_SOT_SMD:SOT-23", pins=[("1", "G"), ("2", "S"), ("3", "D")],
        todo="Generic, not in review; pick a 30 V >=2 A logic-level part with G-S-D SOT-23 pinout.",
    )
)
P.append(
    Part(
        "LED_0603", GEN, "LED 0603", "Indicator LED 0603", "D", "LED_SMD:LED_0603_1608Metric",
        pins=[("1", "K"), ("2", "A")], todo="Generic.",
    )
)

# ---- connectors / mechanical ----------------------------------------------
P.append(
    Part(
        "XT90PW_M", "Amass", "XT90PW-M", "XT90 PCB-mount male input connector (30 A class on LCSC)",
        "J", "Connector_AMASS:AMASS_XT90PW-M_1x02_P10.90mm_Horizontal", lcsc="C3040689",
        pins=[("1", "pos"), ("2", "neg")],
        todo="Confirm which pad is + on the KiCad footprint vs the Amass drawing.",
    )
)
P.append(
    Part(
        "Terminal_DG135T", "Degson", "DG135T-10.16-02P-14-00A(H)",
        "2-pole 10.16 mm PCB screw terminal, 57 A / 750 V (LCSC C708738)",
        "J", "FILE:Degson_DG135T_10p16_2P", lcsc="C708738",
        pins=[("1", "pos"), ("2", "neg")],
        todo="Input terminal for now (replaces XT90). 57 A rated; footprint + STEP from LCSC/EasyEDA C708738 (pad numbering: both legs of a pole share a number). Check wire entry direction against the chassis. Not verified against the Degson datasheet drawing.",
    )
)
P.append(
    Part(
        "FuseHolder_ATO", GEN, "ATO blade fuse holder (Littelfuse FLR 178.6165 footprint)",
        "PCB ATO blade fuse holder for 30 A fuse", "F",
        "Fuse:FuseHolder_Blade_ATO_Littelfuse_FLR_178.6165", pins=[("1", "a"), ("2", "b")],
        todo="Review puts the 30 A fuse inline near the pack; this on-board holder is optional. Pick MPN.",
    )
)
P.append(
    Part(
        "Stud_M5", GEN, "M5 bolt/stud + ring lug (hardware)", "M5 plated hole for stud + ring lug (coil / input bolt)",
        "J", "MountingHole:MountingHole_5.3mm_M5_Pad_Via", pins=[("1", "t")],
        todo="Optionally Wurth REDCUBE 7461103 (review option) with its own footprint.",
    )
)
P.append(
    Part(
        "MountingHole_M3", GEN, "M3 mounting hole", "M3 mounting hole (not connected)", "H",
        "MountingHole:MountingHole_3.2mm_M3",
    )
)
P.append(
    Part(
        "FanHeader_4pin", GEN, "4-pin PC fan header 2.54 mm", "4-pin 12 V PWM fan header", "J",
        "Connector:FanPinHeader_1x04_P2.54mm_Vertical",
        pins=[("1", "GND"), ("2", "VFAN"), ("3", "TACH"), ("4", "PWM")], todo="Generic.",
    )
)
P.append(
    Part(
        "JST_PH_2pin", "JST", "B2B-PH-K-S", "JST PH 2-pin header (wired NTC)", "J",
        "Connector_JST:JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical", pins=[("1", "p1"), ("2", "p2")],
        todo="MPN from KiCad footprint name, not from the review.",
    )
)
P.append(
    Part(
        "SWD_Header_2x05_1u27", GEN, "2x05 1.27 mm SMD header (Cortex Debug)",
        "10-pin Cortex Debug SWD/SWO connector", "J",
        "Connector_PinHeader_1.27mm:PinHeader_2x05_P1.27mm_Vertical_SMD",
        pins=[("1", "VTREF"), ("2", "SWDIO"), ("3", "GND"), ("4", "SWCLK"), ("5", "GND"),
              ("6", "SWO"), ("7", "KEY"), ("8", "NC_TDI"), ("9", "GNDDETECT"), ("10", "NRESET")],
        todo="Generic.",
    )
)
P.append(
    Part(
        "Header_1x04_2u54", GEN, "1x04 2.54 mm pin header", "4-pin UART header", "J",
        "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
        pins=[("1", "p1"), ("2", "p2"), ("3", "p3"), ("4", "p4")], todo="Generic.",
    )
)

# ---------------------------------------------------------------------------
# Footprint generators (CUSTOM)
# ---------------------------------------------------------------------------


def _fp_header(name: str, descr: str, smd: bool) -> list:
    return [
        f'(footprint "{name}"',
        "\t(version 20241229)",
        '\t(generator "induction_heater_gen_parts")',
        '\t(layer "F.Cu")',
        f'\t(descr "{descr}")',
        '\t(property "Reference" "REF**" (at 0 -4 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))',
        f'\t(property "Value" "{name}" (at 0 4 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))',
        f"\t(attr {'smd' if smd else 'through_hole'})",
    ]


def _rect(layer, x0, y0, x1, y1, w=0.12):
    return f'\t(fp_rect (start {x0} {y0}) (end {x1} {y1}) (stroke (width {w}) (type solid)) (fill no) (layer "{layer}"))'


def _line(layer, x0, y0, x1, y1, w=0.2):
    return f'\t(fp_line (start {x0} {y0}) (end {x1} {y1}) (stroke (width {w}) (type solid)) (layer "{layer}"))'


def _text(layer, s, x, y):
    return f'\t(fp_text user "{s}" (at {x} {y} 0) (layer "{layer}") (effects (font (size 0.6 0.6) (thickness 0.1))))'


def _smd(num, x, y, w, h):
    return f'\t(pad "{num}" smd rect (at {x} {y}) (size {w} {h}) (layers "F.Cu" "F.Paste" "F.Mask"))'


def _tht(num, x, y, d, drill, shape="circle"):
    return f'\t(pad "{num}" thru_hole {shape} (at {x} {y}) (size {d} {d}) (drill {drill}) (layers "*.Cu" "*.Mask"))'


def fp_film_multipitch(name):
    # pad 1 at 0, pad 2 at 22.5 mm and again at 27.5 mm (either pitch fits)
    L = _fp_header(name, "PP film cap, multi-pitch 22.5/27.5 mm, generated (check body vs actual part)", False)
    L += [_tht("1", 0, 0, 2.6, 1.4, "rect"), _tht("2", 22.5, 0, 2.6, 1.4), _tht("2", 27.5, 0, 2.6, 1.4)]
    L += [_rect("F.SilkS", -2.0, -5.5, 29.5, 5.5), _rect("F.Fab", -2.0, -5.5, 29.5, 5.5, 0.1)]
    L += [_rect("F.CrtYd", -2.5, -6.0, 30.0, 6.0, 0.05), _text("F.Fab", "P22.5/P27.5 (body TBD)", 13.75, 0)]
    return "\n".join(L) + "\n)\n"


def _cu(num, x, y, w, h):
    """copper-only SMD pad (mask/paste handled by separate aperture pads)"""
    return f'\t(pad "{num}" smd rect (at {x:.3f} {y:.3f}) (size {w:.3f} {h:.3f}) (layers "F.Cu"))'


def _mask(x, y, w, h):
    return f'\t(pad "" smd rect (at {x:.3f} {y:.3f}) (size {w:.3f} {h:.3f}) (layers "F.Mask"))'


def _paste(x, y, w, h):
    return f'\t(pad "" smd rect (at {x:.3f} {y:.3f}) (size {w:.3f} {h:.3f}) (layers "F.Paste"))'


def fp_epc2305(name):
    """EPC2305 datasheet v1.3 p.12-13: copper pads, solder-mask-defined openings,
    stencil openings. Datasheet y is up; KiCad y is down (y = -y_up).
    Gate (pad 1) is at the top-left in the datasheet view."""
    L = _fp_header(name, "EPC2305 3x5 mm QFN (7 pads), land pattern per EPC datasheet v1.3", True)
    # copper (p.13): (num, x, y_up, w, h)
    cu = [
        ("1", -2.414, 1.222, 1.028, 1.15), ("2", -2.414, -0.658, 1.028, 2.29),
        ("3", -1.275, 0, 0.45, 3.6), ("4", -0.425, 0, 0.45, 3.6),
        ("5", 0.425, 0, 0.45, 3.6), ("6", 1.275, 0, 0.45, 3.6),
        ("7", 2.414, 0, 1.028, 3.6),
    ]
    for n, x, yu, w, h in cu:
        L.append(_cu(n, x, -yu, w, h))
    # solder mask openings (p.12 land pattern, mask defined)
    for x in (-1.275, -0.425, 0.425, 1.275):
        L.append(_mask(x, 0, 0.30, 3.40))
    L.append(_mask(2.175, 0, 0.40, 3.40))              # pad 7 bump strip
    L.append(_mask(-2.175, -1.207, 0.40, 0.985))       # gate bump
    L.append(_mask(-2.175, 0.650, 0.40, 2.10))         # pad 2 bump strip (y_up -1.70..0.40)
    for yu in (0.975, 0.325, -0.325, -0.975):          # side-wettable flank teeth, pad 7
        L.append(_mask(2.3375, -yu, 0.725, 0.37))
    for yu in (0.975, 0.225, -0.325, -0.975):          # flank teeth, gate + pad 2
        L.append(_mask(-2.3375, -yu, 0.725, 0.37))
    # stencil openings (p.12)
    for x in (-1.275, -0.425, 0.425, 1.275):
        for yu in (0.9, -0.9):
            L.append(_paste(x, -yu, 0.40, 1.60))
    for yu in (0.9, -0.9):
        L.append(_paste(2.143, -yu, 0.435, 1.60))
    L.append(_paste(-2.090, -1.222, 0.54, 1.035))
    for yu in (-0.1215, -1.1945):
        L.append(_paste(-2.090, -yu, 0.535, 0.973))
    L += [_rect("F.Fab", -2.5, -1.5, 2.5, 1.5, 0.1), _rect("F.CrtYd", -3.2, -2.2, 3.2, 2.2, 0.05)]
    L += [_text("F.Fab", "EPC2305", 0, 0), _line("F.SilkS", -3.3, -1.7, -3.00, -1.7)]
    return "\n".join(L) + "\n)\n"


def fp_acs37030(name):
    """Allegro ACS37030 LZ custom 6-pin SOIC, 'PCB Layout Reference View'.
    Orientation = branding view: pin 1 bottom-left, counter-clockwise."""
    L = _fp_header(name, "Allegro ACS37030 LZ 6-pin custom SOIC; land pattern per Allegro reference view", True)
    L += [_smd("1", -1.27, 2.10, 1.92, 1.58), _smd("2", 1.27, 2.10, 1.92, 1.58)]
    for n, x in zip("3456", (1.905, 0.635, -0.635, -1.905)):
        L.append(_smd(n, x, -2.10, 0.65, 1.58))
    L += [_rect("F.Fab", -3.0, -1.95, 3.0, 1.95, 0.1), _rect("F.CrtYd", -3.2, -3.1, 3.2, 3.1, 0.05)]
    L += [_text("F.Fab", "ACS37030 LZ", 0, 0), _line("F.SilkS", -2.9, 3.2, -2.60, 3.2)]
    return "\n".join(L) + "\n)\n"


def fp_pa1005(name):
    """Pulse PA1005.XXXNL (8.4 x 7.2 mm SMD), pad layout transcribed from the
    datasheet drawing (not to scale): 6 signal pads 1.27 sq. at 2.54 pitch,
    2 primary pads 3.05 x 2.4. Top-view orientation: pins 1-3 on the right
    (1 bottom), 4-6 on the left (4 top), pin 8 at the top, pin 7 at the bottom."""
    L = _fp_header(name, "Pulse PA1005.XXXNL current sense transformer, SMD (pad geometry approximate)", True)
    for n, x, y in (("1", 3.5, 2.54), ("2", 3.5, 0.0), ("3", 3.5, -2.54),
                    ("4", -3.5, -2.54), ("5", -3.5, 0.0), ("6", -3.5, 2.54)):
        L.append(_smd(n, x, y, 1.27, 1.27))
    L += [_smd("8", 0.0, -2.5, 3.05, 2.4), _smd("7", 0.0, 2.5, 3.05, 2.4)]
    L += [_rect("F.Fab", -4.19, -3.6, 4.19, 3.6, 0.1), _rect("F.CrtYd", -4.6, -4.1, 4.6, 4.1, 0.05)]
    L += [_text("F.Fab", "PA1005", 0, 0), _line("F.SilkS", 4.6, 3.7, 4.90, 3.7)]
    return "\n".join(L) + "\n)\n"


CUSTOM = {
    "film_multipitch": ("C_Film_MultiPitch_P22.5_P27.5mm", fp_film_multipitch),
    "epc2305": ("EPC2305_QFN_3x5mm", fp_epc2305),
    "acs37030_lz": ("Allegro_ACS37030_LZ", fp_acs37030),
    "pa1005": ("Pulse_PA1005_CT_SMD", fp_pa1005),
}

# ---------------------------------------------------------------------------
# Symbols
# ---------------------------------------------------------------------------

_symlibs: dict[str, list] = {}


def kicad_symbol(spec: str, new_name: str) -> str:
    lib, name = spec.split(":")
    if lib not in _symlibs:
        txt = fetch(SYM_URL.format(tag=KICAD_TAG, lib=lib), CACHE / "sym" / f"{lib}.kicad_sym")
        _symlibs[lib] = parse(txt)
    root = _symlibs[lib]
    syms = {s[1]: s for s in find(root, "symbol")}
    s = syms[name]
    ext = find(s, "extends")
    body = syms[ext[0][1]] if ext else s
    props = [e for e in s if isinstance(e, list) and e and e[0] == "property"]
    out = [Sym("symbol"), new_name]
    for e in body[2:]:
        if isinstance(e, list) and e and e[0] == "property":
            continue
        if isinstance(e, list) and e and e[0] == "symbol":
            sub = list(e)
            base = body[1]
            sub[1] = new_name + sub[1][len(base):]
            out.append(sub)
            continue
        out.append(e)
    out[2:2] = props
    lib_out = [Sym("kicad_symbol_lib"), [Sym("version"), Sym("20241209")],
               [Sym("generator"), "induction_heater_gen_parts"], out]
    return dump(lib_out) + "\n"


def box_symbol(p: Part) -> str:
    pins = p.pins or [("1", "1"), ("2", "2")]
    n = len(pins)
    left = pins[: (n + 1) // 2]
    right = pins[(n + 1) // 2 :]
    h = max(len(left), len(right)) * 2.54 + 2.54
    w = 15.24
    lines = [
        "(kicad_symbol_lib",
        "\t(version 20241209)",
        '\t(generator "induction_heater_gen_parts")',
        f'\t(symbol "{p.name}"',
        "\t\t(pin_names (offset 1.016))",
        "\t\t(exclude_from_sim no) (in_bom yes) (on_board yes)",
        f'\t\t(property "Reference" "{p.prefix}" (at 0 {h / 2 + 1.27:.2f} 0) (effects (font (size 1.27 1.27))))',
        f'\t\t(property "Value" "{p.name}" (at 0 {-h / 2 - 1.27:.2f} 0) (effects (font (size 1.27 1.27))))',
        '\t\t(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '\t\t(property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        f'\t\t(property "Description" "{p.descr}" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        f'\t\t(symbol "{p.name}_0_1"',
        f"\t\t\t(rectangle (start {-w / 2} {h / 2:.2f}) (end {w / 2} {-h / 2:.2f}) (stroke (width 0.254) (type default)) (fill (type background)))",
        "\t\t)",
        f'\t\t(symbol "{p.name}_1_1"',
    ]
    for side, plist in ((-1, left), (1, right)):
        for i, (num, sig) in enumerate(plist):
            y = h / 2 - 2.54 * (i + 1)
            x = side * (w / 2 + 2.54)
            ang = 0 if side < 0 else 180
            lines.append(
                f'\t\t\t(pin passive line (at {x} {y:.2f} {ang}) (length 2.54) '
                f'(name "{sig}" (effects (font (size 1.27 1.27)))) (number "{num}" (effects (font (size 1.27 1.27)))))'
            )
    lines += ["\t\t)", "\t\t(embedded_fonts no)", "\t)", ")"]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# ato component
# ---------------------------------------------------------------------------


def ato_text(p: Part, fp_file: str, sym_file: str) -> str:
    doc = p.descr + (f"\n\n    TODO: {p.todo}" if p.todo else "")
    imports = ["is_atomic_part", "has_part_picked", "has_designator_prefix"]
    if p.base:
        imports.append(p.base)
    lines = [
        "# Generated by hardware/tools/gen_parts.py - edit the generator, not this file.",
        '#pragma experiment("TRAITS")',
        "",
        *[f"import {i}" for i in imports],
        "",
        f"component {p.name}{' from ' + p.base if p.base else ''}:",
        f'    """{doc}"""',
        f'    trait is_atomic_part<manufacturer="{p.mfr}", partnumber="{p.mpn}", footprint="{fp_file}", symbol="{sym_file}">',
        f'    trait has_part_picked::by_supplier<supplier_id="lcsc", supplier_partno="{p.lcsc}", manufacturer="{p.mfr}", partno="{p.mpn}">',
        f'    trait has_designator_prefix<prefix="{p.prefix}">',
    ]
    if p.params:
        lines.append("")
        lines += [f"    {x}" for x in p.params]
    if p.pins:
        lines.append("")
        seen: set[str] = set()
        for num, sig in p.pins:
            if sig in seen:
                lines.append(f"    {sig} ~ pin {num}")
            else:
                lines.append(f"    signal {sig} ~ pin {num}")
                seen.add(sig)
    return "\n".join(lines) + "\n"


def main():
    PARTS.mkdir(exist_ok=True)
    for p in P:
        d = PARTS / p.name
        d.mkdir(parents=True, exist_ok=True)
        if p.fp.startswith("CUSTOM:"):
            fp_name, gen = CUSTOM[p.fp.split(":")[1]]
            fp_txt = gen(fp_name)
        elif p.fp.startswith("FILE:"):
            # curated, manufacturer-sourced footprint committed in hardware/parts_footprints/
            fp_name = p.fp[5:]
            fp_txt = (HW / "parts_footprints" / f"{fp_name}.kicad_mod").read_text()
        else:
            lib, fp_name = p.fp.split(":")
            fp_txt = fetch(FP_URL.format(tag=KICAD_TAG, lib=lib, name=fp_name), CACHE / "fp" / lib / f"{fp_name}.kicad_mod")
        fp_file = f"{fp_name}.kicad_mod"
        (d / fp_file).write_text(fp_txt)
        sym_txt = kicad_symbol(p.sym, p.name) if p.sym else box_symbol(p)
        sym_file = f"{p.name}.kicad_sym"
        (d / sym_file).write_text(sym_txt)
        (d / f"{p.name}.ato").write_text(ato_text(p, fp_file, sym_file))
        print(f"ok {p.name}")
    # parts table for the README
    rows = ["| Part (ato) | Manufacturer | MPN | LCSC | Footprint | Notes |", "|---|---|---|---|---|---|"]
    for p in P:
        fp = CUSTOM[p.fp.split(":")[1]][0] + " (generated)" if p.fp.startswith("CUSTOM:") else p.fp
        rows.append(f"| {p.name} | {p.mfr} | {p.mpn} | {p.lcsc} | {fp} | {p.todo} |")
    (PARTS / "PARTS.md").write_text(
        "# Local part library (generated by tools/gen_parts.py)\n\n" + "\n".join(rows) + "\n"
    )


if __name__ == "__main__":
    main()
