"""Overlay for idle-page measurements. Ordinary firec and application code are unchanged."""
from pathlib import Path
from hashlib import sha256
here=Path(__file__).resolve().parent
def apply(tree,mask):
    assert mask in (1,2,4,7)
    boot=tree/'bootstrap'
    script=boot/'build-live.sh'
    ledger=boot/'live/ledger.h'
    header=boot/'live/prime.h'
    for src,h in [(ledger,'ffb0a845b387a4c41cffa40fd82f2cdb3bc41937bed85aa67e797124a119fd20'),(script,'15b77c7645d9bb4c24974bade582857abe2ebf827b048de071965f82a10cd222')]:
        if sha256(src.read_bytes()).hexdigest()!=h:raise ValueError(str(src))
    if header.exists():raise ValueError(str(header))
    s=ledger.read_text()
    a='    struct pollfd pending={permit,POLLIN,0};'
    assert s.count(a)==1
    header.write_text(f'#define PRIME_MODE {mask}\n'+(here/'prime.h').read_text())
    ledger.write_text('#include "prime.h"\n'+s.replace(a,'    prime_before(permit);\n'+a))
    if mask&1:
        src=script.read_text()
        marker='xcrun llvm-profdata merge -o'
        assert src.count(marker)==1
        bind='''python3 -I -B - "$work/ir/host.ll" <<'LIVE_ALLOC'
from pathlib import Path
import sys
file=Path(sys.argv[1])
ir=file.read_text()
assert ir.count("declare ptr @calloc(i64, i64)")==1
assert ir.count("call ptr @calloc(")>0 and "@fire_prime_calloc" not in ir
file.write_text(ir.replace("@calloc(", "@fire_prime_calloc("))
LIVE_ALLOC
'''
        script.write_text(src.replace(marker,bind+marker))
