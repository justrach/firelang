#!/usr/bin/env python3
"""Wrapping Bit.add / wrap-sub / Bit.mul and a frame-free Float.sqrt loop."""
from pathlib import Path
import os
import platform
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC_CLI = ROOT / ('firec.cmd' if os.name == 'nt' else 'firec')

SRC = r'''
partial def appU64(b: ByteBuf, n: u64) : ByteBuf :=
  let b1 := if n >= 10 then appU64(b, n / 10) else b;
  if byteBufLen(b1) < 17592186044416 then byteBufPush(b1, 48 + (n % 10)) else b1

partial def wr(s: Bytes) : u64 uses [Io] :=
  try Io.write(Io.stdout, s)
  catch Io.Denied then 0
  catch Io.Invalid then 0
  catch Io.Failure then 0

-- Sum of sqrt(i*i) = i for i = 1..n, frame-free.
partial def sumSq(n: u64, i: u64, acc: u64) : u64 :=
  if i > n then acc else
  let t := Float.sqrt(Float.mul(Float.fromU64(i), Float.fromU64(i)));
  sumSq(n, Bit.add(i, 1), Float.add(acc, t))

partial def main() : u64 uses [Io] :=
  let add0 := Bit.add(18446744073709551615, 1);
  -- wrap-sub: a - b == a + (~b + 1); Bit.sub is not an opcode after PR #30.
  let sub0 := Bit.add(0, Bit.add(Bit.xor(1, 18446744073709551615), 1));
  let mul0 := Bit.mul(4294967296, 4294967296);
  let xor1 := Bit.xor(1, 1);
  let sq := Float.toI64(sumSq(8, 1, Float.fromU64(0)));
  let ok := if add0 = 0 && sub0 = 18446744073709551615 && mul0 = 0 && xor1 = 0 && sq = 36 then 1 else 0;
  let s0 := appU64(byteBuf(0), ok);
  let s1 := if byteBufLen(s0) < 17592186044416 then byteBufPush(s0, 10) else s0;
  let w := wr(byteBufBytes(s1));
  let d := byteBufDrop(s1);
  0
'''

BAD_FSQRT = 0x1E62C000


def main():
    with tempfile.TemporaryDirectory(prefix='fire-bit-wrap-') as scratch:
        work = Path(scratch)
        src = work / 'wrap.fire'
        exe = work / ('wrap.exe' if os.name == 'nt' else 'wrap')
        src.write_text(SRC)
        r = subprocess.run(
            [str(FIREC_CLI), 'build', '--release', str(src), '-o', str(exe)],
            capture_output=True, text=True)
        if r.returncode != 0:
            raise AssertionError(f'build failed:\n{r.stderr}\n{r.stdout}')
        data = exe.read_bytes()
        words = struct.unpack('<%dI' % (len(data) // 4), data[:len(data) // 4 * 4])
        if BAD_FSQRT in words:
            raise AssertionError('wrap binary contains illegal FSQRT encoding 0x1E62C000')
        p = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        if p.returncode != 0 or p.stdout.strip() != '1':
            raise AssertionError(f'wrap rc={p.returncode} stdout={p.stdout!r} stderr={p.stderr!r}')
        if platform.system() == 'Darwin' and platform.machine() == 'arm64':
            asm = subprocess.check_output(['/usr/bin/otool', '-tv', str(exe)], text=True)
            if 'fsqrt' not in asm:
                raise AssertionError('expected fsqrt in frame-free Float.sqrt loop')
    print('bit wrap + fsqrt loop OK')


if __name__ == '__main__':
    try:
        main()
    except AssertionError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
