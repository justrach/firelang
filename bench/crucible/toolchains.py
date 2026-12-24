"""How each language is built. One release command per language, printed in every report."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

EXT = {'c': 'c', 'fire': 'fire', 'rust': 'rs', 'zig': 'zig', 'go': 'go', 'rattle': 'rs', 'blood': 'blood'}
LANGS = ('fire', 'rust', 'zig', 'go', 'rattle', 'blood')
# Blood builds packages, not files. A program is the namespace `app` of this one.
BLOOD_PACKAGE = 'Package {\n    name: "app"\n    entry: "app.main"\n}\n'


def fire() -> str:
    return os.environ.get('CRUCIBLE_FIREC', str(ROOT / 'firec'))


def rattle() -> str | None:
    """A wrapper that takes SRC -o EXE. Rattle ships no such command; see README.md."""
    return os.environ.get('CRUCIBLE_RATTLE') or shutil.which('rattlec-build')


def command(lang: str, src: Path, out: Path) -> list[str]:
    s, o = str(src), str(out)
    if lang == 'c':
        return ['gcc', '-O3', '-std=c11', s, '-o', o, '-lm', '-pthread']
    if lang == 'fire':
        return [fire(), 'build', '--release', s, '-o', o]
    if lang == 'rust':
        return ['rustc', '--edition', '2024', '-C', 'opt-level=3', '-A', 'warnings', s, '-o', o]
    if lang == 'zig':
        return ['zig', 'build-exe', '-O', 'ReleaseFast', s, '-femit-bin=' + o]
    if lang == 'go':
        return ['go', 'build', '-o', o, s]
    if lang == 'rattle':
        tool = rattle()
        if not tool:
            raise FileNotFoundError('no Rattle build wrapper; set CRUCIBLE_RATTLE')
        return [tool, s, '-o', o, '-O3']
    if lang == 'blood':
        return ['blood', 'build', '--release', '-o', o]
    raise ValueError(lang)


def available(lang: str) -> bool:
    if lang == 'rattle':
        return rattle() is not None
    tool = {'c': 'gcc', 'fire': fire(), 'rust': 'rustc', 'zig': 'zig', 'go': 'go', 'blood': 'blood'}[lang]
    return bool(shutil.which(tool) or Path(tool).exists())


def version(lang: str) -> str:
    cmd = {
        'c': ['gcc', '--version'], 'fire': [fire(), '--version'], 'rust': ['rustc', '--version'],
        'zig': ['zig', 'version'], 'go': ['go', 'version'], 'blood': ['blood', '--version'],
    }.get(lang)
    if cmd is None:
        return os.environ.get('CRUCIBLE_RATTLE_VERSION', 'unknown revision')
    r = subprocess.run(cmd, capture_output=True, text=True)
    return (r.stdout or r.stderr).splitlines()[0].strip()


def build(lang: str, src: Path, out: Path, timeout: float = 300) -> tuple[bool, str]:
    """Returns (accepted, diagnostics). Each build runs in its own folder, with warm global caches."""
    with tempfile.TemporaryDirectory(prefix='crucible-') as tmp:
        work = Path(tmp) / f'main.{EXT[lang]}'
        shutil.copyfile(src, work)
        if lang == 'blood':
            (Path(tmp) / 'package.blood').write_text(BLOOD_PACKAGE)
        try:
            r = subprocess.run(command(lang, work, out), cwd=tmp, capture_output=True, text=True,
                               timeout=timeout, errors='replace')
        except subprocess.TimeoutExpired:
            return False, f'build timed out after {timeout:.0f} s'
        except FileNotFoundError as exc:
            return False, str(exc)
        return r.returncode == 0 and out.exists(), (r.stdout + r.stderr).replace(tmp + '/', '')
