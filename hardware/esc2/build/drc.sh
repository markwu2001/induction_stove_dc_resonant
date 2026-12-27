#!/bin/bash
# usage: drc.sh board.kicad_pcb  -> prints summary of violations by type
B=${1:-out/esc2.kicad_pcb}
kicad-cli pcb drc --format json --severity-all --all-track-errors --units mm -o /tmp/drc.json "$B" >/dev/null 2>&1
python3 - <<'P'
import json, collections
d=json.load(open('/tmp/drc.json'))
for k in ('violations','unconnected_items','schematic_parity'):
    v=d.get(k,[])
    c=collections.Counter(x['type'] if 'type' in x else '?' for x in v)
    print(k,len(v),dict(c))
P
