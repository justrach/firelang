"""A four-position directory for immutable proof records. Apply to an isolated host."""
import hashlib
from pathlib import Path
import sys

inputs = {
    'body.h': 'ab5215be5779d7e682aa89cc076d759388aba985507af86045d60107e7bf5a42',
    'receipts.h': 'a495a2fbb229cf0c39929354605a871fa74dbeb23eb22b3e8eddc338ea6a1941',
}

helpers = """// A probe selects a candidate only. Every candidate must pass body_equal
// and the existing answer, plan, extent and binding checks. A collision
// or eviction can cost a hit. A reset clears jobs, so stale tags are inert.
static int directory_stats;
static struct {
    unsigned probes, collisions, displaced, hits, jobs, evictions;
} directory;
static inline uint32_t body_position(const BodyBank *bank,uint32_t hash) {
    uint32_t home=hash%BODY_SLOTS;
    for (uint32_t step=0;step<4;++step) {
        uint32_t j=(home+step)%BODY_SLOTS;
        if (!bank->slot[j].jobs || bank->tag[j]==hash) return j;
    }
    return home;
}
static inline void body_publish(uint32_t hash,const BodyRow *a) {
    uint32_t dest=body_position(body_next,hash);
    if (directory_stats && body_next->slot[dest].jobs && body_next->tag[dest]!=hash)
        ++directory.evictions;
    body_next->tag[dest]=hash;
    body_next->slot[dest]=*a;
}
"""
report = r'''    if (directory_stats && body_next && compiler_pid==getpid())
        fprintf(stderr,"proof directory probes=%u collisions=%u displaced=%u hits=%u jobs=%u evictions=%u\n",
            directory.probes,directory.collisions,directory.displaced,directory.hits,directory.jobs,directory.evictions);
'''
lookup = """    // Veto policy belongs to the home bucket. Publication searches the
    // new bank independently. Plans always refer to the immutable read slot.
    body.read_slot=body_position(body_last,body.hash);
    const BodyRow *row=body_last->slot+body.read_slot;
    if (directory_stats) {
        ++directory.probes;
        directory.collisions+=body_last->slot[body.bucket].jobs && body_last->tag[body.bucket]!=body.hash;
        directory.displaced+=body.read_slot!=body.bucket && row->jobs;
    }"""
def apply(root):
    base=Path(root)/'bootstrap/live'
    src={}
    for name,digest in inputs.items():
        path=base/name
        if path.is_symlink() or not path.is_file():
            raise ValueError(path)
        data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!=digest:
            raise ValueError('unexpected parent '+name)
        src[name]=data.decode('utf-8')
    def patch(name,a,b):
        if src[name].count(a)!=1: raise ValueError((name,a))
        src[name]=src[name].replace(a,b)
    def body(a,b): patch('body.h',a,b)
    def plan(a,b): patch('receipts.h',a,b)
    body('    BodyRow slot[BODY_SLOTS];','    BodyRow slot[BODY_SLOTS];\n    uint32_t tag[BODY_SLOTS];')
    body('static int body_audit,body_stats;',helpers+'static int body_audit,body_stats;')
    body('uint32_t bucket, waiting, pending, invalid;', 'uint32_t bucket, hash, read_slot, waiting, pending, invalid;')
    body('    body_audit=!strcmp(e,"audit");', '    directory_stats=sr_switch("FIRE_LIVE_DIRECTORY_STATS");\n    body_audit=!strcmp(e,"audit");')
    body('    bo_report();','    bo_report();\n'+report.rstrip())
    body('    return h%BODY_SLOTS;', '    body.hash=h;\n    return h%BODY_SLOTS;')
    body('    const BodyRow *row=body_last->slot+body.bucket;',lookup)
    body('            ++body.matches;','''            ++body.matches;
            if (directory_stats && body.read_slot!=body.bucket) {
                ++directory.hits;
                directory.jobs+=row->jobs;
            }''')
    body('body_next->slot[body.bucket]=saved;', 'body_publish(body.hash,&saved);')
    body('body_next->slot[body.bucket]=*a;', 'body_publish(body.hash,a);')
    plan('uint32_t bucket=h%BODY_SLOTS;', 'uint32_t bucket=body_position(body_last,h);')
    if src['receipts.h'].count('body.bucket')!=3: raise ValueError('region plan')
    src['receipts.h']=src['receipts.h'].replace('body.bucket','body.read_slot')
    for name,text in src.items():
        (base/name).write_text(text)
if __name__=='__main__':apply(sys.argv[1])
