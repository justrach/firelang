"""Install the private gv no-effect guard, either standalone or after typebatch."""
from hashlib import sha256
from pathlib import Path
import sys

HEADERS = {
    '6dfc02ce96890d5984986b1a2346f2df2a73dc5787fb06fedbf5c8c5862796be',
    '9b6f900807b25e80fffee3768dafab0b98c56c60e78b99fc02479450d0b45df5',
}
LOWER = '6825ee56c805f8e61c3f8b404a7de39295c132b93f8aee9cdc7b8c81091a342e'
HEADER = r"""
// In the unmarked body context (f=0), gv may call gf or set d[21]
// only after entering the arguments of a call with a "par" prefix.
// Certify its absence over precisely the visited links. Never trust a
// previous body, token length or spelling. Failure runs the full Fire
// walk with the original arguments and without any prior arena mutation.
static int order_unmarked(const uint64_t *r, uint64_t e, unsigned depth,
                          unsigned *fuel) {
    while (e) {
        if (!depth || !*fuel || e < 1024 || e > r[1]-6) return 0;
        --*fuel;
        uint64_t k = r[e];
        if (k == 126) return 1;
        if (k >= 6) {
            if (k == 6) {
                uint64_t t = r[e+1];
                if (t < 1024 || t >= r[1] || r[t] > PARSE_SLAB-3) return 0;
                const unsigned char *s = (const unsigned char *)(uintptr_t)r[2];
                if (!memcmp(s + r[t], "par", 3)) return 0;
            }
            if (r[e+2] && !order_unmarked(r, r[e+2], depth-1, fuel)) return 0;
            if (k == 47) {
                for (uint64_t h = r[e+3]; h; h = r[h+1]) {
                    if (!*fuel || h < 1024 || h > r[1]-3) return 0;
                    --*fuel;
                    if (!order_unmarked(r, r[h+2], depth-1, fuel)) return 0;
                }
            } else if (r[e+3] && !order_unmarked(r, r[e+3], depth-1, fuel)) return 0;
            if (r[e+4] && !order_unmarked(r, r[e+4], depth-1, fuel)) return 0;
            if (k == 24 && (e > r[1]-10 ||
                            !order_unmarked(r, r[e+9], depth-1, fuel))) return 0;
        }
        e = r[e+5];
    }
    return 1;
}

uint64_t fire_order_unmarked(const uint64_t *r, uint64_t e, uint64_t f) {
    if (f || r[1] < 1024 || r[1] > LIVE_ARENA_END || !r[2] || r[3] > PARSE_SLAB)
        return 0;
    unsigned fuel = 131072;
    return order_unmarked(r, e, 128, &fuel);
}
"""

GUARD = r"""
def order_defs(image):
    # Effective source, after shake and arena expansion. Audit the full
    # traversal and spelling primitives, including the case-list visitor.
    from hashlib import sha256
    names = {b'gv',b'gvKC',b'gvKs',b'lE',b'maT',b'po',b'ce',b'e1',b'e2',b'e3',b'e4',b'e5',b'sC'}
    ids, lines = {}, {}
    source = bytes(image.src[:image.r[3]])
    for d in image.defs:
        name = image.token(image.r[d+1])
        if name not in names: continue
        start = image.r[image.r[d+1]] - 4
        end = source.find(b'\n',start)
        require(name not in ids and start >= 0 and (not start or source[start-1]==10)
                and end > start and source[start:end].startswith(b'def '+name+b'(')
                and (not source[end:].strip() or source[end:].lstrip().startswith(b'def ')),
                ('invalid order helper',name))
        ids[name], lines[name] = d, source[start:end]
    require(ids.keys()==names and sha256(b'\n'.join(lines[n] for n in sorted(names))).hexdigest()
            == 'c661c2132b153278acbbff603ea424777e782766d687dbf93bec403870168fbf',
            'unexpected order helper')
    return ids[b'gvKs'], ids[b'gv']

"""
CALL = r"""            if (self.d,ref)==self.image.order and args[1]!='1':
                # Only the outer body call. The original recursion has no
                # extra checks; profile edges of the caller stay identical.
                return self.reg(f'call fastcc i64 @gv_order({actual}, ptr swiftself %arena)')
"""
WRAPPER = """        print('declare i64 @fire_order_unmarked(ptr, i64, i64)')
        print('define internal fastcc i64 @gv_order(i64 %e, i64 %f, ptr swiftself %arena) noinline noprofile {')
        print('  %ok = call i64 @fire_order_unmarked(ptr %arena, i64 %e, i64 %f)')
        print('  %skip = icmp ne i64 %ok, 0')
        print('  br i1 %skip, label %done, label %full')
        print('done:\\n  ret i64 0')
        print('full:')
        print(f'  %v = tail call fastcc i64 @f{self.order[1]}(i64 %e, i64 %f, ptr swiftself %arena)')
        print('  ret i64 %v\\n}')
"""
def apply(root):
    root=Path(root)/'bootstrap'
    h=root/'live/type.h'
    p=root/'live_ir/lower.py'
    if (h.is_symlink() or p.is_symlink() or sha256(h.read_bytes()).hexdigest() not in HEADERS
            or sha256(p.read_bytes()).hexdigest()!=LOWER):
        raise ValueError('expected original or typebatch private resident host')
    s=p.read_text()
    def before(key, code):
        nonlocal s
        if s.count(key)!=1: raise ValueError(key)
        s=s.replace(key,code+key)
    before('class Image:',GUARD)
    before('        self.arena=arena_defs(self)', '        self.order=order_defs(self)\n')
    before('            if ref in self.image.arena and self.d not in self.image.arena:',CALL)
    before("        print('define void @fire_ledger_consume",WRAPPER)
    p.write_text(s)
    h.write_text(h.read_text()+HEADER)
if __name__=='__main__': apply(Path(sys.argv[1]).resolve())
