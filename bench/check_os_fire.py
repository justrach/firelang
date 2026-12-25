#!/usr/bin/env python3
"""End-to-end tests for pure-Fire OS CLIs (Cli, Io, Dir, Proc, ByteBuf, Stat, lit, Float, --axioms)."""
import argparse
from pathlib import Path
import os
import platform
import re
import shutil
import signal
import stat as pystat
import subprocess
import sys
import tempfile
import time
import traceback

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
            catch Io.Denied then return 0
            catch Io.Invalid then return 0
            catch Io.Failure then return 0;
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
            catch Io.Denied then return 0
            catch Io.Invalid then return 0
            catch Io.Failure then return 0;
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
            catch Io.Denied then return 0
            catch Io.Invalid then return 0
            catch Io.Failure then return 0;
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
            catch Io.Missing then return 99
            catch Io.Denied then return 99
            catch Io.Invalid then return 99
            catch Io.Failure then return 99;
  statKind(st)

def fstatatInfo(dirfd: u64, p: Bytes) : u64 uses [Io] :=
  let st := statNew();
  let ok := try Io.fstatat(dirfd, p, mutStat(st), Io.AT_SYMLINK_NOFOLLOW)
            catch Io.Missing then return 999999
            catch Io.Denied then return 999999
            catch Io.Invalid then return 999999
            catch Io.Failure then return 999999;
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
  let fs := try Io.fstat(wfd, mutStat(st)) catch Io.Invalid then return 1 catch Io.Failure then return 1;
  let l0 := writeLine(lit("fstat_size="), statSize(st));
  let l1 := writeLine(lit("fstat_kind="), statKind(st));
  let l2 := writeLine(lit("fstat_nlink="), statNlink(st));
  let l3 := writeLine(lit("fstat_tty="), tty);
  let l4 := if statDev(st) = statDev(st) && statIno(st) > 0 && statMode(st) > 0 && statBlocks(st) >= 0 && statMtime(st) >= 0 then 0 else 1;
  let c1 := closeTry(wfd);
  let c2 := closeTry(dfd);

  let l5 := writeLine(lit("lstat_kind="), lstatKindTry(lit("sym_entry")));
  let stamps := statNew();
  if statAtime(stamps) != 0 || statCtime(stamps) != 0 || statAtimeNsec(stamps) != 0 ||
     statMtimeNsec(stamps) != 0 || statCtimeNsec(stamps) != 0 then 17 else
  let timed := try Io.lstat(lit("a.txt"), mutStat(stamps))
    catch Io.Missing then return 18 catch Io.Denied then return 18 catch Io.Invalid then return 18 catch Io.Failure then return 18;
  let ta := writeLine(lit("atime="), statAtime(stamps));
  let tm := writeLine(lit("mtime="), statMtime(stamps));
  let tc := writeLine(lit("ctime="), statCtime(stamps));
  let na := writeLine(lit("atime_nsec="), statAtimeNsec(stamps));
  let nm := writeLine(lit("mtime_nsec="), statMtimeNsec(stamps));
  let nc := writeLine(lit("ctime_nsec="), statCtimeNsec(stamps));
  if statSize(st) != 15 || statSize(stamps) != 5 then 19 else
  let path := byteBuf(1);
  let resolved := try Io.realpath(lit("sym_entry"), mutBuf(path))
                  catch Io.Missing then return 20 catch Io.Denied then return 21
                  catch Io.Invalid then return 22 catch Io.Failure then return 23;
  let pathLabel := writeOut(lit("resolved="));
  let pathOut := writeOut(byteBufBytes(path));
  let pathNewline := writeOut(lit("\n"));
  let missing := try Io.realpath(byteBufBytes(mpath), mutBuf(path))
                 catch Io.Missing then 1 catch Io.Denied then 2 catch Io.Invalid then 3 catch Io.Failure then 4;
  if resolved != 0 || missing != 1 || byteBufLen(path) != 0 then 24 else
  let freed := byteBufDrop(path);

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
    os.utime(sandbox / 'a.txt', ns=(1_500_000_001_123_456_789, 1_600_000_002_987_654_321))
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
        assert kv['resolved'] == str((sandbox / 'a.txt').resolve()), kv
        stamp = (sandbox / 'a.txt').stat()
        for field in ('atime', 'mtime', 'ctime'):
            seconds, nanos = divmod(getattr(stamp, f'st_{field}_ns'), 1_000_000_000)
            assert (int(kv[field]), int(kv[f'{field}_nsec'])) == (seconds, nanos), (field, kv, stamp)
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
            catch Io.Denied then return 0
            catch Io.Invalid then return 0
            catch Io.Failure then return 0;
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


# Io, Dir and a sleeping worker in one program, and Io.cpus under a CPU affinity mask.
WAIT_OS_PROGRAM = '''
def names(fd: u64, out: MutByteBuf) : u64 uses [Dir] :=
  try Dir.readnames(fd, out) catch Io.Invalid then 0 catch Io.Failure then 0

def openHere() : u64 uses [Io] :=
  try Io.open(lit("."), Io.O_RDONLY + Io.O_DIRECTORY, 0)
  catch Io.Missing then 0 catch Io.Denied then 0 catch Io.Invalid then 0 catch Io.Failure then 0

def closeIt(fd: u64) : u64 uses [Io] :=
  try Io.close(fd) catch Io.Invalid then 1 catch Io.Failure then 1

-- Worker 0 waits for the count that worker 1 finds.
partial def w(i: u64, c: Atomics) : u64 uses [Atomic, Io, Dir] requires len(c) = 3 :=
  if i = 0 then
    let seen := atomicWait(c, 0, 0);
    atomicStore(c, 1, seen)
  else
    let fd := openHere();
    let b := byteBuf(0);
    let n := names(fd, mutBuf(b));
    let x := closeIt(fd);
    let s := atomicStore(c, 0, Bit.add(Bit.mul(n, 1000), byteBufLen(b)));
    let k := atomicStore(c, 2, Io.cpus());
    atomicWake(c, 0)

partial def main() : u64 uses [Atomic, Io, Dir, Cli] :=
  let out := parFor(buffer(3), 2, w, 2);
  if len(out) != 3 then 1 else
  if get(out, 1) != 1016 then 2 else
  if get(out, 2) != Io.cpus() then 3 else
  if Cli.argc() < 2 then 0 else get(out, 2)
'''


def test_wait_with_os(work):
    pdir = work / 'wait_sandbox'
    pdir.mkdir()
    (pdir / 'one').write_bytes(b'')

    def check_wait(exe, prefix):
        res = subprocess.run([*prefix, str(exe)], cwd=str(pdir), capture_output=True, text=True, timeout=60)
        assert res.returncode == 0, f'{prefix} wait with OS calls failed ({res.returncode}): {res.stderr}'
        if hasattr(os, 'sched_getaffinity'):
            cpus = sorted(os.sched_getaffinity(0))
            for take in (1, len(cpus)):
                res = subprocess.run([*prefix, str(exe), 'count'], cwd=str(pdir), capture_output=True, timeout=60,
                                     preexec_fn=lambda: os.sched_setaffinity(0, cpus[:take]))
                assert res.returncode == take, f'{prefix} Io.cpus: {res.returncode} of {take}'

    run_target_variants(work, 'wait_os', WAIT_OS_PROGRAM, check_wait)


# Commands. main returns 0, or the number of the first check that fails.
PROC_PROGRAM = r'''
-- Status of a finished command, or 1000 + the error.
def shell(cmd: Bytes) : u64 uses [Proc] := try Proc.system(cmd) catch Io.Invalid then 1011 catch Io.Failure then 1012

def start(cmd: Bytes, write: u64) : u64 uses [Proc] := try Proc.popen(cmd, write) catch Io.Invalid then 11 catch Io.Failure then 12

def finish(h: u64) : u64 uses [Proc] := try Proc.pclose(h) catch Io.Invalid then 1011 catch Io.Failure then 1012

def send(h: u64, s: Bytes) : u64 uses [Proc] :=
  try Proc.write(h, s) catch Io.Denied then 1010 catch Io.Invalid then 1011 catch Io.Failure then 1012

def take(h: u64, dst: MutBytes) : u64 uses [Io] :=
  try Io.read(h % 4294967296, dst) catch Io.Denied then 1010 catch Io.Invalid then 1011 catch Io.Failure then 1012

def closeIt(fd: u64) : u64 uses [Io] := try Io.close(fd) catch Io.Invalid then 11 catch Io.Failure then 12

-- Writes until there is an error and returns that.
partial def fillUp(h: u64, s: Bytes) : u64 uses [Proc] :=
  let n := send(h, s);
  if n > 1000 then n else fillUp(h, s)

partial def readAll(h: u64, b: ByteBuf, n: u64) : ByteBuf uses [Io] :=
  if n >= byteBufLen(b) then b else
  let got := take(h, byteBufMut(b, n, byteBufLen(b)));
  if got = 0 || got > 1000 || got > byteBufLen(b) - n then byteBufTrunc(b, n) else readAll(h, b, n + got)

partial def main() : u64 uses [Cli, Io, Proc] :=
  -- system: the status, output, a signal, and what is no command
  if shell(lit("exit 3\0")) != 768 then 1 else
  if shell(lit("echo from-system\0")) != 0 then 2 else
  if shell(lit("kill -9 $$\0")) != 9 then 3 else
  if shell(lit("exit 3")) != 1011 || shell(lit("")) != 1011 then 4 else
  -- a pipe to read: all of it, the status, and that its handle is gone
  let r := start(lit("printf 'one two'; exit 5\0 this is not part of it"), 0);
  if r <= 4294967296 then 5 else
  let fd := r % 4294967296;
  if closeIt(fd) != 11 then 6 else
  let got := readAll(r, byteBuf(100), 0);
  if byteBufLen(got) != 7 then 7 else
  if byteBufGet(got, 0) != 111 || byteBufGet(got, 6) != 111 then 8 else
  if finish(r) != 1280 then 9 else
  if finish(r) != 1011 || send(r, lit("x")) != 1011 || closeIt(fd) = 0 then 10 else
  -- pipes to write, two at a time, in the order in which they are closed
  let a := start(lit("cat\0"), 1);
  let b := start(lit("sed 's/^/b: /'; exit 1\0"), 1);
  if a <= 4294967296 || b <= 4294967296 || a = b then 11 else
  if send(a, lit("first\n")) != 6 || send(b, lit("second\n")) != 7 || send(a, lit("third\n")) != 6 then 12 else
  if send(Bit.add(a, 4294967296), lit("x")) != 1011 || finish(Bit.add(a, 4294967296)) != 1011 || finish(a % 4294967296) != 1011 then 13 else
  if finish(a) != 0 || finish(b) != 256 then 14 else
  -- a reader that goes away is an error, not the end of this program, but Io.write keeps its signal
  let gone := start(lit("exit 7\0"), 1);
  if fillUp(gone, lit("0123456789abcdef")) != 1012 then 15 else
  if finish(gone) != 1792 then 16 else
  if start(lit("true\0"), 2) != 11 || start(lit("true"), 0) != 11 || start(lit("true"), 1) != 11 then 17 else
  -- no command holds the pipe of another, so closing it is enough
  let one := start(lit("cat\0"), 1);
  let two := shell(lit("sleep 5 > /dev/null 2>&1 &\0"));
  if send(one, lit("last\n")) != 5 || finish(one) != 0 then 18 else
  if Cli.argc() > 1 then fillUp2(lit("0123456789abcdef")) else 0
'''

PROC_PROGRAM = PROC_PROGRAM.replace('partial def main()', '''partial def fillUp2(s: Bytes) : u64 uses [Io] :=
  let n := try Io.write(1, s) catch Io.Denied then return 1010 catch Io.Invalid then return 1011 catch Io.Failure then return 1012;
  if n > 1000 then 19 else fillUp2(s)

partial def main()''')


