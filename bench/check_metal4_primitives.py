#!/usr/bin/env python3
"""Verify Metal 4 compute primitives: allocPrivate, GPU zero/copyBuf, setParams (>64B), dispatchIndirect, execBatch."""
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SHADER = """#include <metal_stdlib>
using namespace metal;

struct Params {
    uint u[64];
};

kernel void write_indirect(device uint *ind [[buffer(0)]], constant Params &p [[buffer(11)]]) {
    ind[0] = p.u[0];
    ind[1] = 1u;
    ind[2] = 1u;
}

kernel void add_params(device const uint *src [[buffer(0)]],
                       device uint *dst [[buffer(1)]],
                       constant Params &p [[buffer(11)]],
                       uint gid [[thread_position_in_grid]]) {
    if (gid < 32u) {
        dst[gid] = src[gid] + p.u[gid];
    }
}
"""

FIRE_PROG = """
partial def fillSrc(s: u64, i: u64) : u64 uses [Store] :=
  if i >= 32 then 0 else
  let w := Store.setU32(s, i * 4, i * 10);
  fillSrc(s, i + 1)

partial def fillParams(s: u64, i: u64) : u64 uses [Store] :=
  if i >= 32 then 0 else
  let w := Store.setU32(s, i * 4, 100 + i);
  fillParams(s, i + 1)

partial def checkOut(s: u64, i: u64) : u64 uses [Store] :=
  if i >= 32 then 0 else
  let got := Store.u32(s, i * 4);
  let want := i * 10 + 100 + i;
  if got != want then 100 + i else checkOut(s, i + 1)

partial def checkZero(s: u64, i: u64) : u64 uses [Store] :=
  if i >= 32 then 0 else
  if Store.u32(s, i * 4) != 0 then 200 + i else checkZero(s, i + 1)

partial def main() : u64 uses [Cli, Files.Read, Metal, Store] :=
  let ctx := Metal.open();
  if ctx = 0 then 1 else
  let libPath := Cli.argStore(1);
  let lib := Metal.loadLib(ctx, libPath, 0, Store.len(libPath), 4);
  if lib = 0 then 2 else
  let pInd := Metal.pipeline(ctx, lib, Store.lit("write_indirect"), 0, 14);
  let pAdd := Metal.pipeline(ctx, lib, Store.lit("add_params"), 0, 10);
  if pInd = 0 || pAdd = 0 then 3 else
  let shIn := Metal.alloc(ctx, 256);
  let shOut := Metal.alloc(ctx, 256);
  let pvA := Metal.allocPrivate(ctx, 256);
  let pvB := Metal.allocPrivate(ctx, 256);
  let indBuf := Metal.allocPrivate(ctx, 64);
  if shIn = 0 || shOut = 0 || pvA = 0 || pvB = 0 || indBuf = 0 then 4 else
  -- Safety checks: CPU access on private buffer must fail cleanly returning 0.
  let badW32 := Metal.writeU32(ctx, pvA, 0, 7);
  let badW64 := Metal.writeU64(ctx, pvA, 0, 7);
  let badR32 := Metal.readU32(ctx, pvA, 0);
  let sIn := Store.alloc(128);
  let sOut := Store.alloc(128);
  let sPar := Store.alloc(128);
  let badUp := Metal.upload(ctx, pvA, 0, sIn, 0, 128);
  let badDn := Metal.download(ctx, sOut, 0, pvA, 0, 128);
  if badW32 != 0 || badW64 != 0 || badR32 != 0 || badUp != 0 || badDn != 0 then 5 else
  -- Unaligned and OOB indirect offsets must fail cleanly returning 0.
  let badAlign := Metal.dispatchIndirect(ctx, pAdd, indBuf, 2, 1, 1, 1);
  let badOob := Metal.dispatchIndirect(ctx, pAdd, indBuf, 56, 1, 1, 1);
  if badAlign != 0 || badOob != 0 then 6 else
  -- GPU fillBuffer on private buffer + copyBuf back to shared must verify all zeros.
  let f0 := fillSrc(sIn, 0);
  let u0 := Metal.upload(ctx, shIn, 0, sIn, 0, 128);
  let c0 := Metal.copyBuf(ctx, pvB, 0, shIn, 0, 128);
  let b0 := Metal.barrier(ctx);
  let z0 := Metal.zero(ctx, pvB, 0, 128);
  let b1 := Metal.barrier(ctx);
  let c1 := Metal.copyBuf(ctx, shOut, 0, pvB, 0, 128);
  let sy0 := Metal.sync(ctx);
  let d0 := Metal.download(ctx, sOut, 0, shOut, 0, 128);
  if checkZero(sOut, 0) != 0 then 7 else
  -- Full flow: Shared -> Private -> Kernel A writes (4,1,1) -> barrier -> indirect Kernel B (>64B params) -> Private -> Shared.
  let fp := fillParams(sPar, 0);
  let sp0 := Metal.setParams(ctx, sPar, 0, 128);
  let c2 := Metal.copyBuf(ctx, pvA, 0, shIn, 0, 128);
  let b2 := Metal.barrier(ctx);
  let sb0 := Metal.setBuf(ctx, 0, indBuf, 0);
  let p0 := Metal.setParam(ctx, 0, 4);
  let di := Metal.dispatch(ctx, pInd, 1, 1, 1, 1, 1, 1);
  let b3 := Metal.barrier(ctx);
  let sp1 := Metal.setParams(ctx, sPar, 0, 128);
  let sb1 := Metal.setBuf(ctx, 0, pvA, 0);
  let sb2 := Metal.setBuf(ctx, 1, pvB, 0);
  let dind := Metal.dispatchIndirect(ctx, pAdd, indBuf, 0, 8, 1, 1);
  if dind = 0 then 8 else
  let b4 := Metal.barrier(ctx);
  let c3 := Metal.copyBuf(ctx, shOut, 0, pvB, 0, 128);
  let sy1 := Metal.sync(ctx);
  let d1 := Metal.download(ctx, sOut, 0, shOut, 0, 128);
  let bad := checkOut(sOut, 0);
  if bad != 0 then bad else
  if Metal.stat(ctx, 8) != 1 then 9 else
  -- Reject >256-byte setParams cleanly.
  let sBig := Store.alloc(260);
  let badPar := Metal.setParams(ctx, sBig, 0, 260);
  let cl := Metal.close(ctx);
  if badPar != 0 then 10 else 0
"""


