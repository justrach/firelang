"""Retain exact dependency prefixes across unrelated context appends."""
from pathlib import Path
from hashlib import sha256
import sys
def apply(root):
    p=Path(root)/'bootstrap/live/reuse.h'
    if p.is_symlink() or sha256(p.read_bytes()).hexdigest()!='d9c35da849e172b299881d48fffbba41548407a7eb88bc5381536b8ca885f2ae':
        raise ValueError('unexpected reuse.h')
    s=p.read_text()
    def change(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(a)
        s=s.replace(a,b)
    change('size_t generation,count,walks,shared,bytes;', '''size_t generation,count,walks,shared,bytes;
    size_t shifts,changed,across,owners,carried;''')
    change('    if (reuse.audit)\n        fprintf',r'''    if (reuse.audit)
        fprintf(stderr,"prefix append %zu %zu %zu %zu %zu\n",reuse.shifts,
                reuse.changed,reuse.across,reuse.owners,reuse.carried);
    if (reuse.audit)
        fprintf''')
    change('static size_t reuse_prefix(void) {','''// Text indices begin at 1 and grow at each successful command. Each
// definition is assigned once. A fact can extend an existing list even
// when the head is unchanged. Check every link of every consumed owner.
// Name pinning is monotone. All retained references were unpinned when
// numbered (ord_bound otherwise returns SIZE_MAX). Each one must still
// be unpinned because the same ID occupies the same unpinned queue slot.
// A forward reference only needs the same number. Its own command bytes
// are checked when we reach its row, or read anew by the ordinary walk.
static size_t reuse_unchanged(size_t shared) {
    for (size_t j=0;j<shared;++j) {
        const Name *v=names+queue[j];
        if (v->def>reuse.generation) return j;
        for (size_t f=v->facts;f;f=texts[f-1].next)
            if (f>reuse.generation) return j;
    }
    return shared;
}
static size_t reuse_prefix(void) {''')
    change('    if (reuse.generation!=text_count) reuse.count=0;\n    reuse.generation=text_count;',
           '''    if (reuse.generation>text_count) reuse.count=0;
    int shifted=reuse.generation!=text_count;''')
    change('    size_t keep=shared;', '''    size_t keep=shifted ? reuse_unchanged(shared) : shared;
    if (reuse.audit && shifted && reuse.count) {
        ++reuse.shifts;
        reuse.changed+=keep<shared;
    }
    // Only validated rows survive the generation advance. Never trim
    // shared itself on a changed fact: later owners may be renumbered
    // only if the common input queue also changed.
    reuse.generation=text_count;''')
    change('        if (reuse.audit) reuse_verify(keep,carried);','''        if (reuse.audit && shifted) {
            ++reuse.across;reuse.owners+=keep;reuse.carried+=carried;
        }
        if (reuse.audit) reuse_verify(keep,carried);''')
    # Store only request-local bytes and integer indices. No page or
    # pointer survives this compiler child. A collision loses work only.
    start=s.index('static struct {')
    end=s.index('} reuse;',start)
    s=s[:start]+"""enum { REUSE_PAGES=8 };
typedef struct {
    size_t generation,count;
    ReuseRow rows[REUSE_COUNT];
    unsigned char data[REUSE_BYTES];
} ReusePage;
static struct {
    unsigned enabled,audit;
    size_t walks,shared,bytes;
    size_t shifts,changed,across,owners,carried;
    ReusePage pages[REUSE_PAGES];
"""+s[end:]
    change('    reuse.count=0;', '    for (unsigned i=0;i<REUSE_PAGES;++i) reuse.pages[i].count=0;')
    change('static void reuse_verify(size_t keep', 'static void reuse_verify(const ReusePage *page,size_t keep')
    change('reuse_verify(keep,carried)', 'reuse_verify(page,keep,carried)')
    change('static size_t reuse_unchanged(size_t shared)', 'static size_t reuse_unchanged(const ReusePage *page,size_t shared)')
    change('reuse_unchanged(shared)', 'reuse_unchanged(page,shared)')
    for field in ['generation','count','data','rows']:
        change_from='reuse.'+field
        if change_from not in s:raise ValueError(field)
        s=s.replace(change_from, 'page->'+field)
    change('    if (!question || initial>UINT32_MAX) { page->count=0; return 0; }',"""    if (!question || initial>UINT32_MAX) {
        for (unsigned i=0;i<REUSE_PAGES;++i) reuse.pages[i].count=0;
        return 0;
    }
    if (!initial) return 0;
    // Select one independent candidate. Only the full comparison below
    // determines whether any byte can be carried.
    ReusePage *page=reuse.pages+(queue[0]%REUSE_PAGES);""")
    p.write_text(s)
if __name__=='__main__':apply(sys.argv[1])