# Programs that are started without a shell, the directory, the last error, SIGPIPE and the owner of a file.
RUN_PROGRAM = r'''
-- The status, or 1000 + the error.
def start(argv: Bytes, capture: u64, out: MutByteBuf, err: MutByteBuf) : u64 uses [Proc] :=
  try Proc.run(argv, capture, out, err)
  catch Io.Missing then 1009 catch Io.Denied then 1010 catch Io.Invalid then 1011 catch Io.Failure then 1012

def go(path: Bytes) : u64 uses [Io] :=
  try Io.chdir(path) catch Io.Missing then 9 catch Io.Denied then 10 catch Io.Invalid then 11 catch Io.Failure then 12

partial def endless(s: Bytes) : u64 uses [Io] :=
  let n := try Io.write(1, s) catch Io.Denied then 1010 catch Io.Invalid then 1011 catch Io.Failure then 1012;
  if n > 1000 then n else endless(s)

def look(path: Bytes, st: MutStat) : u64 uses [Io] :=
  try Io.lstat(path, st) catch Io.Missing then 9 catch Io.Denied then 10 catch Io.Invalid then 11 catch Io.Failure then 12

-- A record in a loop: each round has a fresh one.
partial def owners(n: u64, sum: u64) : u64 uses [Io] :=
  if n = 0 then sum else
  let st := statNew();
  let stale := statAtime(st) != 0 || statCtime(st) != 0 || statAtimeNsec(st) != 0 || statMtimeNsec(st) != 0 || statCtimeNsec(st) != 0;
  let was := if stale then 1 else Bit.add(statOwner(st), Bit.add(statKind(st), statDev(st)));
  let r := look(if n % 2 = 0 then lit("mine") else lit("gone"), mutStat(st));
  owners(n - 1, Bit.add(sum, if was != 0 then 1000000 else if n % 2 = 0 then Bit.add(statOwner(st) % 1048576, r) else statOwner(st)))

partial def sameFrom(a: Bytes, b: Bytes, i: u64) : bool :=
  if i >= byteLen(a) || i >= byteLen(b) then byteLen(a) = byteLen(b) else byteGet(a, i) = byteGet(b, i) && sameFrom(a, b, i + 1)

partial def same(a: Bytes, b: Bytes) : bool := sameFrom(a, b, 0)

partial def number(s: ByteBuf, i: u64, n: u64) : u64 :=
  if i >= byteBufLen(s) then (let d := byteBufDrop(s); n) else
  let digit := byteBufGet(s, i) % 16;
  number(s, i + 1, Bit.add(Bit.mul(n, 10), digit))

partial def main() : u64 uses [Cli, Io, Proc] :=
  let out := byteBuf(0);
  let err := byteBuf(0);
  if Cli.argc() < 2 then 99 else
  let owner := number(Cli.arg(1), 0, 0);
  -- the arguments arrive as they are, with quotes, blanks and all, and there is no shell
  if start(lit("printf\0%s|\0a  b\0'$HOME'\0\0-n\0*;\"\0"), 1, mutBuf(out), mutBuf(err)) != 0 then 1 else
  if !same(byteBufBytes(out), lit("a  b|'$HOME'||-n|*;\"|")) || byteBufLen(err) != 0 then 2 else
  let none := byteBuf(0);
  if start(lit("sh\0-c\0echo to-err >&2; cat; exit 4\0"), 1, mutBuf(none), mutBuf(err)) != 1024 then 3 else
  if byteBufLen(none) != 0 || !same(byteBufBytes(err), lit("to-err\n")) then 4 else
  -- what cannot be started, and why
  if start(lit("./gone\0"), 1, mutBuf(none), mutBuf(err)) != 1009 || Io.errno() != 2 then 5 else
  if start(lit("./mine\0"), 0, mutBuf(none), mutBuf(err)) != 1010 || Io.errno() != 13 then 6 else
  if start(lit("true"), 0, mutBuf(none), mutBuf(err)) != 1011 || start(lit(""), 0, mutBuf(none), mutBuf(err)) != 1011 then 7 else
  if start(lit("true\0"), 2, mutBuf(none), mutBuf(err)) != 1011 || byteBufLen(none) != 0 then 8 else
  -- the owner: the user, and the group above it
  let st := statNew();
  if statOwner(st) != 0 || look(lit("mine"), mutStat(st)) != 0 || statOwner(st) != owner then 9 else
  if owners(1000, 0) != Bit.mul(500, owner % 1048576) then 10 else
  -- another directory, which the program that is started has too
  if go(lit("gone")) != 9 || Io.errno() != 2 || go(lit("mine")) != 11 || go(lit("sub")) != 0 then 11 else
  if start(lit("sh\0-c\0pwd; echo $PPID >&2\0"), 0, mutBuf(none), mutBuf(err)) != 0 then 12 else
  if byteBufLen(none) != 0 || byteBufLen(err) != 7 then 13 else
  if Cli.argc() < 3 then 0 else
  if Io.ignoreSigpipe() != 0 || endless(lit("0123456789abcdef")) != 1012 || Io.errno() != 32 then 14 else 42
'''


# Threads that start programs at the same time: each one gets the output of its own, and a reader that goes away is an error
# for the thread that writes to it, while the others are not hurt.
WORKERS_PROGRAM = r'''
def start(argv: Bytes, out: MutByteBuf, err: MutByteBuf) : u64 uses [Proc] :=
  try Proc.run(argv, 1, out, err) catch Io.Missing then 1009 catch Io.Denied then 1010 catch Io.Invalid then 1011 catch Io.Failure then 1012

def open(cmd: Bytes) : u64 uses [Proc] := try Proc.popen(cmd, 1) catch Io.Invalid then 0 catch Io.Failure then 0

def finish(h: u64) : u64 uses [Proc] := try Proc.pclose(h) catch Io.Invalid then 1011 catch Io.Failure then 1012

partial def fillUp(h: u64, s: Bytes) : u64 uses [Proc] :=
  let n := try Proc.write(h, s) catch Io.Denied then 1010 catch Io.Invalid then 1011 catch Io.Failure then 1012;
  if n > 1000 then n else fillUp(h, s)

partial def sameFrom(a: Bytes, b: Bytes, i: u64) : bool :=
  if i >= byteLen(a) || i >= byteLen(b) then byteLen(a) = byteLen(b) else byteGet(a, i) = byteGet(b, i) && sameFrom(a, b, i + 1)

partial def same(a: Bytes, b: Bytes) : bool := sameFrom(a, b, 0)

def push(b: ByteBuf, c: u64) : ByteBuf := if byteBufLen(b) < 1000 then byteBufPush(b, c) else b

def append(b: ByteBuf, s: Bytes) : ByteBuf := if byteBufLen(b) < 1000 && byteLen(s) < 1000 then byteBufAppend(b, s) else b

-- The number i as text.
partial def digits(b: ByteBuf, i: u64) : ByteBuf :=
  let c := push(if i < 10 then b else digits(b, i / 10), 48 + i % 10); c

partial def one(i: u64, c: Atomics) : u64 uses [Atomic, Proc] requires len(c) = 2 :=
  let out := byteBuf(0);
  let err := byteBuf(0);
  if i % 3 = 0 then
    let h := open(lit("exit 7\0"));
    if h != 0 && fillUp(h, lit("0123456789abcdef")) = 1012 && finish(h) = 1792 then atomicAdd(c, 0, 1) else atomicAdd(c, 1, 1)
  else
    let argv := push(digits(append(byteBuf(0), lit("printf\0<%s>\0")), i), 0);
    let r := start(byteBufBytes(argv), mutBuf(out), mutBuf(err));
    let want := push(digits(append(byteBuf(0), lit("<")), i), 62);
    if r = 0 && byteBufLen(err) = 0 && same(byteBufBytes(out), byteBufBytes(want)) then atomicAdd(c, 0, 1) else atomicAdd(c, 1, 1)

partial def main() : u64 uses [Atomic, Io, Proc] :=
  let b := parFor(buffer(2), 300, one, 8);
  let good := get(b, 0);
  let bad := get(b, 1);
  if good = 300 && bad = 0 then 0 else 1
'''


def check_workers(exe, prefix):
    with subprocess.Popen([*prefix, str(exe)], stdin=subprocess.DEVNULL) as p:
        assert p.wait(120) == 0, f'{prefix} programs of several threads: {p.returncode}'


