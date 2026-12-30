"""Move exact reply comparison to the verified cache helper on adopted objects."""
from pathlib import Path
from hashlib import sha256
import sys
def apply(root):
    p=Path(root)/'bootstrap'
    cache=p/'proofcache.c'
    pair=p/'live/pair.h'
    for f,h in [(cache,'6e2dd32da9237f398b5ec6aa6ee9ac2f54cf73c1c22baa0ff67a8d4a0e0cb4c2'),
                (pair,'44215e54373ac662e479923545c65a07a7392f323e887b7742a0ab349af3665d')]:
        if f.is_symlink() or sha256(f.read_bytes()).hexdigest()!=h:raise ValueError(f)
    def r(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(a)
        s=s.replace(a,b)
    s=cache.read_text()
    r('static int fetch_functions(int fd, uint64_t count, uint64_t outgoing) {',r'''#ifdef FIRE_LIVE
enum { FETCH_COMPARE=40000000 };
static int receipt_exact(int,void *,size_t);
// The helper alone builds the true batch under the normal read snapshot.
// Never size an allocation from the prediction or consume a subsequent
// header before comparison. Buffered surplus remains with receipt_exact.
static int compare_fetch(int fd,const Bytes *batch) {
    uint64_t n;
    if (batch->n>4*TEXT_LIMIT || !receipt_exact(fd,&n,8) || n!=batch->n) return 0;
    unsigned char chunk[32768];
    for (size_t at=0;at<batch->n;) {
        size_t left=batch->n-at;
        size_t part=left<sizeof chunk ? left : sizeof chunk;
        if (!receipt_exact(fd,chunk,part) || memcmp(chunk,batch->at+at,part)) return 0;
        at+=part;
    }
    const char *stats=getenv("FIRE_LIVE_COMPARE_STATS");
    if (stats && !strcmp(stats,"1"))
        fprintf(stderr,"native compare bytes=%zu\n",batch->n+8);
    return 1;
}
#endif
static int fetch_functions(int fd, uint64_t count, uint64_t outgoing, int deferred) {''')
    r('    int sent = send_all(fd, (unsigned char *)&length, 8) && send_all(fd, batch.at, batch.n);',
      '''    int sent;
#ifdef FIRE_LIVE
    if (deferred) sent=compare_fetch(fd,&batch);
    else
#else
    (void)deferred;
#endif
    sent = send_all(fd, (unsigned char *)&length, 8) && send_all(fd, batch.at, batch.n);''')
    r('    unsigned consecutive = 0;', '''#ifdef FIRE_LIVE
    unsigned fetched=0;
#endif
    unsigned consecutive = 0;''')
    r('            if (header[2] == FETCH) {\n                if (!fetch_functions(fd, added, length)) return 0;', '''#ifdef FIRE_LIVE
            if (header[2]==FETCH_COMPARE) {
                if (!stage_emit || pipeline_attempt!=3 || fetched || added>TEXT_LIMIT ||
                    length>TEXT_LIMIT || length%8) return 0;
                fetched=2;
                if (!fetch_functions(fd,added,length,1)) return 0;
            } else
#endif
            if (header[2] == FETCH) {
#ifdef FIRE_LIVE
                if (fetched) return 0;
                fetched=1;
#endif
                if (!fetch_functions(fd, added, length,0)) return 0;''')
    r('    stage_emit=emit;\n    int staged_cache', '    int staged_cache')
    r('    open_store(trusted);','''#ifdef FIRE_LIVE
    stage_emit=emit;
#endif
    open_store(trusted);''')
    cache.write_text(s)
    s=pair.read_text()
    r('    if (!send_all(1,w->ask,w->ask_n)) bad_reply();','''    // wire_fetch_ok and wire_reply_ok checked the immutable message.
    // The last word is FETCH. Keep the image untouched. The comparison
    // completes before the helper accepts any following frame. No SAVE,
    // object or readiness notification is committed on a failed attempt.
    if (pipeline_attempt==3 && pair_state.mode==4) {
        uint64_t tag=FETCH_COMPARE;
        if (w->ask_n<24 || w->ask_n>sizeof w->ask || w->reply_n<8 ||
            w->reply_n>sizeof w->reply ||
            !send_all(1,w->ask,w->ask_n-8) ||
            !send_all(1,(const unsigned char *)&tag,8) ||
            !send_all(1,w->reply,w->reply_n)) bad_reply();
        pair_state.received=pair_ns(); // submission only on this path
        return;
    }
    if (!send_all(1,w->ask,w->ask_n)) bad_reply();''')
    pair.write_text(s)
if __name__=='__main__':apply(sys.argv[1])
