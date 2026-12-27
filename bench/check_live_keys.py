#!/usr/bin/env python3
"""Compare resident prefix reuse against the ordinary proof key algorithm.

This compiler-only probe includes the same C source as the POSIX helper and
the resident host. Both consume identical sequences of SMT commands, questions,
logic choices and budgets. Compare digest bytes, the canonical stream, the
dependency queue, and the names marked as seen. A planted wrong queue cursor
must be detected even if both calls have the same final Boolean verdict.
"""
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile

from build_edits import ROOT
from dropin.pipe_run import run_with_input

PROBE = r'''
#ifdef LIVE_TEST
#define FIRE_LIVE 1
#else
#define main unused_helper
#endif
#include "bootstrap/proofcache.c"
#ifdef LIVE_TEST
static size_t live_hits(void) { return 0; }
static void live_record(const Digest key, unsigned char answer) { (void)key; (void)answer; }
uint64_t fire_compile(uint64_t n, char **a) { (void)n; (void)a; return 0; }
#else
#undef main
#endif

static unsigned char buf[TEXT_LIMIT];
int main(void) {
#ifdef LIVE_TEST
    (void)compile_once;
#endif
    uint64_t hdr[4];
    while (fread(hdr, 1, sizeof hdr, stdin) == sizeof hdr) {
        uint64_t c = hdr[0], n = hdr[1], m = hdr[2];
        Digest identity = {0}, key = {0};
        memcpy(identity, hdr + 3, sizeof hdr[3]);
        if (c > sizeof buf || n > sizeof buf - c ||
            fread(buf, 1, c+n, stdin) != c+n || !commands(buf, c)) return 2;
        int ok = make_key(identity, m, buf+c, n, key);
        fwrite(&ok, 1, sizeof ok, stdout);
        if (!ok) continue;
        fwrite(key, 1, sizeof key, stdout);
        fwrite(&stream.n, 1, sizeof stream.n, stdout);
        fwrite(stream.at, 1, stream.n, stdout);
        fwrite(&queue_count, 1, sizeof queue_count, stdout);
        for (size_t i = 0; i < queue_count; ++i) {
            Name *name = &names[queue[i]];
            if (name->seen != question || name->number != i) return 3;
            fwrite(&name->id, 1, sizeof name->id, stdout);
        }
    }
    return ferror(stdout) ? 4 : 0;
}
'''


def samples():
    rng = random.Random(482240)
    commands = (b'(declare-const v1 Words) (declare-const v2 Words) '
                b'(declare-fun f8 (Words) Bool) (define-fun f7 () Bool (f8 v2))')
    assumptions = b'(push 1) ' + b'(assert (f8 v1)) (assert f7) ' * 25
    yield commands, assumptions + b'(assert (f8 v1))'
    yield b'', assumptions + b'(assert (f8 v2))'
    yield b'', assumptions + b'(assert (f8 v3))'
    # A new fact changes a dependency without altering the question.
    yield b'(assert (= (wlen v1) (_ bv11 64)))', assumptions + b'(assert (f8 v1))'
    # Other assertions pin all referenced definitions and their names.
    yield b'(assert f7)', assumptions + b'(assert (f8 v1))'
    yield b'', assumptions
    yield b'', assumptions + b'(assert (f8 v2))'
    # A raw prefix ending at the last digit is insufficient. The following
    # text may continue the symbol, including at an internal chunk boundary.
    for width in (94, 95, 96, 191, 192, 193, 65534, 65535, 65536, 65537):
        partial = b' ' * (width - 2) + b'v4'
        yield b'', partial
        yield b'', partial + b'0 v4'
        yield b'', partial + b'not-a-name v4'
        yield b'', partial + b' '
        yield b'', b'v4' + b'x' * width
    # Extending a valid text by one delimiter repeatedly must not save an
    # unbounded number of tiny cursors.
    for n in range(900):
        yield b'', assumptions + b' ' * n
    # Bad input near the end of a valid prefix must still disable this key.
    for byte in range(256):
        yield b'', assumptions + bytes([byte]) + b'f7'
        yield b'', assumptions + b'f7'
    choices = [b'v1', b'v2', b'v3', b'io57', b'lit38', b'f7', b'v0', b'v01', b'v123foo',
               b'v1234567890', b'flag', b'(~)', b'(_ bv2 64)', b'phiv3', b'v4!v4']
    tokens = [rng.choice(choices) for _ in range(300)]
    for _ in range(1000):
        pivot = rng.randrange(len(tokens))
        tokens[pivot] = rng.choice(choices)
        yield b'', b' '.join(tokens[:rng.randint(pivot+1, len(tokens))])


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP proof key comparison needs a POSIX compiler host')
        return
    data = b''.join(struct.pack('=4Q', len(c), len(s), (300000, 154, 20000)[i % 3], i // 7) + c + s
                    for i, (c, s) in enumerate(samples()))
    libs = ['-lsqlite3'] + ([] if sys.platform == 'darwin' else ['-lcrypto'])
    with tempfile.TemporaryDirectory(prefix='fire-proof-keys-') as tmp:
        folder = Path(tmp)
        src = folder / 'check.c'
        src.write_text(PROBE)
        cc = [os.environ.get('CC', 'cc'), '-std=c11', '-Wall', '-Wextra', '-Werror', '-O2',
              '-I', ROOT, '-I', ROOT / 'bootstrap', src, *libs]
        def probe(name, *options):
            exe = folder / name
            subprocess.run([*cc, *options, '-o', exe], check=True)
            return run_with_input([exe], input=data, capture_output=True, timeout=60,
                                  env={**os.environ, 'FIRE_LIVE_KEYS': '1'})

        plain = probe('plain')
        live = probe('live', '-DLIVE_TEST')
        assert plain.returncode == live.returncode == 0 and plain.stdout
        assert plain.stdout == live.stdout, 'resident dependency queue or canonical key diverged'
        # Alter only the private copy of the cursor, never the compiler tree.
        boot = folder / 'bootstrap'
        (boot / 'live').mkdir(parents=True)
        (boot / 'proofcache.c').write_bytes((ROOT / 'bootstrap/proofcache.c').read_bytes())
        header = (ROOT / 'bootstrap/live/proof_prefix.h').read_text()
        anchor = 'blocks[k].assigned = queue_count;'
        assert header.count(anchor) == 1
        (boot / 'live/proof_prefix.h').write_text(header.replace(anchor, 'blocks[k].assigned = 0;'))
        faulty = probe('faulty', '-DLIVE_TEST')
        assert faulty.returncode == 0 and faulty.stdout != plain.stdout
    print('Resident and ordinary proof keys agree, and the bad numbering cursor was detected.')


if __name__ == '__main__':
    main()
