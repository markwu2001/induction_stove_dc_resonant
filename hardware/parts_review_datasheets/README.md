# Datasheets and 3D models (review only, not used by the build)

`datasheets/` official PDFs: EPC2305 (EPC), STDRIVEG600 and STM32G474 (ST), INA241A, OPA2365, TPS62933, LM5164,
TLV755P, SN74LVC1G74/G32/G08 (TI), ACS37030/32 (Allegro), PA1005 SPM2007_58 (Pulse), XT90PW-M (Amass via bto.pl;
the sheet is for the XT90PW30-M variant, dimension drawings are images).
`step/<MPN>/` STEP models, from LCSC/EasyEDA via easyeda2kicad. `lcsc/` the easyeda2kicad symbol and
footprint for the ones fetched this round (3D models live in step/): C3040689 XT90PW-M.G.Y, C428625 PA1005.100NL, C3655212 STDRIVEG600,
C431632 STM32G474VET6 (same LQFP-100 package as the VBT6; C-number for the exact VBT6 not found), C404027 TLV75533.
Earlier EasyEDA fetches (ACS37030, INA241A2, OPA2365, TPS62933) stay in `../parts_review_lcsc/`.

Manufacturer sources added 2026-12-10 (files from Mark): `mfr_libs/epc_kicad/` (EPC KiCad library: footprint
D0606F_200V and STEP D0606F for EPC2305, also copied to `step/EPC2305/`), `mfr_libs/item3/` (ST STDRIVEG600
datasheet with the suggested land, Amass XT90PW30-M spec, official KiCad XT90PW-M footprint, LCSC C3655710 and C3040689
libraries; see its README.txt). Footprint policy (Mark): manufacturer recommended land first, then the `fpgen`
generator, ahead of the KiCad stock library; LCSC/EasyEDA parts are acceptable.

Still missing:
- 0.22 uF / 1200 V film caps: no MPN chosen (unbranded part in the BoM), so no datasheet or model exists.
- LM5164, 74LVC1G74/G32/G08 STEP: only KiCad's stock models are on this Mac; no vendor STEP fetched.
- Digi-Key/Mouser pages were not used (they need a login or block scripts).
mfr_libs/epc_kicad keeps only the EPC2305 files (D0606F); the full library is EPC's EPC-KiCad-Library.zip.
