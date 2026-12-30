"""Private build experiment. Only the record retention decision is changed."""
import hashlib
import sys
from pathlib import Path

base = 'ab5215be5779d7e682aa89cc076d759388aba985507af86045d60107e7bf5a42'
entry = 'static void body_end(uint64_t *r) {'
policy = """// This is an admission policy for a completed normal traversal. Small
// records are held to one slot's share of the byte bank, including the
// exact writes and name bits still to be appended. Do not replace another
// record on insertion or displace a previously productive bucket here.
// The unchanged body_end checks can still reject it. Every subsequent
// use requires the same full body key, answer, and replay checks as before.
static int body_compact_admission(const BodyRow *a) {
    if (sr_open || sr_floor!=4 || !body_minimum || !a->jobs || a->jobs>=4 ||
        body.invalid || body_next->used<a->start || body_next->used>BODY_POOL)
        return 0;
    uint64_t bytes=(uint64_t)(body_next->used-a->start)+bs.nw+bs.count;
    return bytes<=BODY_POOL/BODY_SLOTS && !body_next->slot[body.bucket].jobs &&
           body_last->slot[body.bucket].jobs<4;
}
"""
point = '    BodyRow *a=&body.row;'
lower = '    if (body_compact_admission(a)) sr_floor=1;'

def apply(root):
    path = Path(root)/'bootstrap/live/body.h'
    src = path.read_bytes()
    if hashlib.sha256(src).hexdigest()!=base:
        raise ValueError('expected pristine b6ae74d9 resident body.h')
    text=src.decode('utf-8')
    for old,new in [(entry,policy+entry),(point,point+'\n'+lower)]:
        if text.count(old)!=1:
            raise ValueError('unexpected anchor '+old)
        text=text.replace(old,new)
    path.write_bytes(text.encode('utf-8'))

if __name__=='__main__':
    apply(sys.argv[1])
