"""Install post-fixpoint ownership filtering in a disposable resident host only."""
from pathlib import Path
import orderfront
from hashlib import sha256
home=Path(__file__).resolve().parent

def replace(path,*pairs):
    s=path.read_text()
    for x,y in pairs:
        if s.count(x)!=1:raise ValueError(x)
        s=s.replace(x,y)
    path.write_text(s)

NAMES="gvAl Ay gK gvDf gvRC gR gU gf gN gvOw tyD tF tG tD tySt eD e6 e8 ce e1 e2 e3 e4 e5"
GUARD=orderfront.GUARD.replace('order_defs','slice_defs').replace('order helper','ownership helper')
GUARD=GUARD[:GUARD.index('    names = ')]+'    names = set('+repr(NAMES.encode())+'.split())\n'+GUARD[GUARD.index('    ids, lines'):].replace(
    'c661c2132b153278acbbff603ea424777e782766d687dbf93bec403870168fbf',
    'e2f04ff6fadb8a6cbfd181736817458b67f4d6c7f00800bf72afbc433ccefeaf'
).replace("ids[b'gvKs'], ids[b'gv']","ids[b'gvAl'], ids[b'Ay']")
CALL="""            if (self.d,ref)==self.image.ownership:
                require(args[1]=='0','expected empty ownership accumulator')
                return self.reg(f'call fastcc i64 @gv_clear({actual}, ptr swiftself %arena)')
"""
WRAPPER=orderfront.WRAPPER.replace('fire_order_unmarked','fire_slice_clear').replace('gv_order','gv_clear').replace('self.order','self.ownership')

def apply(tree,mode):
    b=tree/'bootstrap'
    h=b/'live/type.h'
    p=b/'live_ir/lower.py'
    target=b/'live/slice_guard.h'
    if (mode not in (1,2,3,7) or (tree/'.git').exists() or target.exists()
        or sha256(p.read_bytes()).hexdigest()!=orderfront.LOWER
        or sha256(h.read_bytes()).hexdigest()!='6dfc02ce96890d5984986b1a2346f2df2a73dc5787fb06fedbf5c8c5862796be'
        or sha256((b/'live/parse.h').read_bytes()).hexdigest()!='2f6d0bb7d75a14aa156786b6b1e12475e7d2e4dfa55bc131eb6ac1e5b94ce895'):
        raise ValueError('expected pristine private resident kit')
    target.write_text(f'#define SLICE_MODE {mode}\n'+(home/'slice_guard.h').read_text())
    # LLVM inlines the gvAl call into coIn. Drop that one stale profile
    # for every trial host and retain all profile mismatch errors.
    replace(b/'live_ir/lower_setup.py',("(b'smDl',b'smDe')","(b'smDl',b'smDe',b'coIn')"))
    profile=b/'live_ir/training.txt'
    chunks=profile.read_text().split('\n\n')
    [entry]=[c for c in chunks if c.startswith('fire-live-compiler.fire;f86699\n# Func Hash:\n234954093443061473\n')]
    chunks.remove(entry)
    profile.write_text('\n\n'.join(chunks))
    if mode&1:orderfront.apply(tree)
    if mode&2:
        h.write_text(h.read_text()+'\n#include "slice_guard.h"\n')
        def before(a,b):return (a,b+a)
        replace(p,before('class Image:',GUARD),
                before('        self.arena=arena_defs(self)','        self.ownership=slice_defs(self)\n'),
                before('            if ref in self.image.arena and self.d not in self.image.arena:',CALL),
                before("        print('define void @fire_ledger_consume",WRAPPER))
    if mode&4:
        a=b/'live/parse.h'
        (b/'live/short.h').write_bytes((home/'short.h').read_bytes())
        a.write_text('#include "short.h"\n'+a.read_text())
        for path,args in [(h,'src + r[token], src + r[name], r[token+1]'),
                          (h,'s + p + prefix, s + off, n'),
                          (a,'source + r[i+2], parse_last->source + name->offset, name->bytes')]:
            replace(path,('!memcmp('+args+')','epoch_equal('+args+')'))