def check_run(exe, prefix):
    with tempfile.TemporaryDirectory() as d:
        d = Path(os.path.realpath(d))
        (d / 'mine').write_text('no program\n')
        (d / 'mine').chmod(0o644)
        (d / 'sub').mkdir()
        try:
            os.chown(d / 'mine', 1234, 77)
        except PermissionError:
            pass  # only root may; then it is the owner that it has
        st = (d / 'mine').stat()
        owner = str(st.st_gid << 32 | st.st_uid)
        with subprocess.Popen([*prefix, str(exe), owner], cwd=d, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
            out, err = p.communicate(b'not for them\n', 60)
        assert p.returncode == 0, f'{prefix} Proc.run: check {p.returncode} failed: {out} {err}'
        assert (out, err) == (f'{d}/sub\n'.encode(), f'{p.pid}\n'.encode()), (out, err)
        if not prefix:
            with subprocess.Popen([str(exe), owner, 'fill'], cwd=d, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as p:
                p.stdout.readline()
                p.stdout.close()
                assert p.wait(60) == 42, f'Io.write after Io.ignoreSigpipe: {p.returncode}'


def test_proc(work):
    def check_proc(exe, prefix):
        t = time.monotonic()
        res = subprocess.run([*prefix, str(exe)], capture_output=True, text=True, timeout=60)
        assert res.returncode == 0, f'{prefix} Proc: check {res.returncode} failed: {res.stdout} {res.stderr}'
        assert res.stdout == 'from-system\nfirst\nthird\nb: second\nlast\n', res.stdout
        assert time.monotonic() - t < 5, 'a command still holds the pipe of another'
        with subprocess.Popen([*prefix, str(exe), 'fill'], stdout=subprocess.PIPE) as p:
            assert [p.stdout.readline() for _ in range(5)][4] == b'last\n'
            p.stdout.close()
            assert p.wait(60) == -signal.SIGPIPE, f'{prefix} Io.write after Proc.write: {p.returncode}'

    if os.name == 'posix':
        run_target_variants(work, 'proc', PROC_PROGRAM, check_proc)
        run_target_variants(work, 'run', RUN_PROGRAM, check_run)
        run_target_variants(work, 'run_workers', WORKERS_PROGRAM, check_workers)
        for name, text, caps, symbols in (('proc', PROC_PROGRAM, 'Proc, Io, Cli', 'popen pclose pipe_write system'),
                                          ('run', RUN_PROGRAM, 'Proc, Io, Cli', 'run chdir errno ignore_sigpipe')):
            src = work / f'{name}.fire'
            src.write_text(text)
            ax = run_firec(['--axioms', str(src)])
            assert ax.returncode == 0, ax.stderr
            assert f'capabilities: {caps}\n' in ax.stdout, ax.stdout
            for symbol in symbols.split():
                assert f'fire_os_{symbol} [standard: runtime/os.c]' in ax.stdout, ax.stdout
            assert 'non_standard_symbols: none\n' in ax.stdout


PROC_CATCH = 'catch Io.Invalid then 0 catch Io.Failure then 0'
NEGATIVE_CASES = [
    ('Proc.system without cap', f'def main() : u64 uses [Cli, Io, Dir] := try Proc.system(lit("true\\0")) {PROC_CATCH}', 'requires uses [Proc]'),
    ('Proc.popen without cap', f'def main() : u64 uses [Cli, Io, Dir] := try Proc.popen(lit("true\\0"), 0) {PROC_CATCH}', 'requires uses [Proc]'),
    ('Proc.pclose without cap', f'def main() : u64 uses [Cli, Io, Dir] := try Proc.pclose(4294967299) {PROC_CATCH}', 'requires uses [Proc]'),
    ('Proc.write without cap', f'def main() : u64 uses [Cli, Io, Dir] := try Proc.write(4294967299, lit("x")) catch Io.Denied then 0 {PROC_CATCH}',
     'requires uses [Proc]'),
    ('Proc through a function', f'def run() : u64 uses [Proc] := try Proc.system(lit("true\\0")) {PROC_CATCH}\ndef main() : u64 uses [Cli, Io, Dir] := run()',
     "missing service in caller's uses list"),
    ('Proc in #eval', f'#eval (try Proc.system(lit("true\\0")) {PROC_CATCH})', 'requires uses [Proc]'),
    ('Proc in #eval through a function', f'def run() : u64 uses [Proc] := try Proc.system(lit("true\\0")) {PROC_CATCH}\n#eval run()',
     "missing service in caller's uses list"),
    ('Proc in a worker',
     f'def w(i: u64, c: Atomics) : u64 uses [Atomic, Proc] requires len(c) = 1 := try Proc.system(lit("true\\0")) {PROC_CATCH}\n'
     'def main() : u64 uses [Atomic, Io] := let b := parFor(buffer(1), 2, w); 0',
     'operation requires uses [Proc]'),
    ('Clock in a worker',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic, Proc, Clock] requires len(c) = 1 := atomicAdd(c, 0, Clock.ns() % 2)\n'
     'def main() : u64 uses [Atomic, Proc, Clock] := let b := parFor(buffer(1), 2, w); 0',
     'at most [Atomic, Files.Read, Cli, Io, Dir, Proc]'),
    ('Proc.run without cap', 'def main() : u64 uses [Cli, Io, Dir] := let b := byteBuf(0); let c := byteBuf(0); '
     f'try Proc.run(lit("true\\0"), 0, mutBuf(b), mutBuf(c)) catch Io.Missing then 0 catch Io.Denied then 0 {PROC_CATCH}', 'requires uses [Proc]'),
    ('Proc.run with one buffer for both', 'def main() : u64 uses [Proc] := let b := byteBuf(0); '
     f'try Proc.run(lit("true\\0"), 0, mutBuf(b), mutBuf(b)) catch Io.Missing then 0 catch Io.Denied then 0 {PROC_CATCH}', 'mutably borrow'),
    ('Proc.run without Io.Missing', 'def main() : u64 uses [Proc] := let b := byteBuf(0); let c := byteBuf(0); '
     f'try Proc.run(lit("true\\0"), 0, mutBuf(b), mutBuf(c)) catch Io.Denied then 0 {PROC_CATCH}', 'unhandled error Io.Missing'),
    ('Io.chdir without cap', f'def main() : u64 uses [Proc] := try Io.chdir(lit("x")) catch Io.Missing then 0 catch Io.Denied then 0 {PROC_CATCH}', 'requires uses [Io]'),
    ('Io.chdir without its errors', 'def main() : u64 uses [Io] := Io.chdir(lit("x"))', 'unhandled error Io.Missing'),
    ('Io.realpath without its errors', 'def main() : u64 uses [Io] := let b := byteBuf(0); Io.realpath(lit("."), mutBuf(b))', 'unhandled error Io.Missing'),
    ('Io.realpath without cap', f'def main() : u64 := let b := byteBuf(0); try Io.realpath(lit("."), mutBuf(b)) '
     f'catch Io.Missing then 0 catch Io.Denied then 0 {PROC_CATCH}', 'requires uses [Io]'),
    ('Io.realpath aliased arguments', 'def main() : u64 uses [Io] := let b := byteBuf(0); try Io.realpath(byteBufBytes(b), mutBuf(b)) '
     f'catch Io.Missing then 0 catch Io.Denied then 0 {PROC_CATCH}', 'mutably borrow'),
    ('Io.errno without cap', 'def main() : u64 uses [Proc] := Io.errno()', 'requires uses [Io]'),
    ('Io.ignoreSigpipe without cap', 'def main() : u64 uses [Proc] := Io.ignoreSigpipe()', 'requires uses [Io]'),
    ('Io.errno takes nothing', 'def main() : u64 uses [Io] := Io.errno(1)', 'wrong number of OS call arguments'),
    ('Proc.write without Io.Denied', f'def main() : u64 uses [Proc] := try Proc.write(4294967299, lit("x")) {PROC_CATCH}', 'Io.Denied'),
    ('Proc.system without handlers', 'def main() : u64 uses [Proc] := Proc.system(lit("true\\0"))', 'unhandled error Io.Invalid'),
    ('Proc.write writes no more than there is',
     'def main() : u64 uses [Proc] := let n := try Proc.write(4294967299, lit("abc")) catch Io.Denied then return 0 '
     'catch Io.Invalid then return 0 catch Io.Failure then return 0; if n <= 2 then 0 else 1 / 0',
     'cannot prove divisor is nonzero'),
    ('Cli without cap',
     'def main() : u64 := Cli.argc()',
     'requires uses [Cli]'),
    ('Io without cap',
     'def main() : u64 := Io.isatty(0)',
     'requires uses [Io]'),
    ('Io.cpus without cap',
     'def main() : u64 := Io.cpus()',
     'requires uses [Io]'),
    ('Dir without cap',
     'def main() : u64 := try Dir.closedir(0) catch Io.Invalid then 0 catch Io.Failure then 0',
     'requires uses [Dir]'),
    ('parFor missing Io cap in caller',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic, Io] requires len(c) = 1 := atomicAdd(c, 0, Io.isatty(i))\n'
     'def main() : u64 uses [Atomic] := let b := parFor(buffer(1), 2, w); 0',
     'operation requires uses ['),
    ('parFor worker missing Dir cap in caller',
     'def w(i: u64, c: Atomics) : u64 uses [Atomic, Dir] requires len(c) = 1 := atomicAdd(c, 0, 1)\n'
     'def main() : u64 uses [Atomic] := let b := parFor(buffer(1), 2, w); 0',
     'operation requires uses ['),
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
     'def main() : u64 uses [Io] := let b := try Io.mapFile(0) catch Io.Invalid then return 0 catch Io.Failure then return 0; byteBufLen(b)',
     'Io.Denied'),
    ('Io.mapFile missing cap',
     'def main() : u64 := let b := try Io.mapFile(0) catch Io.Denied then return 0 catch Io.Invalid then return 0 catch Io.Failure then return 0; byteBufLen(b)',
     'requires uses [Io]'),
    ('Io.getcwd missing cap',
     'def main() : u64 := let b := byteBuf(0); try Io.getcwd(mutBuf(b)) catch Io.Invalid then 0 catch Io.Failure then 0',
     'requires uses [Io]'),
    ('Clock.ns with Io alone', 'def main() : u64 uses [Io] := Clock.ns()', 'requires uses [Clock]'),
    ('Clock.ns reads are independent',
     'def twice() : bool uses [Clock] ensures result := Clock.ns() = Clock.ns()', 'cannot prove postcondition'),
    ('Io.now missing cap', 'def main() : u64 := Io.now()', 'requires uses [Io]'),
    ('Io.nowMicros missing cap', 'def main() : u64 := Io.nowMicros()', 'requires uses [Io]'),
    ('Io.seek missing cap', 'def main() : u64 := try Io.seek(0, 0, 1) catch Io.Invalid then 1 catch Io.Failure then 1', 'requires uses [Io]'),
    ('Io.seek without its errors', 'def main() : u64 uses [Io] := Io.seek(0, 0, 1)', 'unhandled error Io.Invalid'),
    ('Io.seek takes three arguments',
     'def main() : u64 uses [Io] := try Io.seek(0, 0) catch Io.Invalid then 1 catch Io.Failure then 1', 'wrong number of OS call arguments'),
    ('Io.faccessat missing cap',
     'def main() : u64 := try Io.faccessat(0, lit("x"), 1) catch Io.Missing then 1 catch Io.Denied then 1 catch Io.Invalid then 1 catch Io.Failure then 1',
     'requires uses [Io]'),
    ('Cli.environ missing cap',
     'def main() : u64 := let b := byteBuf(0); Cli.environ(mutBuf(b))',
     'requires uses [Cli]'),
    ('Cli.environ forgets the old length',
     'def main() : u64 uses [Cli] := let b := byteBuf(0); let n := Cli.environ(mutBuf(b)); byteBufGet(b, 0)',
     'cannot prove ByteBuf index < length'),
    ('Dir.readnames missing handlers',
     'def main() : u64 uses [Dir] := let b := byteBuf(0); Dir.readnames(0, mutBuf(b))',
     'unhandled error Io.Invalid'),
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


def test_operation_numbers():
    """No two operations of one family may share a number; a merge can introduce that silently."""
    text = '\n'.join(f.read_text() for f in sorted((ROOT / 'bootstrap').glob('*.fire')))
    families = {'nodes': ('arOp', 'atOp', 'bbMO', 'biOp', 'slOp'),
                'services': ('osOp', 'seOp', 'seOF', 'seOM', 'seOS')}
    for family, tables in families.items():
        seen = {}
        for table in tables:
            body = re.search(rf'^(?:partial )?def {table}\(.*$', text, re.M).group(0)
            found = [(int(n), name) for name, n in re.findall(r'a6\(\w+,"([^"]+)"\)then (\d+)\b', body)]
            for base, names in re.findall(r'sK\(\w+,(\d+),([^)]*)\)', body):
                found += [(int(base) + i, n.strip('"')) for i, n in enumerate(names.split(',')) if n != '0']
            assert len(found) >= 3, f'{table}: the pattern no longer matches the source'
            for number, name in found:
                # An operation may have a second name: bitAnd is Bit.and, and three of ByteBuf have a short one.
                name = {'byteSlice': 'byteBufSlice', 'push': 'byteBufPush', 'append': 'byteBufAppend'}.get(name, re.sub('^bit(?=[A-Z])', 'Bit.', name))
                name = name[:4] + name[4:].lower() if name.startswith('Bit.') else name
                assert seen.setdefault(number, name) == name, f'{family}: {name} and {seen[number]} are both {number}'


def test_target_constant():
    """`Io.target` folds to the id of the target being compiled for, in code and in proofs."""
    targets = ('macos-arm64', 'linux-x64', 'windows-x64', 'macos-x64', 'linux-arm64', 'windows-arm64')
    for want, target in enumerate(targets):
        for claim in range(len(targets)):
            src = f'def id() : u64 := Io.target\ntheorem t() : id() = {claim} := by decide\n#eval id()\n'
            res = subprocess.run([str(FIREC), f'--{target}'], input=src.encode(), capture_output=True)
            assert (res.returncode == 0) == (claim == want), f'Io.target on {target}, claim {claim}: {res.stderr!r}'


def test_clock(work):
    """Clock stays a distinct capability while its only import comes from the OS shim."""
    src = (ROOT / 'tests/language/programs/clock.fire').read_text()

    def check(exe, prefix):
        r = subprocess.run([*prefix, str(exe)], capture_output=True, timeout=30)
        assert (r.returncode, r.stdout, r.stderr) == (0, b'forward\n', b''), r

    run_target_variants(work, 'clock', src, check)
    millis = b'def main() : u64 uses [Clock] := Clock.ns() / 1000000\n'
    for target in ('macos-arm64', 'macos-x64', 'linux-arm64', 'linux-x64', 'windows-arm64', 'windows-x64'):
        obj = subprocess.run([str(FIREC), f'--{target}'], input=millis, capture_output=True, check=True)
        assert b'fire_os_clock_ns' in obj.stdout and b'fire_sys_' not in obj.stdout, target
    if os.name == 'posix':
        ax = run_firec(['--axioms', str(work / 'clock-host.fire')])
        assert ax.returncode == 0, ax.stderr
        assert 'fire_os_clock_ns [standard: runtime/os.c]' in ax.stdout, ax.stdout
        assert 'fire_sys_' not in ax.stdout, ax.stdout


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

    if os.name == 'posix':
        # An unavailable symbol reader must not certify even a partial result.
        nm = work / 'nm'
        nm.write_text('#!/bin/sh\necho _partial_symbol\nexit 1\n')
        nm.chmod(0o755)
        env = dict(os.environ, PATH=str(work) + os.pathsep + os.environ['PATH'])
        failed = subprocess.run(
            [str(FIREC_CLI), 'axioms', '--lib', 'my_add', str(lib_f)],
            env=env, capture_output=True, text=True,
        )
        assert failed.returncode != 0, failed.stdout
        assert 'nm' in failed.stderr, failed.stderr
        assert 'external_symbols' not in failed.stdout, failed.stdout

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


