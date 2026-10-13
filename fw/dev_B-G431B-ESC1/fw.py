#!/usr/bin/env python3
"""Build / flash helper for the B-G431B-ESC1 resonant-tank firmware.

    python fw.py build            # configure + build (Release) into build/
    python fw.py flash            # build, then program over the on-board ST-LINK (OpenOCD)
    python fw.py flash --no-build
    python fw.py reset            # reset the target
    python fw.py backup out.bin   # dump the full 128 KB flash
    python fw.py monitor          # raw serial monitor on the ST-LINK VCP

Tool discovery (first hit wins):
  arm-none-eabi-gcc : $ARM_GCC_DIR/bin, PATH, ~/tools/xpack-arm-none-eabi-gcc-*/
  openocd           : $OPENOCD_DIR/bin, PATH, ~/tools/xpack-openocd-*/
  cmake / ninja     : PATH (pip install cmake ninja)
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"
ELF = BUILD / "esc_tank_fw.elf"
EXE = ".exe" if os.name == "nt" else ""


def _find_tool_dir(env_var, exe, glob_pat):
    if os.environ.get(env_var):
        d = Path(os.environ[env_var])
        if (d / "bin" / (exe + EXE)).exists():
            return d
    p = shutil.which(exe)
    if p:
        return Path(p).resolve().parent.parent
    hits = sorted(glob.glob(str(Path.home() / "tools" / glob_pat)))
    for h in reversed(hits):
        if (Path(h) / "bin" / (exe + EXE)).exists():
            return Path(h)
    sys.exit(f"error: cannot find {exe}; set {env_var} or add it to PATH")


def gcc_dir():
    return _find_tool_dir("ARM_GCC_DIR", "arm-none-eabi-gcc", "xpack-arm-none-eabi-gcc-*")


def openocd_dir():
    return _find_tool_dir("OPENOCD_DIR", "openocd", "xpack-openocd-*")


def run(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    r = subprocess.run([str(c) for c in cmd], **kw)
    if r.returncode != 0:
        sys.exit(r.returncode)


def build(args):
    cmake = shutil.which("cmake") or sys.exit("error: cmake not found (pip install cmake ninja)")
    gen = ["-G", "Ninja"] if shutil.which("ninja") else []
    if not (BUILD / "CMakeCache.txt").exists():
        run([cmake, "-S", HERE, "-B", BUILD, *gen, f"-DCMAKE_BUILD_TYPE={args.config}",
             f"-DARM_GCC_DIR={gcc_dir().as_posix()}"])
    run([cmake, "--build", BUILD, "-j"])


def openocd(cmds):
    d = openocd_dir()
    scripts = d / "openocd" / "scripts"
    if not scripts.exists():
        scripts = d / "share" / "openocd" / "scripts"
    run([d / "bin" / ("openocd" + EXE), "-s", scripts, "-f", "interface/stlink.cfg",
         "-c", "transport select swd", "-f", "target/stm32g4x.cfg", *sum((["-c", c] for c in cmds), [])])


def flash(args):
    if not args.no_build:
        build(args)
    openocd([f"program {ELF.as_posix()} verify reset exit"])


def reset(args):
    openocd(["init", "reset run", "shutdown"])


def backup(args):
    openocd(["init", "reset halt", f"dump_image {Path(args.out).resolve().as_posix()} 0x08000000 0x20000",
             "reset run", "shutdown"])


def monitor(args):
    import serial  # pyserial
    with serial.Serial(args.port, args.baud, timeout=0.1) as s:
        print(f"[{args.port} @ {args.baud}] Ctrl-C to quit")
        try:
            while True:
                d = s.read(4096)
                if d:
                    sys.stdout.write(d.decode(errors="replace"))
                    sys.stdout.flush()
        except KeyboardInterrupt:
            pass


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--config", default="Release", choices=["Release", "Debug"])
    f = sub.add_parser("flash")
    f.add_argument("--config", default="Release", choices=["Release", "Debug"])
    f.add_argument("--no-build", action="store_true")
    sub.add_parser("reset")
    k = sub.add_parser("backup")
    k.add_argument("out")
    m = sub.add_parser("monitor")
    m.add_argument("--port", default="COM3" if os.name == "nt" else "/dev/ttyACM0")
    m.add_argument("--baud", type=int, default=1000000)
    a = ap.parse_args()
    {"build": build, "flash": flash, "reset": reset, "backup": backup, "monitor": monitor}[a.cmd](a)


if __name__ == "__main__":
    main()
