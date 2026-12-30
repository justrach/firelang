"""Apply capacity hints to the private Fire resident host."""
from pathlib import Path
import hashlib
import sys

BASE = 'abdd72d348bec9056f3c25638e9986d73e8eae86d26d9bf17a76ac444f579b0c'
PROOF = '6e2dd32da9237f398b5ec6aa6ee9ac2f54cf73c1c22baa0ff67a8d4a0e0cb4c2'


def apply(dest):
    live = Path(dest) / 'bootstrap' / 'live'
    host = live / 'host.c'
    proof = live.parent / 'proofcache.c'
    target = live / 'rooms.h'
    for path, digest in ((host, BASE), (proof, PROOF)):
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f'unexpected rooms baseline {path}')
    if target.exists() or target.is_symlink():
        raise ValueError('rooms.h already exists')
    source = host.read_text()
    edits = [
        ('static struct Front { uint64_t parsed, typed, proved; } *front;',
         '''typedef struct { size_t table,names,texts,context,stream,queue; } ProofRooms;
static struct Front {
    uint64_t parsed, typed, proved;
    ProofRooms rooms;
    size_t rooms_bytes;
    unsigned rooms_mask;
} *front;'''),
        ('#include "body.h"', '#include "body.h"\n#include "rooms.h"'),
        ('    if (!ledger_child) share_begin();', '    rooms_begin();\n    if (!ledger_child) share_begin();'),
        ('        digest_accept();', '        digest_accept();\n        rooms_accept();'),
        ('    body_report();', '    rooms_capture();\n    body_report();'),
    ]
    for old, new in edits:
        if source.count(old) != 1:
            raise ValueError(f'missing or ambiguous rooms hook {old!r}')
        source = source.replace(old, new)
    target.write_bytes(Path(__file__).with_name('rooms.h').read_bytes())
    host.write_text(source)


if __name__ == '__main__':
    apply(sys.argv[1])