WAVE3A_PROGRAM = r'''def access(dir: u64, path: Bytes, what: u64) : u64 uses [Io] :=
  try Io.faccessat(dir, path, what)
  catch Io.Missing then 9
  catch Io.Denied then 10
  catch Io.Invalid then 11
  catch Io.Failure then 12

def seekTry(fd: u64, at: u64, from: u64) : u64 uses [Io] :=
  try Io.seek(fd, at, from) catch Io.Invalid then 911 catch Io.Failure then 912

def readTry(fd: u64, dst: MutBytes) : u64 uses [Io] :=
  try Io.read(fd, dst) catch Io.Denied then 910 catch Io.Invalid then 911 catch Io.Failure then 912

def writeOut(s: Bytes) : u64 uses [Io] :=
  let wr := try Io.write(Io.stdout, s)
            catch Io.Denied then return 0
            catch Io.Invalid then return 0
            catch Io.Failure then return 0;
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

def readnamesTry(d: u64, dst: MutByteBuf) : u64 uses [Dir] :=
  try Dir.readnames(d, dst) catch Io.Invalid then 0 catch Io.Failure then 0

def opendirAt(p: Bytes) : u64 uses [Io] :=
  try Io.openat(Io.cwd, p, Io.O_RDONLY + Io.O_DIRECTORY, 0) catch Io.Missing then 0 catch Io.Denied then 0
  catch Io.Invalid then 0 catch Io.Failure then 0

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

  let dh := opendirAt(lit("."));
  if dh = 0 then 17 else
  let bb := byteBuf(0);
  let cnt := readbulkTry(dh, mutBuf(bb));
  let okBulk := cnt >= 1 && byteBufLen(bb) >= 64;
  let dbb := byteBufDrop(bb);
  let cdh := closeTry(dh);
  if !okBulk || cdh != 0 then 18 else

  -- The directory holds one entry, mapped.txt: a regular file with a ten-byte name.
  let nh := opendirAt(lit("."));
  let nb := byteBuf(0);
  let some := readnamesTry(nh, mutBuf(nb));
  let okName := some = 1 && byteBufLen(nb) = 24 && byteBufGet64(nb, 0) = 8 + 256 * 10 && byteBufGet(nb, 8) = 109;
  let rest := readnamesTry(nh, mutBuf(nb));
  let cnh := closeTry(nh);
  let stale := readnamesTry(nh, mutBuf(nb));
  if !okName || rest != 0 || byteBufLen(nb) != 24 || cnh != 0 || stale != 0 then 19 else

  let env := byteBufPush(byteBuf(0), 120);
  let vars := Cli.environ(mutBuf(env));
  if vars != 1 || byteBufLen(env) != 8 || byteBufGet(env, 0) != 120 || byteBufGet(env, 6) != 118 || byteBufGet(env, 7) != 0 then 20 else

  -- A file made just before this program ran is no more than a day old.
  let made := statNew();
  let me := try Io.lstat(lit("mapped.txt"), mutStat(made))
            catch Io.Missing then return 21 catch Io.Denied then return 21 catch Io.Invalid then return 21 catch Io.Failure then return 21;
  let now := Io.now();
  if now < statMtime(made) || now - statMtime(made) > 86400 then 22 else
  let us := Io.nowMicros();
  let us2 := Io.nowMicros();
  if us2 < us || us / 1000000 < now || us / 1000000 - now > 60 then 34 else

  -- Read and write, but not run; search a directory; a link leads to its target; nothing there; no such question.
  let name := lit("mapped.txt");
  if access(Io.cwd, name, 0) != 0 || access(Io.cwd, name, 6) != 0 || access(Io.cwd, name, 1) != 10 || access(Io.cwd, name, 7) != 10 then 23 else
  if access(Io.cwd, lit("."), 1) != 0 || access(Io.cwd, lit("../w3a_link"), 4) != 0 || access(Io.cwd, lit("../w3a_link"), 1) != 10 then 24 else
  if access(Io.cwd, lit("gone"), 4) != 9 || access(Io.cwd, name, 8) != 11 || access(99999999999, name, 4) != 11 then 25 else
  let here := try Io.open(lit("."), Io.O_RDONLY, 0)
              catch Io.Missing then return 99999999999 catch Io.Denied then return 99999999999 catch Io.Invalid then return 99999999999 catch Io.Failure then return 99999999999;
  if access(here, name, 6) != 0 || access(here, name, 1) != 10 then 26 else

  -- "hello-world" from its start, from behind "he", from its last three bytes, and behind its end.
  let f := openRo(name);
  let two := byteBuf(3);
  let was := seekTry(f, 0, 1);
  let r1 := readTry(f, byteBufMut(two, 0, 2));
  let now2 := seekTry(f, 0, 1);
  let on := seekTry(f, 4, 1);
  let r2 := readTry(f, byteBufMutBytes(two));
  let okOn := byteBufGet(two, 0) = 119 && byteBufGet(two, 2) = 114;
  let near := seekTry(f, 1, 0);
  let r3 := readTry(f, byteBufMutBytes(two));
  let okNear := byteBufGet(two, 0) = 101 && byteBufGet(two, 2) = 108;
  let far := seekTry(f, 9, 2);
  let r4 := readTry(f, byteBufMutBytes(two));
  if was != 0 || r1 != 2 || now2 != 2 || on != 6 || r2 != 3 || !okOn then 27 else
  if near != 1 || r3 != 3 || !okNear || far != 20 || r4 != 0 then 28 else
  if seekTry(f, 0, 4) != 911 || seekTry(99999999999, 0, 1) != 911 || seekTry(f, 0, 1) != 20 then 29 else
  -- no hole but the end, and none behind that
  if seekTry(f, 3, 3) != 11 || seekTry(f, 0, 1) != 11 || seekTry(f, 12, 3) < 911 || seekTry(f, 0, 1) != 11 then 30 else 0
'''


def test_wave3a(work):
    wdir = work / 'w3a_sandbox'
    wdir.mkdir()
    (wdir / 'mapped.txt').write_bytes(b'hello-world')
    (wdir / 'mapped.txt').chmod(0o644)
    (work / 'w3a_link').symlink_to('w3a_sandbox/mapped.txt')

    def check_w3a(exe, prefix):
        # `arch` on macOS adds a variable of its own, so set the environment after it.
        env = ['/usr/bin/env', '-i', 'NAME=v'] if prefix else []
        res = subprocess.run([*prefix, *env, str(exe)], cwd=str(wdir), env={'NAME': 'v'}, capture_output=True, text=True)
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
    assert 'fire_os_dir_readnames [standard: runtime/os.c]' in ax.stdout, ax.stdout
    assert 'fire_os_environ [standard: runtime/os.c]' in ax.stdout, ax.stdout
    assert 'fire_os_now [standard: runtime/os.c]' in ax.stdout, ax.stdout
    assert 'fire_os_now_us [standard: runtime/os.c]' in ax.stdout, ax.stdout
    assert 'fire_os_faccessat [standard: runtime/os.c]' in ax.stdout, ax.stdout
    assert 'fire_os_seek [standard: runtime/os.c]' in ax.stdout, ax.stdout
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
  let c3 := axpy2(c2, Float.fromU64(2), 0, 100);
  if byteBufLen(c3) < 32 then (let d6b := byteBufDrop(c3); 47) else
  let t0 := byteBufGet64(c3, 0);
  let t1 := byteBufGet64(c3, 1);
  let t2 := byteBufGet64(c3, 2);
  let t3 := byteBufGet64(c3, 3);
  if t0 != Float.fromU64(21) || t1 != Float.fromU64(42) || t2 != Float.fromU64(63) || t3 != Float.fromU64(84) then (let d6 := byteBufDrop(c3); 48) else
  let c4 := axpy2(c3, Float.fromU64(1), 0, 5);
  if byteBufLen(c4) < 32 then (let d6c := byteBufDrop(c4); 49) else
  let u0 := byteBufGet64(c4, 0);
  let u1 := byteBufGet64(c4, 1);
  let u2 := byteBufGet64(c4, 2);
  let u3 := byteBufGet64(c4, 3);
  let d6 := byteBufDrop(c4);
  if u0 = Float.fromU64(41) && u1 = Float.fromU64(72) && u2 = Float.fromU64(103) && u3 = Float.fromU64(84) then 0 else 50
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


def test_jump_thread_guards(work):
    # Ensure jump-threading never bypasses mutable bounds guards or treats != as =.
    src = '''partial def scan(s: Bytes, i: u64, acc: u64, st: u64) : u64
  requires i <= byteLen(s) && acc < 1000000
:=
  if i >= byteLen(s) then acc else
  if st = 0 then scan(s, i + 1, (acc + byteGet(s, i)) % 1000000, 1)
  else if st = 1 then scan(s, i + 1, (acc + byteGet(s, i) * 2) % 1000000, 0)
  else acc

partial def scanReg(s: Bytes, i: u64, acc: u64, st: u64) : u64
  requires i <= byteLen(s)
:=
  if i >= byteLen(s) then acc else
  if st = 0 then scanReg(s, i + 1, Bit.add(acc, byteGet(s, i)), 1)
  else if st = 1 then scanReg(s, i + 1, Bit.add(acc, Bit.mul(byteGet(s, i), 2)), 0)
  else acc

partial def neqLoop(n: u64, acc: u64, st: u64) : u64
  requires acc < 1000000
:=
  if n = 0 then acc else
  if st != 0 then neqLoop(n - 1, (acc + 10) % 1000000, 0)
  else neqLoop(n - 1, (acc + 1) % 1000000, 1)

partial def copyUnpinned8(a: Bytes, b: Bytes, st: MutBytes, s0: u64, s1: u64, n: u64, k0: u64, k1: u64) : u64
  requires byteLen(a) > 0 && byteLen(b) > 0 && byteLen(st) >= 256 && s0 <= 128 && s1 <= 128 && k0 < 256 && k1 < 256
:=
  if n = 0 then k0 + k1 else
  let w := byteSet64(st, s1 + 8, byteGet64(st, s0 + 8));
  copyUnpinned8(a, b, st, s0, s1, n - 1, byteGet(a, 0), byteGet(b, 0))

partial def main() : u64 :=
  let st := byteBuf(256);
  let st1 := byteBufSet64(st, 5, 305419896);
  let r := copyUnpinned8(lit("x"), lit("y"), byteBufMutBytes(st1), 32, 64, 2, 0, 0);
  let got := byteBufGet64(st1, 9);
  let bad := byteBufGet64(st1, 13);
  let dr := byteBufDrop(st1);
  if scan(lit("abcd"), 0, 0, 0) = 592 && scanReg(lit("abcd"), 0, 0, 0) = 592 && neqLoop(4, 0, 0) = 22 && got = 305419896 && bad = 0 && r = 241 then 0 else 1
'''

    def check_jt(exe, prefix):
        res = subprocess.run([*prefix, str(exe)], capture_output=True, text=True, timeout=10)
        assert res.returncode == 0, f'{prefix} jump-thread guard test failed ({res.returncode}):\n{res.stdout}\n{res.stderr}'

    run_target_variants(work, 'jt_guards', src, check_jt)


