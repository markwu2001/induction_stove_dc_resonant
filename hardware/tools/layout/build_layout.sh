#!/bin/sh
# usage: build_layout.sh <board.kicad_pcb>   (setup -> placement -> copper -> fill)
# needs KiCad 9's bundled python; run from anywhere
PY=${KICAD_PY:-/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3}
D=$(cd "$(dirname "$0")" && pwd)
for s in setup_board place route; do
  $PY "$D/$s.py" "$1" 2>&1 | grep -v -i "swig\|stdpbase\|assert"
done
