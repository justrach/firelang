#!/usr/bin/env python3
"""End-to-end tests for pure-Fire OS CLIs (Cli, Io, Dir, ByteBuf, Stat, lit, Float, --axioms)."""
from pathlib import Path
import os
import platform
import re
import shutil
import stat as pystat
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC_CLI = ROOT / ('firec.cmd' if os.name == 'nt' else 'firec')
FIREC = ROOT / '.fire-build' / ('firec.exe' if os.name == 'nt' else 'firec')


def run_firec(args, stdin_text=None):
    return subprocess.run(
        [str(FIREC_CLI), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
    )


def build_exe(work, name, src, target=None):
    fire_path = work / f'{name}.fire'
    exe_path = work / (f'{name}.exe' if os.name == 'nt' else name)
    fire_path.write_text(src)
    cmd = ['build', str(fire_path), '-o', str(exe_path)]
    if target:
        cmd.extend(['--target', target])
    res = run_firec(cmd)
    if res.returncode != 0:
        raise AssertionError(f'{name} ({target or "host"}) build failed:\n{res.stderr}\n{res.stdout}')
    return exe_path


def run_target_variants(work, name, src, fn):
    host_exe = build_exe(work, f'{name}-host', src)
    fn(host_exe, ())
    if (
        platform.system() == 'Darwin'
        and platform.machine() == 'arm64'
        and subprocess.run(['arch', '-x86_64', '/usr/bin/true'], capture_output=True).returncode == 0
    ):
        x64_exe = build_exe(work, f'{name}-x64', src, target='macos-x64')
        fn(x64_exe, ('arch', '-x86_64'))


CLI_PROGRAM = r'''def writeOut(s: Bytes) : u64 uses [Io] :=
  let wr := try Io.write(Io.stdout, s)
            catch Io.Denied then 0
            catch Io.Invalid then 0
            catch Io.Failure then 0;
  0

def main() : u64 uses [Cli, Io] :=
  let argc := Cli.argc();
  if argc <= 1 then
    let o0 := writeOut(lit("no-args\n"));
    0
  else if argc = 2 then
    let a1 := Cli.arg(1);
    let o1 := writeOut(byteBufBytes(a1));
    let o2 := writeOut(lit("\n"));
    let ab := byteBufBytes(a1);
    let isExit2 := byteLen(ab) = 5 && byteGet(ab, 0) = 101 && byteGet(ab, 1) = 120 &&
                   byteGet(ab, 2) = 105 && byteGet(ab, 3) = 116 && byteGet(ab, 4) = 50;
    if isExit2 then Cli.exit(2) else 1
  else
    let dst := byteBufPush(byteBuf(4), 90);
    let dst2 := Cli.argCopy(2, dst);
    let o3 := writeOut(byteBufBytes(dst2));
    let o4 := writeOut(lit("\n"));
    0
'''

PARTIAL_CLI_PROGRAM = r'''partial def main() : u64 uses [Cli, Io] :=
  let wr := try Io.write(Io.stdout, lit("partial-ok\n"))
            catch Io.Denied then 0
            catch Io.Invalid then 0
            catch Io.Failure then 0;
  if Cli.argc() > 1 then 7 else 0
'''

EVAL_CLI_PROGRAM = r'''def countArgs() : u64 uses [Cli] := Cli.argc()
#eval countArgs()
'''


def test_cli_entrypoints(work):
    def check_cli(exe, prefix):
        r0 = subprocess.run([*prefix, str(exe)], capture_output=True, text=True)
        assert r0.returncode == 0 and r0.stdout == 'no-args\n', (r0.returncode, r0.stdout, r0.stderr)

        r1 = subprocess.run([*prefix, str(exe), 'hello'], capture_output=True, text=True)
        assert r1.returncode == 1 and r1.stdout == 'hello\n', (r1.returncode, r1.stdout, r1.stderr)

        r2 = subprocess.run([*prefix, str(exe), 'exit2'], capture_output=True, text=True)
        assert r2.returncode == 2 and r2.stdout == 'exit2\n', (r2.returncode, r2.stdout, r2.stderr)

        r3 = subprocess.run([*prefix, str(exe), 'one', 'two'], capture_output=True, text=True)
        assert r3.returncode == 0 and r3.stdout == 'two\n', (r3.returncode, r3.stdout, r3.stderr)

    run_target_variants(work, 'cli_main', CLI_PROGRAM, check_cli)

    def check_partial_cli(exe, prefix):
        r0 = subprocess.run([*prefix, str(exe)], capture_output=True, text=True)
        assert r0.returncode == 0 and r0.stdout == 'partial-ok\n', r0
        r1 = subprocess.run([*prefix, str(exe), 'x'], capture_output=True, text=True)
        assert r1.returncode == 7 and r1.stdout == 'partial-ok\n', r1

    run_target_variants(work, 'cli_partial', PARTIAL_CLI_PROGRAM, check_partial_cli)

    def check_eval_cli(exe, prefix):
        r = subprocess.run([*prefix, str(exe), 'a', 'b'], capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip() == 'countArgs() = 3', (r.returncode, r.stdout)

    run_target_variants(work, 'cli_eval', EVAL_CLI_PROGRAM, check_eval_cli)


IO_DIR_PROGRAM = r'''def writeOut(s: Bytes) : u64 uses [Io] :=
  let wr := try Io.write(Io.stdout, s)
            catch Io.Denied then 0
            catch Io.Invalid then 0
            catch Io.Failure then 0;
  0

def writeFd(fd: u64, s: Bytes) : u64 uses [Io] :=
  try Io.write(fd, s)
  catch Io.Denied then 0
  catch Io.Invalid then 0
  catch Io.Failure then 0

def openTry(p: Bytes, flags: u64, mode: u64) : u64 uses [Io] :=
  try Io.open(p, flags, mode)
  catch Io.Missing then 999991
  catch Io.Denied then 999992
  catch Io.Invalid then 999993
  catch Io.Failure then 999994

def openatTry(dfd: u64, p: Bytes, flags: u64, mode: u64) : u64 uses [Io] :=
  try Io.openat(dfd, p, flags, mode)
  catch Io.Missing then 999991
  catch Io.Denied then 999992
  catch Io.Invalid then 999993
  catch Io.Failure then 999994

def closeTry(fd: u64) : u64 uses [Io] :=
  try Io.close(fd)
  catch Io.Invalid then 303
  catch Io.Failure then 304

def preadTry(fd: u64, dst: MutBytes, off: u64) : u64 uses [Io] :=
  try Io.pread(fd, dst, off)
  catch Io.Denied then 0
  catch Io.Invalid then 0
  catch Io.Failure then 0

def lstatKindTry(p: Bytes) : u64 uses [Io] :=
  let st := statNew();
  let ok := try Io.lstat(p, mutStat(st))
            catch Io.Missing then 99
            catch Io.Denied then 99
            catch Io.Invalid then 99
            catch Io.Failure then 99;
  statKind(st)

def fstatatInfo(dirfd: u64, p: Bytes) : u64 uses [Io] :=
  let st := statNew();
  let ok := try Io.fstatat(dirfd, p, mutStat(st), Io.AT_SYMLINK_NOFOLLOW)
            catch Io.Missing then 999999
            catch Io.Denied then 999999
            catch Io.Invalid then 999999
            catch Io.Failure then 999999;
  let sz := if statSize(st) < 100000 then statSize(st) else 0;
  let sk := if statKind(st) < 100 then statKind(st) else 0;
  sk * 1000000 + sz

def opendirTry(p: Bytes) : u64 uses [Dir] :=
  try Dir.opendir(p)
  catch Io.Missing then 0
  catch Io.Denied then 0
  catch Io.Invalid then 0
  catch Io.Failure then 0

def fdopendirTry(fd: u64) : u64 uses [Dir] :=
  try Dir.fdopendir(fd)
  catch Io.Invalid then 0
  catch Io.Failure then 0

def dirfdTry(d: u64) : u64 uses [Dir] :=
  try Dir.dirfd(d)
  catch Io.Invalid then 0

def readdirTry(d: u64, out: MutByteBuf) : u64 uses [Dir] :=
  try Dir.readdir(d, out)
  catch Io.Invalid then 0
  catch Io.Failure then 0

def closedirTry(d: u64) : u64 uses [Dir] :=
  try Dir.closedir(d)
  catch Io.Invalid then 0
  catch Io.Failure then 0

def fmtInt(v: u64, dst: MutByteBuf) : u64 :=
  let bits := Float.fromU64(v);
  Float.format(bits, lit("%.0f"), dst)

def writeLine(s: Bytes, v: u64) : u64 uses [Io] :=
  let p0 := writeOut(s);
  let out := byteBufTrunc(byteBuf(32), 0);
  let rc := fmtInt(v, mutBuf(out));
  let out2 := if byteBufLen(out) < 1048576 then byteBufPush(out, 10) else out;
  writeOut(byteBufBytes(out2))

partial def walkEntries(d: u64, dirfd: u64, name: ByteBuf, count: u64, sumBytes: u64) : u64 uses [Io, Dir] :=
  let kind := readdirTry(d, mutBuf(name));
  if kind = 0 || count >= 100000 || sumBytes >= 1000000000 then
    let dropped := byteBufDrop(name);
    if count < 1000000 && sumBytes < 10000000000 then count * 1000000 + sumBytes else 0
  else
    let info := fstatatInfo(dirfd, byteBufBytes(name));
    let sk := info / 1000000;
    let sz := if info % 1000000 < 1000000 then info % 1000000 else 0;
    let w0 := writeOut(lit("entry:"));
    let w1 := writeOut(byteBufBytes(name));
    let w2 := writeOut(lit(":"));
    let w3 := writeLine(lit("k="), sk);
    walkEntries(d, dirfd, name, count + 1, sumBytes + sz)

partial def readStreamLoop(fd: u64, buf: ByteBuf, total: u64, iters: u64) : ByteBuf uses [Io] :=
  if byteBufLen(buf) < 8 then buf else
  let r := preadTry(fd, byteBufMut(buf, 0, 1), total);
  if r = 0 || r > 65536 || total >= 1000000 || iters >= 25000 then byteBufSet64(buf, 0, total)
  else readStreamLoop(fd, buf, total + r, iters + 1)

partial def main() : u64 uses [Cli, Io, Dir] :=
  if Cli.argc() < 5 then 99 else
  let fpath := Cli.arg(1);
  let dpath := Cli.arg(2);
  let mpath := Cli.arg(3);
  let denied := Cli.arg(4);
  let dfd := openTry(byteBufBytes(dpath), Io.O_RDONLY + Io.O_DIRECTORY, 0);
  if dfd >= 999990 then 10 else
  let wfd := openatTry(dfd, byteBufBytes(fpath), Io.O_RDWR + Io.O_CREAT + Io.O_TRUNC, 420);
  if wfd >= 999990 then
    let c0 := closeTry(dfd);
    11
  else
  let wn := writeFd(wfd, lit("hello-io-world!"));
  let tty := Io.isatty(wfd);
  let st := statNew();
  let fs := try Io.fstat(wfd, mutStat(st)) catch Io.Invalid then 1 catch Io.Failure then 1;
  let l0 := writeLine(lit("fstat_size="), statSize(st));
  let l1 := writeLine(lit("fstat_kind="), statKind(st));
  let l2 := writeLine(lit("fstat_nlink="), statNlink(st));
  let l3 := writeLine(lit("fstat_tty="), tty);
  let l4 := if statDev(st) = statDev(st) && statIno(st) > 0 && statMode(st) > 0 && statBlocks(st) >= 0 && statMtime(st) >= 0 then 0 else 1;
  let c1 := closeTry(wfd);
  let c2 := closeTry(dfd);

  let l5 := writeLine(lit("lstat_kind="), lstatKindTry(lit("sym_entry")));

  let missErr := openTry(byteBufBytes(mpath), Io.O_RDONLY, 0);
  let denErr := openTry(byteBufBytes(denied), Io.O_RDONLY, 0);
  let invErr := closeTry(999999);
  let l6 := writeLine(lit("miss="), if missErr = 999991 then 101 else 0);
  let l7 := writeLine(lit("denied="), if denErr = 999992 then 202 else 0);
  let l8 := writeLine(lit("invalid="), invErr);

  let rfd := openTry(lit("stream.bin"), Io.O_RDONLY, 0);
  if rfd >= 999990 then 12 else
  let sbuf := readStreamLoop(rfd, byteBuf(8), 0, 0);
  let c3 := closeTry(rfd);
  let streamTotal := if byteBufLen(sbuf) >= 8 then byteBufGet64(sbuf, 0) else 0;
  let l9 := writeLine(lit("stream_ok="), streamTotal);

  let dirp := opendirTry(byteBufBytes(dpath));
  if dirp = 0 then 13 else
  let df2 := dirfdTry(dirp);
  let summary := walkEntries(dirp, df2, byteBuf(64), 0, 0);
  let c4 := closedirTry(dirp);
  let l10 := writeLine(lit("walk="), summary);

  let fdDir := openTry(byteBufBytes(dpath), Io.O_RDONLY + Io.O_DIRECTORY, 0);
  if fdDir >= 999990 then 14 else
  let d2 := fdopendirTry(fdDir);
  if d2 = 0 then 15 else
  let nb := byteBuf(32);
  let firstKind := readdirTry(d2, mutBuf(nb));
  let l11 := writeLine(lit("fdopendir_first="), firstKind);
  let c5 := closedirTry(d2);
  if wn = 15 && missErr = 999991 && invErr = 303 && l4 = 0 then 0 else 16
'''


def test_io_dir_stat(work):
    sandbox = work / 'io_sandbox'
    sandbox.mkdir()
    sub = sandbox / 'subdir'
    sub.mkdir()
    (sandbox / 'a.txt').write_bytes(b'abcde')
    os.symlink('a.txt', sandbox / 'sym_entry')
    (sandbox / 'stream.bin').write_bytes(b'z' * 15000)
    denied = sandbox / 'secret.txt'
    denied.write_bytes(b'secret')
    denied.chmod(0)

    def check_io(exe, prefix):
        out_file = sandbox / 'created.txt'
        if out_file.exists():
            out_file.unlink()
        res = subprocess.run(
            [*prefix, str(exe), 'created.txt', str(sandbox), str(sandbox / 'nope.txt'), str(denied)],
            cwd=str(sandbox),
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f'{prefix} failed ({res.returncode}):\n{res.stdout}\n{res.stderr}'
        assert out_file.read_bytes() == b'hello-io-world!', out_file.read_bytes()
        lines = res.stdout.splitlines()
        kv = dict(line.split('=', 1) for line in lines if '=' in line and not line.startswith('entry:'))
        assert kv['fstat_size'] == '15', kv
        assert kv['fstat_kind'] == '8', kv
        assert kv['fstat_nlink'] == '1', kv
        assert kv['fstat_tty'] == '0', kv
        assert kv['lstat_kind'] == '10', kv
        assert kv['miss'] == '101', kv
        if os.geteuid() != 0:
            assert kv['denied'] == '202', kv
        assert kv['invalid'] == '303', kv
        assert kv['stream_ok'] == '15000', kv
        entries = [line for line in lines if line.startswith('entry:')]
        names = {e.split(':')[1]: e.split('k=')[1] for e in entries}
        assert names.get('a.txt') == '8', names
        assert names.get('subdir') == '4', names
        assert names.get('sym_entry') == '10', names
        assert names.get('created.txt') == '8', names
        assert 'fdopendir_first' in kv and int(kv['fdopendir_first']) > 0, kv

    try:
        run_target_variants(work, 'io_dir_stat', IO_DIR_PROGRAM, check_io)
    finally:
        denied.chmod(pystat.S_IRUSR | pystat.S_IWUSR)


BYTEBUF_FLOAT_PROGRAM = r'''def writeOut(s: Bytes) : u64 uses [Io] :=
  let wr := try Io.write(Io.stdout, s)
            catch Io.Denied then 0
            catch Io.Invalid then 0
            catch Io.Failure then 0;
  0

partial def byteFind(buf: Bytes, i: u64, stop: u64, target: u64) : u64 :=
  if i >= stop || i >= byteLen(buf) then stop else
  if byteGet(buf, i) = target then i else
  byteFind(buf, i + 1, stop, target)

partial def byteFind2(buf: Bytes, i: u64, stop: u64, delta: u64, b0: u64, b1: u64) : u64 :=
  if i >= stop || i >= byteLen(buf) || delta >= byteLen(buf) - i then stop else
  if byteGet(buf, i) = b0 && byteGet(buf, i + delta) = b1 then i else
  byteFind2(buf, i + 1, stop, delta, b0, b1)

partial def byteCopy(src: Bytes, sOff: u64, dst: MutBytes, dOff: u64, n: u64) : u64 :=
  if n = 0 || sOff >= byteLen(src) || dOff >= byteLen(dst) then n else
  let w := byteSet(dst, dOff, byteGet(src, sOff));
  byteCopy(src, sOff + 1, dst, dOff + 1, n - 1)

partial def byteEqual(a: Bytes, aOff: u64, b: Bytes, bOff: u64, n: u64) : bool :=
  if n = 0 then true else
  if aOff >= byteLen(a) || bOff >= byteLen(b) then false else
  if byteGet(a, aOff) != byteGet(b, bOff) then false else
  byteEqual(a, aOff + 1, b, bOff + 1, n - 1)

partial def pushMany(bb: ByteBuf, n: u64) : ByteBuf :=
  if n = 0 || byteBufLen(bb) >= 1000000 then bb
  else pushMany(byteBufPush(bb, 65 + (n % 26)), n - 1)

def checkLit() : bool :=
  let s := lit("a\nb\tc\rd\\e\"f\0g");
  byteLen(s) = 13 &&
  byteGet(s, 0) = 97 && byteGet(s, 1) = 10 &&
  byteGet(s, 3) = 9 && byteGet(s, 5) = 13 &&
  byteGet(s, 7) = 92 && byteGet(s, 9) = 34 &&
  byteGet(s, 11) = 0 && byteGet(s, 12) = 103

partial def main() : u64 uses [Io] :=
  if !checkLit() then 10 else
  let b := byteBufTrunc(byteBuf(16), 0);
  let b1 := byteBufPush(b, 100);
  let b2 := byteBufAppend(b1, lit("xyz12345"));
  let ok1 := byteBufLen(b2) = 9 && byteBufCap(b2) >= 9;
  let b3 := byteBufSet(b2, 0, 97);
  let ok2 := ok1 && byteBufGet(b3, 0) = 97 && byteBufGet(b3, 1) = 120;
  let b4 := byteBufSet64(b3, 0, 72623859790382856);
  let ok3 := ok2 && byteBufGet64(b4, 0) = 72623859790382856;
  let b5 := byteBufTrunc(b4, 4);
  let b6 := byteBufGrow(b5, 80);
  let ok4 := ok3 && byteBufLen(b6) = 80;
  let b7 := byteBufCopy(b6, 62, lit("HELLOWORLD"), 5, 5);
  let ok5 := ok4 && byteEqual(byteBufSlice(b7, 62, 67), 0, lit("WORLD"), 0, 5);
  let ok6 := ok5 && byteFind(byteBufBytes(b7), 0, 80, 82) = 64 &&
                    byteFind2(byteBufBytes(b7), 0, 80, 1, 79, 82) = 63;
  let rem0 := byteCopy(lit("ABC"), 0, byteBufMut(b7, 0, 3), 0, 3);
  let ok7 := ok6 && rem0 = 0 && byteBufGet(b7, 2) = 67;
  let pat := lit("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcdefgh");
  let rem1 := byteCopy(pat, 0, byteBufMutBytes(b7), 0, 80);
  let ok8 := ok7 && rem1 = 0 && byteEqual(byteBufBytes(b7), 0, pat, 0, 80);
  let d0 := byteBufDrop(b7);
  if !ok8 then 19 else

  let big := pushMany(byteBuf(0), 20000);
  let bigLen := byteBufLen(big);
  let d1 := byteBufDrop(big);
  if bigLen != 20000 then 20 else

  let f1 := Float.fromI64(18446744073709551609);
  let f2 := Float.fromU64(3);
  let f3 := Float.add(f1, f2);
  if Float.toI64(f3) != 18446744073709551612 then 21 else
  if Float.cmp(Float.fromI64(Float.toI64(Float.parse(lit("-7")))), f1) != 1 then 21 else
  let a := Float.parse(lit("3.5"));
  let c := Float.parse(lit("-2.25"));
  let z := Float.parse(lit("nonnumeric"));
  if Float.cmp(z, Float.fromU64(0)) != 1 then 22 else
  let prod := Float.mul(a, c);
  let q := Float.div(Float.fromU64(9), Float.fromU64(4));
  let m := Float.mod(Float.fromU64(7), Float.fromU64(4));
  let p := Float.pow(Float.fromU64(2), Float.fromU64(5));
  let sq := Float.sqrt(Float.fromU64(9));
  let fl := Float.floor(Float.parse(lit("3.9")));
  let neg := Float.neg(a);
  if Float.cmp(neg, a) != 0 || Float.cmp(a, neg) != 2 then 23 else
  let nan := Float.div(Float.fromU64(0), Float.fromU64(0));
  if Float.cmp(nan, nan) != 3 then 24 else

  let out := byteBufTrunc(byteBuf(64), 0);
  let rc1 := Float.format(prod, lit("%.3f"), mutBuf(out));
  let out2 := if byteBufLen(out) < 1048576 then byteBufPush(out, 124) else out;
  let rc2 := Float.format(Float.add(Float.add(q, m), Float.add(p, Float.add(sq, fl))), lit(""), mutBuf(out2));
  let out3 := if byteBufLen(out2) < 1048576 then byteBufPush(out2, 124) else out2;
  let rcBad := Float.format(a, lit("%n"), mutBuf(out3));
  let out4 := if byteBufLen(out3) < 1048576 then byteBufPush(out3, 10) else out3;
  if rc1 != 0 || rc2 != 0 || rcBad != 1 then 25 else
  let o0 := writeOut(byteBufBytes(out4));
  0
'''


def test_bytebuf_lit_float(work):
    def check_bf(exe, prefix):
        res = subprocess.run([*prefix, str(exe)], capture_output=True, text=True)
        assert res.returncode == 0, f'{prefix} failed ({res.returncode}):\n{res.stdout}\n{res.stderr}'
        assert res.stdout.strip() == '-7.875|43.25|', repr(res.stdout)

    run_target_variants(work, 'bytebuf_float', BYTEBUF_FLOAT_PROGRAM, check_bf)


PARFOR_OS_PROGRAM = r'''def openRo(p: Bytes) : u64 uses [Io] :=
  try Io.open(p, Io.O_RDONLY, 0)
  catch Io.Missing then 999999
  catch Io.Denied then 999999
  catch Io.Invalid then 999999
  catch Io.Failure then 999999

def readOnce(fd: u64, dst: MutBytes) : u64 uses [Io] :=
  try Io.read(fd, dst)
  catch Io.Denied then 0
  catch Io.Invalid then 0
  catch Io.Failure then 0

def closeSafe(fd: u64) : u64 uses [Io] :=
  try Io.close(fd)
  catch Io.Invalid then 0
  catch Io.Failure then 0

def openDirSafe(p: Bytes) : u64 uses [Dir] :=
  try Dir.opendir(p)
  catch Io.Missing then 0
  catch Io.Denied then 0
  catch Io.Invalid then 0
  catch Io.Failure then 0

def closeDirSafe(d: u64) : u64 uses [Dir] :=
  try Dir.closedir(d)
  catch Io.Invalid then 0
  catch Io.Failure then 0

def parWorker(i: u64, c: Atomics) : u64 uses [Atomic, Io, Dir]
  requires len(c) = 2
:=
  let fd := openRo(lit("data.txt"));
  let n := if fd >= 999990 then 0 else (
    let bb := byteBuf(16);
    let r := readOnce(fd, byteBufMutBytes(bb));
    let db := byteBufDrop(bb);
    let cl := closeSafe(fd);
    r
  );
  let d := openDirSafe(lit("."));
  let dc := if d = 0 then 0 else closeDirSafe(d);
  let a0 := atomicAdd(c, 0, n);
  atomicAdd(c, 1, 1)

def main() : u64 uses [Atomic, Io, Dir] :=
  let out := parFor(buffer(2), 8, parWorker);
  let totalBytes := get(out, 0);
  let totalIters := get(out, 1);
  if totalBytes = 40 && totalIters = 8 then 0 else 1
'''


def test_parfor_os(work):
    pdir = work / 'par_sandbox'
    pdir.mkdir()
    (pdir / 'data.txt').write_bytes(b'12345')

    def check_pf(exe, prefix):
        res = subprocess.run([*prefix, str(exe)], cwd=str(pdir), capture_output=True, text=True)
        assert res.returncode == 0, f'{prefix} parFor failed ({res.returncode}): {res.stderr}'

    run_target_variants(work, 'parfor_os', PARFOR_OS_PROGRAM, check_pf)


NEGATIVE_CASES = [
    ('Cli without cap',
     'def main() : u64 := Cli.argc()',
     'requires uses [Cli]'),
    ('Io without cap',
     'def main() : u64 := Io.isatty(0)',
     'requires uses [Io]'),
    ('Dir without cap',
     'def main() : u64 := try Dir.closedir(0) catch Io.Invalid then 0 catch Io.Failure then 0',
     'requires uses [Dir]'),
    ('parFor missing Io cap in caller',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic, Io] requires len(c) = 1 := atomicAdd(c, 0, Io.isatty(i))\n'
     'def main() : u64 uses [Atomic] := let b := parFor(buffer(1), 2, w); 0',
     'operation requires uses [Io]'),
    ('parFor worker missing Dir cap in caller',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic, Dir] requires len(c) = 1 := atomicAdd(c, 0, 1)\n'
     'def main() : u64 uses [Atomic] := let b := parFor(buffer(1), 2, w); 0',
     'operation requires uses [Dir]'),
    ('ByteBuf use after move',
     'def main() : u64 := let b := byteBuf(4); let _ := byteBufDrop(b); byteBufLen(b)',
     'use of moved ByteBuf'),
    ('ByteBuf move while shared bytes live',
     'def main() : u64 := let b := byteBuf(4); let s := byteBufBytes(b); let _ := byteBufDrop(b); byteLen(s)',
     'while shared reads are live'),
    ('ByteBuf aliased mutBuf arguments',
     'def f(a: MutByteBuf, c: MutByteBuf) : u64 := 0\n'
     'def main() : u64 := let b := byteBuf(4); f(mutBuf(b), mutBuf(b))',
     'mutably borrow'),
    ('ByteBuf shared + mutBuf in same call',
     'def f(a: Bytes, c: MutByteBuf) : u64 := byteLen(a)\n'
     'def main() : u64 := let b := byteBuf(4); f(byteBufBytes(b), mutBuf(b))',
     'mutably borrow'),
    ('ByteBuf mutBuf + shared in same call',
     'def f(c: MutByteBuf, a: Bytes) : u64 := byteLen(a)\n'
     'def main() : u64 := let b := byteBuf(4); f(mutBuf(b), byteBufBytes(b))',
     'while mutably borrowed'),
    ('MutByteBuf bound in let',
     'def main() : u64 := let b := byteBuf(4); let m := mutBuf(b); 0',
     'cannot bind MutByteBuf in let'),
    ('MutStat bound in let',
     'def main() : u64 := let s := statNew(); let m := mutStat(s); 0',
     'cannot bind MutStat in let'),
    ('Stat aliased in let',
     'def main() : u64 := let s := statNew(); let s2 := s; statSize(s2)',
     'cannot alias a Stat in let'),
    ('MutByteBuf escaping return',
     'def f() : MutByteBuf := let b := byteBuf(4); mutBuf(b)',
     'cannot escape its scope'),
    ('mutStat on Stat param',
     'def f(st: Stat) : u64 uses [Io] := try Io.fstat(0, mutStat(st)) catch Io.Invalid then 0 catch Io.Failure then 0',
     'MutStat'),
    ('unhandled Io.Missing',
     'def main() : u64 uses [Io] := try Io.open(lit("a"), 0, 0) catch Io.Denied then 0 catch Io.Invalid then 0 catch Io.Failure then 0',
     'Io.Missing'),
    ('ByteBuf OOB byteBufGet',
     'def main() : u64 := let b := byteBuf(4); let _ := byteBufGet(b, 4); byteBufDrop(b)',
     'cannot prove ByteBuf index < length'),
    ('ByteBuf OOB byteBufGet64',
     'def main() : u64 := let b := byteBuf(4); let _ := byteBufGet64(b, 0); byteBufDrop(b)',
     'cannot prove ByteBuf 64-bit word index in bounds'),
    ('ByteBuf bad slice lo > hi',
     'def eat(s: Bytes) : u64 := byteLen(s)\n'
     'def main() : u64 := let b := byteBuf(4); let r := eat(byteBufSlice(b, 2, 1)); byteBufDrop(b)',
     'cannot prove byteBufSlice bounds'),
    ('Cli.arg unproved index',
     'def main() : u64 uses [Cli] := let b := Cli.arg(Cli.argc()); byteBufDrop(b)',
     'cannot prove Cli.arg index < Cli.argc()'),
    ('byteGet64 OOB short',
     'def f(s: Bytes) : u64 := byteGet64(s, 0)',
     'cannot prove byte slice 64-bit offset in bounds'),
    ('byteGet64 OOB off',
     'def f(s: Bytes) : u64 requires byteLen(s) = 15 := byteGet64(s, 8)',
     'cannot prove byte slice 64-bit offset in bounds'),
    ('byteSet64 OOB off',
     'def f(s: MutBytes) : u64 requires byteLen(s) = 8 := byteSet64(s, 1, 9)',
     'cannot prove byte slice 64-bit offset in bounds'),
    ('byteGet32 OOB short',
     'def f(s: Bytes) : u64 := byteGet32(s, 0)',
     'cannot prove byte slice 32-bit offset in bounds'),
    ('byteSet32 OOB off',
     'def f(s: MutBytes) : u64 requires byteLen(s) = 7 := byteSet32(s, 4, 9)',
     'cannot prove byte slice 32-bit offset in bounds'),
    ('byteSet64 in contract',
     'def f(s: MutBytes) : u64 requires byteLen(s) >= 8 && byteSet64(s, 0, 1) = 1 := 0',
     'byteSet cannot be used in contracts or theorems'),
    ('byteGet64 MutBytes in contract',
     'def f(s: MutBytes) : u64 requires byteLen(s) >= 8 && byteGet64(s, 0) = 0 := 0',
     'byteGet on MutBytes cannot be used in contracts or theorems'),
    ('Io.mapFile missing catch',
     'def main() : u64 uses [Io] := let b := try Io.mapFile(0) catch Io.Invalid then 0 catch Io.Failure then 0; byteBufLen(b)',
     'Io.Denied'),
    ('Io.mapFile missing cap',
     'def main() : u64 := let b := try Io.mapFile(0) catch Io.Denied then 0 catch Io.Invalid then 0 catch Io.Failure then 0; byteBufLen(b)',
     'requires uses [Io]'),
    ('Io.getcwd missing cap',
     'def main() : u64 := let b := byteBuf(0); try Io.getcwd(mutBuf(b)) catch Io.Invalid then 0 catch Io.Failure then 0',
     'requires uses [Io]'),
    ('Dir.readbulk missing cap',
     'def main() : u64 := let b := byteBuf(0); try Dir.readbulk(0, mutBuf(b)) catch Io.Invalid then 0 catch Io.Failure then 0',
     'requires uses [Dir]'),
    ('ByteBuf cap not assumed >= len',
     'def f(b: ByteBuf) : u64 := if byteBufLen(b) <= byteBufCap(b) then 0 else 1 / 0',
     'cannot prove divisor is nonzero'),
    ('bitShl literal 64',
     'def f(x: u64) : u64 := bitShl(x, 64)',
     'cannot prove shift amount < 64'),
    ('bitShr unguarded var',
     'def f(x: u64, s: u64) : u64 := bitShr(x, s)',
     'cannot prove shift amount < 64'),
    ('SWAR mutated bounds guard',
     'def f(b: Bytes, i: u64, n: u64) : u64 requires n <= byteLen(b) := if n < 7 || i > n - 7 then n else byteGet64(b, i)',
     'cannot prove byte slice 64-bit offset in bounds'),
]


def test_negative_cases():
    for name, src, expected in NEGATIVE_CASES:
        res = subprocess.run([str(FIREC), '--check'], input=src + '\n', capture_output=True, text=True)
        assert res.returncode != 0, f'{name}: unexpectedly compiled cleanly'
        assert expected in res.stderr, f'{name}: expected {expected!r}, got {res.stderr.strip()!r}'


def test_axioms(work):
    pure = work / 'pure.fire'
    pure.write_text('def main() : u64 := 42\n')
    r_pure = run_firec(['--axioms', str(pure)])
    assert r_pure.returncode == 0, r_pure.stderr
    assert 'mode: checked\n' in r_pure.stdout
    assert 'proof: verified\n' in r_pure.stdout
    assert 'capabilities: none\n' in r_pure.stdout
    assert 'non_standard_symbols: none\n' in r_pure.stdout

    cli_f = work / 'os_cli.fire'
    cli_f.write_text(CLI_PROGRAM + '\n' + 'def fl(x: u64) : u64 := Float.toI64(Float.pow(Float.fromU64(x), Float.fromU64(2)))\n')
    r_os = run_firec(['axioms', str(cli_f)])
    assert r_os.returncode == 0, r_os.stderr
    assert 'mode: checked\n' in r_os.stdout
    assert 'proof: verified\n' in r_os.stdout
    cap_lines = [l for l in r_os.stdout.splitlines() if l.startswith('capabilities: ')]
    assert len(cap_lines) == 1 and set(cap_lines[0].split(': ', 1)[1].split(', ')) == {'Cli', 'Io'}, cap_lines
    assert 'fire_os_init_args [standard: runtime/os.c]' in r_os.stdout
    assert 'fire_f64_pow [standard: runtime/float.c]' in r_os.stdout
    assert 'fire_f64_from_u64' not in r_os.stdout
    assert 'fire_f64_to_i64' not in r_os.stdout
    assert 'non_standard_symbols: none\n' in r_os.stdout

    lib_f = work / 'lib_add.fire'
    lib_f.write_text('def main(x: u64) : u64 requires x < 100 := x + 1\n')
    r_lib = run_firec(['--axioms', '--lib', 'my_add', str(lib_f)])
    assert r_lib.returncode == 0, r_lib.stderr
    assert 'mode: --lib my_add\n' in r_lib.stdout
    assert 'proof: verified\n' in r_lib.stdout
    assert 'non_standard_symbols: none\n' in r_lib.stdout

    sys_f = work / 'foreign.fire'
    sys_f.write_text('partial def main() : u64 := sys_getpid()\n')
    r_sys = run_firec(['--axioms', '--system', str(sys_f)])
    assert r_sys.returncode == 0, r_sys.stderr
    assert 'mode: system (unproved)\n' in r_sys.stdout
    assert 'proof: skipped (--system)\n' in r_sys.stdout
    assert 'capabilities: unproved (--system)\n' in r_sys.stdout
    assert 'getpid [NON-STANDARD]' in r_sys.stdout
    assert 'non_standard_symbols (1): getpid' in r_sys.stdout


def test_linux_cross_builds(work):
    if not shutil.which('zig'):
        return False
    for tgt in ('linux-x64', 'linux-arm64'):
        build_exe(work, f'cross_io_{tgt}', IO_DIR_PROGRAM, target=tgt)
        build_exe(work, f'cross_bf_{tgt}', BYTEBUF_FLOAT_PROGRAM, target=tgt)
        build_exe(work, f'cross_w3a_{tgt}', WAVE3A_PROGRAM, target=tgt)
        build_exe(work, f'cross_w3b_{tgt}', WAVE3B_PROGRAM, target=tgt)
        build_exe(work, f'cross_w3c_{tgt}', WAVE3C_PROGRAM, target=tgt)
        build_exe(work, f'cross_w3d_{tgt}', WAVE3D_PROGRAM, target=tgt)
    return True


WAVE3A_PROGRAM = r'''def writeOut(s: Bytes) : u64 uses [Io] :=
  let wr := try Io.write(Io.stdout, s)
            catch Io.Denied then 0
            catch Io.Invalid then 0
            catch Io.Failure then 0;
  0

def sliceWordRoundtrip(b: MutBytes) : u64
  requires byteLen(b) >= 16
:=
  let s64 := byteSet64(b, 0, 72623859790382856);
  let s32 := byteSet32(b, 12, 305419896);
  let g64 := byteGet64(b, 0);
  let g32 := byteGet32(b, 12);
  let u64v := byteGet64(b, 3);
  if g64 = 72623859790382856 && g32 = 305419896 && u64v = 4328719365 then 1 else 0

partial def sliceWordLoop(b: Bytes, i: u64, stop: u64, acc: u64) : u64
  requires stop <= byteLen(b)
:=
  if stop < 8 || i > stop - 8 then acc
  else
    let g64 := byteGet64(b, i) % 256;
    let g32 := byteGet32(b, i) % 256;
    let nacc := if acc <= 1000000 then acc + g64 + g32 else acc;
    sliceWordLoop(b, i + 8, stop, nacc)

partial def sliceMutLoop(b: MutBytes, i: u64, stop: u64, v: u64) : u64
  requires stop <= byteLen(b)
:=
  if stop < 8 || i > stop - 8 then v
  else
    let w0 := byteSet64(b, i, v);
    let w1 := byteSet32(b, i, v);
    let r0 := byteGet64(b, i) % 256;
    let r1 := byteGet32(b, i) % 256;
    sliceMutLoop(b, i + 8, stop, r0 + r1)

partial def floatLoop(n: u64, acc: u64, cur: u64) : u64 :=
  if n = 0 then acc else
  let next := Float.add(acc, Float.sqrt(Float.mul(cur, cur)));
  let fl := Float.floor(Float.div(next, Float.fromU64(2)));
  let neg := Float.neg(Float.sub(cur, Float.fromI64(1)));
  let cmp := Float.cmp(neg, cur);
  floatLoop(n - 1, if cmp = 0 then next else fl, Float.add(cur, Float.fromU64(1)))

partial def checkFloats() : bool :=
  let z := Float.fromU64(0);
  let nz := Float.neg(z);
  let nan := Float.div(z, z);
  let inf := Float.div(Float.fromU64(1), z);
  let ninf := Float.neg(inf);
  let m35 := Float.div(Float.fromI64(18446744073709551609), Float.fromU64(2));
  let fl := Float.floor(m35);
  let neg3 := Float.toI64(m35);
  let satHi := Float.toI64(inf);
  let satLo := Float.toI64(ninf);
  let satNan := Float.toI64(nan);
  let maxU := Float.fromU64(18446744073709551615);
  let big := Float.toI64(maxU);
  let lp := Float.toI64(floatLoop(5, z, Float.fromU64(1)));
  let fastParse := Float.parse(lit("  -12.5"));
  let expParse := Float.parse(lit("1.25e2"));
  let p0 := Float.parse(lit("-0.0"));
  Float.cmp(z, nz) = 1 &&
  Float.cmp(p0, z) = 1 && p0 = 9223372036854775808 &&
  Float.cmp(nan, nan) = 3 && Float.cmp(nan, z) = 3 && Float.cmp(z, nan) = 3 &&
  Float.cmp(ninf, z) = 0 && Float.cmp(z, inf) = 0 && Float.cmp(inf, ninf) = 2 &&
  Float.toI64(fl) = 18446744073709551612 &&
  neg3 = 18446744073709551613 &&
  satHi = 9223372036854775807 &&
  satLo = 9223372036854775808 &&
  satNan = 0 &&
  big = 9223372036854775807 &&
  lp = 15 &&
  Float.cmp(Float.add(fastParse, expParse), Float.parse(lit("112.5"))) = 1 &&
  Float.cmp(Float.sqrt(Float.fromU64(16)), Float.fromU64(4)) = 1

def checkInlineBuf() : bool :=
  let b := byteBuf(24);
  let b1 := byteBufSet64(b, 0, 1234567890123456789);
  let b2 := byteBufSet(b1, 16, 300);
  let ok1 := byteBufGet64(b2, 0) = 1234567890123456789 && byteBufGet(b2, 16) = 44 && byteBufLen(b2) = 24;
  let b3 := byteBufTrunc(b2, 17);
  let b4 := byteBufPush(b3, 65);
  let l4 := byteBufLen(b4);
  let b5 := byteBufPush(b4, 66);
  let ok2 := ok1 && l4 = 18 && byteBufLen(b5) = 19 && byteBufGet(b5, 17) = 65 && byteBufGet(b5, 18) = 66;
  let d := byteBufDrop(b5);
  ok2

def openRo(p: Bytes) : u64 uses [Io] :=
  try Io.open(p, Io.O_RDONLY, 0)
  catch Io.Missing then 999999 catch Io.Denied then 999999
  catch Io.Invalid then 999999 catch Io.Failure then 999999

partial def mapFileFallback(fd: u64) : ByteBuf uses [Io] :=
  try Io.mapFile(fd)
  catch Io.Denied then byteBuf(0)
  catch Io.Invalid then byteBuf(0)
  catch Io.Failure then byteBuf(0)

def getcwdTry(dst: MutByteBuf) : u64 uses [Io] :=
  try Io.getcwd(dst) catch Io.Invalid then 1 catch Io.Failure then 1

def readbulkTry(d: u64, dst: MutByteBuf) : u64 uses [Dir] :=
  try Dir.readbulk(d, dst) catch Io.Invalid then 0 catch Io.Failure then 0

partial def bulkScan(d: u64, buf: ByteBuf, i: u64, cnt: u64, acc: u64) : u64 uses [Dir] :=
  if i = cnt then
    let next := readbulkTry(d, mutBuf(buf));
    if next = 0 then (let dr := byteBufDrop(buf); acc)
    else bulkScan(d, buf, 0, next, acc)
  else
    let dr := byteBufDrop(buf);
    if acc < 1000000 && cnt < 1000000 then acc + cnt else acc

def closeTry(fd: u64) : u64 uses [Io] :=
  try Io.close(fd) catch Io.Invalid then 1 catch Io.Failure then 1

def opendirTry(p: Bytes) : u64 uses [Dir] :=
  try Dir.opendir(p) catch Io.Missing then 0 catch Io.Denied then 0
  catch Io.Invalid then 0 catch Io.Failure then 0

def closedirTry(d: u64) : u64 uses [Dir] :=
  try Dir.closedir(d) catch Io.Invalid then 1 catch Io.Failure then 1

partial def main() : u64 uses [Cli, Io, Dir] :=
  if !checkFloats() then 10 else
  if !checkInlineBuf() then 11 else
  let wb := byteBuf(24);
  let wlen := byteBufLen(wb);
  let okW := sliceWordRoundtrip(byteBufMutBytes(wb));
  let wl := sliceWordLoop(byteBufBytes(wb), 0, wlen, 0);
  let wm := sliceMutLoop(byteBufMutBytes(wb), 0, wlen, 7);
  let dw := byteBufDrop(wb);
  if okW != 1 || wl = 0 || wm = 0 then 12 else

  let cwd := byteBuf(0);
  let gerr := getcwdTry(mutBuf(cwd));
  let okCwd := gerr = 0 && byteBufLen(cwd) > 0 && byteBufGet(cwd, 0) = 47;
  let dc := byteBufDrop(cwd);
  if !okCwd then 13 else

  let fd := openRo(lit("mapped.txt"));
  if fd >= 999990 then 14 else
  let mb := mapFileFallback(fd);
  let cl := closeTry(fd);
  if byteBufLen(mb) != 11 || byteBufCap(mb) != 0 then (let dm := byteBufDrop(mb); 15) else
  let mb1 := byteBufTrunc(mb, 5);
  let mb2 := byteBufPush(mb1, 33);
  if byteBufLen(mb2) != 6 || byteBufCap(mb2) = 0 || byteBufGet(mb2, 5) != 33 then
    (let dm := byteBufDrop(mb2); 16) else
  let o0 := writeOut(byteBufBytes(mb2));
  let dm := byteBufDrop(mb2);

  let dh := opendirTry(lit("."));
  if dh = 0 then 17 else
  let bb := byteBuf(0);
  let cnt := readbulkTry(dh, mutBuf(bb));
  let okBulk := cnt >= 1 && byteBufLen(bb) >= 64;
  let dbb := byteBufDrop(bb);
  let cdh := closedirTry(dh);
  if !okBulk || cdh != 0 then 18 else 0
'''


def test_wave3a(work):
    wdir = work / 'w3a_sandbox'
    wdir.mkdir()
    (wdir / 'mapped.txt').write_bytes(b'hello-world')

    def check_w3a(exe, prefix):
        res = subprocess.run([*prefix, str(exe)], cwd=str(wdir), capture_output=True, text=True)
        assert res.returncode == 0, f'{prefix} wave3a failed ({res.returncode}):\n{res.stdout}\n{res.stderr}'
        assert res.stdout == 'hello!', repr(res.stdout)

    run_target_variants(work, 'wave3a', WAVE3A_PROGRAM, check_w3a)

    # Confirm byteGet64/byteSet64/byteGet32/byteSet32 + Float.* + ByteBuf appear in --axioms cleanly
    wf = work / 'wave3a_ax.fire'
    wf.write_text(WAVE3A_PROGRAM)
    ax = run_firec(['--axioms', str(wf)])
    assert ax.returncode == 0, ax.stderr
    assert 'fire_os_getcwd [standard: runtime/os.c]' in ax.stdout, ax.stdout
    assert 'fire_os_map_file [standard: runtime/os.c]' in ax.stdout, ax.stdout
    assert 'fire_os_dir_readbulk [standard: runtime/os.c]' in ax.stdout, ax.stdout
    assert 'non_standard_symbols: none\n' in ax.stdout, ax.stdout
    # Pure inline ByteBuf + Float.* should emit no fire_f64_* / inline fire_os_buf_* calls
    pure_inl = work / 'pure_inl.fire'
    pure_inl.write_text(
        'partial def fl(n: u64, acc: u64, x: u64) : u64 := if n = 0 then acc else '
        'fl(n - 1, Float.add(acc, Float.floor(Float.sqrt(Float.mul(Float.sub(Float.div(x, Float.fromU64(2)), Float.neg(Float.fromI64(1))), Float.fromU64(1))))), x)\n'
        'partial def main() : u64 := let b := byteBuf(8); let b1 := byteBufSet64(b, 0, 42); '
        'let b2 := byteBufSet(b1, 0, 9); let x := byteBufGet64(b2, 0); let y := byteBufGet(b2, 0); '
        'let l := byteBufLen(b2); let c := byteBufCap(b2); let d := byteBufDrop(b2); '
        'Float.toI64(fl(3, Float.fromU64(0), Float.fromU64((x % 256) + (y % 256) + (l % 256) + (c % 256) + Float.cmp(Float.fromU64(1), Float.fromU64(2)))))\n'
    )
    ax_p = run_firec(['--axioms', str(pure_inl)])
    assert ax_p.returncode == 0, ax_p.stderr
    for sym in ('fire_os_buf_len', 'fire_os_buf_cap', 'fire_os_buf_get', 'fire_os_buf_set',
                'fire_os_buf_get64', 'fire_os_buf_set64', 'fire_os_buf_trunc', 'fire_f64_'):
        assert sym not in ax_p.stdout, f'unexpected C call {sym} in:\n{ax_p.stdout}'


WAVE3B_PROGRAM = r'''partial def stateMachine(buf: MutBytes, i: u64, n: u64, acc: u64, f: u64, mode: bool) : u64
  requires n <= byteLen(buf) && byteLen(buf) >= 128
:=
  let tag := (acc % 10000) * 3 + 7;
  let d0 := byteSet64(buf, 0, tag);
  let d1 := byteSet64(buf, 8, tag + 1);
  let d2 := byteSet64(buf, 16, tag + 2);
  let d3 := byteSet64(buf, 24, tag + 3);
  let d4 := byteSet64(buf, 32, tag + 4);
  let d5 := byteSet64(buf, 40, tag + 5);
  let d6 := byteSet64(buf, 48, tag + 6);
  let d7 := byteSet64(buf, 56, tag + 7);
  let d8 := byteSet64(buf, 64, tag + 8);
  let d9 := byteSet64(buf, 72, tag + 9);
  let d10 := byteSet64(buf, 80, tag + 10);
  let d11 := byteSet64(buf, 88, tag + 11);
  let d12 := byteSet64(buf, 96, tag + 12);
  if n < 8 || i > n - 8 || acc >= 1000000 then
    let endW := byteSet64(buf, 104, tag);
    Float.toI64(f) % 100000 + tag
  else
    let w := byteGet64(buf, i) % 16;
    if mode then
      let nf := Float.add(f, Float.fromU64(w));
      if Float.cmp(nf, Float.fromU64(20)) = 0 then
        stateMachine(buf, i + 8, n, acc + w + (tag % 32), nf, false)
      else
        let u := byteSet64(buf, 112, tag);
        stateMachine(buf, i + 8, n, acc + w * 2, nf, true)
    else
      if !mode && w = 0 then
        stateMachine(buf, i + 8, n, acc + 1, f, true)
      else
        let keep := (tag % 10000) + w;
        let nf2 := Float.add(Float.fromU64(w), f);
        let s0 := byteSet64(buf, 0, 100);
        let s1 := byteSet64(buf, 8, 101);
        let s2 := byteSet64(buf, 16, 102);
        let s3 := byteSet64(buf, 24, 103);
        let s4 := byteSet64(buf, 32, 104);
        let s5 := byteSet64(buf, 40, 105);
        let s6 := byteSet64(buf, 48, 106);
        let s7 := byteSet64(buf, 56, 107);
        let s8 := byteSet64(buf, 64, 108);
        let s9 := byteSet64(buf, 72, 109);
        let s10 := byteSet64(buf, 80, 110);
        let s11 := byteSet64(buf, 88, 111);
        let s12 := byteSet64(buf, 96, 112);
        let deadUnused := byteSet64(buf, 120, keep);
        stateMachine(buf, i + 8, n, keep, nf2, (keep % 2) = 0)

partial def swapState(a: u64, b: u64, steps: u64, f: u64, mode: bool) : u64 :=
  if steps = 0 then (a % 100000) + (b % 100000) * 10 + (Float.toI64(f) % 1000) else
  if mode then
    let nf := Float.add(f, Float.fromU64(a % 7));
    swapState(b, (a % 1000) + 3, steps - 1, nf, Float.cmp(nf, Float.fromU64(12)) = 0)
  else
    swapState((b % 1000) + 1, a % 1000, steps - 1, Float.add(Float.fromU64(b % 5), f), true)

def deadAfterLive(buf: MutBytes, x: u64) : u64
  requires byteLen(buf) >= 128
:=
  let keep := (x % 1000) * 13 + 5;
  let k0 := byteSet64(buf, 0, 1);
  let k1 := byteSet64(buf, 8, 2);
  let k2 := byteSet64(buf, 16, 3);
  let k3 := byteSet64(buf, 24, 4);
  let k4 := byteSet64(buf, 32, 5);
  let k5 := byteSet64(buf, 40, 6);
  let k6 := byteSet64(buf, 48, 7);
  let k7 := byteSet64(buf, 56, 8);
  let k8 := byteSet64(buf, 64, 9);
  let k9 := byteSet64(buf, 72, 10);
  let k10 := byteSet64(buf, 80, 11);
  let k11 := byteSet64(buf, 88, 12);
  let k12 := byteSet64(buf, 96, 13);
  if x = 0 then 0 else keep

def initWords(buf: MutBytes) : u64
  requires byteLen(buf) >= 128
:=
  let w0 := byteSet64(buf, 0, 5);
  let w1 := byteSet64(buf, 8, 0);
  let w2 := byteSet64(buf, 16, 3);
  let w3 := byteSet64(buf, 24, 9);
  let w4 := byteSet64(buf, 32, 2);
  let w5 := byteSet64(buf, 40, 7);
  let w6 := byteSet64(buf, 48, 0);
  let w7 := byteSet64(buf, 56, 4);
  let w8 := byteSet64(buf, 64, 6);
  let w9 := byteSet64(buf, 72, 11);
  let w10 := byteSet64(buf, 80, 1);
  byteSet64(buf, 88, 8)

partial def main() : u64 :=
  let b := byteBuf(128);
  let iw := initWords(byteBufMutBytes(b));
  let r1 := stateMachine(byteBufMutBytes(b), 0, 96, 1, Float.fromU64(0), true);
  if byteBufLen(b) < 128 then (let dr0 := byteBufDrop(b); 2) else
  let m104 := byteBufGet64(b, 13);
  let m112 := byteBufGet64(b, 14);
  let m120 := byteBufGet64(b, 15);
  let r2 := swapState(4, 9, 10, Float.fromU64(0), true);
  let r3 := deadAfterLive(byteBufMutBytes(b), 7);
  let dr := byteBufDrop(b);
  if r1 = 762 && m104 = 673 && m112 = 649 && m120 = 77 && r2 = 196 && r3 = 96 then 0 else 1
'''


def test_wave3b(work):
    # Independently compute expected Wave 3b state-machine outputs and verify all 5 arms execute.
    def sim_sm(words, acc, f, mode):
        buf = list(words) + [0] * (16 - len(words))
        i = 0
        n = len(words) * 8
        arms = set()
        while True:
            tag = (acc % 10000) * 3 + 7
            for k in range(13):
                buf[k] = tag + k
            if n < 8 or i > n - 8 or acc >= 1000000:
                buf[13] = tag
                arms.add('exit')
                return (int(f) % 100000 + tag, buf[13], buf[14], buf[15]), arms
            w = buf[i // 8] % 16
            if mode:
                nf = float(f) + float(w)
                if nf < 20.0:
                    arms.add('t1')
                    acc, f, mode = acc + w + (tag % 32), nf, False
                else:
                    arms.add('t2')
                    buf[14] = tag
                    acc, f, mode = acc + w * 2, nf, True
            else:
                if w == 0:
                    arms.add('f1')
                    acc, mode = acc + 1, True
                else:
                    arms.add('f2')
                    keep = (tag % 10000) + w
                    nf2 = float(w) + float(f)
                    for k in range(13):
                        buf[k] = 100 + k
                    buf[15] = keep
                    acc, f, mode = keep, nf2, (keep % 2) == 0
            i += 8

    def sim_swap(a, b, steps, f, mode):
        while steps > 0:
            if mode:
                nf = float(f) + float(a % 7)
                a, b, f, mode = b, (a % 1000) + 3, nf, nf < 12.0
            else:
                a, b, f, mode = (b % 1000) + 1, a % 1000, float(b % 5) + float(f), True
            steps -= 1
        return (a % 100000) + (b % 100000) * 10 + (int(f) % 1000)

    exp, arms = sim_sm([5, 0, 3, 9, 2, 7, 0, 4, 6, 11, 1, 8], 1, 0.0, True)
    assert arms == {'exit', 't1', 't2', 'f1', 'f2'}, arms
    exp2 = sim_swap(4, 9, 10, 0.0, True)
    exp3 = (7 % 1000) * 13 + 5
    assert (exp, exp2, exp3) == ((762, 673, 649, 77), 196, 96), (exp, exp2, exp3)
    src = WAVE3B_PROGRAM

    def check_w3b(exe, prefix):
        res = subprocess.run([*prefix, str(exe)], capture_output=True, text=True)
        assert res.returncode == 0, f'{prefix} wave3b failed ({res.returncode}):\n{res.stdout}\n{res.stderr}'

    run_target_variants(work, 'wave3b', src, check_w3b)

    # Disassembly check: stateMachine, swapState, and deadAfterLive must be frame-free (zero sub sp)
    # and stateMachine/swapState must loop with a backward branch.
    if platform.system() == 'Darwin' and platform.machine() == 'arm64':
        obj = work / 'w3b_dis.o'
        res = subprocess.run(
            [str(FIREC), '--macos-arm64'],
            input=src.encode(),
            capture_output=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr.decode(errors='replace')
        obj.write_bytes(res.stdout)
        asm = subprocess.check_output(['/usr/bin/otool', '-tv', str(obj)], text=True)
        # Split into functions: main() starts with enterFrame (stp x29, x30), preceded by
        # stateMachine, swapState, and deadAfterLive.
        marker = asm.find('\tstp\tx29, x30,')
        assert marker != -1, f'expected main prologue in:\n{asm}'
        helpers_asm = asm[:marker]
        assert 'sub\tsp' not in helpers_asm, f'expected zero sub sp in frame-free state-machine helpers:\n{helpers_asm}'
        # Confirm both multi-branch loops contain backward branches (target address < current address).
        back_branches = 0
        for line in helpers_asm.splitlines():
            m = re.match(r'^([0-9a-f]+)\tb\t0x([0-9a-f]+)$', line)
            if m and int(m.group(2), 16) < int(m.group(1), 16):
                back_branches += 1
        assert back_branches >= 5, f'expected >= 5 backward branches in stateMachine/swapState:\n{helpers_asm}'


WAVE3C_PROGRAM = r'''theorem ctzNonzeroLt64(x: u64) : x != 0 -> ctz(x) < 64 := by decide
theorem ctzLe64(x: u64) : ctz(x) <= 64 := by decide
theorem swarZeroNoOverflow(x: u64) :
  bitAnd(x, 9187201950435737471) + 9187201950435737471 >= 9187201950435737471
:= by decide

def vShl(x: u64, s: u64) : u64
  requires s < 64
:= bitShl(x, s)

def vShr(x: u64, s: u64) : u64
  requires s < 64
:= bitShr(x, s)

def mul8(x: u64) : u64 := bitMul(x, 8)
def mul7(x: u64) : u64 := bitMul(x, 7)
def addRegs(x: u64, y: u64) : u64 := bitAdd(x, y)
def mulRegs(x: u64, y: u64) : u64 := bitMul(x, y)

partial def swarFindDelim(buf: Bytes, i: u64, n: u64, sp0: u64, sp1: u64) : u64
  requires n <= byteLen(buf)
:=
  let m7f := 9187201950435737471;
  let hi := 9259542123273814144;
  if n < 8 || i > n - 8 then n else
  let w := byteGet64(buf, i);
  let x0 := bitXor(w, sp0);
  let z0 := bitAnd(bitOr(bitAnd(x0, m7f) + m7f, x0), hi);
  let x1 := bitXor(w, sp1);
  let z1 := bitAnd(bitOr(bitAnd(x1, m7f) + m7f, x1), hi);
  let hit := bitXor(bitAnd(z0, z1), hi);
  if hit != 0 then i + bitShr(ctz(hit), 3)
  else swarFindDelim(buf, i + 8, n, sp0, sp1)

partial def nestEsc(i: u64, n: u64, lim: u64, acc: u64) : u64 :=
  if i >= n then acc
  else if acc >= lim then acc
  else nestEsc(bitAdd(i, 1), n, lim, bitAdd(acc, i))

partial def orEsc(i: u64, n: u64, lim: u64, acc: u64) : u64 :=
  if i >= n || acc >= lim then acc
  else orEsc(bitAdd(i, 1), n, lim, bitAdd(acc, i))

partial def shlWalk(x: u64, s: u64, n: u64, i: u64) : u64 :=
  if i >= n || s >= 64 then x
  else shlWalk(bitShl(x, s), s, n, bitAdd(i, 1))

partial def spin(z: u64, it: u64, max: u64) : u64 :=
  if it >= max then it
  else
    let z2 := Float.mul(z, z);
    if Float.cmp(z2, 4616189618054758400) = 2 then it
    else spin(Float.add(z2, z), bitAdd(it, 1), max)

partial def mulWalk(acc: u64, x: u64, n: u64, i: u64) : u64 :=
  if i >= n then acc
  else mulWalk(bitAdd(acc, bitMul(i, x)), x, n, bitAdd(i, 1))

partial def addWords(b: ByteBuf, i: u64, n: u64) : ByteBuf :=
  if i >= n then b
  else if i > 2199023255551 || bitAdd(bitMul(i, 8), 8) > byteBufLen(b) then b
  else
    let old := byteBufGet64(b, i);
    addWords(byteBufSet64(b, i, bitAdd(old, 1)), bitAdd(i, 1), n)

def oobWord(i: u64, len: u64) : bool :=
  i > 2199023255551 || bitAdd(bitMul(i, 8), 8) > len

partial def scanLike(a: ByteBuf, i: u64, pivot: u64, n: u64) : ByteBuf :=
  if oobWord(3, byteBufLen(a)) then a
  else if i >= n then byteBufSet64(a, 3, i)
  else if oobWord(i, byteBufLen(a)) then byteBufSet64(a, 3, i)
  else
    let v := byteBufGet64(a, i);
    if v >= pivot then byteBufSet64(a, 3, i)
    else scanLike(a, bitAdd(i, 1), pivot, n)

partial def axpy2(m: ByteBuf, s: u64, j: u64, n: u64) : ByteBuf :=
  if j >= n then m
  else
    let cj := j;
    let bj := bitAdd(n, j);
    if cj > 2199023255551 || bj > 2199023255551 || bitAdd(bitMul(cj, 8), 8) > byteBufLen(m) || bitAdd(bitMul(bj, 8), 8) > byteBufLen(m) then m
    else
      let old := byteBufGet64(m, cj);
      let bv := byteBufGet64(m, bj);
      axpy2(byteBufSet64(m, cj, Float.add(old, Float.mul(s, bv))), s, bitAdd(j, 1), n)

partial def strideMark(b: ByteBuf, j: u64, p: u64, maxk: u64) : ByteBuf :=
  if j > maxk then b
  else
    let i := bitAdd(16, bitShr(j, 3));
    if i >= byteBufLen(b) then b
    else
      let old := byteBufGet(b, i);
      let bit := bitShl(1, bitAnd(j, 7));
      strideMark(byteBufSet(b, i, bitOr(old, bit)), bitAdd(j, p), p, maxk)

def checkBits() : bool :=
  bitAnd(240, 60) = 48 &&
  bitOr(240, 60) = 252 &&
  bitXor(240, 60) = 204 &&
  bitAdd(1, 1) = 2 &&
  bitAdd(18446744073709551615, 1) = 0 &&
  bitMul(2, 3) = 6 &&
  bitMul(18446744073709551615, 2) = 18446744073709551614 &&
  bitShl(1, 0) = 1 &&
  bitShl(1, 63) = 9223372036854775808 &&
  bitShr(9223372036854775808, 0) = 9223372036854775808 &&
  bitShr(9223372036854775808, 63) = 1 &&
  vShl(3, 5) = 96 &&
  vShl(1, 63) = 9223372036854775808 &&
  vShr(96, 5) = 3 &&
  vShr(9223372036854775808, 63) = 1 &&
  mul8(2000258) = 16002064 &&
  mul7(5) = 35 &&
  mul7(9) = 63 &&
  bitMul(9, 3) = 27 &&
  addRegs(3, 5) = 8 &&
  mulRegs(2, 3) = 6 &&
  mulRegs(2000258, 7) = 14001806 &&
  ctz(0) = 64 &&
  ctz(1) = 0 &&
  ctz(128) = 7 &&
  ctz(9223372036854775808) = 63

partial def main() : u64 :=
  if !checkBits() then 10 else
  let lo := 72340172838076673;
  let s := lit("0123456789abcdef,xyz;end01234567");
  let spC := 44 * lo;
  let spS := 59 * lo;
  let p0 := swarFindDelim(s, 0, byteLen(s), spC, spS);
  let p1 := swarFindDelim(s, 24, byteLen(s), spC, spS);
  let p2 := swarFindDelim(s, 0, byteLen(s), spS, spC);
  let p3 := swarFindDelim(s, 17, byteLen(s), spS, spC);
  let p4 := swarFindDelim(s, 0, 10, spC, spS);
  if p0 != 16 || p1 != 32 || p2 != 16 || p3 != 20 || p4 != 10 then 20 else
  if nestEsc(0, 10, 100, 0) != 45 then 30 else
  if nestEsc(0, 10, 10, 0) != 10 then 31 else
  if orEsc(0, 10, 100, 0) != 45 then 32 else
  if orEsc(0, 10, 10, 0) != 10 then 33 else
  if shlWalk(1, 1, 5, 0) != 32 then 34 else
  if spin(0, 0, 5) != 5 then 35 else
  if mulWalk(0, 3, 5, 0) != 30 then 39 else
  if mulWalk(0, 7, 4, 0) != 42 then 40 else
  let raw := byteBuf(24);
  if byteBufLen(raw) < 24 then (let d0 := byteBufDrop(raw); 36) else
  let b1 := byteBufSet64(byteBufSet64(raw, 0, 10), 1, 20);
  let b2 := addWords(b1, 0, 2);
  if byteBufLen(b2) < 16 then (let d1 := byteBufDrop(b2); 37) else
  let w0 := byteBufGet64(b2, 0);
  let w1 := byteBufGet64(b2, 1);
  let d := byteBufDrop(b2);
  if w0 != 11 || w1 != 21 then 38 else
  let raw3 := byteBuf(32);
  if byteBufLen(raw3) < 32 then (let d3 := byteBufDrop(raw3); 41) else
  let s0 := byteBufSet64(byteBufSet64(byteBufSet64(raw3, 0, 1), 1, 5), 2, 3);
  let sHit := scanLike(s0, 0, 4, 3);
  if byteBufLen(sHit) < 32 then (let d3 := byteBufDrop(sHit); 41) else
  let hit := byteBufGet64(sHit, 3);
  let sMiss := scanLike(sHit, 0, 9, 3);
  if byteBufLen(sMiss) < 32 then (let d3b := byteBufDrop(sMiss); 41) else
  let miss := byteBufGet64(sMiss, 3);
  let d3 := byteBufDrop(sMiss);
  if hit != 1 || miss != 3 then 42 else
  let raw4 := byteBuf(32);
  if byteBufLen(raw4) < 32 then (let d4 := byteBufDrop(raw4); 43) else
  let a0 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(raw4, 0, Float.fromU64(1)), 1, Float.fromU64(2)), 2, Float.fromU64(3)), 3, Float.fromU64(4));
  let a1 := axpy2(a0, Float.fromU64(2), 0, 2);
  if byteBufLen(a1) < 16 then (let d4 := byteBufDrop(a1); 43) else
  let r0 := byteBufGet64(a1, 0);
  let r1 := byteBufGet64(a1, 1);
  let d4 := byteBufDrop(a1);
  if r0 != Float.fromU64(7) || r1 != Float.fromU64(10) then 44 else
  let raw5 := byteBuf(24);
  if byteBufLen(raw5) < 24 then (let d5 := byteBufDrop(raw5); 45) else
  let sm0 := byteBufSet(byteBufSet(raw5, 16, 0), 17, 0);
  let sm := strideMark(sm0, 0, 3, 10);
  if byteBufLen(sm) < 18 then (let d5b := byteBufDrop(sm); 45) else
  let b16 := byteBufGet(sm, 16);
  let b17 := byteBufGet(sm, 17);
  let d5 := byteBufDrop(sm);
  if b16 != 73 || b17 != 2 then 46 else
  let raw6 := byteBuf(64);
  if byteBufLen(raw6) < 64 then (let d6 := byteBufDrop(raw6); 47) else
  let c0 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(raw6, 0, Float.fromU64(1)), 1, Float.fromU64(2)), 2, Float.fromU64(3)), 3, Float.fromU64(4));
  let c1 := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(c0, 4, Float.fromU64(10)), 5, Float.fromU64(20)), 6, Float.fromU64(30)), 7, Float.fromU64(40));
  let c2 := axpy2(c1, Float.fromU64(2), 0, 4);
  if byteBufLen(c2) < 32 then (let d6b := byteBufDrop(c2); 47) else
  let t0 := byteBufGet64(c2, 0);
  let t1 := byteBufGet64(c2, 1);
  let t2 := byteBufGet64(c2, 2);
  let t3 := byteBufGet64(c2, 3);
  let d6 := byteBufDrop(c2);
  if t0 = Float.fromU64(21) && t1 = Float.fromU64(42) && t2 = Float.fromU64(63) && t3 = Float.fromU64(84) then 0 else 48
'''


def test_wave3c(work):
    def check_w3c(exe, prefix):
        res = subprocess.run([*prefix, str(exe)], capture_output=True, text=True)
        assert res.returncode == 0, f'{prefix} wave3c failed ({res.returncode}):\n{res.stdout}\n{res.stderr}'

    run_target_variants(work, 'wave3c', WAVE3C_PROGRAM, check_w3c)

    if platform.system() == 'Darwin' and platform.machine() == 'arm64':
        obj = work / 'w3c_dis.o'
        res = subprocess.run(
            [str(FIREC), '--macos-arm64'],
            input=WAVE3C_PROGRAM.encode(),
            capture_output=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr.decode(errors='replace')
        obj.write_bytes(res.stdout)
        asm = subprocess.check_output(['/usr/bin/otool', '-tv', str(obj)], text=True)
        # Slice swarFindDelim from the ret preceding its backward branch up to main's prologue.
        marker = asm.find('\tstp\tx29, x30,')
        assert marker != -1, f'expected prologue in:\n{asm}'
        pre = asm[:marker]
        back = None
        for line in pre.splitlines():
            m = re.match(r'^([0-9a-f]+)\tb\t0x([0-9a-f]+)$', line)
            if m and int(m.group(2), 16) < int(m.group(1), 16):
                back = (int(m.group(1), 16), int(m.group(2), 16))
                break
        assert back is not None, f'expected backward branch in swarFindDelim:\n{pre}'
        loop_target = back[1]
        lines = pre.splitlines()
        target_idx = next(i for i, l in enumerate(lines) if l.startswith(f'{loop_target:016x}\t'))
        start_idx = 0
        for i in range(target_idx - 1, -1, -1):
            if lines[i].endswith('\tret'):
                start_idx = i + 1
                break
        swar_lines = lines[start_idx:]
        swar_asm = '\n'.join(swar_lines)
        assert 'sub\tsp' not in swar_asm, f'expected zero sub sp in swarFindDelim:\n{swar_asm}'
        hoisted = []
        for line in swar_lines:
            m = re.match(r'^([0-9a-f]+)\t(movz?|movk)\t', line)
            if m and int(m.group(1), 16) < loop_target:
                hoisted.append(line)
        assert len(hoisted) >= 2, f'expected hoisted mov/movk before loop target 0x{loop_target:x}:\n{swar_asm}'

    if platform.system() == 'Linux' and platform.machine() in ('x86_64', 'amd64'):
        exe = work / 'wave3c-host'
        asm = subprocess.check_output(['objdump', '-d', str(exe)], text=True)
        assert 'mulpd' in asm, 'expected packed f64 mulpd in stride-1 axpy2'
        assert 'movupd' in asm, 'expected movupd for f64x2 axpy2'
        assert 'bts' in asm, 'expected BTS for bitShl(1, x) in strideMark'


WAVE3D_PROGRAM = r'''partial def hoistFoldLoop(b: Bytes, st: MutBytes, i: u64, n: u64, slot: u64, acc: u64, tag: u64, flag: bool) : u64
  requires n <= byteLen(b) && byteLen(st) >= 64 && slot <= 32
:=
  let k0 := 9187201950435737471;
  if n < 16 || i > n - 16 || acc >= 1000000000 then acc
  else
    let w1 := byteGet64(b, i + 8);
    let m0 := bitAnd((byteGet64(b, i) % 65536) + (w1 % 65536) + byteGet32(b, i + 4) + byteGet(b, i + 3) + (tag % 65536), 1023);
    let s0 := byteSet64(st, slot + 24, bitAnd(w1, k0) % 65536 + m0);
    let s1 := byteSet32(st, slot + 12, m0 + 231);
    let s2 := byteSet(st, slot + 5, m0);
    if flag then
      hoistFoldLoop(b, st, i + 8, n, 0, acc + m0 + s2, 123456789012345, false)
    else
      hoistFoldLoop(b, st, i + 8, n, 16, acc + (s0 % 1024) + (s1 % 256) + 1, 987654321012345, true)

partial def swapBytesLoop(a: Bytes, b: Bytes, i: u64, n: u64, acc: u64) : u64
  requires n <= byteLen(a) && n <= byteLen(b)
:=
  if i >= n || acc >= 1000000 then acc
  else
    let x := byteGet(a, i);
    let y := byteGet(b, i);
    swapBytesLoop(b, a, i + 1, n, acc + x * 2 + y)

partial def varOffsetAndMaskLoop(b: Bytes, i: u64, j: u64, n: u64, acc: u64) : u64
  requires n <= byteLen(b)
:=
  if n < 16 || i > n - 16 || j > 8 || acc >= 100000000 then acc
  else
    let v0 := byteGet64(b, i + j) % 256;
    let v1 := byteGet64(b, i + 7) % 256;
    let m1 := bitAnd(v0, 1);
    let m63 := bitAnd(v1, 9223372036854775807);
    let m64 := bitAnd(v1, 18446744073709551615);
    let m0 := bitAnd(v1, 0);
    let mn := bitAnd(v1, 1000);
    varOffsetAndMaskLoop(b, i + 8, j, n, acc + v0 + m1 + m63 + m64 + m0 + mn)

partial def main() : u64 :=
  let src := lit("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ01");
  let empty := byteBuf(0);
  let st := byteBuf(64);
  let r0 := hoistFoldLoop(byteBufBytes(empty), byteBufMutBytes(st), 0, byteBufLen(empty), 0, 77, 1, true);
  let r1 := hoistFoldLoop(src, byteBufMutBytes(st), 0, byteLen(src), 0, 0, 5, true);
  let w24 := byteBufGet64(st, 3);
  let w40 := byteBufGet64(st, 5);
  let u12 := byteBufGet(st, 12);
  let u5 := byteBufGet(st, 5);
  let u21 := byteBufGet(st, 21);
  let zsrc := byteBuf(8);
  let rEmpty := hoistFoldLoop(byteBufSlice(zsrc, 0, 0), byteBufMutBytes(st), 0, 0, 0, 42, 0, false);
  let dz := byteBufDrop(zsrc);
  let rSwap := swapBytesLoop(lit("abcd"), lit("WXYZ"), 0, 4, 0);
  let rVar := varOffsetAndMaskLoop(src, 0, 3, byteLen(src), 0);
  let d0 := byteBufDrop(empty);
  let d1 := byteBufDrop(st);
  if r0 = 77 && rEmpty = 42 && r1 > 0 && w24 > 0 && w40 > 0 &&
     u12 < 256 && u5 < 256 && u21 < 256 && rSwap > 0 && rVar > 0
  then 0 else 1
'''


def test_wave3d(work):
    def sim_hoist_fold(src_bytes, i, n, slot, acc, tag, flag):
        st = bytearray(64)
        k0 = 9187201950435737471
        while not (n < 16 or i > n - 16 or acc >= 1000000000):
            w0 = int.from_bytes(src_bytes[i:i + 8], 'little')
            w1 = int.from_bytes(src_bytes[i + 8:i + 16], 'little')
            h0 = int.from_bytes(src_bytes[i + 4:i + 8], 'little')
            c0 = src_bytes[i + 3]
            m0 = ((w0 % 65536) + (w1 % 65536) + h0 + c0 + (tag % 65536)) & 1023
            s0 = (w1 & k0) % 65536 + m0
            s1 = (m0 + 231) & 0xffffffff
            s2 = m0 & 0xff
            st[slot + 24:slot + 32] = (s0 & ((1 << 64) - 1)).to_bytes(8, 'little')
            st[slot + 12:slot + 16] = s1.to_bytes(4, 'little')
            st[slot + 5] = s2
            if flag:
                slot, acc, tag, flag = 0, acc + m0 + s2, 123456789012345, False
            else:
                slot, acc, tag, flag = 16, acc + (s0 % 1024) + (s1 % 256) + 1, 987654321012345, True
            i += 8
        return acc, int.from_bytes(st[24:32], 'little'), int.from_bytes(st[40:48], 'little'), st[12], st[5], st[21]

    src_bytes = b'0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ01'
    exp_hf = sim_hoist_fold(src_bytes, 0, len(src_bytes), 0, 0, 5, True)
    a_b, b_b = b'abcd', b'WXYZ'
    exp_swap = 0
    for idx in range(4):
        exp_swap += a_b[idx] * 2 + b_b[idx]
        a_b, b_b = b_b, a_b
    exp_var = 0
    for idx in range(0, len(src_bytes) - 15, 8):
        v0 = int.from_bytes(src_bytes[idx + 3:idx + 11], 'little') % 256
        v1 = int.from_bytes(src_bytes[idx + 7:idx + 15], 'little') % 256
        exp_var += v0 + (v0 & 1) + (v1 & ((1 << 63) - 1)) + v1 + 0 + (v1 & 1000)

    exact_prog = WAVE3D_PROGRAM.replace(
        'if r0 = 77 && rEmpty = 42 && r1 > 0 && w24 > 0 && w40 > 0 &&\n     u12 < 256 && u5 < 256 && u21 < 256 && rSwap > 0 && rVar > 0',
        f'if r0 = 77 && rEmpty = 42 && r1 = {exp_hf[0]} && w24 = {exp_hf[1]} && w40 = {exp_hf[2]} &&\n'
        f'     u12 = {exp_hf[3]} && u5 = {exp_hf[4]} && u21 = {exp_hf[5]} && rSwap = {exp_swap} && rVar = {exp_var}',
    )

    def check_w3d(exe, prefix):
        res = subprocess.run([*prefix, str(exe)], capture_output=True, text=True)
        assert res.returncode == 0, f'{prefix} wave3d failed ({res.returncode}):\n{res.stdout}\n{res.stderr}'

    run_target_variants(work, 'wave3d', exact_prog, check_w3d)

    if platform.system() == 'Darwin' and platform.machine() == 'arm64':
        obj = work / 'w3d_dis.o'
        res = subprocess.run(
            [str(FIREC), '--macos-arm64'],
            input=exact_prog.encode(),
            capture_output=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr.decode(errors='replace')
        obj.write_bytes(res.stdout)
        asm = subprocess.check_output(['/usr/bin/otool', '-tv', str(obj)], text=True)
        marker = asm.find('\tstp\tx29, x30,')
        assert marker != -1, f'expected prologue in:\n{asm}'
        pre = asm[:marker]
        assert 'sub\tsp' not in pre, f'expected zero sub sp in frame-free helpers:\n{pre}'
        # Extract hoistFoldLoop: ends before swapBytesLoop (first backward branch starts hoistFoldLoop).
        lines = pre.splitlines()
        back = None
        for line in lines:
            m = re.match(r'^([0-9a-f]+)\tb\t0x([0-9a-f]+)$', line)
            if m and int(m.group(2), 16) < int(m.group(1), 16):
                back = (int(m.group(1), 16), int(m.group(2), 16))
                break
        assert back is not None, f'expected backward branch in hoistFoldLoop:\n{pre}'
        loop_target = back[1]
        # Find last line of hoistFoldLoop (the last backward branch targeting loop_target).
        end_idx = 0
        for i, l in enumerate(lines):
            if l.endswith(f'\tb\t0x{loop_target:x}'):
                end_idx = i
        hf_lines = [l for l in lines[:end_idx + 1] if re.match(r'^[0-9a-f]+\t', l)]
        hf_asm = '\n'.join(hf_lines)
        pre_loop = [l for l in hf_lines if int(l.split('\t', 1)[0], 16) < loop_target]
        in_loop = [l for l in hf_lines if int(l.split('\t', 1)[0], 16) >= loop_target]
        assert any(re.search(r'\tldr\tx\d+, \[x0\]$', l) for l in pre_loop), f'expected hoisted ldr x<ptr>, [x0] before 0x{loop_target:x}:\n{hf_asm}'
        assert not any(re.search(r'\tldr\tx11, \[x0\]$', l) for l in in_loop), f'unexpected ldr x11, [x0] inside loop:\n{hf_asm}'
        assert any(re.search(r'\tand\tx\d+, x\d+, #0x3ff$', l) for l in in_loop), f'expected single-insn and ..., #0x3ff inside loop:\n{hf_asm}'
        for pat in (r'\tldr\tx\d+, \[x11, #0x8\]$', r'\tldr\tw\d+, \[x11, #0x4\]$', r'\tldrb\tw\d+, \[x11, #0x3\]$',
                    r'\tstr\tx\d+, \[x11, #0x18\]$', r'\tstr\tw\d+, \[x11, #0xc\]$', r'\tstrb\tw\d+, \[x11, #0x5\]$'):
            assert any(re.search(pat, l) for l in in_loop), f'expected {pat} inside loop:\n{hf_asm}'
        # Deferred constant literal self-call args written directly into x4 (slot) / x7 (flag) before back-edge.
        assert any(re.search(r'\tmov\tx4, #0x10$', l) or re.search(r'\torr\tx4, xzr, #0x10$', l) for l in in_loop), f'expected deferred mov x4, #0x10 inside loop:\n{hf_asm}'
        assert any(re.search(r'\tmov\tx7, #0x[01]$', l) for l in in_loop), f'expected deferred mov x7, #0/#1 inside loop:\n{hf_asm}'
        # swapBytesLoop must NOT hoist swapped Bytes parameters (still loads [x0] and [x1]).
        # varOffsetAndMaskLoop must emit and #1 and and #0x7fffffffffffffff, and NOT fold variable j.
        rest_lines = [l for l in lines[end_idx + 1:] if re.match(r'^[0-9a-f]+\t', l)]
        rest_asm = '\n'.join(rest_lines)
        assert any(re.search(r'\tldr\tx11, \[x0\]$', l) for l in rest_lines), f'expected unhoisted ldr x11, [x0] in swapBytesLoop:\n{rest_asm}'
        assert any(re.search(r'\tldr\tx11, \[x1\]$', l) for l in rest_lines), f'expected unhoisted ldr x11, [x1] in swapBytesLoop:\n{rest_asm}'
        assert any(re.search(r'\tand\tx\d+, x\d+, #0x1$', l) for l in rest_lines), f'expected and ..., #0x1:\n{rest_asm}'
        assert any(re.search(r'\tand\tx\d+, x\d+, #0x7fffffffffffffff$', l) for l in rest_lines), f'expected and ..., #0x7fffffffffffffff:\n{rest_asm}'


def main():
    assert r'''a\nb\tc\rd\\e\"f\0g''' != ''
    (ROOT / '.fire-build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='fire-os-test-') as td:
        work = Path(td)
        test_cli_entrypoints(work)
        test_io_dir_stat(work)
        test_bytebuf_lit_float(work)
        test_wave3a(work)
        test_wave3b(work)
        test_wave3c(work)
        test_wave3d(work)
        test_parfor_os(work)
        test_negative_cases()
        test_axioms(work)
        linux_ok = test_linux_cross_builds(work)
    rosetta_msg = ', macos-x64 Rosetta' if (
        platform.system() == 'Darwin' and platform.machine() == 'arm64'
    ) else ''
    linux_msg = ', linux-x64 + linux-arm64 cross-links' if linux_ok else ''
    print(f'PASS: pure-Fire OS runtime suite (Cli, Io, Dir, ByteBuf, Stat, lit, Float, parFor, negative checks, --axioms{rosetta_msg}{linux_msg})')


if __name__ == '__main__':
    main()