BYTEBUF_POOL_PROGRAM = r'''partial def fillPat(b: MutBytes, i: u64, n: u64, v: u64) : u64
  requires n <= byteLen(b) && v < 256
:=
  if i >= n then 0 else
  let _w := byteSet(b, i, v);
  fillPat(b, i + 1, n, v)

partial def allZero(b: Bytes, i: u64, n: u64) : bool
  requires n <= byteLen(b)
:=
  if i >= n then true else
  if byteGet(b, i) != 0 then false else
  allZero(b, i + 1, n)

partial def checkPoolPair(a: u64, b: u64) : bool
  requires a <= 131072 && b <= 131072
:=
  let b1 := byteBuf(a);
  let l1 := byteBufLen(b1);
  let c1 := byteBufCap(b1);
  let z1 := allZero(byteBufBytes(b1), 0, l1);
  let _f1 := fillPat(byteBufMutBytes(b1), 0, l1, 165);
  let lastOk := if l1 = 0 then true else byteBufGet(b1, l1 - 1) = 165;
  let _d1 := byteBufDrop(b1);
  let b2 := byteBuf(b);
  let l2 := byteBufLen(b2);
  let c2 := byteBufCap(b2);
  let z2 := allZero(byteBufBytes(b2), 0, l2);
  let _f2 := fillPat(byteBufMutBytes(b2), 0, l2, 90);
  let _d2 := byteBufDrop(b2);
  l1 = a && c1 >= a && z1 && lastOk && l2 = b && c2 >= b && z2

partial def checkZeroCap() : bool :=
  let d := byteBuf(792);
  let dl := byteBufLen(d);
  let _fd := fillPat(byteBufMutBytes(d), 0, dl, 165);
  let _dd := byteBufDrop(d);
  let z := byteBuf(0);
  let ok0 := byteBufLen(z) = 0;
  let z1 := byteBufPush(z, 165);
  let ok1 := byteBufLen(z1) = 1 && byteBufGet(z1, 0) = 165;
  let _dz := byteBufDrop(z1);
  let n := byteBuf(792);
  let ok2 := byteBufLen(n) = 792 && byteBufCap(n) >= 792 && allZero(byteBufBytes(n), 0, 792);
  let _dn := byteBufDrop(n);
  ok0 && ok1 && ok2

partial def checkGrowTrunc() : bool :=
  let b := byteBuf(16);
  let bl := byteBufLen(b);
  let _fb := fillPat(byteBufMutBytes(b), 0, bl, 165);
  let b1 := byteBufGrow(b, 792);
  let b1l := byteBufLen(b1);
  let ok1 := b1l = 792 && (if b1l >= 16 then byteBufGet(b1, 15) = 165 && allZero(byteBufBytes(b1), 16, 792) else false);
  let _fb1 := fillPat(byteBufMutBytes(b1), 0, b1l, 165);
  let _db1 := byteBufDrop(b1);
  let r := byteBuf(512);
  let ok2 := byteBufLen(r) = 512 && allZero(byteBufBytes(r), 0, 512);
  let r1 := byteBufGrow(r, 1000);
  let r1l := byteBufLen(r1);
  let ok3 := r1l = 1000 && allZero(byteBufBytes(r1), 0, 1000);
  let _fr1 := fillPat(byteBufMutBytes(r1), 0, r1l, 165);
  let r2 := byteBufGrow(r1, 70000);
  let ok4 := byteBufLen(r2) = 70000 && byteBufCap(r2) >= 70000 && allZero(byteBufBytes(r2), 1000, 70000);
  let _dr2 := byteBufDrop(r2);
  let t := byteBuf(792);
  let tl := byteBufLen(t);
  let _ft := fillPat(byteBufMutBytes(t), 0, tl, 165);
  let t1 := byteBufTrunc(t, 4);
  let _dt1 := byteBufDrop(t1);
  let u := byteBuf(792);
  let ok5 := byteBufLen(u) = 792 && allZero(byteBufBytes(u), 0, 792);
  let _du := byteBufDrop(u);
  let s := byteBuf(64);
  let ok6 := byteBufLen(s) = 64 && allZero(byteBufBytes(s), 0, 64);
  let _ds := byteBufDrop(s);
  ok1 && ok2 && ok3 && ok4 && ok5 && ok6

partial def checkOverflow() : bool :=
  let a0 := byteBuf(64); let a1 := byteBuf(64); let a2 := byteBuf(64); let a3 := byteBuf(64);
  let a4 := byteBuf(64); let a5 := byteBuf(64); let a6 := byteBuf(64); let a7 := byteBuf(64);
  let a8 := byteBuf(64); let a9 := byteBuf(64); let a10 := byteBuf(64); let a11 := byteBuf(64);
  let _f0 := fillPat(byteBufMutBytes(a0), 0, 64, 165);
  let _f1 := fillPat(byteBufMutBytes(a1), 0, 64, 165);
  let _f2 := fillPat(byteBufMutBytes(a2), 0, 64, 165);
  let _f3 := fillPat(byteBufMutBytes(a3), 0, 64, 165);
  let _f4 := fillPat(byteBufMutBytes(a4), 0, 64, 165);
  let _f5 := fillPat(byteBufMutBytes(a5), 0, 64, 165);
  let _f6 := fillPat(byteBufMutBytes(a6), 0, 64, 165);
  let _f7 := fillPat(byteBufMutBytes(a7), 0, 64, 165);
  let _f8 := fillPat(byteBufMutBytes(a8), 0, 64, 165);
  let _f9 := fillPat(byteBufMutBytes(a9), 0, 64, 165);
  let _f10 := fillPat(byteBufMutBytes(a10), 0, 64, 165);
  let _f11 := fillPat(byteBufMutBytes(a11), 0, 64, 165);
  let _d0 := byteBufDrop(a0); let _d1 := byteBufDrop(a1); let _d2 := byteBufDrop(a2); let _d3 := byteBufDrop(a3);
  let _d4 := byteBufDrop(a4); let _d5 := byteBufDrop(a5); let _d6 := byteBufDrop(a6); let _d7 := byteBufDrop(a7);
  let _d8 := byteBufDrop(a8); let _d9 := byteBufDrop(a9); let _d10 := byteBufDrop(a10); let _d11 := byteBufDrop(a11);
  let b0 := byteBuf(64); let b1 := byteBuf(64); let b2 := byteBuf(64); let b3 := byteBuf(64);
  let b4 := byteBuf(64); let b5 := byteBuf(64); let b6 := byteBuf(64); let b7 := byteBuf(64);
  let b8 := byteBuf(64); let b9 := byteBuf(64); let b10 := byteBuf(64); let b11 := byteBuf(64);
  let ok := allZero(byteBufBytes(b0), 0, 64) && allZero(byteBufBytes(b1), 0, 64) &&
            allZero(byteBufBytes(b2), 0, 64) && allZero(byteBufBytes(b3), 0, 64) &&
            allZero(byteBufBytes(b4), 0, 64) && allZero(byteBufBytes(b5), 0, 64) &&
            allZero(byteBufBytes(b6), 0, 64) && allZero(byteBufBytes(b7), 0, 64) &&
            allZero(byteBufBytes(b8), 0, 64) && allZero(byteBufBytes(b9), 0, 64) &&
            allZero(byteBufBytes(b10), 0, 64) && allZero(byteBufBytes(b11), 0, 64);
  let _e0 := byteBufDrop(b0); let _e1 := byteBufDrop(b1); let _e2 := byteBufDrop(b2); let _e3 := byteBufDrop(b3);
  let _e4 := byteBufDrop(b4); let _e5 := byteBufDrop(b5); let _e6 := byteBufDrop(b6); let _e7 := byteBufDrop(b7);
  let _e8 := byteBufDrop(b8); let _e9 := byteBufDrop(b9); let _e10 := byteBufDrop(b10); let _e11 := byteBufDrop(b11);
  ok

def openRo(p: Bytes) : u64 uses [Io] :=
  try Io.open(p, Io.O_RDONLY, 0)
  catch Io.Missing then 999999 catch Io.Denied then 999999
  catch Io.Invalid then 999999 catch Io.Failure then 999999

partial def mapFileOrEmpty(fd: u64) : ByteBuf uses [Io] :=
  try Io.mapFile(fd)
  catch Io.Denied then byteBuf(0)
  catch Io.Invalid then byteBuf(0)
  catch Io.Failure then byteBuf(0)

def closeTry(fd: u64) : u64 uses [Io] :=
  try Io.close(fd) catch Io.Invalid then 1 catch Io.Failure then 1

partial def checkMmapDrop() : bool uses [Io] :=
  let fd := openRo(lit("dirty_map.bin"));
  if fd >= 999990 then false else
  let mb := mapFileOrEmpty(fd);
  let ok0 := byteBufLen(mb) = 1024 && byteBufCap(mb) = 0;
  let _dm := byteBufDrop(mb);
  let b := byteBuf(1024);
  let ok1 := byteBufLen(b) = 1024 && byteBufCap(b) >= 1024 && allZero(byteBufBytes(b), 0, 1024);
  let _db := byteBufDrop(b);
  let mb2 := mapFileOrEmpty(fd);
  let _cl := closeTry(fd);
  if byteBufLen(mb2) < 5 then (let _dm2 := byteBufDrop(mb2); false) else
  let mb3 := byteBufTrunc(mb2, 5);
  let mb4 := byteBufPush(mb3, 165);
  let ok2 := byteBufLen(mb4) = 6 && byteBufCap(mb4) >= 6;
  let _dm4 := byteBufDrop(mb4);
  let b2 := byteBuf(64);
  let ok3 := byteBufLen(b2) = 64 && allZero(byteBufBytes(b2), 0, 64);
  let _db2 := byteBufDrop(b2);
  ok0 && ok1 && ok2 && ok3

partial def main() : u64 uses [Io] :=
  if !checkPoolPair(0, 0) then 1 else
  if !checkPoolPair(1, 1) then 2 else
  if !checkPoolPair(7, 7) then 3 else
  if !checkPoolPair(64, 64) then 4 else
  if !checkPoolPair(792, 792) then 5 else
  if !checkPoolPair(65536, 65536) then 6 else
  if !checkPoolPair(65537, 65537) then 7 else
  if !checkPoolPair(131072, 131072) then 8 else
  if !checkPoolPair(1, 7) then 9 else
  if !checkPoolPair(7, 64) then 10 else
  if !checkPoolPair(64, 792) then 11 else
  if !checkPoolPair(792, 65536) then 12 else
  if !checkPoolPair(1, 65536) then 13 else
  if !checkPoolPair(65536, 792) then 14 else
  if !checkPoolPair(792, 64) then 15 else
  if !checkPoolPair(64, 7) then 16 else
  if !checkPoolPair(7, 1) then 17 else
  if !checkPoolPair(65536, 65537) then 18 else
  if !checkPoolPair(65537, 131072) then 19 else
  if !checkPoolPair(131072, 65536) then 20 else
  if !checkZeroCap() then 21 else
  if !checkGrowTrunc() then 22 else
  if !checkOverflow() then 23 else
  if !checkMmapDrop() then 24 else 0
'''


