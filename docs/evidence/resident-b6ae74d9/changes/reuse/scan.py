"""Apply the existing validated query scanner to complete proof commands."""
from pathlib import Path
import hashlib
EXPECTED={
 'proofcache.c':'6e2dd32da9237f398b5ec6aa6ee9ac2f54cf73c1c22baa0ff67a8d4a0e0cb4c2',
 'live/fast_ask.h':'82e8ac31a9d3818e953d566a6395bb946f369893e1a1124a237f75a85d90c0b3',
 'live/body.h':'ab5215be5779d7e682aa89cc076d759388aba985507af86045d60107e7bf5a42',
 'live/proof_prefix.h':'c9c3855017d5d9370d9ea56ecd684fc91865f4a4c7854185a53e8dd0b1e95b6f'}
CODE=r"""
// Disjoint from an active ask_number. prefix_query only calls compile
// when it has no live candidate plan. Validate before interning. On
// rejection preserve compile_scan including its partial updates.
static int scan_commands(Bytes *out,const unsigned char *p,size_t n) {
    if (!ask_prepare(p,0,n)) return 0;
    size_t start=0;
    unsigned found=0;
    for (size_t g=0;g<ask_plan.count;g++) {
        uint64_t bits=ask_plan.bits[g];
        while (bits) {
            size_t i=ask_plan.offset[g]+(__builtin_ctzll(bits)>>ASK_SHIFT);
            bits&=bits-1;
            if (i<start || (i && live_class[p[i-1]]>=2)) continue;
            size_t j=i+1;
            while (j<n && j-i<=12 && live_class[p[j]]>=2) ++j;
            uint64_t id;
            if (!generated(p+i,j-i,&id)) continue;
            uint32_t idx=name_index(id);
            size_t gap=i-start;
            size_t total=out->n+gap+1+sizeof idx;
            out->at=more(out->at,total,&out->room,1);
            unsigned char *at=out->at+out->n;
            if (gap) memcpy(at,p+start,gap);
            at[gap]=1;
            memcpy(at+gap+1,&idx,sizeof idx);
            out->n=total;
            start=j;
            ++found;
        }
    }
    if (n>start) put(out,p+start,n-start);
    if (command_observe) {
        ++command_stats.calls;command_stats.bytes+=n;command_stats.names+=found;
    }
    return 1;
}
"""
def apply(dest):
    b=Path(dest)/'bootstrap'
    for file,h in EXPECTED.items():
        if (b/file).is_symlink() or hashlib.sha256((b/file).read_bytes()).hexdigest()!=h:raise ValueError(file)
    def insert(file,a,z):
        p=b/file
        s=p.read_text()
        if s.count(a)!=1:raise ValueError(a)
        p.write_text(s.replace(a,z))
    insert('proofcache.c','static int compile_scan(','''static int scan_commands(Bytes *,const unsigned char *,size_t);
static int compile_scan(''')
    insert('proofcache.c','    if (live_scan) return compile_scan(out, p, n);','''    if (live_scan) {
        if (n>=32 && scan_commands(out,p,n)) return 1;
        return compile_scan(out,p,n);
    }''')
    insert('live/fast_ask.h','static void ask_init(void) {','''static int command_observe;
static struct {size_t calls,bytes,names;} command_stats;
static void ask_init(void) {
    const char *observe=getenv("FIRE_LIVE_COMMAND_STATS");
    command_observe=observe && !strcmp(observe,"1");''')
    with (b/'live/fast_ask.h').open('a') as f:f.write(CODE)
    insert('live/body.h','static void body_report(void) {',r'''static void body_report(void) {
    if (command_observe && compiler_pid==getpid())
        fprintf(stderr,"resident commands: calls=%zu bytes=%zu names=%zu\n",
            command_stats.calls,command_stats.bytes,command_stats.names);''')
