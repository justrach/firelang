"""Forward private proof-state fields in the pinned resident compiler only."""
from pathlib import Path
from hashlib import sha256
home=Path(__file__).resolve().parent
def edit(p,*pairs):
    s=p.read_text()
    for before,after in pairs:
        if before not in s:raise ValueError((p,before))
        s=s.replace(before,after)
    p.write_text(s)
def field(path,*idx):
    edit(path,*[(f'r[{k}]',f'fire_bi_get((uintptr_t)r,{k})') for k in idx])
def apply(root,mode):
    b=root/'bootstrap'
    d=b/'live'
    h=d/'bindings.h'
    if (root/'.git').exists() or mode not in (1,2,3,7) or h.exists() or h.is_symlink():raise ValueError(mode)
    for row in (home/'pins.txt').read_text().splitlines():
        digest,f=row.split()
        if (b/f).is_symlink() or sha256((b/f).read_bytes()).hexdigest()!=digest:raise ValueError(f)
    h.write_text(f'#define BIND_MODE {mode}\n'+(home/'bindings.h').read_text())
    edit(d/'host.c',('#include "terms.h"', '#include "bindings.h"\n#include "terms.h"'))
    edit(d/'queue.h',('            return 7;','            if (BIND_MODE&2) bi_begin(r);\n            return 7;'),
         ('    return Q_PARENT;', '    if ((BIND_MODE&2) && pair_state.child) bi_begin(r);\n    return Q_PARENT;'),
         ('qu.in=jobs[1];return Q_WRITER;','qu.in=jobs[1];if (BIND_MODE&1) bi_begin(r);return Q_WRITER;'))
    edit(d/'body.h',('        if (apply) r[bs.write[i]]=bs.value[i]?bs.value[i]:p[i];',
'''        if (apply) {
            if (bs.value[i]) fire_bi_set((uintptr_t)r,bs.write[i],bs.value[i]);
            else r[bs.write[i]]=p[i];
        }'''),('r[bs.binder[i]+3]=bs.binder[i];','fire_bi_set((uintptr_t)r,bs.binder[i]+3,bs.binder[i]);'),
       ('uint64_t n=r[bs.write[i]];','uint64_t n=bs.value[i] ? fire_bi_get((uintptr_t)r,bs.write[i]) : r[bs.write[i]];'))
    field(d/'body.h','bs.binder[i]+3')
    field(d/'bodyshape.h','p+3','e+13')
    field(d/'terms.h','e+13','a+13','a+3')
    field(d/'dry.h','p+3','e+13')
    # Keep graph remainder stores raw. Separate by explicit kind bit.
    edit(d/'graph.h',('(DgWrite){(uint32_t)e+8,0}', '(DgWrite){((uint32_t)e+8)|0x80000000u,0}'))
    edit(d/'dry.h',('                r[w->index]=w->value;', '''                if (w->index & 0x80000000u) r[w->index & 0x7fffffffu]=w->value;
                else fire_bi_set((uintptr_t)r,w->index,w->value);'''),
       ('r[dry.at[i]]=dry.value[i];','fire_bi_set((uintptr_t)r,dry.at[i],dry.value[i]);'))
    if mode&4:
        edit(d/'body.h',('r[bs.d+11]=sr.status;', 'fire_bi_set((uintptr_t)r,bs.d+11,sr.status);'))
        field(d/'body.h','d+11','d+20','bs.d+11')
        field(d/'bodyshape.h','d+11','d+20')
        field(d/'dry.h','d+11','target+11')
        field(d/'compact_proof.h','a+11')
    edit(d/'pair.h',('    uint64_t heap[PAIR_WORDS];','''    uint64_t heap[PAIR_WORDS];
    uint32_t limit, names[BI_N];'''),
        ('    memcpy(heap,r,pair_state.low*8);','''    if (bi.r && (bi.r!=r || bi.limit>pair_state.low)) _exit(76);
    t->limit=bi.limit;
    if (bi.r) memcpy(t->names,bi.slot,bi_bytes());
    memcpy(heap,r,pair_state.low*8);'''),
        ('    if (memcmp(heap,canonical,sizeof canonical)) return 0;','''    if (c->limit!=bi.limit || (bi.r && (r!=bi.r || bi.limit>pair_state.low ||
        memcmp(c->names,bi.slot,bi_bytes())))) return 0;
    if (memcmp(heap,canonical,sizeof canonical)) return 0;'''),
        ('uint64_t fire_phase_entry(uint64_t *r,uint64_t head) {','static uint64_t bi_entry(uint64_t *r,uint64_t head) {'),
        ('uint64_t fire_phase_object(void) {','''// Every zero return, including predictor, shadow or fallback, emits locally.
uint64_t fire_phase_entry(uint64_t *r,uint64_t head) {
    uint64_t adopted=bi_entry(r,head);
    if (!adopted) bi_flush();
    return adopted;
}
uint64_t fire_phase_object(void) {'''))
    lower_binding(b/'live_ir/lower.py',mode)
