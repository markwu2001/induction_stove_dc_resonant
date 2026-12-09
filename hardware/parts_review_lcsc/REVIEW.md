# LCSC / EasyEDA footprint review (not used by the build)

Fetched with `easyeda2kicad` v1.0.1 (`uv tool run --from easyeda2kicad easyeda2kicad --lcsc_id <C#> --full`),
2026-12-09, onto the Mac. Each folder is `lib.kicad_sym`, `lib.pretty/*.kicad_mod`, `lib.3dshapes/*.step|wrl`.
Nothing here is referenced by atopile or the PCBs; `hardware/parts/` is untouched. The STEP models are kept
for the chassis work. EasyEDA footprints are community-made: only use after comparing with the datasheet.

| LCSC | Part | Result | Compared with `hardware/parts` |
|---|---|---|---|
| C22406095 | ACS37030LLZATR-040B3 (SOIC-6 LZ) | fetched | Same land pattern geometry as my datasheet-drawn `Allegro_ACS37030_LZ`: two 1.92 x 1.58 IP pads 2.54 mm apart, four 0.65 x 1.58 signal pads at 1.27 mm pitch (offsets 0.63/1.9 vs my 0.64/1.91). EasyEDA's is rotated 90 deg and numbers the pads 1,4,5-8 (8 pads), so the pin numbering is NOT the same as mine; do not swap without remapping nets. Supports the geometry; says nothing about pin assignment. |
| C5240853 | INA241A2IDDFR (TSOT-23-8) | fetched | Same pad count/pitch (0.65) as KiCad `SOT-23-8` in use; EasyEDA is rotated 90 deg, pads 0.4 x 0.9 vs KiCad 1.325 x 0.5 (different land lengths, EasyEDA's shorter). No reason to switch. |
| C130011 | OPA2365AIDR (SOIC-8) | fetched | Matches KiCad `SOIC-8_3.9x4.9mm_P1.27mm` (pitch, pad extents 3.5 vs 3.46 mm outer), rotated 90 deg. |
| C3200405 | TPS62933DRLR (SOT-583-8) | fetched | Same 8 pads at 0.5 mm pitch as KiCad `SOT-583-8`; EasyEDA pads are shorter (0.68 vs 0.67-ish) and rotated 90 deg. Equivalent. |
| C521608 | STM32G474RET6 (LQFP-64) | fetched | Not compared (the build uses KiCad's stock LQFP-64); STEP kept. |
| C5393492 | EPC2305ENGRT | **FAILED** ("Failed to fetch data from EasyEDA API"), so no EPC2305 footprint from LCSC | still my datasheet-drawn footprint; get EPC's own library / EPC90143 files. |

Not attempted: STDRIVEG600, XT90PW-M, PA1005.100NL (no LCSC number in the repo; PA1005 is listed NONE),
film caps (no part chosen). Manufacturer libraries (EPC, ST, Pulse) and SnapEDA / Ultra Librarian were not
fetched: they need a login or a download I have not been cleared to do.

Conclusion: no footprint changed. The LCSC ones agree in pad geometry with what is already in the design;
they are all rotated 90 deg and some use different pad numbering, so they are reference only.
