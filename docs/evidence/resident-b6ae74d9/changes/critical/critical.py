"""Patches only the pinned, private development host. No user compiler changes."""
import hashlib
from pathlib import Path
import mail

def edit(p,old,new):
    src=p.read_text()
    if src.count(old)!=1:raise ValueError(old)
    p.write_text(src.replace(old,new))

def apply(root,mode):
    root=Path(root)
    b=root/'bootstrap'
    p=b/'proofcache.c'
    l=b/'live/ledger.h'
    q=b/'live/queue.h'
    h=b/'live/dispatch.h'
    if mode not in (1,2,3,7) or (root/'.git').exists() or h.exists():raise ValueError(mode)
    for f,digest in [(p,'6e2dd32da9237f398b5ec6aa6ee9ac2f54cf73c1c22baa0ff67a8d4a0e0cb4c2'),
                     (l,'ffb0a845b387a4c41cffa40fd82f2cdb3bc41937bed85aa67e797124a119fd20'),
                     (q,'7d1907229744338ad595541691b27d26cab7ce322c5d7764f96d2c972d7bd1f3')]:
        if f.is_symlink() or hashlib.sha256(f.read_bytes()).hexdigest()!=digest:raise ValueError(f)
    if mode&4:mail.apply(root)
    l.write_text(f'#define CRITICAL_MODE {mode}\n'+l.read_text())
    report='static void ledger_report(void) {'
    if mode&1:
        proto='static void ledger_prepare(int);'
        permit='if (!exact(pair[1],&permit,1) || permit!=83 || !standby_checker_source()) {ledger_cancel();_exit(1);}'
        edit(p,proto,proto+'\nstatic void ledger_renew(void);')
        edit(p,permit,permit+'\n            ledger_renew();')
        anchor='static void ledger_prepare(int permit) {'
        edit(l,anchor,'''static pid_t renewal_pending;
static unsigned renewal_began,renewal_started;
'''+anchor)
        edit(l,'    // The ordinary permission byte remains unread.', '''    if (permit<0) return; // the renewed group already has a current request
    // The ordinary permission byte remains unread.''')
        edit(l,'''    if (poll(&pending,1,2000)!=1 || !(pending.revents&POLLIN))
        ledger_cancel();''','''    int ready=poll(&pending,1,2000);
    if (ready!=1 || !(pending.revents&POLLIN)) {
        ledger_cancel();
        if (!ready) renewal_pending=getpid();
    }''')
        anchor='// Resolve eligibility at the same decision point as the original queue.'
        edit(l,anchor,'''// One new private generation only after a true timeout, confirmed
// retirement and the current request's normal permit and source check.
// The new pool starts cold. Selection and release are still mandatory.
static void ledger_renew(void) {
    if (!renewal_pending || renewal_pending!=getpid() ||
        lgpool.owner!=renewal_pending || lgpool.manager || lgpool.active) return;
    renewal_pending=0;
    renewal_began=1;
    ledger_prepare(-1);
    renewal_started=lgpool.manager>0;
}
'''+anchor)
        edit(l,report,report+r'''
    if (lgpool.stats && lgpool.owner==getpid())
        fprintf(stderr,"renew attempted=%u started=%u active=%u\n",
                renewal_began,renewal_started,lgpool.active);''')
    if mode&2:
        with h.open('xb') as f:f.write(Path(__file__).with_name('dispatch.h').read_bytes())
        edit(l,'#include <dirent.h>','#include <dirent.h>\n#include "dispatch.h"')
        edit(l,'} LedgerGate;','''    Dispatch dispatch;
} LedgerGate;
_Static_assert((int)DISPATCH_LEAVES==(int)L_LEAVES, "same capacity");''')
        edit(l,'The sole shared writes are diagnostics.','Shared gate writes include transport counters and diagnostics.')
        anchor='    atomic_init(&lgpool.a->state,L_WAIT);'
        edit(l,anchor,'    dispatch_init(&lgpool.a->dispatch);\n'+anchor)
        edit(q,'    if (local!=1) qsignal(qu.in,id);','''    if (local!=1) {
        if (lgpool.active) {
            if (!ex.writer || !dispatch_send(&lgpool.a->dispatch,qu.in,id)) _exit(0);
        } else qsignal(qu.in,id);
    }''')
        anchor='            qu.urgent_saved=0;'
        edit(q,anchor,anchor+'''
        } else if (ledger_child) {
            if (!dispatch_take(&lgpool.a->dispatch,qu.in,&id)) _exit(0);''')
        edit(l,report,report+r'''
    if (lgpool.active && lgpool.stats && lgpool.owner==getpid()) {
        Dispatch *d=&lgpool.a->dispatch;
        fprintf(stderr,"forward posted=%u claimed=%u emitted=%u consumed=%u\n",
                atomic_load(&d->posted),atomic_load(&d->claimed),
                atomic_load(&d->emitted),atomic_load(&d->consumed));
    }''')
