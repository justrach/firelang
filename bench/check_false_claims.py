#!/usr/bin/env python3
"""Programs that rest on a false claim must not pass `fire check`.

bench/false_claims/*.fire hold one program each: `-- expect:` is the start of the message. Fire
0.0.3.12 accepted them, except two that use byteSlice, which it did not have, and cap_callback,
which gets a clear message now. Some then
read outside a buffer when they ran. Each rule also has a true twin below that must pass, so
that rejecting everything does not count as a fix.
"""
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIREC = str(ROOT / ('firec.cmd' if os.name == 'nt' else 'firec'))

TRUE = {
    'set_same_value': '''def rd(x: u64) : u64 := let b := byteBufSet(byteBuf(1), 0, x); byteBufGet(b, 0)
theorem t(x: u64) : rd(x) = rd(x) := by decide
partial def f(x: u64, y: u64) : u64 := if x = y then (if rd(x) = rd(y) then 1 else 0 - 1) else 2
#eval f(3, 3)
''',
    'lengths': '''partial def f(n: u64, v: u64) : u64 :=
  if n > 100 then 0 else
  let b := byteBufPush64(byteBufPush(byteBufSet(byteBufFill(n + 1, v), n, v), v), v);
  let c := byteBufGrow(byteBufReserve(b, 500), 200);
  let d := byteBufTrunc(c, 150);
  let r := byteBufGet(d, 149);
  let e := byteBufDrop(d); r
#eval f(3, 7)
''',
    'append_and_copy': '''partial def f(s: Bytes) : u64 requires byteLen(s) = 3 :=
  let b := byteBufAppend(byteBuf(1), s);
  let c := byteBufCopy(b, 1, s, 0, 3);
  let r := byteBufGet(c, 3);
  let d := byteBufDrop(c); r
#eval f(lit("abc"))
''',
    'capacity_bound': '''partial def f(n: u64) : u64 := let b := byteBuf(8); let c := byteBufCap(b) + n % 8; let d := byteBufDrop(b); 1
#eval f(3)
''',
    'view_with_promise': '''def first(b: ByteBuf) : u64 ensures result < 256 := if byteBufLen(b) = 0 then 0 else let v := byteBufBytes(b); byteGet(v, 0)
partial def f(x: u64) : u64 := let b := byteBufFill(1, x); let r := first(b); 255 - r
#eval f(3)
''',
    'stat_fields': '''def read(fd: u64, m: MutStat) : u64 uses [Io] :=
  try Io.fstat(fd, m) catch Io.Invalid then 1 catch Io.Failure then 1
def g(fd: u64) : u64 uses [Io] ensures result = 0 :=
  let st := statNew(); let r := read(fd, mutStat(st));
  let x := statSize(st); if x = statSize(st) && statMode(st) = statMode(st) then 0 else 1
#eval 1
''',
    'stat_in_branch': '''def read(fd: u64, m: MutStat) : u64 uses [Io] :=
  try Io.fstat(fd, m) catch Io.Invalid then 1 catch Io.Failure then 1
def g(fd: u64) : u64 uses [Io] ensures result = 0 :=
  let st := statNew();
  let before := statSize(st);
  let x := if fd = 0 then (let r := read(fd, mutStat(st)); statSize(st)) else before;
  if fd = 0 || before = x then 0 else 1
#eval 1
''',
    'stat_in_and': '''def read(fd: u64, m: MutStat) : u64 uses [Io] :=
  try Io.fstat(fd, m) catch Io.Invalid then 1 catch Io.Failure then 1
def g(fd: u64) : bool uses [Io] ensures result :=
  let st := statNew();
  let ok := fd = 0 && (let r := read(fd, mutStat(st)); statMode(st) = statMode(st));
  ok || fd != 0
#eval 1
''',
    'f32_same_argument': '''def g(x: u64, y: u64) : u64 := F32.add(F32.fromU64(x), y)
theorem t(a: u64, b: u64) : a = b → g(a, 3) = g(b, 3) := by decide
#eval g(1, 0)
''',
    'view_in_map_callback': '''def h(p: Bytes) : u64 := if byteLen(p) > 0 then byteGet(p, 0) else 0
def cb(x: u64) : u64 := let b := byteBufFill(8, x); let v := h(byteBufBytes(b)); let d := byteBufDrop(b); v
def main() : u64 := let s := set(set(buffer(2), 0, 1), 1, 2); let d := parMap(buffer(2), s, cb); get(d, 1)
''',
    'promise_after_writes': '''def fill(b: MutBytes, v: u64) : u64 := if byteLen(b) = 0 then 0 else byteSet(b, 0, v)
def grow(n: u64) : u64 requires n < 100 ensures result = n + 3 :=
  let b := byteBuf(n); let w := fill(byteBufMutBytes(b), 7); let c := byteBufPush(b, 1); let x := fill(byteBufMutBytes(c), 9);
  let l := byteBufLen(c) + 2; let d := byteBufDrop(c); l
#eval grow(3)
''',
}
# Declarations with the same hash are in one list, which has nothing to do with what they promise.
TRUE['many_promises'] = ''.join(
    f'def p{i}(x: u64) : u64 requires x < 100 ensures result = x + {i} := x + {i}\n' for i in range(100)
) + 'def all(x: u64) : u64 requires x < 100 ensures result < 200 := let a := p0(x); ' + ' '.join(
    f'let b{i} := p{i}(x);' for i in range(1, 100)) + ' b99\n#eval all(1)\n'


def check(path: Path) -> tuple[bool, str]:
    r = subprocess.run([FIREC, 'check', str(path)], cwd=ROOT, capture_output=True, text=True)
    said = r.stdout + r.stderr
    for error in ('Error:', '(error "', 'solver could not read', 'solver inconclusive'):
        if error in said:
            raise AssertionError(f'{path.name}: {said}')
    return r.returncode == 0, said


def main() -> None:
    bad = []
    files = sorted((ROOT / 'bench/false_claims').glob('*.fire'))
    assert files, 'no programs found'
    for path in files:
        want = next(l for l in path.read_text().splitlines() if l.startswith('-- expect: '))[11:]
        accepted, said = check(path)
        if accepted or want not in said:
            bad.append(f'{path.name}: {"accepted" if accepted else said[:200]}')
    with tempfile.TemporaryDirectory(prefix='fire-claims-') as scratch:
        for name, text in TRUE.items():
            path = Path(scratch) / f'{name}.fire'
            path.write_text(text)
            accepted, said = check(path)
            if not accepted:
                bad.append(f'{name} is true but was rejected: {said[:200]}')
    assert not bad, '\n'.join(bad)
    print(f'{len(files)} false claims rejected, {len(TRUE)} true ones accepted')


if __name__ == '__main__':
    main()
