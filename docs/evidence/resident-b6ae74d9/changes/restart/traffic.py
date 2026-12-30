"""Discard only hints with a shorter setup than the reader already consumes."""
from pathlib import Path
from hashlib import sha256
import sys
def apply(root):
    f=Path(root)/'bootstrap/live/exchange.h'
    if f.is_symlink() or sha256(f.read_bytes()).hexdigest() not in {
        '66972614f61ed0321ed19c3ee1aceb3803496b2f6751e75d596dca711cf52ec8',
        '6989920bbe6723bc88bdd6ca21c6032a653e950ccee8b39d258d7b083588e817'}:
        raise ValueError(f)
    s=f.read_text()
    def r(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(a)
        s=s.replace(a,b)
    r('    _Atomic unsigned head[EX_SLOTS];','''    _Atomic unsigned head[EX_SLOTS];
    _Atomic unsigned through,dropped,avoided;''')
    r('} ex;', '''    unsigned reported;
} ex;''')
    r('        atomic_init(&s->put,0);','''        atomic_init(&s->through,0);
        atomic_init(&s->dropped,0);
        atomic_init(&s->avoided,0);
        atomic_init(&s->put,0);''')
    r('    ExLane *s=ex.lanes+ex.writer;', '''    ExLane *s=ex.lanes+ex.writer;
    // The reader's context_sent never retreats in a worker. A complete
    // earlier setup cannot be requested again after a longer one. Equal
    // lengths may still match. Dropping a hint writes no part of a record.
    if (length<atomic_load_explicit(&ex.lanes[!ex.writer].through,memory_order_relaxed)) {
        if (ex.stats) {
            atomic_fetch_add_explicit(&s->dropped,1,memory_order_relaxed);
            atomic_fetch_add_explicit(&s->avoided,(unsigned)size,memory_order_relaxed);
        }
        return;
    }''')
    r('    const ExLane *s=ex.lanes+!ex.writer;', '''    // Scheduling only. No acquire/release publication depends on this
    // value. Even an overestimate can only cause the normal local fallback.
    if (length>ex.reported && length<=TEXT_LIMIT) {
        ex.reported=(unsigned)length;
        atomic_store_explicit(&ex.lanes[ex.writer].through,ex.reported,memory_order_relaxed);
    }
    const ExLane *s=ex.lanes+!ex.writer;''')
    r('        fprintf(stderr,"resident exchange:',r'''        fprintf(stderr,"cursor side=%u through=%u dropped=%u bytes=%u\n",i,
            atomic_load_explicit(&s->through,memory_order_relaxed),
            atomic_load_explicit(&s->dropped,memory_order_relaxed),
            atomic_load_explicit(&s->avoided,memory_order_relaxed));
        fprintf(stderr,"resident exchange:''')
    f.write_text(s)
if __name__=='__main__':apply(sys.argv[1])
