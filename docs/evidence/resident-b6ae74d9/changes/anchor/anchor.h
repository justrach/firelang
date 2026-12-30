// Start a private native prediction before the ordinary pool. Never act
// as the checker on the helper or solver connection.
static int anchor_safe(const uint64_t *r) {
    return r && lgpool.manager>0 && lgpool.owner==compiler_pid &&
        pipeline_attempt==3 && !ledger_child && enabled && populated &&
        early_candidate && r[8]==1 && !r[4] && !r[304] && !r[530] &&
        !r[140] && !r[141] && !r[154] && !r[502] && r[529] &&
        r[150] && !pair_state.child && !qu.active && compiler_pid==getpid();
}
static int anchor_fork(uint64_t *r) {
    if (!anchor_safe(r) || !launch_supported(r) || !ledger_eq("FIRE_JOBS","16") ||
        !ledger_eq("FIRE_LIVE_FANOUT","2")) return 0;
    pair_prepare(r);
    if (!pair_state.child) return 0;
    qu.owner=getpid();
    pid_t pid=fork();
    if (pid<0) {
        phase_unlock();
        free(pair_state.shadow);
        munmap(pair_state.child,sizeof *pair_state.child);
        memset(&pair_state,0,sizeof pair_state);
        return 0;
    }
    if (!pid) {
        ledger_detach();
        qchild();
        mirror_writer();
        ex.lanes=NULL;
        site_pending=NULL;
        for (size_t i=0;i<shared_count;i++)
            if (mprotect(shared_regions[i].base,shared_regions[i].size,PROT_NONE)) _exit(74);
        r[8]=0;
        dry_mode=ledger_eq("FIRE_LIVE_DRY_EFFECTS","1");
        return 1;
    }
    pair_state.pid=pid;
    if (mprotect(pair_state.child,sizeof *pair_state.child,PROT_READ)) {
        pair_reap();
        bad_reply();
    }
    anchor.started=ANCHOR;
    return 0;
}
#if ANCHOR >= 3
// In the prediction only, anticipate the queue transition. A wrong
// declaration number or effect remains visible in the complete snapshot.
void fire_anchor_probe(uint64_t *r,unsigned before) {
    if (anchor.guessing) {
        if (!before) {
            r[510]=r[309];
            anchor.guessing=0;
            dry_mode=ledger_eq("FIRE_LIVE_DRY_EFFECTS","1");
        }
        return;
    }
    if (before!=(ANCHOR==4) || r[509]!=16 || !r[308] || r[510] ||
        !anchor_fork(r)) return;
    r[304]=7;
    r[509]=0;
    r[530]=r[511]=1;
    if (before) {
        // Walk the prefix to discover the first question.
        dry_mode=0;
        anchor.guessing=1;
    } else r[510]=r[309];
}
#endif