def main() -> int:
    if sys.platform != "darwin" or platform.machine() != "arm64":
        print("SKIP: check_metal4_primitives requires Apple Silicon macOS")
        return 0
    firec = ROOT / "firec"
    if not firec.exists():
        print("SKIP: firec not built yet", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="fire-m4-prims-") as td:
        td_path = Path(td)
        shader_path = td_path / "m4_prims.metal"
        prog_path = td_path / "m4_prims.fire"
        bin_path = td_path / "m4_prims"
        shader_path.write_text(SHADER)
        prog_path.write_text(FIRE_PROG)
        env = os.environ.copy()
        env.setdefault("PKG_CONFIG_PATH", "/opt/nanobrew/prefix/Cellar/z3/4.15.4/lib/pkgconfig")
        build = subprocess.run(
            [str(firec), "build", str(prog_path), "-o", str(bin_path)],
            capture_output=True, text=True, env=env, cwd=ROOT,
        )
        if build.returncode != 0:
            print("FAIL: firec build failed:\n" + build.stdout + build.stderr, file=sys.stderr)
            return 1
        run = subprocess.run([str(bin_path), str(shader_path)], capture_output=True, text=True)
        if run.returncode != 0:
            print(f"FAIL: m4_prims exited {run.returncode}\n{run.stdout}{run.stderr}", file=sys.stderr)
            return 1
        print("PASS: Metal 4 primitives (allocPrivate, GPU zero/copyBuf, setParams 128B, dispatchIndirect, safety guards)")
        for name, expected in (("batch", "batch() = 42"), ("rollover", "rollover() = 42")):
            source = ROOT / "tests" / f"metal_{name}.fire"
            program = td_path / name
            subprocess.run(
                [str(firec), "build", str(source), "-o", str(program)],
                check=True, stdout=subprocess.DEVNULL, env=env, cwd=ROOT,
            )
            run = subprocess.run([str(program)], capture_output=True, text=True, cwd=ROOT, timeout=60)
            if run.returncode or run.stdout.strip() != expected:
                print(f"FAIL: {source.name}: exit {run.returncode}, {run.stdout.strip()} {run.stderr.strip()}", file=sys.stderr)
                return 1
            print(f"PASS: {source.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