POOL_C_TEST = r'''#include "os.h"
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define CHECK(c) do { if (!(c)) { fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); exit(1); } } while (0)

typedef struct {
    int tid;
    const char *map_path;
} ThreadArg;

static void *thread_worker(void *arg) {
    ThreadArg *ta = (ThreadArg *)arg;
    static const uint64_t sizes[] = {0, 1, 7, 64, 792, 4096, 65536, 65537, 131072};
    enum { NS = sizeof(sizes) / sizeof(sizes[0]), LIVE = 10 };

    /* Verify exact LIFO pooling for this thread independent of other threads. */
    FireByteBuf *saved[8];
    for (int i = 0; i < 8; ++i) {
        saved[i] = fire_os_buf_alloc(128);
        CHECK(saved[i]->len == 128 && saved[i]->cap == 128 && saved[i]->error == 0);
        memset(saved[i]->data, 0xA5, 128);
    }
    FireByteBuf *extra0 = fire_os_buf_alloc(128);
    FireByteBuf *extra1 = fire_os_buf_alloc(128);
    for (int i = 0; i < 8; ++i) CHECK(fire_os_buf_free(saved[i]) == 0);
    /* Pool is now full (8). Overflow frees, plus >65536 / cap==0 / mmap must not disturb saved[0..7]. */
    CHECK(fire_os_buf_free(extra0) == 0);
    CHECK(fire_os_buf_free(extra1) == 0);
    FireByteBuf *big1 = fire_os_buf_alloc(65537);
    memset(big1->data, 0xA5, 65537);
    CHECK(fire_os_buf_free(big1) == 0);
    FireByteBuf *big2 = fire_os_buf_alloc(131072);
    memset(big2->data, 0xA5, 131072);
    CHECK(fire_os_buf_free(big2) == 0);
    FireByteBuf *z = fire_os_buf_alloc(0);
#if FIRE_TEST_REQUIRE_R5
    CHECK(z->len == 0 && z->cap >= 128 && z->data != NULL && z->error == 0);
#else
    CHECK(z->len == 0 && z->error == 0 && (z->cap == 0 ? z->data == NULL : z->data != NULL));
#endif
    CHECK(fire_os_buf_free(z) == 0);

    FireBytes mp = {(const uint8_t *)ta->map_path, (uint64_t)strlen(ta->map_path)};
    FireBuffer *op = fire_os_open(&mp, FIRE_O_RDONLY, 0);
    CHECK(op->words[1] == 0);
    uint64_t fd = op->words[0];
    FireBuffer *mr = fire_os_map_file(fd);
    CHECK(mr->words[1] == 0);
    FireByteBuf *mb = (FireByteBuf *)(uintptr_t)mr->words[0];
    CHECK(mb->len == 1024 && mb->cap == 0 && mb->error == 1024);
    CHECK(fire_os_buf_free(mb) == 0);
    CHECK(fire_os_close(fd) == 0);

    for (int i = 7; i >= 0; --i) {
        FireByteBuf *p = fire_os_buf_alloc(128);
        CHECK(p == saved[i]);
        CHECK(p->len == 128 && p->cap == 128 && p->error == 0);
        for (size_t j = 0; j < 128; ++j) CHECK(p->data[j] == 0);
        saved[i] = p;
    }
    for (int i = 0; i < 8; ++i) CHECK(fire_os_buf_free(saved[i]) == 0);

    /* Concurrent stress across sizes 0..131072 with unique thread/iter fill pattern. */
    for (uint64_t iter = 0; iter < 4000; ++iter) {
        FireByteBuf *live[LIVE];
        uint64_t lsizes[LIVE];
        for (int k = 0; k < LIVE; ++k) {
            uint64_t n = sizes[(iter + (uint64_t)k + (uint64_t)ta->tid) % NS];
            lsizes[k] = n;
            live[k] = fire_os_buf_alloc(n);
            CHECK(live[k]->len == n && live[k]->error == 0);
            if (n == 0) {
                CHECK(live[k]->len == 0 && (live[k]->cap == 0 ? live[k]->data == NULL : live[k]->data != NULL));
            } else {
                CHECK(live[k]->cap >= n && live[k]->data != NULL);
                for (uint64_t j = 0; j < n; ++j) {
                    if (live[k]->data[j] != 0) { fprintf(stderr, "dirty byte tid=%d n=%llu j=%llu\n", ta->tid, (unsigned long long)n, (unsigned long long)j); exit(2); }
                }
                uint8_t pat = (uint8_t)(((ta->tid * 37u) + (uint32_t)iter + (uint32_t)k) | 1u);
                memset(live[k]->data, pat, (size_t)n);
            }
        }
        for (int k = LIVE - 1; k >= 0; --k) {
            uint64_t n = lsizes[k];
            if (n > 0) {
                uint8_t pat = (uint8_t)(((ta->tid * 37u) + (uint32_t)iter + (uint32_t)k) | 1u);
                CHECK(live[k]->data[0] == pat && live[k]->data[n - 1] == pat);
            }
            CHECK(fire_os_buf_free(live[k]) == 0);
        }
    }
    return NULL;
}

int main(int argc, char **argv) {
    CHECK(argc == 2);
    /* Grow reuse on a fresh 64-byte pooled buffer (pool starts empty): 64 -> 128 reallocs and zeroes. */
    FireByteBuf *b_keep = fire_os_buf_alloc(64);
    CHECK(b_keep->len == 64 && b_keep->cap == 64 && b_keep->error == 0);
    memset(b_keep->data, 0xA5, 64);
    CHECK(fire_os_buf_free(b_keep) == 0);
    /* A buffer above 131072 bytes is not kept: b_keep stays the next one. */
    FireByteBuf *b_over = fire_os_buf_alloc(131073);
    memset(b_over->data, 0xA5, 131073);
    CHECK(fire_os_buf_free(b_over) == 0);
    FireByteBuf *b_pop = fire_os_buf_alloc(128);
    CHECK(b_pop == b_keep && b_pop->len == 128 && b_pop->cap == 128 && b_pop->error == 0);
    for (size_t j = 0; j < 128; ++j) CHECK(b_pop->data[j] == 0);
    CHECK(fire_os_buf_free(b_pop) == 0);

    /* Verify 65536 boundary pooling and shrink/grow reuse (cap stays 65536). */
    FireByteBuf *b64k = fire_os_buf_alloc(65536);
    CHECK(b64k == b_pop && b64k->cap == 65536);
    memset(b64k->data, 0xA5, 65536);
    CHECK(fire_os_buf_free(b64k) == 0);
    FireByteBuf *b_small = fire_os_buf_alloc(7);
    CHECK(b_small == b64k && b_small->len == 7 && b_small->cap == 65536 && b_small->error == 0);
    for (size_t j = 0; j < 7; ++j) CHECK(b_small->data[j] == 0);
    b_small = fire_os_buf_grow(b_small, 792);
    for (size_t j = 0; j < 792; ++j) CHECK(b_small->data[j] == 0);
    CHECK(fire_os_buf_free(b_small) == 0);
    FireByteBuf *b_tiny = fire_os_buf_alloc(792);
    CHECK(b_tiny == b64k && b_tiny->cap == 65536);
    for (size_t j = 0; j < 792; ++j) CHECK(b_tiny->data[j] == 0);
    CHECK(fire_os_buf_free(b_tiny) == 0);

    /* 65537 to 131072 bytes: always new zero pages, but kept afterwards; what they held is not seen again. */
    for (uint64_t n = 65537; n <= 131072; n += 65535) {
        FireByteBuf *b_big = fire_os_buf_alloc(n);
        CHECK(b_big != b64k && b_big->len == n && b_big->cap == n && b_big->error == 0);
        for (size_t j = 0; j < n; ++j) CHECK(b_big->data[j] == 0);
        memset(b_big->data, 0xA5, (size_t)n);
        CHECK(fire_os_buf_free(b_big) == 0);
        FireByteBuf *b_again = fire_os_buf_alloc(65536);
        CHECK(b_again == b_big && b_again->len == 65536 && b_again->cap == n && b_again->error == 0);
        for (size_t j = 0; j < 65536; ++j) CHECK(b_again->data[j] == 0);
        b_again = fire_os_buf_grow(b_again, n);
        CHECK(b_again->len == n && b_again->cap == n);
        for (size_t j = 65536; j < n; ++j) CHECK(b_again->data[j] == 0);
        b_big = fire_os_buf_alloc(300000); /* leaves the pool as it is */
        CHECK(fire_os_buf_free(b_again) == 0 && fire_os_buf_free(b_big) == 0);
    }

    /* Four concurrent threads with independent _Thread_local pools. */
    pthread_t th[4];
    ThreadArg args[4];
    for (int i = 0; i < 4; ++i) {
        args[i].tid = i + 1;
        args[i].map_path = argv[1];
        CHECK(pthread_create(&th[i], NULL, thread_worker, &args[i]) == 0);
    }
    for (int i = 0; i < 4; ++i) CHECK(pthread_join(th[i], NULL) == 0);
#if FIRE_TEST_REQUIRE_R5
    /* Round 5: fire_os_buf_fill + fire_os_buf_push64 across cap boundaries. */
    FireByteBuf *f0 = fire_os_buf_fill(0, 0xFF);
    CHECK(f0->len == 0 && f0->error == 0);
    CHECK(fire_os_buf_free(f0) == 0);
    FireByteBuf *f792 = fire_os_buf_fill(792, 255);
    CHECK(f792->len == 792 && f792->cap >= 792 && f792->error == 0);
    for (size_t j = 0; j < 792; ++j) CHECK(f792->data[j] == 255);
    CHECK(fire_os_buf_free(f792) == 0);
    FireByteBuf *f100 = fire_os_buf_fill(100, 0x15a);
    CHECK(f100->len == 100 && f100->cap >= 100 && f100->error == 0);
    for (size_t j = 0; j < 100; ++j) CHECK(f100->data[j] == 0x5a);
    CHECK(fire_os_buf_free(f100) == 0);
    uint64_t bnds[] = {0, 7, 8, 63, 64, 65, 792};
    for (size_t bi = 0; bi < sizeof(bnds) / sizeof(bnds[0]); ++bi) {
        FireByteBuf *pb = fire_os_buf_fill(bnds[bi], 0x33);
        uint64_t want_w = 0x1122334455667788ULL ^ (uint64_t)bi;
        pb = fire_os_buf_push64(pb, want_w);
        CHECK(pb->len == bnds[bi] + 8 && pb->cap >= bnds[bi] + 8 && pb->error == 0);
        for (size_t j = 0; j < bnds[bi]; ++j) CHECK(pb->data[j] == 0x33);
        uint64_t got_w = 0;
        memcpy(&got_w, pb->data + bnds[bi], 8);
        CHECK(got_w == want_w);
        CHECK(fire_os_buf_free(pb) == 0);
    }
#endif
#if FIRE_TEST_REQUIRE_R7
    /* Round 7: fire_os_buf_reserve (warm inline hit, cold realloc, mmap copy-on-reserve, len preservation). */
    FireByteBuf *rb = fire_os_buf_alloc(64);
    uint64_t rb_cap = rb->cap;
    CHECK(rb_cap >= 64);
    memset(rb->data, 0x42, 64);
    rb->len = 16;
    uint8_t *old_ptr = rb->data;
    rb = fire_os_buf_reserve(rb, 32);
    CHECK(rb->data == old_ptr && rb->len == 16 && rb->cap == rb_cap && rb->error == 0);
    for (size_t j = 0; j < 16; ++j) CHECK(rb->data[j] == 0x42);
    uint64_t grow_req = rb_cap + 512;
    rb = fire_os_buf_reserve(rb, grow_req);
    CHECK(rb->len == 16 && rb->cap >= grow_req && rb->error == 0);
    for (size_t j = 0; j < 16; ++j) CHECK(rb->data[j] == 0x42);
    CHECK(fire_os_buf_free(rb) == 0);

    FireBytes rmp = {(const uint8_t *)argv[1], (uint64_t)strlen(argv[1])};
    FireBuffer *rop = fire_os_open(&rmp, FIRE_O_RDONLY, 0);
    CHECK(rop->words[1] == 0);
    uint64_t rfd = rop->words[0];
    FireBuffer *rmr = fire_os_map_file(rfd);
    CHECK(rmr->words[1] == 0);
    FireByteBuf *rmb = (FireByteBuf *)(uintptr_t)rmr->words[0];
    CHECK(rmb->len == 1024 && rmb->cap == 0 && rmb->error == 1024);
    /* room for nothing is there already: the mapping stays, as in the generated code, which does not call at all then */
    rmb = fire_os_buf_reserve(rmb, 0);
    CHECK(rmb->len == 1024 && rmb->cap == 0 && rmb->error == 1024);
    for (size_t j = 0; j < 1024; ++j) CHECK(rmb->data[j] == 0xA5);
    rmb = fire_os_buf_reserve(rmb, 2048);
    CHECK(rmb->len == 1024 && rmb->error == 0 && rmb->cap >= 2048);
    for (size_t j = 0; j < 1024; ++j) CHECK(rmb->data[j] == 0xA5);
    CHECK(fire_os_buf_free(rmb) == 0);
    CHECK(fire_os_close(rfd) == 0);
#endif
    return 0;
}
'''

