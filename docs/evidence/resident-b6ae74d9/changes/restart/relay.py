"""Resume the private proof writer's hit hints under exact comparison."""
from hashlib import sha256
from pathlib import Path
import sys
def apply(root):
    p=Path(root)/'bootstrap/live'
    files=[p/'exchange.h',p/'compact_proof.h']
    for f,h in zip(files,['66972614f61ed0321ed19c3ee1aceb3803496b2f6751e75d596dca711cf52ec8','f0c87ead70bcdc46ce6e7670a7bee7da11ffc3c130fe66559c8a5a73a92e9951']):
        if f.is_symlink() or sha256(f.read_bytes()).hexdigest()!=h:raise ValueError(f)
    s=files[0].read_text()
    def r(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(a)
        s=s.replace(a,b)
    r('    Digest key,policy;', '''    Digest key,policy;
    size_t commands;
    unsigned resumed;
    Digest fixed;''')
    r('    _Atomic unsigned put,get,unsafe,bytes;', '''    _Atomic unsigned put,get,unsafe,bytes,after;''')
    r('} ex;', '''    unsigned resumed,rechecked,taken;
} ex;''')
    r('        atomic_init(&s->put,0);','''        atomic_init(&s->after,0);
        atomic_init(&s->put,0);''')
    r('    ExLane *s=ex.lanes+ex.writer;', '''    ExLane *s=ex.lanes+ex.writer;
    // Recheck even the already copied setup at the first resumed send.
    // Each subsequent commands() consumes only a complete append.
    if (ex.resumed && !ex.rechecked) {
        if (!ex.writer || memcmp(s->prefix,base,ex.copied)) {
            ex.send&=~2u;
            return;
        }
        ex.rechecked=1;
    }''')
    r('    e->first=ex.assigned;', '''    e->resumed=ex.resumed;
    if (ex.resumed) {
        e->commands=text_count;
        memcpy(e->fixed,always,sizeof(Digest));
    }
    e->first=ex.assigned;''')
    r('        atomic_store_explicit(&s->put,', '''        if (ex.resumed) atomic_fetch_add_explicit(&s->after,1,memory_order_relaxed);
        atomic_store_explicit(&s->put,''')
    r('    if (e->count>EX_NAMES', '''    // Omitted questions can change intern numbers and .seen but cannot
    // change an accepted command sequence. Require identical unconditional
    // facts and command count in addition to exact setup, policy, mode and
    // question. Reconstruct all ordinal effects by ID. No verdict is sent.
    if (e->resumed && (e->resumed!=1 || ex.writer || !usable ||
        e->commands!=text_count || memcmp(e->fixed,always,sizeof(Digest)))) return 0;
    if (e->count>EX_NAMES''')
    r('    previous.count=0;', '''    previous.count=0;
    if (ex.stats && e->resumed) ++ex.taken;''')
    r('    if (!ex.stats || !ex.lanes || ex.writer) return;',r'''    if (!ex.stats || !ex.lanes || ex.writer) return;
    fprintf(stderr,"relay posted=%u taken=%u\n",
            atomic_load_explicit(&ex.lanes[1].after,memory_order_relaxed),ex.taken);''')
    files[0].write_text(s)
    s=files[1].read_text()
    r('After any omission, also stop sending digest hints to the parent.',
      'After any omission, require additional checks for every hint.')
    r('    ex.send&=~2u;', '''    // Never enable an unauthorized direction.
    if (ex.lanes && (ex.send&2u)) ex.resumed=1;''')
    files[1].write_text(s)
if __name__=='__main__':apply(sys.argv[1])
