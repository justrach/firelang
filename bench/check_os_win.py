#!/usr/bin/env python3
"""Check the buffers and Io.mapFile of runtime/os_win.c on Linux and macOS. The file is compiled unchanged over bench/os_win_mock.h,
in which a page without access follows each view and a mapping can be refused. A driver and a checked Fire program run
every buffer operation on views, after buffers that were freed and without. Mutants of os_win.c and the shared buffer code in os.h have to be noticed.

`--build DIR` links the Fire program for Windows with Zig, on any host, and `--run DIR` runs it on Windows."""
import argparse
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'

# What holds for a buffer: a block has room for len bytes, a view has no capacity, so that compiled code, which
# looks at cap only, never writes behind it.
DRIVER = r'''
#include "os_win.c"
#include <assert.h>
#include <fcntl.h>
static uint8_t byte_at(uint64_t i) { return (uint8_t)(i * 37 + i / 251 + 5); }
static void holds(const FireByteBuf *b) {
    if (b->error) assert(!b->cap && b->len <= b->error && mock.views == 1); else assert(b->len <= b->cap && !mock.views);
}
static void nothing_left(void) { /* each buffer of the pool is a header and a block */
    assert(!mock.handles && !mock.views); assert(mock.blocks == 2 * (long)g_pool.n);
}
static FireByteBuf *push(FireByteBuf *b, uint8_t v) { /* as compiled code does it */
    if (b->len + 1 > b->cap) return fire_os_buf_push(b, v);
    b->data[b->len++] = v; return b;
}
static void freed(uint64_t n, int count) {
    FireByteBuf *b[8]; for (int i = 0; i < count; ++i) b[i] = push(fire_os_buf_alloc(n), 1);
    for (int i = 0; i < count; ++i) fire_os_buf_free(b[i]);
}
static void file(uint64_t n) {
    int fd = open("file", O_RDWR | O_CREAT | O_TRUNC, 0600); assert(fd >= 0 && dup2(fd, 0) == 0); if (fd) close(fd);
    for (uint64_t i = 0; i < n; ++i) { uint8_t c = byte_at(i); assert(write(0, &c, 1) == 1); }
}
enum { NOTHING, RESERVE_0, RESERVE_HALF, RESERVE_LEN, RESERVE_MORE, RESERVE_FAR, GROW, APPEND, PUSH, PUSH64, SET, HALF_PUSH, NONE_PUSH, HALF_RESERVE, COPY, OPS };
static void one(uint64_t n, int op) {
    FireBuffer *r = fire_os_map_file(0); assert(!r->words[1]);
    FireByteBuf *b = (FireByteBuf *)(uintptr_t)r->words[0];
    assert(b->len == n && b->error == n && (!n || !b->cap)); holds(b);
    uint64_t kept = n, room = 0; uint8_t extra[8] = {9, 8, 7, 6, 5, 4, 3, 2}; uint64_t word, more = 0; memcpy(&word, extra, 8);
    switch (op) {
        case RESERVE_0: fire_os_buf_reserve(b, 0); assert(!n || b->error == n); break;
        case RESERVE_HALF: fire_os_buf_reserve(b, room = n / 2); break;
        case RESERVE_LEN: fire_os_buf_reserve(b, room = n); break;
        case RESERVE_MORE: fire_os_buf_reserve(b, room = n + 1); break;
        case RESERVE_FAR: fire_os_buf_reserve(b, room = 5 * n + 300); break;
        case GROW: fire_os_buf_grow(b, n + 6); memset(extra, 0, 8); more = 6; break;
        case APPEND: fire_os_buf_append(b, &(FireBytes){extra, 5}); more = 5; break;
        case PUSH: for (; more < 8; ++more) { push(b, extra[more]); holds(b); } break;
        case PUSH64: fire_os_buf_push64(b, word); more = 8; break;
        case SET: if (n) { b->data[n - 1] = 77; assert(b->data[n - 1] == 77); b->data[n - 1] = byte_at(n - 1); } break; /* a view can be written */
        case HALF_PUSH: b->len = kept = n / 2; push(b, extra[0]); more = 1; break;
        case NONE_PUSH: b->len = kept = 0; push(b, extra[0]); more = 1; break;
        case HALF_RESERVE: b->len = kept = n / 2; fire_os_buf_reserve(b, room = n / 4); break;
        case COPY: if (n > 8) { fire_os_buf_copy(b, n - 8, &(FireBytes){extra, 8}, 0, 8); kept = n - 8; b->len = kept; push(b, extra[0]); more = 1; } break;
    }
    holds(b); assert(b->len == kept + more && (!room || b->cap >= room));
    for (uint64_t i = 0; i < kept; ++i) assert(b->data[i] == byte_at(i));
    if (more) assert(!memcmp(b->data + kept, extra, more));
    fire_os_buf_free(b); nothing_left();
}
static void check_pool(void) {
    FireByteBuf *b = fire_os_buf_fill(65536, 0x1ab);
    assert(b->len == 65536 && b->cap == 65536 && !b->error);
    for (uint64_t i = 0; i < b->len; ++i) assert(b->data[i] == 0xab);
    fire_os_buf_free(b);
    FireByteBuf *next = fire_os_buf_alloc(65536);
    assert(next == b && next->len == 65536 && !next->error);
    for (uint64_t i = 0; i < next->len; ++i) assert(!next->data[i]);
    fire_os_buf_free(next);
    nothing_left();
}
int main(void) {
    check_pool();
    static const uint64_t sizes[] = {0, 1, 10, 4095, 4096, 4097, 8192, 65536, 70000}, before[] = {0, 100, 8000, 60000};
    for (int s = 0; s < 9; ++s) {
        file(sizes[s]);
        for (int k = 0; k < 4; ++k) for (int op = 0; op < OPS; ++op) { freed(before[k], k == 3 ? 8 : k); nothing_left(); one(sizes[s], op); }
        for (int k = 0; k < 4 && sizes[s]; ++k) for (int view = 0; view < 2; ++view) {
            freed(before[k], k); mock.refuse_mapping = !view; mock.refuse_view = view;
            assert(fire_os_map_file(0)->words[1] == FIRE_OS_ERR_FAILURE); nothing_left(); mock.refuse_mapping = mock.refuse_view = 0;
        }
    }
    int p[2]; assert(!pipe(p) && dup2(p[0], 0) == 0); assert(fire_os_map_file(0)->words[1] == FIRE_OS_ERR_INVALID); nothing_left();
    assert(fire_os_map_file(9)->words[1] == FIRE_OS_ERR_INVALID); nothing_left(); return 0;
}
'''

