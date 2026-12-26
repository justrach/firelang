// Private transport for a speculative proof traversal. Only solver results
// are returned. Parent still checks the exact command and context.
#include <poll.h>
#include <time.h>
enum { Q_SLOTS=8192, Q_BYTES=TEXT_LIMIT*2, Q_PARENT=4, Q_WRITER, Q_SOLVER };
typedef struct { uint32_t prefix, offset, size, mode, flag; } QItem;
typedef struct {
    atomic_uint issued;
    QItem row[Q_SLOTS];
    unsigned char prefix[TEXT_LIMIT], scopes[Q_BYTES];
} QShared;
static struct {
    QShared *sh;
    pid_t owner, children[16];
    unsigned count;
    int in,out;
    unsigned used,length,queried,matched,active,scanning,target;
    unsigned char answer[Q_SLOTS], extra[Q_SLOTS];
    unsigned follow;
} qu;
static void pairclose(int p[2]) { close(p[0]);close(p[1]); }

static void qstop(void);
static void qchild(void) {
    close(0);close(1);close(2);
    solver_detach();
    sigset_t mask;
    if (signal(SIGPIPE,SIG_DFL)==SIG_ERR || signal(SIGALRM,SIG_DFL)==SIG_ERR ||
        sigemptyset(&mask) || sigaddset(&mask,SIGALRM) ||
        sigprocmask(SIG_UNBLOCK,&mask,NULL)) _exit(1);
    // Bound orphan lifetime if even the main compiler is killed.
    alarm(3);
    share.enabled=share.pending=0;
}

