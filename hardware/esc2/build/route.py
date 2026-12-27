#!/usr/bin/env python3
"""Route signals with Freerouting, refill zones.  /usr/bin/python3 route.py [--ses existing.ses] [--passes N]
Pipeline: out/esc2.kicad_pcb (placed + power pours) -> DSN -> Freerouting -> SES -> out/esc2_routed.kicad_pcb"""
import os, sys, subprocess, argparse, shutil
import pcbnew
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import proj
ap = argparse.ArgumentParser()
ap.add_argument("--ses"); ap.add_argument("--passes", type=int, default=40)
ap.add_argument("--minutes", type=int, default=8); ap.add_argument("--oit", type=float, default=20.0); ap.add_argument("--jar", default="/tmp/fr/fr-2.1.0.jar")
ap.add_argument("--src", default=os.path.join(HERE, "..", "out", "esc2.kicad_pcb"))
ap.add_argument("--dst", default=os.path.join(HERE, "..", "out", "esc2_routed.kicad_pcb"))
a = ap.parse_args()
b = pcbnew.LoadBoard(a.src)
dsn = "/tmp/esc2_route.dsn"; ses = a.ses or "/tmp/esc2_route.ses"
# routing copy: keep signal tracks/vias out of the inner power pours (they would cut the pours)
rb = pcbnew.LoadBoard(a.src)
for z in list(rb.Zones()):
    if z.GetLayer() == pcbnew.In2_Cu and z.GetNetname() not in ("GND", ""):
        k = z.Duplicate()
        k.SetIsRuleArea(True); k.SetDoNotAllowTracks(True); k.SetDoNotAllowVias(True)
        k.SetDoNotAllowCopperPour(False); k.SetDoNotAllowPads(False); k.SetDoNotAllowFootprints(False)
        k.SetNetCode(0); rb.Add(k)
pcbnew.ExportSpecctraDSN(rb, dsn)
if not a.ses:
    if os.path.exists(ses): os.remove(ses)
    subprocess.run(["java", "-jar", a.jar, "-de", dsn, "-do", ses, "-mp", str(a.passes), "-oit", str(a.oit), "--gui.enabled=false", "--router.optimizer.enabled=false", "--router.job_timeout=00:%02d:00" % a.minutes],
                   stdout=open("/tmp/fr_route.log", "w"), stderr=subprocess.STDOUT, timeout=3000)
print("ses", os.path.exists(ses))
import ses_import
print("import tracks/vias:", ses_import.import_ses(b, ses))
b.BuildConnectivity()
pcbnew.ZONE_FILLER(b).Fill(b.Zones())
pcbnew.SaveBoard(a.dst, b)
proj.write_pro(os.path.splitext(a.dst)[0] + ".kicad_pro")
print("saved", a.dst)