R5_BYTEBUF_PROGRAM = r'''
partial def allEq(b: Bytes, i: u64, n: u64, v: u64) : bool
  requires n <= byteLen(b) && v < 256
:=
  if i >= n then true else
  if byteGet(b, i) != v then false else
  allEq(b, i + 1, n, v)

partial def fillPat(b: MutBytes, i: u64, n: u64, v: u64) : u64
  requires n <= byteLen(b) && v < 256
:=
  if i >= n then 0 else
  let _w := byteSet(b, i, v);
  fillPat(b, i + 1, n, v)

partial def pushMany64(b: ByteBuf, i: u64, n: u64) : ByteBuf
  requires n <= 1024
:=
  if i >= n || byteBufLen(b) > 17592186044408 then b else
  let w := Bit.add(72623859790382848, i);
  pushMany64(byteBufPush64(b, w), Bit.add(i, 1), n)

partial def verifyMany64(b: Bytes, i: u64, n: u64) : bool
  requires n <= 1024 && byteLen(b) = n * 8
:=
  if i >= n then true else
  let want := Bit.add(72623859790382848, i);
  if byteGet64(b, Bit.shl(i, 3)) != want then false else
  verifyMany64(b, Bit.add(i, 1), n)

partial def get64At(b: Bytes, off: u64) : u64 :=
  if byteLen(b) < 8 || off > Bit.sub(byteLen(b), 8) then 0 else byteGet64(b, off)

partial def checkR5ZeroReuse() : bool :=
  let d := byteBuf(792);
  let _fd := fillPat(byteBufMutBytes(d), 0, 792, 165);
  let _dd := byteBufDrop(d);
  let z0 := byteBuf(0);
  let ok0 := byteBufLen(z0) = 0 && byteBufCap(z0) >= 792;
  let z1 := byteBufPush(z0, 90);
  let z2 := byteBufPush64(z1, 1234605616436508552);
  let ok1 := byteBufLen(z2) = 9 && byteBufGet(z2, 0) = 90 && get64At(byteBufBytes(z2), 1) = 1234605616436508552;
  let _dz := byteBufDrop(z2);
  ok0 && ok1

partial def checkR5Fill() : bool :=
  let d := byteBuf(792);
  let _fd := fillPat(byteBufMutBytes(d), 0, 792, 165);
  let _dd := byteBufDrop(d);
  let a := byteBufFill(792, 255);
  let ok1 := byteBufLen(a) = 792 && byteBufCap(a) >= 792 && allEq(byteBufBytes(a), 0, 792, 255);
  let _da := byteBufDrop(a);
  let b := byteBufFill(100, 90);
  let ok2 := byteBufLen(b) = 100 && byteBufCap(b) >= 100 && allEq(byteBufBytes(b), 0, 100, 90);
  let _db := byteBufDrop(b);
  let c := byteBufFill(0, 255);
  let ok3 := byteBufLen(c) = 0;
  let _dc := byteBufDrop(c);
  let e := byteBufFill(16, 346);
  let ok4 := byteBufLen(e) = 16 && allEq(byteBufBytes(e), 0, 16, 90);
  let _de := byteBufDrop(e);
  ok1 && ok2 && ok3 && ok4

partial def checkR5Push64Grow() : bool :=
  let b0 := pushMany64(byteBuf(0), 0, 200);
  let ok1 := byteBufLen(b0) = 1600 && byteBufCap(b0) >= 1600 && verifyMany64(byteBufBytes(b0), 0, 200);
  let _db0 := byteBufDrop(b0);
  let full := byteBufFill(792, 51);
  let g := byteBufPush64(full, 18364758544493064720);
  let ok2 := byteBufLen(g) = 800 && byteBufCap(g) >= 800 &&
             allEq(byteBufBytes(g), 0, 792, 51) &&
             get64At(byteBufBytes(g), 792) = 18364758544493064720;
  let _dg := byteBufDrop(g);
  let u0 := byteBufPush(byteBuf(0), 171);
  let u1 := byteBufPush64(u0, 1147797409030816545);
  let ok3 := byteBufLen(u1) = 9 && byteBufGet(u1, 0) = 171 && get64At(byteBufBytes(u1), 1) = 1147797409030816545;
  let _du := byteBufDrop(u1);
  ok1 && ok2 && ok3

partial def main() : u64 :=
  if !checkR5ZeroReuse() then 1 else
  if !checkR5Fill() then 2 else
  if !checkR5Push64Grow() then 3 else 0
'''


def test_r5_bytebuf(work):
    def check_r5(exe, prefix):
        res = subprocess.run([*prefix, str(exe)], capture_output=True, text=True)
        assert res.returncode == 0, f'{prefix} r5_bytebuf failed ({res.returncode}):\n{res.stdout}\n{res.stderr}'

    run_target_variants(work, 'r5_bytebuf', R5_BYTEBUF_PROGRAM, check_r5)

    r5_path = work / 'r5_bytebuf-host.fire'
    ax = run_firec(['--axioms', str(r5_path)])
    assert ax.returncode == 0, f'r5_bytebuf --axioms failed:\n{ax.stderr}\n{ax.stdout}'
    for sym in ('fire_os_buf_fill', 'fire_os_buf_push64'):
        assert re.search(rf'{sym}.*standard:\s*runtime/os\.c', ax.stdout), (
            f'missing standard runtime/os.c classification for {sym}:\n{ax.stdout}'
        )


R7_SLICE_RESERVE_PROGRAM = r'''
partial def allEq(b: Bytes, i: u64, n: u64, v: u64) : bool
  requires n <= byteLen(b) && v < 256
:=
  if i >= n then true else
  if byteGet(b, i) != v then false else
  allEq(b, i + 1, n, v)

def lookupByWord(rows: Bytes, parent: Bytes, count: u64) : u64
  requires count >= 1 && count <= 268435455
    && byteLen(rows) = 32
    && byteLen(parent) = count * 8
    && bytesWordsLt(rows, count)
:=
  let v := byteGet64(rows, 8);
  byteGet64(parent, Bit.shl(v, 3))

def openRoR7(p: Bytes) : u64 uses [Io] :=
  try Io.open(p, Io.O_RDONLY, 0)
  catch Io.Missing then 999999 catch Io.Denied then 999999
  catch Io.Invalid then 999999 catch Io.Failure then 999999

partial def mapFileR7(fd: u64) : ByteBuf uses [Io] :=
  try Io.mapFile(fd)
  catch Io.Denied then byteBuf(0)
  catch Io.Invalid then byteBuf(0)
  catch Io.Failure then byteBuf(0)

def closeR7(fd: u64) : u64 uses [Io] :=
  try Io.close(fd) catch Io.Invalid then 1 catch Io.Failure then 1

def checkLt(s: Bytes, lim: u64) : bool := bytesWordsLt(s, lim)

def callLookup(rows: Bytes, parent: Bytes, count: u64) : bool
  requires count >= 1 && count <= 268435455 && byteLen(rows) = 32 && byteLen(parent) = count * 8
:=
  if bytesWordsLt(rows, count) then lookupByWord(rows, parent, count) = 777 else false

def checkBytesWordsLt() : u64 :=
  let e := byteBuf(0);
  if !checkLt(byteBufBytes(e), 0) || !checkLt(byteBufBytes(e), 10) then (let _d := byteBufDrop(e); 1) else
  let _de := byteBufDrop(e);
  let u7 := byteBuf(7);
  let u9 := byteBuf(9);
  let u15 := byteBuf(15);
  let unOk := !checkLt(byteBufBytes(u7), 100) &&
              !checkLt(byteBufBytes(u9), 100) &&
              !checkLt(byteBufBytes(u15), 100);
  let _d7 := byteBufDrop(u7);
  let _d9 := byteBufDrop(u9);
  let _d15 := byteBufDrop(u15);
  if !unOk then 2 else
  let okb := byteBufSet64(byteBufSet64(byteBufSet64(byteBuf(24), 0, 0), 1, 1), 2, 99);
  let badEq := !checkLt(byteBufBytes(okb), 99);
  let goodLt := checkLt(byteBufBytes(okb), 100);
  let _dok := byteBufDrop(okb);
  if !badEq || !goodLt then 3 else
  let cross := byteBufSet64(byteBufSet64(byteBuf(16), 0, 0), 1, 1);
  let crossOk := checkLt(byteBufBytes(cross), 256);
  let _dc := byteBufDrop(cross);
  if !crossOk then 4 else
  let rows := byteBufSet64(byteBufSet64(byteBufSet64(byteBufSet64(byteBuf(32), 0, 0), 1, 2), 2, 1), 3, 0);
  let par := byteBufSet64(byteBufFill(32, 0), 2, 777);
  let z3Ok := callLookup(byteBufBytes(rows), byteBufBytes(par), 4);
  let _dr := byteBufDrop(rows);
  let _dp := byteBufDrop(par);
  if !z3Ok then 5 else 0

partial def checkReserveHeap() : u64 :=
  let warm := byteBuf(792);
  let _dw := byteBufDrop(warm);
  let z0 := byteBufReserve(byteBuf(0), 128);
  let okWarm := byteBufLen(z0) = 0 && byteBufCap(z0) >= 792;
  let _dz0 := byteBufDrop(z0);
  if !okWarm then 10 else
  let c0 := byteBufReserve(byteBuf(0), 2048);
  let okCold := byteBufLen(c0) = 0 && byteBufCap(c0) >= 2048;
  let _dc0 := byteBufDrop(c0);
  if !okCold then 11 else
  let f0 := byteBufFill(16, 65);
  let f1 := byteBufReserve(f0, 512);
  let okLen := byteBufLen(f1) = 16 && byteBufCap(f1) >= 512 && allEq(byteBufBytes(f1), 0, 16, 65);
  let f2 := byteBufReserve(f1, 0);
  let okZero := byteBufLen(f2) = 16 && byteBufCap(f2) >= 512 && allEq(byteBufBytes(f2), 0, 16, 65);
  let _df := byteBufDrop(f2);
  if !okLen || !okZero then 12 else 0

partial def checkReserveMmap() : u64 uses [Io] :=
  let fd := openRoR7(lit("mapped_r7.txt"));
  if fd >= 999990 then 20 else
  let mb := mapFileR7(fd);
  let _cl := closeR7(fd);
  if byteBufLen(mb) != 11 || byteBufCap(mb) != 0 then (let _d := byteBufDrop(mb); 21) else
  let mr := byteBufReserve(mb, 64);
  let okHdr := byteBufLen(mr) = 11 && byteBufCap(mr) >= 64 &&
               byteBufGet(mr, 0) = 104 && byteBufGet(mr, 10) = 100;
  let mp := byteBufPush(mr, 33);
  let okPush := okHdr && byteBufLen(mp) = 12 && byteBufGet(mp, 11) = 33;
  let _dm := byteBufDrop(mp);
  if !okPush then 22 else 0

partial def main() : u64 uses [Io] :=
  let r1 := checkBytesWordsLt();
  if r1 != 0 then r1 else
  let r2 := checkReserveHeap();
  if r2 != 0 then r2 else
  checkReserveMmap()
'''

