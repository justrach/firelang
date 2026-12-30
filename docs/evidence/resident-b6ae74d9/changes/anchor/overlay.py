"""Move the native prediction fork. Never change a proof or link decision."""
from pathlib import Path
from hashlib import sha256
here=Path(__file__).resolve().parent
def edit(p,*changes):
    s=p.read_text()
    for a,b in changes:
        if s.count(a)!=1:raise ValueError((p,a,s.count(a)))
        s=s.replace(a,b)
    p.write_text(s)
def apply(root,mode):
    b=root/'bootstrap'
    l=b/'live'
    h=l/'anchor.h'
    if mode not in (1,2,3,4) or (root/'.git').exists() or h.exists() or h.is_symlink():raise ValueError(mode)
    for row in (here/'pins.txt').read_text().splitlines():
        digest,p=row.split()
        if (b/p).is_symlink() or sha256((b/p).read_bytes()).hexdigest()!=digest:raise ValueError(p)
    h.write_text(f'#define ANCHOR {mode}\n'+(here/'anchor.h').read_text())
    pair=l/'pair.h'
    edit(pair,('    if (mprotect((void *)left,right-left,PROT_READ)) return;',
             """    if (mprotect((void *)left,right-left,PROT_READ)) {
        if (mprotect((void *)left,right-left,PROT_READ|PROT_WRITE)) _exit(90);
        free(pair_state.shadow);pair_state.shadow=NULL;
        munmap(c,sizeof *c);
        return;
    }"""),
         ('static uint64_t phase_origin;', '''static struct { unsigned started,confirmed,guessing; } anchor;
static uint64_t phase_origin;'''),
         ('    METRIC(projected,c->projected);','    METRIC(anchor,anchor.started); METRIC(confirmed,anchor.confirmed);\n    METRIC(projected,c->projected);'),
         ('    if (pair_state.mode==1) {','    if (anchor.started && !anchor.confirmed) {\n        free(pair_state.shadow);pair_state.shadow=NULL;\n        return phase_fallback();\n    }\n    if (pair_state.mode==1) {'))
    q=l/'queue.h'
    contents=q.read_text()
    i=contents.index('    if ((!launched || branches) && enabled')
    j=contents.index('    // A single producer',i)
    launch=contents[i:j]
    if mode==1:
        # No producer exists when the moved fork acquires its read-only view.
        launch=launch.replace('if (early) (void)launch_reap(qu.children[0]);','pair_reap();')
        launch=launch.replace('An early writer\n        // cannot see the mapping, which was allocated after its fork.', 'The producer\n        // also starts after protection has been installed.')
        edit(q,(contents[i:j],''),('    unsigned early=start && !strcmp(start,"1");',
          '    unsigned early=start && !strcmp(start,"1");\n'+launch.replace('    if (pair_state.child) {','    if (pair_state.child) {\n        anchor.started=1;')))
    else:
        edit(q,('#include "ledger.h"','#include "ledger.h"\n#include "anchor.h"'),
             (launch,'    if (!anchor.started) {\n'+launch+'    }\n'))
        if mode==2:
            edit(q,('    int parked=ledger_select(r,n,jobs,replies);','''    if (n==16 && live_hits() && batch_hit==2 && anchor_fork(r)) return 7;
    int parked=ledger_select(r,n,jobs,replies);'''))
        else:
            edit(b/'live_ir/lower.py',("        print('@root = internal global i64 0, align 8')","""        print('declare void @fire_anchor_probe(ptr,i32)')
        self.anchors=[]
        print('@root = internal global i64 0, align 8')"""),
                 ("        require(not self.context or self.setter_seen, 'missing root setter')",
                  "        require(self.anchors.count('ask')==1 and self.anchors.count('walk')>0,self.anchors)\n        require(not self.context or self.setter_seen, 'missing root setter')"),
                 ("        print('entry:\\n  br label %loop\\nloop:')","""        print('entry:')
        if self.image.token(self.r[self.d+1])==b'wAsk':
            self.image.anchors.append('ask')
            print('  call void @fire_anchor_probe(ptr %arena,i32 0)')
        print('  br label %loop\\nloop:')"""),
                 ("            if ref in self.image.arena and self.d not in self.image.arena:",f"""            if self.image.token(r[ref+1])==b'smDe' and self.image.token(r[self.d+1])==b'wDe':
                self.image.anchors.append('walk')
                if {mode}==4:self.inst('call void @fire_anchor_probe(ptr %arena,i32 1)')
            if ref in self.image.arena and self.d not in self.image.arena:"""))
    edit(q,('    return Q_PARENT;', '''    // A prediction can consume no authority before ordinary admission.
    if (anchor.started && enabled && populated && batch_hit==2 && live_hits() && !r[502] &&
        !r[140] && !r[154] && (!launched || branches) && r[8] && qu.owner==getpid())
        anchor.confirmed=1;
    return Q_PARENT;'''))
