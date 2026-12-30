"""Split the last proof-cache header from provisional SQLite writes on adopted builds."""
import hashlib, sys
from pathlib import Path

def apply(root):
    base=Path(root)/'bootstrap'
    cache=base/'proofcache.c'
    pipe=base/'live/pipeline.h'
    for path,expected in [(cache,'6e2dd32da9237f398b5ec6aa6ee9ac2f54cf73c1c22baa0ff67a8d4a0e0cb4c2'),
                          (pipe,'00f8142c93e4f085241e8efd5c517dbf3844bdb6108ef59382f7c9828bf4f742')]:
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
            raise ValueError(path)
    def edit(s, old, new):
        if s.count(old)!=1: raise ValueError(old)
        return s.replace(old,new)
    s=cache.read_text()
    s=edit(s, '    stage_emit=emit;\n    int staged_cache = complete && stage_begin();', '''    // The last possible COMMIT by end_reads() was above stage_begin.
    // After the marker, accept only the original zero. Never return to
    // exchange or end_reads with a provisional transaction open.
    int staged_cache = complete && stage_begin();
    if (complete==2) complete=early_zero(pair[0],staged_cache);''')
    s=edit(s, '    int emit = argc > 2;', '''    int emit = argc > 2;
#ifdef FIRE_LIVE
    stage_emit=emit; // Must be visible to both normal and standby checkers.
#endif''')
    s=edit(s, 'static int exchange(int fd, const Digest compiler, const Digest helper) {',r'''#ifdef FIRE_LIVE
enum { EARLY_STAGE=40000000 };
static int early_zero(int fd,int staged) {
    uint64_t terminal[3];
    int ok=receipt_exact(fd,terminal,sizeof terminal) &&
           !terminal[0] && !terminal[1] && !terminal[2];
    const char *log=getenv("FIRE_LIVE_EARLY_STAGE_STATS");
    if (log && !strcmp(log,"1"))
        fprintf(stderr,"early stage: staged=%d zero=%d\n",staged,ok);
    return ok;
}
#endif
static int exchange(int fd, const Digest compiler, const Digest helper) {''')
    s=edit(s,'    unsigned consecutive = 0;', '''#ifdef FIRE_LIVE
    int fetched=0;
#endif
    unsigned consecutive = 0;''')
    s=edit(s, '        if (!added && !length && !header[2]) return 1;', '''        if (!added && !length && !header[2]) return 1;
#ifdef FIRE_LIVE
        // 2 grants no authority to finish or publish. The caller still
        // consumes the mandatory zero header before draining the object.
        if (header[2]==EARLY_STAGE)
            return !added && !length && stage_emit && pipeline_attempt==3 && fetched ? 2 : 0;
#endif''')
    s=edit(s, '                if (!fetch_functions(fd, added, length)) return 0;', '''#ifdef FIRE_LIVE
                if (fetched || added>TEXT_LIMIT || length>TEXT_LIMIT || length%8) return 0;
#endif
                if (!fetch_functions(fd, added, length)) return 0;
#ifdef FIRE_LIVE
                fetched=1;
#endif''')
    p=pipe.read_text()
    p=edit(p,'    site_merge();\n    if (flights.late) qstop();', '''    site_merge();
    // No further query, reply, description or SAVE is possible. Tell
    // the helper it may prepare writes while we retire the workers.
    // prCE still sends the real zero only after successful retirement.
    if (flights.late && pipeline_attempt==3 && stage_emit &&
        pair_state.adopted==1 && !pair_state.writer &&
        qu.owner==getpid() && compiler_pid==qu.owner) {
        const uint64_t early[3]={0,0,EARLY_STAGE};
        if (!send_all(1,(const unsigned char *)early,sizeof early)) bad_reply();
    }
    if (flights.late) qstop();''')
    cache.write_text(s)
    pipe.write_text(p)

if __name__=='__main__': apply(sys.argv[1])