# The file is stdin. The status says which step went wrong; after the first line a freed buffer waits for the next owner.
PROGRAM = '''
partial def mapped(fd: u64) : ByteBuf uses [Io] :=
  try Io.mapFile(fd) catch Io.Denied then byteBuf(0) catch Io.Invalid then byteBuf(0) catch Io.Failure then byteBuf(0)
partial def pushes(b: ByteBuf, n: u64) : ByteBuf := if n = 0 || byteBufLen(b) > 99999 then b else pushes(byteBufPush(b, n % 256), n - 1)
partial def main() : u64 uses [Io] :=
  let d := byteBufDrop(byteBufPush(byteBuf(8000), 1));
  let b := mapped(Io.stdin);
  let n := byteBufLen(b);
  let k := byteBufCap(b);
  if n != 4096 then (let e := byteBufDrop(b); 2) else
  let c := byteBufPush(b, 33);
  if k != 0 || byteBufLen(c) != 4097 || byteBufGet(c, 4096) != 33 || byteBufGet(c, 4095) != 120 then (let e := byteBufDrop(c); 3) else
  let e := byteBufDrop(c);
  let f := pushes(mapped(Io.stdin), 5000);
  let ok := byteBufLen(f) = 9096 && byteBufGet(f, 0) = 120 && byteBufGet(f, 4096) = 5000 % 256 && byteBufGet(f, 9095) = 1;
  let g := byteBufDrop(f);
  if ok then 0 else 4
'''

HEADER = 'size.QuadPart ? calloc(1, sizeof(FireByteBuf)) : fire_os_buf_alloc(0)'
# what goes wrong, the text in either runtime file, the text instead of it
MUTATIONS = [
    ('the largest reusable block is missed', 'len <= BUF_REUSE_LIMIT && pl->n', 'len < BUF_REUSE_LIMIT && pl->n'),
    ('a pooled block keeps old bytes', 'memset(b->data, v, (size_t)len);', 'if (v) memset(b->data, v, (size_t)len);'),
    ('the header of a view comes from the pool', HEADER, 'fire_os_buf_alloc(0)'),
    ('a view has a capacity', 'b->len = b->error = size.QuadPart;', 'b->cap = b->len = b->error = size.QuadPart;'),
    ('a refused mapping leaves a header', '{ free(b); CloseHandle(h); return failure(); }', '{ CloseHandle(h); return failure(); }'),
    ('a refused mapping leaves a handle', '{ free(b); CloseHandle(h); return failure(); }', '{ free(b); return failure(); }'),
    ('a view leaves the handle of its mapping', 'size.QuadPart); CloseHandle(map); }', 'size.QuadPart); }'),
    ('room for less than a view holds', 'if (b->error && b->len > need) need = b->len;', ''),
    ('a block that was a view is one still', 'buf_unmap(b);\n        b->error = 0;', 'buf_unmap(b);'),
    ('a view is not unmapped when it is copied', 'buf_unmap(b);\n        b->error = 0;', 'b->error = 0;'),
    ('a view goes to the pool', 'if (!b->error && b->cap > 0 &&', 'if ('),
    ('a pipe is mapped like a file', 'GetFileType(h) != FILE_TYPE_DISK || ', ''),
]


