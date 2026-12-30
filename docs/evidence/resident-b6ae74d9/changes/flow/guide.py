"""Only the compiler build changes. Neither the application pipeline nor proof logic changes."""
from pathlib import Path
import hashlib
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
origin='15b77c7645d9bb4c24974bade582857abe2ebf827b048de071965f82a10cd222'
use='-fprofile-use="$work/guide.profdata" -Werror=backend-plugin -Werror=profile-instr-out-of-date -Werror=profile-instr-unprofiled'
link='clang -std=c11 -O3 -mcpu=apple-m3 -flto=full -Wall -Wextra -Werror bootstrap/live/host.c "$work/compiler.o" -o "$work/firelive" "$@"'

assert __debug__
home=Path(__file__).resolve().parent
def apply(root,mode):
    assert mode in (1,2,3,4)
    build=root/'bootstrap/build-live.sh'
    dest=root/'bootstrap/live_ir/edit.txt'
    if sha(build)!=origin or dest.exists():raise ValueError('unexpected inputs')
    text=build.read_text()
    assert text.count(link)==text.count(use)==1
    src=home/('whole.txt' if mode==4 else 'hybrid.txt' if mode==2 else 'decision.txt')
    dest.write_bytes(src.read_bytes())
    edit=use.replace('guide.profdata','edited.profdata')
    if mode in (1,2,3,4):text=text.replace(use,edit)
    if mode in (2,3,4):
        text=text.replace(link,link.replace('bootstrap/live/host.c',edit+' bootstrap/live/host.c'))
    convert='xcrun llvm-profdata merge -o "$work/guide.profdata" "$work/ir/training.txt"'
    assert text.count(convert)==1
    text=text.replace(convert,convert+'\nxcrun llvm-profdata merge -o "$work/edited.profdata" "$work/ir/edit.txt"')
    build.write_text(text)
    assert 'profile-generate' not in text and 'collect' not in text and 'instrument.py' not in text
