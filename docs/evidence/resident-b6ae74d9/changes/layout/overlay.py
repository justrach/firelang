"""Patch a pinned disposable compiler kit, retaining both ordinary helpers."""
from pathlib import Path
from hashlib import sha256
here=Path(__file__).resolve().parent
def edit(p,*pairs):
    s=p.read_text()
    for a,b in pairs:
        if s.count(a)!=1:raise ValueError(a)
        s=s.replace(a,b)
    p.write_text(s)
def apply(root,mode):
    b=root/'bootstrap'
    ir=b/'live_ir'
    h=ir/'layout.py'
    if mode not in (1,2,3,4) or (root/'.git').exists() or h.exists() or h.is_symlink():raise ValueError(mode)
    for row in (here/'pins.txt').read_text().splitlines():
        digest,p=row.split()
        if (b/p).is_symlink() or sha256((b/p).read_bytes()).hexdigest()!=digest:raise ValueError(p)
    h.write_text(f'MODE={mode}\n'+(here/'layout.py').read_text())
    edit(ir/'lower.py',('import platform','import platform\nimport layout'),
         ("        self.arena=arena_defs(self)", """        self.arena=arena_defs(self)
        names={self.token(self.r[d+1]):d for d in self.defs}
        for n,src in [(b'a4',b'def a4():bool:=ce(4)=1||ce(4)=3'),(b'arL',b'def arL(s:bool):=if s then 33554432 else 8388608')]:
            pos=self.r[self.r[names[n]+1]]-4
            actual=bytes(self.src[pos:self.r[3]]).split(b'\\n',1)[0].replace(b'rtLoad(rtRoot()+32)',b'ce(4)')
            require(actual==src,('changed mode helper',n,actual))"""),
         ("        print('@root = internal global i64 0, align 8')","""        print('@root = internal global i64 0, align 8')
        require(self.arena[names[b'ce']]==b'ce' and self.arena[names[b'put']]==b'put','helpers')
        layout.emit_guards(names[b'ce'],names[b'put'])"""),
         ('        fast,slow,done=self.fresh(),self.fresh(),self.fresh()',"""        if self.image.context and self.d not in (self.image.main,self.image.owner):
            return layout.access(self,name,idx,read,args,ok)
        fast,slow,done=self.fresh(),self.fresh(),self.fresh()"""))