// Before any local Z3 context. A pipe failure or missing worker can
// cause local retries only. All workers relinquish the helper socket.
uint64_t fire_pool_begin(uint64_t *r, unsigned n) {
    if (n<3 || n>16 || ATOMIC_INT_LOCK_FREE!=2) return 0;
    int jobs[2],replies[2];
    qu.sh=live_shared(sizeof *qu.sh);
    if (!qu.sh || pipe(jobs)) return 0;
    atomic_init(&qu.sh->issued,0);
    if (pipe(replies)) {pairclose(jobs);return 0;}
    if (atexit(qstop)) {pairclose(jobs);pairclose(replies);return 0;}
    qu.owner=getpid();
    for (unsigned i=0;i<n;++i) {
        pid_t pid=fork();
        if (pid<0) break;
        if (!pid) {
            qchild();
            close(replies[0]);qu.out=replies[1];r[8]=0;
            if (i==0) {close(jobs[0]);qu.in=jobs[1];return Q_WRITER;}
            close(jobs[1]);qu.in=jobs[0];return Q_SOLVER;
        }
        qu.children[qu.count++]=pid;
    }
    pairclose(jobs);close(replies[1]);qu.in=replies[0];qu.active=1;
    if (qu.count<2) {qstop();return 0;}
    return Q_PARENT;
}
static void qsignal(int fd, uint32_t value) {
    ssize_t sent;
    do sent=write(fd,&value,sizeof value);while(sent<0&&errno==EINTR);
    if (sent!=sizeof value) _exit(0);
}
uint64_t fire_pool_send(uint64_t *r,uint64_t mode,unsigned local) {
    unsigned id=atomic_load_explicit(&qu.sh->issued,memory_order_relaxed);
    if (id>=Q_SLOTS || r[160]<qu.length || r[160]>=r[151] || r[151]>TEXT_LIMIT-256 ||
        r[151]-r[160]>Q_BYTES-qu.used || kill(compiler_pid,0)!=0) _exit(0);
    const unsigned char *base=(void *)(uintptr_t)r[150];
    QItem *q=qu.sh->row+id;
    *q=(QItem){r[160],qu.used,r[151]-r[160],mode,r[533]!=0};
    memcpy(qu.sh->prefix+qu.length,base+qu.length,q->prefix-qu.length);
    qu.length=q->prefix;
    memcpy(qu.sh->scopes+qu.used,base+q->prefix,q->size);
    qu.used+=q->size;
    atomic_store_explicit(&qu.sh->issued,id+1,memory_order_release);
    if (!local) qsignal(qu.in,id);
    qu.target=id;
    return 0;
}
uint64_t fire_pool_take(uint64_t *r) {
    uint32_t id;
    ssize_t got;
    do got=read(qu.in,&id,sizeof id);while(got<0&&errno==EINTR);
    if (got!=sizeof id || id>=Q_SLOTS ||
        id>=atomic_load_explicit(&qu.sh->issued,memory_order_acquire) ||
        kill(compiler_pid,0)!=0) _exit(0);
    QItem q=qu.sh->row[id];
    if (q.prefix<qu.length || q.prefix>TEXT_LIMIT-256 ||
        q.size>TEXT_LIMIT-256-q.prefix || q.offset>Q_BYTES || q.size>Q_BYTES-q.offset)
        _exit(0);
    unsigned char *base=(void *)(uintptr_t)r[150];
    memcpy(base+qu.length,qu.sh->prefix+qu.length,q.prefix-qu.length);
    qu.length=q.prefix;
    memcpy(base+q.prefix,qu.sh->scopes+q.offset,q.size);
    r[160]=q.prefix; r[151]=q.prefix+q.size; r[533]=q.flag;
    qu.target=id;
    return q.mode;
}
uint64_t fire_pool_reply(const uint64_t *r,uint64_t mode,uint64_t verdict,unsigned bv) {
    const QItem *q=qu.sh->row+qu.target;
    const unsigned char *base=(void *)(uintptr_t)r[150];
    if (q->mode!=mode || q->prefix!=r[160] || q->prefix+q->size!=r[151] ||
        memcmp(base,qu.sh->prefix,q->prefix) ||
        memcmp(base+q->prefix,qu.sh->scopes+q->offset,q->size)) _exit(0);
    if (verdict>2 || bv>2) _exit(0);
    qsignal(qu.out,(qu.target<<4)|(bv<<2)|(unsigned)(verdict+1));
    return verdict;
}
static void qstop(void) {
    if (!qu.active || getpid()!=qu.owner) return;
    qu.active=0; close(qu.in);
    for (unsigned i=0;i<qu.count;++i) {
        pid_t pid=qu.children[i], found;
        do found=waitpid(pid,NULL,WNOHANG); while (found<0 && errno==EINTR);
        if (found!=0) continue;
        kill(pid,SIGKILL);
        while (waitpid(pid,NULL,0)<0 && errno==EINTR) {}
    }
    qu.count=0;
}
static int64_t qmillis(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC,&ts)) return -1;
    return ts.tv_sec*INT64_C(1000)+ts.tv_nsec/1000000;
}
static unsigned qreply(int64_t until) {
    struct pollfd p={qu.in,POLLIN,0};
    uint32_t word;
    int64_t now=qmillis();
    if (now<0 || now>=until || poll(&p,1,(int)(until-now))<=0 || read(qu.in,&word,sizeof word)!=sizeof word ||
        (word>>4)>=Q_SLOTS || !(word&3) || qu.answer[word>>4] ||
        (word>>4)>=atomic_load_explicit(&qu.sh->issued,memory_order_acquire)) {
        qstop();return 0;
    }
    qu.answer[word>>4]=word&3;
    qu.extra[word>>4]=(word>>2)&3;
    return 1;
}
// Each row and its prefix are immutable once published. Only the parent
// updates qu.length after checking each newly appended byte. No cache
// key, completion order or speculative verdict is proof of a match.
uint64_t fire_pool_find(const uint64_t *r,uint64_t mode) {
    ++qu.queried;
    if (!qu.active || r[160]<qu.length || r[151]>TEXT_LIMIT || r[151]<=r[160]) return 0;
    const unsigned char *base=(void *)(uintptr_t)r[150];
    // Only the immediate bit-vector follow-up to a matching failed
    // integer approximation may consume an attached solver answer.
    unsigned previous=qu.follow;
    qu.follow=0;
    if (previous && mode==154) {
        QItem q=qu.sh->row[previous-1];
        unsigned extra=qu.extra[previous-1];
        if (extra && extra<=2 && q.mode==300000 && q.prefix==r[160] &&
            q.size==r[151]-r[160] && !memcmp(base+q.prefix,qu.sh->scopes+q.offset,q.size)) {
            ++qu.matched;
            return extra+1;
        }
        return 0;
    }
    unsigned k=qu.scanning;
    int64_t until=qmillis();
    if (until<0) {qstop();return 0;}
    until+=500;
    for (;;) {
        unsigned n=atomic_load_explicit(&qu.sh->issued,memory_order_acquire);
        if (n>Q_SLOTS) {qstop();return 0;}
        for (;k<n;k++) {
            QItem q=qu.sh->row[k];
            if (q.prefix>r[160]) return 0;
            if (q.prefix<r[160]) {qu.scanning=k+1;continue;}
            if (q.mode!=mode || q.size!=r[151]-r[160] ||
                q.offset>Q_BYTES || q.size>Q_BYTES-q.offset ||
                memcmp(base+q.prefix,qu.sh->scopes+q.offset,q.size)) continue;
            if (memcmp(base+qu.length,qu.sh->prefix+qu.length,q.prefix-qu.length)) {
                qstop();return 0;
            }
            qu.length=q.prefix;
            while (!qu.answer[k]) if (!qreply(until)) return 0;
            unsigned answer=qu.answer[k];
            qu.scanning=k+1;
            if ((answer==1 && mode==154) || (mode!=154 && answer>2)) return 0;
            if (mode==300000 && answer==1 && qu.extra[k]) qu.follow=k+1;
            ++qu.matched;
            return answer;
        }
        if (!qreply(until)) return 0;
    }
}
uint64_t fire_pool_finish(void) {
    qstop();
    const char *show=getenv("FIRE_LIVE_QUEUE_STATS");
    if (show && !strcmp(show,"1"))
        fprintf(stderr,"resident queue: issued=%u queried=%u matched=%u\n",
            atomic_load(&qu.sh->issued),qu.queried,qu.matched);
    return 0;
}

uint64_t fire_pool_hit(void) { qu.follow=0;return 0; }