def run(work, runtime, objects):
    """What went wrong with this os_win.c, or None."""
    inc = work / 'include'
    inc.mkdir(exist_ok=True)
    for name, text in (('io.h', ''), ('shellapi.h', ''), ('windows.h', f'#include "{ROOT}/bench/os_win_mock.h"\n'), *runtime.items(), ('driver.c', DRIVER)):
        (inc / name).write_text(text)
    strip = '-Wl,-dead_strip' if sys.platform == 'darwin' else '-Wl,--gc-sections'
    flags = ['-std=gnu11', '-O1', '-D_WIN32', '-D_GNU_SOURCE', f'-I{inc}', f'-I{ROOT}/runtime', '-ffunction-sections', strip]
    jobs = [('driver', ['cc'], [], [inc / 'driver.c'])] + [(f'program for {name}', cc, prefix, [inc / 'os_win.c', obj]) for name, cc, prefix, obj in objects]
    page = work / 'page'
    page.write_bytes(b'x' * 4096)
    for name, cc, prefix, sources in jobs:
        exe = work / 'exe'
        subprocess.run([*cc, *flags, *map(str, sources), '-o', str(exe)], check=True)
        with page.open('rb') as f:
            r = subprocess.run([*prefix, str(exe)], stdin=f, cwd=work, capture_output=True, text=True, timeout=120)
        if r.returncode:
            return f'{name}: status {r.returncode} {r.stderr.strip()[-200:]}'
    return None


def build(out):
    out.mkdir(parents=True, exist_ok=True)
    source = out / 'map_file.fire'
    source.write_text(PROGRAM)
    for cpu in ('x64', 'arm64'):
        subprocess.run([str(ROOT / 'firec'), 'build', '--release', '--target', f'windows-{cpu}', str(source), '-o', str(out / f'map_file-{cpu}.exe')], check=True)


def run_on_windows(out):
    cpu = {'amd64': 'x64', 'arm64': 'arm64'}[platform.machine().lower()]
    with tempfile.TemporaryDirectory(prefix='fire-os-win-') as td:
        page = Path(td) / 'page'
        for size, status in ((4096, 0), (4095, 2), (0, 2)):
            page.write_bytes(b'x' * size)
            with page.open('rb') as f:
                r = subprocess.run([str(out / f'map_file-{cpu}.exe')], stdin=f, capture_output=True, timeout=120)
            assert r.returncode == status, f'{size} bytes: status {r.returncode:#x} instead of {status} {r.stderr[-200:]}'
    print(f'PASS: Io.mapFile and its buffers on Windows {cpu}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, metavar='DIR')
    parser.add_argument('--run', type=Path, metavar='DIR')
    parser.add_argument('-v', action='store_true', help='say how each mutant was noticed')
    args = parser.parse_args()
    if args.build or args.run:
        return build(args.build) if args.build else run_on_windows(args.run)
    if sys.platform not in ('linux', 'darwin'):
        print('SKIP: the stand-in for Windows runs on Linux and macOS')
        return
    runtime = {name: (ROOT / 'runtime' / name).read_text() for name in ('os_win.c', 'os.h')}
    hosts = {'x86_64': 'x64', 'aarch64': 'arm64', 'arm64': 'arm64'}
    native = ('macos-' if sys.platform == 'darwin' else 'linux-') + hosts[platform.machine()]
    targets = [(native, ['cc'], [])]
    cross, qemu = shutil.which('aarch64-linux-gnu-gcc'), shutil.which('qemu-aarch64-static')
    if native == 'linux-x64' and cross and qemu:
        targets.append(('linux-arm64', [cross, '-static'], [qemu]))
    with tempfile.TemporaryDirectory(prefix='fire-os-win-') as td:
        work = Path(td)
        objects = []
        for name, cc, prefix in targets:
            r = subprocess.run([str(FIREC), f'--{name}'], input=PROGRAM.encode(), capture_output=True)
            assert r.returncode == 0, r.stderr.decode()
            obj = work / f'{name}.o'
            obj.write_bytes(r.stdout)
            objects.append((name, cc, prefix, obj))
        wrong = run(work, runtime, objects)
        assert wrong is None, wrong
        for what, old, new in MUTATIONS:
            assert sum(text.count(old) for text in runtime.values()) == 1, f'expected one mutation site for {old!r}'
            mutant = {name: text.replace(old, new) for name, text in runtime.items()}
            wrong = run(work, mutant, objects)
            assert wrong, f'not noticed: {what}'
            if args.v:
                print(f'  {what}: {wrong}')
    print(f'PASS: os_win.c over its stand-in, driver and program for {", ".join(t[0] for t in targets)}; {len(MUTATIONS)} mutants noticed')


if __name__ == '__main__':
    main()
