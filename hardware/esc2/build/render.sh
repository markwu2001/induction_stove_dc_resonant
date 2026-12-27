#!/bin/bash
# usage: render.sh board.kicad_pcb out.png [layers] [scale]
B=$1; O=$2; L=${3:-F.Cu,F.SilkS,Edge.Cuts,F.Courtyard}; S=${4:-10}
kicad-cli pcb export svg --layers "$L" --page-size-mode 2 --exclude-drawing-sheet -o /tmp/r.svg "$B" >/dev/null 2>&1
python3 -c "import cairosvg;cairosvg.svg2png(url='/tmp/r.svg',write_to='$O',scale=$S/3.78*1.0,background_color='white')"
