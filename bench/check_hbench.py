#!/usr/bin/env python3
"""RESULT= parity: Fire vs C -O3 on the five hbench kernels. Per-run timeout."""
from pathlib import Path
import os
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "bench" / "hbench" / "build"
BENCHES = (
    "01_sieve",
    "02_nbody",
    "03_matmul",
    "04_mandelbrot",
    "05_quicksort",
)
TIMEOUT = {
    "01_sieve": 60,
    "02_nbody": 180,
    "03_matmul": 120,
    "04_mandelbrot": 180,
    "05_quicksort": 90,
}


def fire_cmd():
    if os.name == "nt":
        return [str(ROOT / "firec.cmd")]
    cli = ROOT / "firec"
    return [str(cli if cli.is_file() else ROOT / "fire")]


def zig_cc():
    zig = shutil.which("zig")
    if zig:
        return zig
    for cand in (
        Path(r"C:\Users\Docker\tools\zig-x86_64-windows-0.17.1\zig.exe"),
        Path(r"C:\Users\Docker\tools\fire-tools\ziglang\zig.exe"),
    ):
        if cand.is_file():
            return str(cand)
    return None


def check_call(cmd, what, cwd=None):
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if r.returncode != 0:
        raise AssertionError(f"{what} failed ({r.returncode}):\n{r.stderr}\n{r.stdout}")
    return r


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    zig = zig_cc()
    ext = ".exe" if os.name == "nt" else ""
    for name in BENCHES:
        src = ROOT / "bench" / "hbench" / "fire" / f"{name}.fire"
        exe = OUT / f"{name}_fire{ext}"
        check_call(fire_cmd() + ["build", "--release", str(src), "-o", str(exe)], f"fire {name}", cwd=ROOT)
        csrc = ROOT / "bench" / "hbench" / "c" / f"{name}.c"
        cexe = OUT / f"{name}_c{ext}"
        if zig:
            cc = [zig, "cc", "-O3", "-ffp-contract=off", str(csrc), "-o", str(cexe)]
            if name.startswith("02_"):
                cc.insert(-2, "-lm")
        else:
            cc_bin = os.environ.get("CC") or shutil.which("clang") or shutil.which("gcc") or "cc"
            cc = [cc_bin, "-std=c11", "-O3", str(csrc), "-o", str(cexe)]
            if name.startswith("02_"):
                cc.append("-lm")
        check_call(cc, f"c {name}")
        fr = subprocess.run([str(exe)], capture_output=True, text=True, timeout=TIMEOUT[name])
        cr = subprocess.run([str(cexe)], capture_output=True, text=True, timeout=TIMEOUT[name])
        fo = next((ln.strip() for ln in fr.stdout.splitlines() if ln.startswith("RESULT=")), "")
        co = next((ln.strip() for ln in cr.stdout.splitlines() if ln.startswith("RESULT=")), "")
        if fr.returncode != 0 or cr.returncode != 0:
            raise AssertionError(
                f"{name} rc Fire={fr.returncode} C={cr.returncode}\nFire {fr.stdout!r}\nC {cr.stdout!r}"
            )
        if fo != co or not fo.startswith("RESULT="):
            raise AssertionError(f"{name} RESULT mismatch\nFire {fo!r}\nC {co!r}")
        print(f"{name}: {fo}")
    print("hbench RESULT= parity OK")


if __name__ == "__main__":
    try:
        main()
    except subprocess.TimeoutExpired as e:
        print(f"timed out: {e}", file=sys.stderr)
        sys.exit(1)
    except AssertionError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