def lower_binding(lower,mode):
    edit(lower,("        print('@root = internal global i64 0, align 8')",'''        self.bi_calls=[]
        print('declare i64 @fire_bi_get(i64,i64)')
        print('declare i64 @fire_bi_set(i64,i64,i64)')
        print('@root = internal global i64 0, align 8')'''),
         ('    def arena_call(self,ref,args,actual):','    def arena_call(self,ref,args,actual,redirect=False):'),
         ("            value=self.intrinsic('rtLoad',[address])","""            value=self.reg(f'call i64 @fire_bi_get(i64 {root}, i64 {idx})') if redirect else self.intrinsic('rtLoad',[address])"""),
         ("            value=self.intrinsic('rtStore',[address,x])","""            value=self.reg(f'call i64 @fire_bi_set(i64 {root}, i64 {idx}, i64 {x})') if redirect else self.intrinsic('rtStore',[address,x])"""),
         ('            args=self.args(e)\n            if not ref:',"""            args=self.args(e)
            caller=self.image.token(r[self.d+1])
            spelling=bytes(self.image.src[r[t]:r[t]+40])
            # Some eD and e3 helpers are already expanded by live/emit.py.
            # Use their precise, checked fast-path load. Keep the slow edge.
            if caller in (b'ad0',b'Zz') and not ref and spelling.startswith(
                  (b'rtLoad(rtRoot()+(a+13)*8)',b'rtLoad(rtRoot()+(e+13)*8)',b'rtLoad(rtRoot()+(a+3)*8)')):
                self.image.bi_calls.append((caller,spelling.split(b'*8)')[0]))
                root=self.intrinsic('rtRoot',[])
                delta=self.reg(f'sub i64 {args[0]}, {root}')
                idx=self.reg(f'lshr i64 {delta}, 3')
                return self.reg(f'call i64 @fire_bi_get(i64 {root}, i64 {idx})')
            if not ref:"""),
        ('                return self.arena_call(ref,args,actual)',r'''                op=self.image.arena[ref]
                redirect=(caller in (b'smSp',b'sCk') and spelling.startswith(b'put(e+13,')) or (
                    caller==b'Zn' and op==b'put') or (caller in (b'ad0',b'Zz') and op==b'eD') or (caller==b'Zz' and op==b'e3')
                if STATUS and caller in (b'smPr',b'smCC',b'laCa',b'smFirst',b'SB',b'smDl',b'seOa',b'paPr',b'livePromised'):
                    if spelling.startswith((b'ce(d+11)',b'ce(d+20)',b'ce(a+11)',b'ce(j+11)',b'put(d+11,',b'put(d+20,',b'On(d+11)')):
                        redirect=True
                if redirect:self.image.bi_calls.append((caller,spelling.split(b',')[0].split(b')')[0]))
                return self.arena_call(ref,args,actual,redirect)'''.replace('if STATUS and','if '+repr(bool(mode&4))+' and')),
        ("        require(not self.context or self.setter_seen, 'missing root setter')",'''        from collections import Counter
        sites=Counter(c.decode('ascii') for c,_ in self.bi_calls)
        print('binding sites',sorted(sites.items()),file=sys.stderr)
        require(all(sites.get(k,0)>=v for k,v in [('smSp',1),('sCk',1),('ad0',2),('Zz',2),('Zn',2)]),self.bi_calls)
        require(not self.context or self.setter_seen, 'missing root setter')'''))
