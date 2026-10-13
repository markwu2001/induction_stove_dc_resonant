#!/usr/bin/env python3
"""Hardware self-test of the ESC1 modulator, sampler and protection chain - NO power stage needed.

Runs the bridge into the *unpowered* gate drivers (VBUS from USB back-feed only, ~4.7 V, below the
L6387 UVLO) and checks every gate edge with the firmware's `pinscan` command (gate pins sampled
against the TIM8 period position). Verifies phase positions, deadtimes, inversion, live changes,
phase-shifted full bridge, duty mode, leg on/off polarity retention, frequency accuracy over the
whole range, sampler activity and the TIM1 break -> fault chain.

    python hw_selftest.py [--port COM3] [--force] [-v]

Refuses to run with VBUS above 6 V unless --force (with a powered bridge this script WOULD switch
the power stage). Restores all parameters at the end.
"""
from __future__ import annotations

import argparse
import sys
import time

import serial
import serial.tools.list_ports

TIM_HZ = 170e6
PINS = ["HS_A", "LS_A", "HS_B", "LS_B", "HS_C", "LS_C", "SYNC"]
SYNC_OFFSET = 2          # TIM8 is reset ~2 counts after the TIM1 update
POS_TOL = 10             # counts (pin-sampling loop skew + sync offset uncertainty)
DT_TOL_NS = 40.0


class Dev:
    def __init__(self, port: str, verbose: bool):
        self.s = serial.Serial(port, 1_000_000, timeout=0.2)
        self.v = verbose
        self.s.write(b"\n")
        time.sleep(0.1)
        self.s.reset_input_buffer()

    def cmd(self, line: str, timeout: float = 5.0) -> list[str]:
        self.s.reset_input_buffer()
        self.s.write((line + "\n").encode())
        out, buf, t0 = [], b"", time.time()
        while time.time() - t0 < timeout:
            buf += self.s.read(65536)
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                ln = raw.decode(errors="replace").strip()
                if not ln:
                    continue
                if ln.startswith("!"):
                    if self.v:
                        print("    event:", ln)
                    continue
                out.append(ln)
                if ln.startswith("OK") or ln.startswith("ERR"):
                    if self.v:
                        print(f"    > {line}\n    < {ln[:160]}")
                    return out
        raise TimeoutError(line)

    def ok(self, line: str, timeout: float = 5.0) -> str:
        r = self.cmd(line, timeout)[-1]
        if not r.startswith("OK"):
            raise RuntimeError(f"{line!r} -> {r}")
        return r

    def kv(self, line: str) -> dict[str, str]:
        r = self.ok(line)
        return dict(t.split("=", 1) for t in r.split()[1:] if "=" in t)


def pinscan(dev: Dev, n: int = 6000):
    lines = dev.cmd(f"pinscan {n}", timeout=15)
    if not lines[-1].startswith("OK"):
        raise RuntimeError(lines[-1])
    T = int(lines[-1].split("period=")[1])
    samp = []
    for ln in lines[:-1]:
        if ln.startswith("S"):
            for tok in ln.split()[1:]:
                p, b = tok.split(":")
                samp.append((int(p, 16), int(b, 16)))
    return T, samp


