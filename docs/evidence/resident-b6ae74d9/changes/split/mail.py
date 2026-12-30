"""Coalesce private solver notifications. Only the existing checker can consume a reply."""
from pathlib import Path
from hashlib import sha256
import sys

helpers=r'''// A fresh gate serves one attempt. Reservation never publishes a reply.
// Each index is used at most once, even if the worker is interrupted.
// Each successful CAS publishes the immutable node and the prior chain.
typedef struct {
    atomic_uint tickets,head;
    struct {uint32_t word,next;} nodes[Q_SLOTS];
} MailBox;
static struct {
    unsigned count,batches,words_seen;
    uint32_t words[Q_SLOTS];
} mail_local;
static int mail_push(MailBox *m,uint32_t word) {
    unsigned i=atomic_load_explicit(&m->tickets,memory_order_relaxed);
    do {
        if (i>=Q_SLOTS) return -1;
    } while (!atomic_compare_exchange_weak_explicit(&m->tickets,&i,i+1,
                                        memory_order_relaxed,memory_order_relaxed));
    m->nodes[i].word=word;
    unsigned old=atomic_load_explicit(&m->head,memory_order_acquire);
    do {
        m->nodes[i].next=old;
    } while (!atomic_compare_exchange_weak_explicit(&m->head,&old,i+1,
                                        memory_order_acq_rel,memory_order_acquire));
    return !old;
}
static int mail_cut(MailBox *m,unsigned issued) {
    if (mail_local.count || !issued || issued>Q_SLOTS) return 0;
    unsigned head=atomic_exchange_explicit(&m->head,0,memory_order_acq_rel);
    if (!head) return 0;
    unsigned tickets=atomic_load_explicit(&m->tickets,memory_order_relaxed);
    unsigned num=0;
    while (head) {
        if (head>Q_SLOTS || head>tickets || num>=Q_SLOTS) return 0;
        uint32_t word=m->nodes[head-1].word;
        if (!(word&3) || ((word>>2)&3)==3 || (word>>4)>=issued) return 0;
        mail_local.words[num++]=word;
        head=m->nodes[head-1].next;
    }
    // Last in memory is oldest. Only expose complete bounded lists.
    mail_local.count=num;
    mail_local.words_seen+=num;
    ++mail_local.batches;
    return 1;
}
'''
def apply(root):
    d=Path(root)/'bootstrap/live'
    ledger=d/'ledger.h'
    queue=d/'queue.h'
    for f,h in [(ledger,'ffb0a845b387a4c41cffa40fd82f2cdb3bc41937bed85aa67e797124a119fd20'),
                (queue,'7d1907229744338ad595541691b27d26cab7ce322c5d7764f96d2c972d7bd1f3')]:
        if f.is_symlink() or sha256(f.read_bytes()).hexdigest()!=h:raise ValueError(f)
    def replace(text,a,b):
        if text.count(a)!=1:raise ValueError(a)
        return text.replace(a,b)
    s=replace(ledger.read_text(),'#include <dirent.h>','#include <dirent.h>\n'+helpers)
    s=replace(s,'} LedgerGate;','    MailBox mail;\n} LedgerGate;')
    s=replace(s,'    atomic_init(&lgpool.a->state,L_WAIT);','''    atomic_init(&lgpool.a->mail.tickets,0);
    atomic_init(&lgpool.a->mail.head,0);
    atomic_init(&lgpool.a->state,L_WAIT);''')
    s=replace(s,'static void ledger_report(void) {',r'''static void ledger_report(void) {
    if (lgpool.active && lgpool.owner==getpid() && ledger_eq("FIRE_LIVE_MAIL_STATS","1"))
        fprintf(stderr,"solver mail tickets=%u batches=%u words=%u pending=%u\n",
            atomic_load(&lgpool.a->mail.tickets),mail_local.batches,mail_local.words_seen,mail_local.count);''')
    q=replace(queue.read_text(),'#define Q_FULL (UINT32_MAX-1u)', '''#define Q_FULL (UINT32_MAX-1u)
#define MAIL_WAKE (UINT32_MAX-2u)
_Static_assert(Q_SLOTS*16u < MAIL_WAKE, "reserved mail word");''')
    q=replace(q,'    qsignal(qu.out,(qu.target<<4)|(bv<<2)|(unsigned)(verdict+1));','''    uint32_t word=(qu.target<<4)|(bv<<2)|(unsigned)(verdict+1);
    if (ledger_child) {
        int wake=mail_push(&lgpool.a->mail,word);
        if (!wake) return verdict;
        if (wake==1) word=MAIL_WAKE;
    }
    qsignal(qu.out,word);''')
    q=replace(q,'    return *word>=Q_FULL ||','    return *word>=MAIL_WAKE ||')
    q=replace(q,'''    if (!qreceive(&word,until) ||
        (word==UINT32_MAX && !pipeline_attempt)) {''','''    if (mail_local.count) {
        int64_t now=qmillis();
        if (now<0 || now>=until || !qu.active) {qstop();return 0;}
        word=mail_local.words[--mail_local.count];
    } else {
        if (!qreceive(&word,until)) {qstop();return 0;}
        if (word==MAIL_WAKE) {
            if (!lgpool.active || !lgpool.a || pipeline_attempt!=3 ||
                !mail_cut(&lgpool.a->mail,Q_SLOTS)) {qstop();return 0;}
            // Later pushes can join a cut after its wake entered the pipe.
            // Capture issued after detachment, before exposing any word.
            unsigned issued=atomic_load_explicit(&qu.sh->issued,memory_order_acquire);
            if (issued>Q_SLOTS) {qstop();return 0;}
            for (unsigned i=0;i<mail_local.count;i++) {
                if ((mail_local.words[i]>>4)>=issued) {qstop();return 0;}
            }
            word=mail_local.words[--mail_local.count];
        }
    }
    if (word==UINT32_MAX && !pipeline_attempt) {''')
    q=replace(q,'            if (qu.rx.next==qu.rx.count) {','            if (!mail_local.count && qu.rx.next==qu.rx.count) {')
    ledger.write_text(s)
    queue.write_text(q)
if __name__=='__main__':apply(Path(sys.argv[1]))