R7_NEG_UNALIGNED = r'''def badUnaligned(s: Bytes, par: Bytes, count: u64) : u64
  requires count >= 1 && count <= 268435455
    && byteLen(s) = 16
    && byteLen(par) = count * 8
    && bytesWordsLt(s, count)
:=
  let v := byteGet64(s, 1);
  byteGet64(par, Bit.shl(v, 3))
'''

R7_NEG_MISSING_PRED = r'''def badMissingPred(s: Bytes, par: Bytes, count: u64) : u64
  requires count >= 1 && count <= 268435455
    && byteLen(s) = 32
    && byteLen(par) = count * 8
:=
  let v := byteGet64(s, 8);
  byteGet64(par, Bit.shl(v, 3))
'''


def test_r7_slice_and_reserve(work):
    rdir = work / 'r7_sandbox'
    rdir.mkdir()
    (rdir / 'mapped_r7.txt').write_bytes(b'hello-world')

    def check_r7(exe, prefix):
        res = subprocess.run([*prefix, str(exe)], cwd=str(rdir), capture_output=True, text=True)
        assert res.returncode == 0, f'{prefix} r7_slice_reserve failed ({res.returncode}):\n{res.stdout}\n{res.stderr}'

    run_target_variants(work, 'r7_slice_reserve', R7_SLICE_RESERVE_PROGRAM, check_r7)

    r7_path = work / 'r7_slice_reserve-host.fire'
    ax = run_firec(['--axioms', str(r7_path)])
    assert ax.returncode == 0, f'r7_slice_reserve --axioms failed:\n{ax.stderr}\n{ax.stdout}'
    assert re.search(r'fire_os_buf_reserve.*standard:\s*runtime/os\.c', ax.stdout), (
        f'missing standard runtime/os.c classification for fire_os_buf_reserve:\n{ax.stdout}'
    )

    for label, bad_src in (
        ('r7_neg_unaligned', R7_NEG_UNALIGNED),
        ('r7_neg_missing_pred', R7_NEG_MISSING_PRED),
    ):
        bp = work / f'{label}.fire'
        bp.write_text(bad_src)
        res = run_firec(['check', str(bp)])
        assert res.returncode != 0, f'{label} unexpectedly passed Z3 check!'
        assert 'cannot prove' in (res.stderr + res.stdout).lower(), (
            f'{label} failed for unexpected reason:\n{res.stderr}\n{res.stdout}'
        )


def test_bytebuf_pool(work, require_r5=False, require_r7=False):
    pdir = work / 'pool_sandbox'
    pdir.mkdir()
    map_path = pdir / 'dirty_map.bin'
    map_path.write_bytes(b'\xA5' * 1024)

    def check_pool(exe, prefix):
        res = subprocess.run([*prefix, str(exe)], cwd=str(pdir), capture_output=True, text=True)
        assert res.returncode == 0, f'{prefix} bytebuf_pool failed ({res.returncode}):\n{res.stdout}\n{res.stderr}'

    run_target_variants(work, 'bytebuf_pool', BYTEBUF_POOL_PROGRAM, check_pool)

    cc = shutil.which('clang') or shutil.which('cc')
    if cc and os.name == 'posix':
        c_src = work / 'test_pool_mt.c'
        c_exe = work / 'test_pool_mt'
        c_src.write_text(POOL_C_TEST)
        res = subprocess.run(
            [cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pthread',
             f'-DFIRE_TEST_REQUIRE_R5={1 if require_r5 else 0}',
             f'-DFIRE_TEST_REQUIRE_R7={1 if require_r7 else 0}',
             '-I', str(ROOT / 'runtime'), str(ROOT / 'runtime' / 'os.c'), str(c_src), '-o', str(c_exe)],
            capture_output=True, text=True,
        )
        assert res.returncode == 0, f'pool C test compile failed:\n{res.stderr}'
        run = subprocess.run([str(c_exe), str(map_path)], capture_output=True, text=True)
        assert run.returncode == 0, f'pool C test failed ({run.returncode}):\n{run.stderr}'
        # The C test of the whole shim, with the C library of this host and, on Linux, the static one of Zig.
        compilers = [[cc]]
        if sys.platform == 'linux' and shutil.which('zig') and platform.machine() in ('x86_64', 'aarch64'):
            compilers.append(['zig', 'cc', '-target', f'{platform.machine()}-linux-musl'])
        for compiler in compilers:
            exe = work / 'check_os_runtime'
            res = subprocess.run(
                [*compiler, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pthread', str(ROOT / 'runtime' / 'os.c'),
                 str(ROOT / 'runtime' / 'float.c'), str(ROOT / 'bench' / 'check_os_runtime.c'), '-lm', '-o', str(exe)],
                capture_output=True, text=True,
            )
            assert res.returncode == 0, f'{compiler[0]}: check_os_runtime.c does not compile:\n{res.stderr}'
            run = subprocess.run([str(exe)], cwd=str(work), capture_output=True, text=True)
            assert run.returncode == 0, f'{compiler[0]}: check_os_runtime.c failed ({run.returncode}):\n{run.stdout}{run.stderr}'


WINDOWS_METADATA_PROGRAM = r'''def main() : u64 uses [Io] :=
  let path := byteBuf(1);
  let resolved := try Io.realpath(lit("data.txt"), mutBuf(path))
                  catch Io.Missing then return 1 catch Io.Denied then return 2
                  catch Io.Invalid then return 3 catch Io.Failure then return 4;
  if resolved != 0 || byteBufLen(path) <= 8 then 5 else
  let st := statNew();
  let rc := try Io.lstat(byteBufBytes(path), mutStat(st))
            catch Io.Missing then return 6 catch Io.Denied then return 7
            catch Io.Invalid then return 8 catch Io.Failure then return 9;
  if rc != 0 || statSize(st) != 5 || statKind(st) != 8 then 10 else
  if statMtime(st) != 1600000002 || statMtimeNsec(st) != 125000000 then 11 else
  if statAtimeNsec(st) >= 1000000000 || statCtimeNsec(st) >= 1000000000 then 12 else
  let missing := try Io.realpath(lit("missing.txt"), mutBuf(path))
                 catch Io.Missing then 1 catch Io.Denied then 2 catch Io.Invalid then 3 catch Io.Failure then 4;
  if missing = 1 && byteBufLen(path) = 0 then 0 else 13
'''


def windows_runtime(folder, build):
    """Cross-link on the POSIX builder and require the native Windows runner's exact results."""
    # POSIX shell, symlink permissions, assembly and --axioms checks stay on their own hosts.
    # Each case gets a private directory, in particular Dir.readnames must see exactly one name.
    cases = [
        ('clock', (ROOT / 'tests/language/programs/clock.fire').read_text(), {}, [([], 0, b'forward\n')]),
        ('cli', CLI_PROGRAM, {}, [([], 0, b'no-args\n'), (['hello'], 1, b'hello\n'),
                                 (['exit2'], 2, b'exit2\n'), (['one', 'two'], 0, b'two\n')]),
        ('partial', PARTIAL_CLI_PROGRAM, {}, [([], 0, b'partial-ok\n'), (['x'], 7, b'partial-ok\n')]),
        ('float', BYTEBUF_FLOAT_PROGRAM, {}, [([], 0, b'-7.875|43.25|\n')]),
        ('parfor', PARFOR_OS_PROGRAM, {'data.txt': b'12345'}, [([], 0, b'')]),
        ('metadata', WINDOWS_METADATA_PROGRAM, {'data.txt': b'12345'}, [([], 0, b'')]),
        ('wait', WAIT_OS_PROGRAM, {'one': b''}, [([], 0, b'')]),
        ('r5', R5_BYTEBUF_PROGRAM, {}, [([], 0, b'')]),
        ('r7', R7_SLICE_RESERVE_PROGRAM, {'mapped_r7.txt': b'hello-world'}, [([], 0, b'')]),
    ]
    if build:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as td:
            for cpu in ('x64', 'arm64'):
                for name, src, _, _ in cases:
                    exe = build_exe(Path(td), f'{name}-{cpu}.exe', src, target=f'windows-{cpu}')
                    shutil.copyfile(exe, folder / exe.name)
        return
    if os.name != 'nt':
        raise SystemExit('--run-windows requires a Windows host')
    cpu = {'amd64': 'x64', 'arm64': 'arm64'}[platform.machine().lower()]
    for name, _, fixtures, trials in cases:
        exe = folder.resolve() / f'{name}-{cpu}.exe'
        with tempfile.TemporaryDirectory() as td:
            for file, contents in fixtures.items():
                (Path(td) / file).write_bytes(contents)
            if name == 'metadata':
                os.utime(Path(td) / 'data.txt', ns=(1_500_000_001_000_000_000, 1_600_000_002_125_000_000))
            for args, status, stdout in trials:
                result = subprocess.run([exe, *args], cwd=td, capture_output=True, timeout=60)
                assert (result.returncode, result.stdout, result.stderr) == (status, stdout, b''), result
        print(f'PASS: Windows {cpu} {name}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--require-r5', action='store_true',
                        help='Strictly test Round 5 byteBuf(0) warm-pool reuse, byteBufFill, and inline byteBufPush64.')
    parser.add_argument('--require-r7', action='store_true',
                        help='Strictly test Round 7 bytesWordsLt (incl. Z3 erasure & negative rejections) and byteBufReserve.')
    windows = parser.add_mutually_exclusive_group()
    windows.add_argument('--build-windows', type=Path, help='cross-build the native Windows cases in DIR')
    windows.add_argument('--run-windows', type=Path, help='run the checked programs built by --build-windows')
    args = parser.parse_args()
    if args.build_windows or args.run_windows:
        return windows_runtime(args.build_windows or args.run_windows, bool(args.build_windows))
    assert r'''a\nb\tc\rd\\e\"f\0g''' != ''
    (ROOT / '.fire-build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='fire-os-test-') as td:
        work = Path(td)
        parts = [test_clock, test_cli_entrypoints, test_io_dir_stat, test_bytebuf_lit_float,
                 lambda work: test_bytebuf_pool(work, require_r5=args.require_r5, require_r7=args.require_r7)]
        if args.require_r5:
            parts.append(test_r5_bytebuf)
        if args.require_r7:
            parts.append(test_r7_slice_and_reserve)
        parts += [test_wave3a, test_wave3b, test_jump_thread_guards, test_wave3c, test_wave3d, test_parfor_os, test_wait_with_os, test_proc,
                  lambda work: test_negative_cases(), lambda work: test_operation_numbers(), lambda work: test_target_constant(), test_axioms]
        # Every part runs: one that fails must not hide what a later one would find.
        failures = 0
        linux_ok = False
        for part in [*parts, test_linux_cross_builds]:
            try:
                linux_ok = part(work)
            except Exception:
                failures += 1
                traceback.print_exc()
        if failures:
            sys.exit(f'FAIL: {failures} of {len(parts) + 1} parts of the OS runtime suite')
    rosetta_msg = ', macos-x64 Rosetta' if (
        platform.system() == 'Darwin' and platform.machine() == 'arm64'
    ) else ''
    linux_msg = ', linux-x64 + linux-arm64 cross-links' if linux_ok else ''
    r5_msg = ', R5 byteBuf(0)/Fill/Push64' if args.require_r5 else ''
    r7_msg = ', R7 bytesWordsLt/Reserve' if args.require_r7 else ''
    print(f'PASS: pure-Fire OS runtime suite (Cli, Io, Dir, Proc, ByteBuf, Stat, lit, Float, parFor, negative checks, --axioms{rosetta_msg}{linux_msg}{r5_msg}{r7_msg})')


if __name__ == '__main__':
    main()