def edges(T: int, samp, bit: int):
    """Rising/falling edge positions of one pin, clustered (median of transitions within 12 counts)."""
    pts = sorted((p, (b >> bit) & 1) for p, b in samp if p < T)
    if not pts:
        return [], []
    # 5-sample majority filter along position: removes isolated samples whose pin level was
    # read a few cycles away from their position stamp (bus timing), which would otherwise
    # appear as tiny extra pulses.
    lv = [v for _, v in pts]
    n = len(lv)
    lv = [1 if sum(lv[(i + k) % n] for k in range(-2, 3)) >= 3 else 0 for i in range(n)]
    pts = [(p, v) for (p, _), v in zip(pts, lv)]
    trans = {1: [], 0: []}
    for (p0, v0), (p1, v1) in zip(pts, pts[1:] + [(pts[0][0] + T, pts[0][1])]):
        if v0 != v1:
            trans[v1].append(((p0 + p1) / 2) % T)

    def cluster(xs):
        xs = sorted(xs)
        out, cur = [], []
        for x in xs:
            if cur and x - cur[-1] > 12:
                out.append(cur)
                cur = []
            cur.append(x)
        if cur:
            out.append(cur)
        if len(out) > 1 and (out[0][0] + T) - out[-1][-1] <= 12:   # wrap-around cluster
            out[0] = out[-1] + [x + T for x in out[0]]
            out.pop()
        return [sorted(c)[len(c) // 2] % T for c in out]

    return cluster(trans[1]), cluster(trans[0])


def cdist(a: float, b: float, T: int) -> float:
    d = (a - b) % T
    return min(d, T - d)


class Checker:
    def __init__(self):
        self.fails = 0
        self.passes = 0

    def check(self, cond: bool, what: str):
        print(f"  [{'PASS' if cond else 'FAIL'}] {what}")
        if cond:
            self.passes += 1
        else:
            self.fails += 1
        return cond


def scan_legs(dev: Dev, chk: Checker, label: str):
    T, samp = pinscan(dev)
    res = {name: edges(T, samp, i) for i, name in enumerate(PINS)}
    print(f"- {label}: T={T} ({TIM_HZ / T:.1f} Hz), {len(samp)} samples")
    for leg, (hb, lb) in zip("ABC", [(0, 1), (2, 3), (4, 5)]):
        both = sum(1 for _, b in samp if (b >> hb) & 1 and (b >> lb) & 1)
        if res[f"HS_{leg}"][0] or res[f"LS_{leg}"][0]:
            chk.check(both == 0, f"leg {leg}: high and low side never on together ({both} overlapping samples)")
    return T, samp, res


def leg_edges(res, leg):
    """OCxREF rise = LS falling edge; OCxREF fall = HS falling edge; (hs_rise, ls_rise) for deadtimes."""
    hs_r, hs_f = res[f"HS_{leg}"]
    ls_r, ls_f = res[f"LS_{leg}"]
    if len(hs_r) != 1 or len(hs_f) != 1 or len(ls_r) != 1 or len(ls_f) != 1:
        return None
    return {"ref_rise": ls_f[0], "ref_fall": hs_f[0], "hs_on": hs_r[0], "ls_on": ls_r[0]}


def check_phase_leg(chk, T, res, leg, ph, inv, dt_hs, dt_ls):
    e = leg_edges(res, leg)
    if not chk.check(e is not None, f"leg {leg}: exactly one edge of each kind"):
        return
    N = T // 2
    t_ref = (N + 1) // 2
    ccr = t_ref + round(ph * N / 180)
    exp_rise = (N + ccr if inv else ccr) - SYNC_OFFSET
    chk.check(cdist(e["ref_rise"], exp_rise, T) <= POS_TOL,
              f"leg {leg}: OCxREF rise at {e['ref_rise']:.1f}, expected {exp_rise % T:.0f} (ph={ph}, inv={inv})")
    d_hs = ((e["hs_on"] - e["ref_rise"]) % T) / TIM_HZ * 1e9
    d_ls = ((e["ls_on"] - e["ref_fall"]) % T) / TIM_HZ * 1e9
    chk.check(abs(d_hs - dt_hs) <= DT_TOL_NS, f"leg {leg}: high-side deadtime {d_hs:.0f} ns (set {dt_hs})")
    chk.check(abs(d_ls - dt_ls) <= DT_TOL_NS, f"leg {leg}: low-side deadtime {d_ls:.0f} ns (set {dt_ls})")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default=None)
    ap.add_argument("--force", action="store_true", help="run even if VBUS > 6 V (DANGEROUS with a load)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    port = a.port
    if not port:
        for p in serial.tools.list_ports.comports():
            if p.vid == 0x0483 and p.pid == 0x374B:
                port = p.device
        if not port:
            sys.exit("ST-LINK VCP not found; use --port")
    dev = Dev(port, a.verbose)
    chk = Checker()

    info = dev.ok("info")
    print("device:", info[3:])
    dev.ok("stop")
    vbus = float(dev.kv("t")["vbus"])
    print(f"VBUS = {vbus:.2f} V")
    if vbus > 6.0 and not a.force:
        sys.exit("VBUS > 6 V: the power stage is supplied. This test would switch it. Disconnect VBUS or use --force.")

    # save every rw parameter to restore at the end
    saved = []
    for ln in dev.cmd("list", timeout=10):
        if ln.startswith("P "):
            f = dict(t.split("=", 1) for t in ln.split()[1:] if "=" in t and not t.startswith("desc"))
            if f.get("access") == "rw":
                saved.append((f["name"], f["value"]))

    try:
        dev.ok("clear")
        dev.ok("set vbus_min 0 vbus_max 28 wdt_ms 0 fstart 0 freq_slew 0 ph_slew 0 precharge_us 50 ctrl off")
        dev.cmd("set dt_min 100")   # gate drivers are unpowered: allow the short test deadtimes

        print("\n1. phase mode, 3 legs, asymmetric deadtime")
        dev.ok("set mode phase freq 20000 leg_a pwm leg_b pwm leg_c pwm inv_a 0 inv_b 1 inv_c 0 "
               "ph_a 0 ph_b 45 ph_c -30 dt_hs 300 dt_ls 900")
        dev.ok("start")
        time.sleep(0.2)
        T, samp, res = scan_legs(dev, chk, "20 kHz")
        chk.check(abs(TIM_HZ / T - 20000) < 5, f"frequency {TIM_HZ / T:.1f} Hz")
        for leg, ph, inv in (("A", 0, 0), ("B", 45, 1), ("C", -30, 0)):
            check_phase_leg(chk, T, res, leg, ph, inv, 300, 906)
        sr = res["SYNC"][0]
        chk.check(len(sr) == 1 and cdist(sr[0], (T // 2 + 1) // 2 - SYNC_OFFSET, T) <= POS_TOL, f"sync rising edge at 0 deg ({sr})")

        print("\n2. live change: 31 kHz, ph_a 20, dt 600/200")
        dev.ok("set freq 31000 ph_a 20 dt_hs 600 dt_ls 200")
        time.sleep(0.2)
        T, samp, res = scan_legs(dev, chk, "31 kHz")
        for leg, ph, inv in (("A", 20, 0), ("B", 45, 1), ("C", -30, 0)):
            check_phase_leg(chk, T, res, leg, ph, inv, 600, 200)
        dev.ok("stop")

        print("\n3. phase-shifted full bridge (live ps_ab changes)")
        dev.ok("set freq 30000 leg_c off inv_b 1 ps_ab 180 dt_hs 400 dt_ls 400")
        dev.ok("start")
        for ps in (180, 120, 60, 20):
            dev.ok(f"set ps_ab {ps}")
            time.sleep(0.15)
            T, samp, res = scan_legs(dev, chk, f"ps_ab={ps}")
            ea, eb = leg_edges(res, "A"), leg_edges(res, "B")
            if chk.check(ea is not None and eb is not None, "edges found"):
                rel = ((eb["ref_rise"] - ea["ref_rise"]) % T) / T * 360
                chk.check(abs(rel - ps) < 1.0, f"leg B rises {rel:.2f} deg after leg A (ps_ab={ps})")

        print("\n4. leg B off and on again while running keeps its polarity")
        dev.ok("set ps_ab 90")
        time.sleep(0.15)
        T, _, res = scan_legs(dev, chk, "before")
        r0 = ((leg_edges(res, "B")["ref_rise"] - leg_edges(res, "A")["ref_rise"]) % T) / T * 360
        dev.ok("set leg_b off")
        time.sleep(0.1)
        T, samp, res = scan_legs(dev, chk, "leg B off")
        chk.check(all(((b >> 2) & 1) == 0 and ((b >> 3) & 1) == 0 for _, b in samp), "leg B gates low while off")
        dev.ok("set leg_b pwm")
        time.sleep(0.1)
        T, _, res = scan_legs(dev, chk, "leg B on again")
        r1 = ((leg_edges(res, "B")["ref_rise"] - leg_edges(res, "A")["ref_rise"]) % T) / T * 360
        chk.check(abs(r1 - r0) < 1.0, f"relative phase {r0:.2f} -> {r1:.2f} deg")
        dev.ok("stop")

        print("\n5. duty mode")
        dev.ok("set mode duty freq 25000 leg_a pwm leg_b pwm leg_c pwm inv_a 0 inv_b 1 inv_c 0 "
               "duty_a 0.3 duty_b 0.5 duty_c 0.7 dt_hs 300 dt_ls 300")
        dev.ok("start")
        time.sleep(0.2)
        T, samp, res = scan_legs(dev, chk, "25 kHz duty")
        for leg, d, inv in (("A", 0.3, 0), ("B", 0.5, 1), ("C", 0.7, 0)):
            hr, hf = res[f"HS_{leg}"]
            if chk.check(len(hr) == 1 and len(hf) == 1, f"leg {leg}: one high-side pulse per period"):
                width = (hf[0] - hr[0]) % T
                exp = d - 300e-9 * 25000
                chk.check(abs(width / T - exp) < 0.005, f"leg {leg}: high-side duty {width / T:.4f} (expected {exp:.4f})")
                center_deg = (((hr[0] + width / 2) - (3 * T / 4 - SYNC_OFFSET)) % T) / T * 360
                exp_c = 270.0 if inv else 90.0
                chk.check(abs(center_deg - exp_c - (300e-9 * TIM_HZ / 2) / T * 360) < 2.0,
                          f"leg {leg}: pulse centered at {center_deg:.1f} deg (expected ~{exp_c:.0f})")
        dev.ok("stop")

        print("\n6. frequency range and sampler activity")
        dev.ok("set mode phase leg_a pwm leg_b off leg_c off inv_b 0 ph_a 0 dt_hs 300 dt_ls 300")
        dev.ok("start")
        for f in (3000, 10000, 14250, 50000, 100000, 150000):
            dev.ok(f"set freq {f}")
            time.sleep(0.15)
            dev.kv("t")
            time.sleep(0.25)
            t = dev.kv("t")
            fa = float(t["f"])
            per = int(t["period"])
            chk.check(abs(fa - f) <= max(1.0, f * f / TIM_HZ * 2), f"f={f}: applied {fa:.2f} Hz (period {per} counts)")
            chk.check(int(t["sweep_ok"]) == 1, f"f={f}: a fresh sweep completed (sweep={t['sweep']})")
        st = dev.kv("stats")
        chk.check(int(st.get("stalls", "0")) == 0, f"no sampler stalls ({st.get('stalls')})")
        dev.ok("stop")

        print("\n7. TIM1 break -> fault chain")
        dev.ok("set freq 30000")
        dev.ok("start")
        r = dev.ok("test brk")
        t = dev.kv("t")
        chk.check(t["state"] == "fault" and int(t["faults"], 16) & 0x4, f"break latched fault (state={t['state']} faults={t['faults']})")
        chk.check(dev.cmd("start")[-1].startswith("ERR 7"), "start refused while faulted")
        dev.ok("clear")
        chk.check(dev.kv("t")["state"] == "idle", "clear returns to idle")
    finally:
        try:
            dev.cmd("stop")
            # ps_ab first: setting it rewrites ph_a/ph_b, which are restored afterwards
            order = [kv for kv in saved if kv[0] == "ps_ab"] + [kv for kv in saved if kv[0] != "ps_ab"]
            failed = []
            for k, v in order:
                if not dev.cmd(f"set {k} {v}")[-1].startswith("OK"):
                    failed.append(k)
            if failed:   # e.g. cross-checked pairs like vbus_min/vbus_max: retry once
                failed = [k for k in failed if not dev.cmd(f"set {k} {dict(order)[k]}")[-1].startswith("OK")]
            if failed:
                print("warning: could not restore:", failed)
            dev.cmd("clear")
        except Exception as e:  # noqa: BLE001
            print("warning: could not restore parameters:", e)

    print(f"\n{chk.passes} passed, {chk.fails} failed")
    return 1 if chk.fails else 0


if __name__ == "__main__":
    sys.exit(main())
