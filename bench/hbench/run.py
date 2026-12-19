#!/usr/bin/env python3
"""Cold-process hbench 5-suite: Fire vs C gcc -O3 with exact RESULT= parity.

Protocol matches the H-language chart: 1 warmup process + 2 timed processes,
wall time, median of the timed passes. Lower is faster.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / ".fire-build" / "hbench"
FIREC = ROOT / "firec"
CC = os.environ.get("CC", "cc")

BENCHES = (
    ("01_sieve", ["-O3"]),
    ("02_nbody", ["-O3", "-lm"]),
    ("03_matmul", ["-O3"]),
    ("04_mandelbrot", ["-O3"]),
    ("05_quicksort", ["-O3"]),
)

# Fire 0.0.3.6 numbers from the H chart (Linux x86_64, Ryzen 9 7950X).
BASELINE_FIRE_MS = {
    "01_sieve": 1461.67,
    "02_nbody": 21642.31,
    "03_matmul": 2470.94,
    "04_mandelbrot": 3558.92,
    "05_quicksort": 2555.45,
}
BASELINE_C_MS = {
    "01_sieve": 82.36,
    "02_nbody": 762.97,
    "03_matmul": 17.29,
    "04_mandelbrot": 765.63,
    "05_quicksort": 88.09,
}


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def compile_c(name: str, extra: list[str]) -> Path:
    src = HERE / f"{name}.c"
    out = BUILD / f"{name}_c"
    run([CC, "-std=c11", *extra, str(src), "-o", str(out)])
    return out


def compile_fire(name: str) -> Path:
    src = HERE / f"{name}.fire"
    out = BUILD / f"{name}_fire"
    run([str(FIREC), "build", "--release", str(src), "-o", str(out)], cwd=ROOT)
    return out


def one_shot(exe: Path) -> tuple[float, str]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        [str(exe)],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    ms = (time.perf_counter() - t0) * 1000.0
    line = ""
    for raw in proc.stdout.splitlines():
        if raw.startswith("RESULT="):
            line = raw.strip()
    if not line:
        raise SystemExit(f"{exe.name}: missing RESULT= in stdout:\n{proc.stdout}\n{proc.stderr}")
    return ms, line


def measure(exe: Path, warmups: int, timed: int) -> tuple[float, str, list[float]]:
    result = None
    samples = []
    for i in range(warmups + timed):
        ms, line = one_shot(exe)
        if result is None:
            result = line
        elif line != result:
            raise SystemExit(f"{exe.name}: RESULT changed {result!r} -> {line!r}")
        if i >= warmups:
            samples.append(ms)
    return statistics.median(samples), result, samples


def cpu_label() -> str:
    if platform.system() == "Linux":
        try:
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or platform.machine()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--timed", type=int, default=2)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--only", action="append")
    parser.add_argument("--skip-fire", action="store_true")
    args = parser.parse_args()
    if args.warmups < 0 or args.timed < 1:
        parser.error("need timed >= 1 and warmups >= 0")

    BUILD.mkdir(parents=True, exist_ok=True)
    names = [b[0] for b in BENCHES]
    if args.only:
        want = set(args.only)
        unknown = want - set(names)
        if unknown:
            parser.error(f"unknown benches: {sorted(unknown)}")
        benches = [b for b in BENCHES if b[0] in want]
    else:
        benches = list(BENCHES)

    rows = []
    print(f"host: {platform.system()} {platform.machine()}  cpu: {cpu_label()}")
    print(f"cc: {CC}  protocol: {args.warmups} warmup + {args.timed} timed cold processes")
    print()
    hdr = f"{'bench':<16} {'C ms':>10} {'Fire ms':>10} {'vs C':>8} {'vs 0.0.3.6':>10}  RESULT"
    print(hdr)
    print("-" * len(hdr))

    for name, extra in benches:
        c_exe = compile_c(name, extra)
        c_ms, c_res, c_samples = measure(c_exe, args.warmups, args.timed)
        if args.skip_fire:
            fire_ms, fire_res, fire_samples = float("nan"), c_res, []
            ratio = float("nan")
            vs_old = float("nan")
        else:
            fire_exe = compile_fire(name)
            fire_ms, fire_res, fire_samples = measure(fire_exe, args.warmups, args.timed)
            if fire_res != c_res:
                raise SystemExit(
                    f"{name}: RESULT mismatch\n  C:    {c_res}\n  Fire: {fire_res}"
                )
            ratio = fire_ms / c_ms if c_ms else float("inf")
            vs_old = fire_ms / BASELINE_FIRE_MS[name]
        print(
            f"{name:<16} {c_ms:10.2f} {fire_ms:10.2f} {ratio:7.2f}x {vs_old:9.3f}x  {c_res}"
        )
        rows.append(
            {
                "bench": name,
                "c_ms": c_ms,
                "c_samples_ms": c_samples,
                "fire_ms": fire_ms,
                "fire_samples_ms": fire_samples,
                "ratio_vs_c": ratio,
                "ratio_vs_fire_0_0_3_6": vs_old,
                "baseline_fire_0_0_3_6_ms": BASELINE_FIRE_MS[name],
                "baseline_c_chart_ms": BASELINE_C_MS[name],
                "result": c_res,
            }
        )

    report = {
        "protocol": {
            "warmups": args.warmups,
            "timed": args.timed,
            "kind": "cold-process wall time",
        },
        "host": {
            "system": platform.system(),
            "machine": platform.machine(),
            "cpu": cpu_label(),
            "cc": CC,
        },
        "benchmarks": rows,
    }
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
        print(args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
