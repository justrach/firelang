"""Install the private atomic proof-body projection on a pristine prepared source tree."""
from pathlib import Path
import hashlib,sys
EXPECTED="58ca77568bbc9dc0b4858f1581957979b3dfaa533ff6613b07e9d393931ad726"
HEADER="""// Nonblocking word atomics only. atCh checks all arguments in order
// and proves the index against hlen or wlen. atTe emits io<node>.
// The normal io reference, type, binding and full argument traversal
// below encode all those inputs. Calls with a worker or wait policy
// stay on the regular checker. Runtime accesses are never replayed.
static int body_word_atomic(uint64_t tag,uint64_t type,uint64_t arg) {
    if (!((tag>=64 && tag<=68) || (tag>=75 && tag<=80)) || type!=1) return 0;
    const uint64_t *r=bs.r;
    unsigned argc=tag==64 ? 2 : tag==68 ? 4 : 3;
    for (unsigned i=0;i<argc;++i) {
        if (arg<=bs.d || arg>bs.limit-14) return 0;
        if (i==0 ? r[arg]!=5 || (r[arg+6]!=8 && r[arg+6]!=11) : r[arg+6]!=1) return 0;
        arg=r[arg+5];
    }
    return !arg;
}
"""
def apply(root):
    h=Path(root)/'bootstrap/live/bodyshape.h'
    if h.is_symlink() or hashlib.sha256(h.read_bytes()).hexdigest()!=EXPECTED:
        raise ValueError('expected the pristine bodyshape.h')
    text=h.read_text()
    a='static int body_tree(size_t e,unsigned depth,int argument) {'
    b='    if ((body_values && body_value_tag(tag,r[e+8])) ||'
    if text.count(a)!=1 or text.count(b)!=1: raise ValueError('entry point mismatch')
    text=text.replace(a,HEADER+a).replace(b,
        '    if ((body_values && (body_value_tag(tag,r[e+8]) || body_word_atomic(tag,r[e+6],b))) ||')
    h.write_text(text)
if __name__=='__main__':apply(Path(sys.argv[1]).resolve())
