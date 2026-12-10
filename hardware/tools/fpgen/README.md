# fpgen

Rust CLI that writes KiCad 9 footprints from a part spec (datasheet dimensions + supplier STEP model) and
cross-checks the result. Footprints go to a review folder; nothing on the board is touched.

```
cd hardware/tools/fpgen
cargo build --release
./target/release/fpgen specs/*.toml --out ../../parts_review_footprints   # add --strict to exit 1 on FAIL, --ipc-only to ignore datasheet lands
```

Per spec it does:

1. Reads the STEP B-rep vertices (mm), finds the lead feet (vertices within 0.1 mm of the lowest Z, outside the body)
   and measures lead count, pitch, foot width/length, lead span, body length and height.
2. Compares those against the datasheet dimensions in the spec (PASS within 0.05 mm, WARN within 0.15 mm, else FAIL).
3. Computes the IPC-7351B gull-wing land (Z/G/X, density M/N/L), and compares it to the datasheet's own recommended
   land when the spec has one. The footprint uses the datasheet land when present, otherwise the IPC result.
4. Compares the generated pads with the footprint already in the design (informational WARNs only).
5. Writes `<name>.kicad_mod` (pads, fab/silk/courtyard, `(model ...)` with centring offset) and `REPORT.md`.

A spec with a `manufacturer_footprint` key instead copies the manufacturer's own .kicad_mod (renamed, 3D model attached)
and compares its pads with the footprint in the design (see `specs/EPC2305_mfr.toml`).

Supported families: `gullwing_dual` (SOIC, SOT-23-n with `left_slots`/`right_slots`, SOT-5x3, VSSOP) and
`gullwing_quad` (LQFP). Not covered yet: exposed pads (LM5164 HSOIC), PA1005, the ACS37030 IP pads and film caps
(EPC2305 and XT90PW-M use the manufacturer passthrough).

Limits to know about:

- STEP parsing uses vertices only and ignores assembly transforms; it warns when a model has any.
- Foot length is the *flat* part of the foot in the model; sloped toes make it read short.
- The IPC goal tables (toe/heel/side, courtyard) are typed from memory of IPC-7351B, which is paywalled; check them
  against your copy. With wide lead-length ranges (SOIC L 0.4..1.27) the raw formula gives pads ~40 % longer than
  ST/TI recommend, which is why datasheet lands win when available.
- The model's rotation is not set; pin 1 orientation of the STEP is not checked.
