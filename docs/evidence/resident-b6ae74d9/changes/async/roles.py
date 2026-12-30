"""Mark only the optional capacity and equality questions around their existing bD calls."""
from pathlib import Path
here=Path(__file__).resolve().parent
def replace(p,*pairs):
    s=p.read_text()
    for a,b in pairs:
        if s.count(a)!=1:raise ValueError((p,a,s.count(a)))
        s=s.replace(a,b)
    p.write_text(s)
def label(tree):
    b=tree/'bootstrap'
    l=b/'live'
    replace(b/'live_ir/abi.py',('_LIVE = {','_LIVE = {\n    "fire_optional_role": "i64 i64",'))
    replace(l/'queue.h',('enum { Q_SLOTS=',"""// Fork-local dynamic scope. Only the call to bD carries the role.
static unsigned optional_role;
uint64_t fire_optional_role(uint64_t next) {
    unsigned saved=optional_role;
    optional_role=(next==PROVED || next==GAVE_UP)?(unsigned)next:0;
    return saved;
}
enum { Q_SLOTS="""))
    orig,=[s for s in (b/'bytebuf.fire').read_text().splitlines() if s.startswith('def smBB(')]
    anchor='if bD(d,e,0)=1 then 0 else let i:=On(119)'
    assert orig.count(anchor)==1
    scoped='let saved:=sys_fire_optional_role(2);let verdict:=bD(d,e,0);let back:=sys_fire_optional_role(saved);if verdict=1 then 0 else let i:=On(119)'
    anchor=anchor.split('On(119)')[0];scoped=scoped.split('On(119)')[0]
    src=b/'live_ir/lower_setup.py'
    before='then liveRemainder(a,c)=1 else bD(a,c,0)=1'
    after='then liveRemainder(a,c)=1 else let saved:=sys_fire_optional_role(1);let verdict:=bD(a,c,0);let back:=sys_fire_optional_role(saved);verdict=1'
    assert (l/'pair.fire').read_text().count(before)==1
    replace(src,('old=Image(',f"""# Private dynamic labels. Keep every definition in the same position.
for before,after in {[(anchor.encode(),scoped.encode()),(before.encode(),after.encode())]!r}:
    assert new.count(before)==1
    new=new.replace(before,after)
old=Image("""),("(b'smDl',b'smDe')","(b'smDl',b'smDe',b'smBB',b'zw')"))
def apply(tree,mode):
    if mode not in (1,2,3,7):raise ValueError(mode)
    label(tree)
    b=tree/'bootstrap';l=b/'live';p=l/'pipeline.h';q=l/'queue.h'
    replace(b/'live_ir/abi.py',('_LIVE = {','_LIVE = {\n    "fire_optional_dispatch": "i64 ptr i64",'))
    # Keep the direct check (including the writer's own extra bounds
    # derivation) exactly once. No worker policy change for tagged queries.
    anchor='def liveProduce(m):=\n'
    worker=anchor+'''let hint:=sys_fire_optional_dispatch(rtRoot(),m);
if hint!=0 then
(let directLocal:=liveBound(m,0);
if directLocal!=0 then
(let posted:=sys_fire_pool_send(rtRoot(),m,1);
let checked:=if directLocal=2 then sys_fire_interval_confirm(liveOrdinary(m))else sys_fire_share_result(m,1,ce(8));
sys_fire_pool_reply(rtRoot(),m,checked,0))else
let posted:=sys_fire_pool_send(rtRoot(),m,3);hint-1)else
'''
    replace(b/'live_ir/lower_setup.py',('old=Image(',f'''assert new.count({anchor.encode()!r})==1
new=new.replace({anchor.encode()!r},{worker.encode()!r})
old=Image('''),("b'smBB',b'zw')","b'smBB',b'zw',b'liveProduce')"))
    with (l/'optional.h').open('x') as out:out.write(f'#define OPTIONAL_MODE {mode}\n'+(here/'optional.h').read_text())
    replace(q,('mode, flag, wait_only;','mode, flag, wait_only, role;'),
     ('} qu;', '} qu;\n#include "optional.h"'),
     ('if (first_miss && !(populated && live_hits())) bound_policy.defer_remainder=0;', '''if (first_miss && !(populated && live_hits()) &&
        !((OPTIONAL_MODE&4) && populated && first_miss==2 && !qu.single))
        bound_policy.defer_remainder=0;'''),
     ('local>2 || (local==2', 'local>3 || (local==3 && !role_dispatch(r,mode)) || (local==2'),
     ('mode,r[533]!=0,local!=0};','mode,r[533]!=0,local!=0,tagged_role(r,mode)};'),
     ('return mode==20000 ? 5 : 4;', 'return mode==20000 && flights.offer.expect==GAVE_UP ? 5 : 4;'))
    replace(p,('    unsigned has_site;', '''    unsigned optional;
    unsigned expect;
    unsigned has_site;'''),
     ('''            // No evidence supports a rewrite. GAVE_UP is the exact worker
            // answer, not a counterexample and never a proof certificate.
            if (!f->decline || result!=GAVE_UP || extra) bad_reply();''','''            // Reuse only a fully confirmed branch. Never convert a guess
            // to a receipt. The current dynamic role may already be clear.
            QItem q=qu.sh->row[k];
            if (!f->decline || f->has_site || extra || result!=f->expect ||
                (result!=PROVED && result!=GAVE_UP) || f->optional!=q.role) bad_reply();
            if (f->optional) {
                if (q.flag || q.wait_only!=1 || f->expect!=f->optional) bad_reply();
            } else if (q.flag!=1 || q.wait_only>1 ||
                (q.wait_only && !(OPTIONAL_MODE&4)) ||
                f->expect!=(q.wait_only?PROVED:GAVE_UP)) bad_reply();'''),
     ('r[533]==1 && !r[357] && qu.active', '''(r[533]==1 || ((OPTIONAL_MODE&1) && populated && !qu.single &&
         tagged_role(r,20000))) && !r[357] && qu.active'''),
     ('''        !decline_enabled(r) || q.mode!=20000 || q.flag!=1) bad_reply();
    if (q.wait_only) {++flights.hinted;return 0;}''','''        !decline_enabled(r) || q.mode!=20000 ||
        flights.offer.optional!=tagged_role(r,20000) ||
        flights.offer.optional!=q.role || flights.offer.has_site) bad_reply();
    if (flights.offer.optional) {
        if (q.flag || r[533] || q.wait_only!=1) bad_reply();
        flights.offer.expect=flights.offer.optional;
    } else {
        if (q.flag!=1 || r[533]!=1 || q.wait_only>1) bad_reply();
        if (q.wait_only) {
            ++flights.hinted;
            if (!(OPTIONAL_MODE&4) || qu.single || !populated) return 0;
            flights.offer.expect=PROVED;
        }
    }'''),
     ('    f->decline=mode==20000;', '''    f->decline=mode==20000;
    f->optional=tagged_role(r,mode);
    f->expect=GAVE_UP;'''))
    replace(l/'queue.fire',('-- Five declines only the tagged optional rewrite. A wrong prediction','-- Five declines an optional rewrite. Four can tentatively take it. A wrong prediction'))
