Item 3 footprint sources (pulled 2026-12-09)

STDRIVEG600 (LCSC C3655710, STDRIVEG600TR, SO-16 narrow)
- STDRIVEG600_datasheet.pdf: ST DS13548, Fig. 17 suggested land: pads 0.55 x 1.25 mm, pitch 1.27, inner edge 4.1, outer edge 6.6 (pad centers +/-2.675).
- lib/C3655710.*: LCSC/EasyEDA symbol, footprint, 3D STEP. Footprint pads are 0.574 x 2.038 at +/-2.77 (3.5 to 7.58 mm span), i.e. longer than ST's land, same issue as the current footprint. Use the 3D model; take the land from ST.

XT90 (LCSC C3040689, MPN XT90PW-M.G.Y)
- XT90PW-M and XT90PW30-M are the same part: Amass's "30"/"M30" code = 3.0 mm solder-tail length (see spec p.1 naming key). Horizontal male, gold, yellow.
- XT90PW30-M_Amass_spec.pdf: Amass spec with mounting-hole drawing (p.3): contacts 2x dia 3.80 at 10.90 pitch; side tabs 2x slots 0.60 x 1.40 at 18.90 spacing, 9.40 behind contact row.
- AMASS_XT90PW-M_1x02_P10.90mm_Horizontal.kicad_mod: official KiCad library footprint; matches the Amass drawing (slots 0.6x1.4, 18.9 apart, 9.4 offset). Saved in KiCad 10 format (version 20260206) - older KiCad may not open it.
- lib/C3040689.*: LCSC/EasyEDA version. Its tab holes are round 1.7 mm, NOT Amass's 0.6x1.4 slots. Use only for the 3D STEP.
