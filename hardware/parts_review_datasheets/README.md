# Datasheets and 3D models (review only, not used by the build)

`datasheets/` official PDFs: EPC2305 (EPC), STDRIVEG600 and STM32G474 (ST), INA241A, OPA2365, TPS62933, LM5164,
TLV755P, SN74LVC1G74/G32/G08 (TI), ACS37030/32 (Allegro), PA1005 SPM2007_58 (Pulse), XT90PW-M (Amass via bto.pl;
the sheet is for the XT90PW30-M variant, dimension drawings are images).
`step/<MPN>/` STEP models, from LCSC/EasyEDA via easyeda2kicad. `lcsc/` the easyeda2kicad symbol and
footprint for the ones fetched this round (3D models live in step/): C3040689 XT90PW-M.G.Y, C428625 PA1005.100NL, C3655212 STDRIVEG600,
C431632 STM32G474VET6 (same LQFP-100 package as the VBT6; C-number for the exact VBT6 not found), C404027 TLV75533.
Earlier EasyEDA fetches (ACS37030, INA241A2, OPA2365, TPS62933) stay in `../parts_review_lcsc/`.

Missing:
- EPC2305 STEP (`https://epc-co.com/epc/documents/STEP/D0606F.step`) and EPC's KiCad library
  (`.../KiCad/EPC-KiCad-Library.zip`): the links work in a browser but EPC's Cloudflare blocks scripted downloads.
- 0.22 uF / 1200 V film caps: no MPN chosen (unbranded part in the BoM), so no datasheet or model exists.
- LM5164, 74LVC1G74/G32/G08 STEP: only KiCad's stock models are on this Mac; no vendor STEP fetched.
- Digi-Key/Mouser pages were not used (they need a login or block scripts).
