#!/usr/bin/env python3
"""Restore a pinned Fire compiler experiment or run a private resident host."""
import argparse
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
BASE = '22727c3dd50134655dec1628b52d12466f3d4ee4'
# Full repository tree IDs from applying the original, unsplit source patches.
TREES = {
    'projection': 'efe4c85c540f0a31bc19633921012aa4a5aafdc0',
    'state': 'd7a2d8aef275520bf744e87def9e4f3b01d349f9',
    'retained': 'e08b60f145b1348d414499427d7b05ee143142e2',
    'relations': 'd39b1bac9a2e5037dfeb1ac721f74b970c89fabb',
    'foreground': 'd55ec3dc755d97a953c324c82c9ac6ca6287a7e9',
    'order': '1eed18eb6725a8e0fa1da8b6131c07ebc5825f96',
}
PROFILE = ('names-proofs-link-keys-slice-share-terms-reparse-fastlink-batch-bind-'
           'overlap-owner-sites-ahead-witness-edges-tokens-front-arena-j8-m4')
COMMON = dict(QUEUE=1, OPAQUE=1, PRODUCE=1, MISS_FILTER=1, EARLY=1, PREFILL=1,
              PIPELINE=3, LOCAL=2, INTERVAL=3, FLOW=1, RANGE_BV=1, WORD_BOUNDS=1)
OPTIONS = {
    'beta': ('BETA',), 'bounds': ('ACCEL',), 'relations': ('BETA', 'ACCEL'),
    'word': ('WORD_FIRST',), 'short': ('PREFIX_CUT',), 'order': ('WORD_FIRST', 'PREFIX_CUT'),
    'foreground': ('WORD_FIRST', 'BETA', 'ACCEL'),
    'reuse': ('PHASE',), 'both': ('WORD_FIRST', 'PHASE'),
    'off': (),
}


def git(cwd, *args):
    return subprocess.check_output(['git', *args], cwd=cwd, text=True).strip()


def restore(dest, name):
    if dest.exists() or dest.is_symlink():
        raise SystemExit(f'Choose a new worktree path. Already present: {dest}')
    dest = dest.absolute()
    git(HERE, 'worktree', 'add', '--detach', '--no-checkout', dest, BASE)
    git(dest, 'sparse-checkout', 'set', '--cone', 'bootstrap', 'bench', 'examples',
        'docs', 'proofs', 'runtime', 'std', 'tests')
    git(dest, 'checkout', '--detach', BASE)
    parts = ['retained']
    if name == 'foreground':
        parts.append('relations')
    if name == 'projection':
        parts.append('state')
    if name != 'retained':
        parts.append(name)
    for part in parts:
        patch = HERE / (part + '.patch')
        git(dest, 'apply', '--check', '--index', patch)
        git(dest, 'apply', '--index', patch)
        if git(dest, 'write-tree') != TREES[part]:
            raise SystemExit(f'Unexpected source tree after {part}. Inspect {dest} before building.')
    # Leave the restored changes editable and unstaged in this new worktree.
    git(dest, 'restore', '--staged', '--', '.')
    print(f'Restored {name} in {dest} at {BASE}. Changes are unstaged.')


def run(dest, source, output, mode, builtin=False, reap=False):
    dest = dest.resolve()
    if not (dest / '.fire-build/firec').is_file():
        raise SystemExit('Run sh bootstrap/build.sh --seed in the restored checkout first.')
    live = dest / 'bootstrap/live'
    if not (live / 'interval.h').is_file():
        raise SystemExit('Expected a restored resident compiler.')
    switches = list(OPTIONS[mode])
    if builtin:
        switches.append('BUILTIN')
    if reap:
        switches.append('REAP')
    host_text = '\n'.join(path.read_text() for path in [live / 'host.c', *live.glob('*.h')])
    for k in switches:
        if 'FIRE_LIVE_' + k not in host_text:
            raise SystemExit(f'This checkout does not contain {k}. Choose the corresponding patch.')
    sys.path.insert(0, str(dest / 'bench'))
    from elite_search import Variant
    with TemporaryDirectory(prefix='fire-checkpoint-') as temp:
        fire, env = Variant.parse(PROFILE).setup(Path(temp) / 'host', dest)
        env.update({'FIRE_LIVE_' + k: str(v) for k, v in COMMON.items()})
        # PHASE=1 is observation only. PHASE=2 permits checked reuse.
        env.update({'FIRE_LIVE_' + k: '2' if k == 'PHASE' else '1' for k in switches})
        subprocess.run(['sh', 'bootstrap/build-live.sh'], cwd=fire.parent, env=env,
                       check=True, stdout=sys.stderr)
        binary = fire.parent / '.fire-build/firelive'
        print('Resident host SHA-256', sha256(binary.read_bytes()).hexdigest(), file=sys.stderr)
        return subprocess.call([fire, 'build', '--resident', source.absolute(), '-o',
                                output.absolute()], env=env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest='action')
    make = commands.add_parser('restore', help='Create a new detached Git worktree')
    make.add_argument('name', choices=TREES)
    make.add_argument('dest', type=Path)
    live = commands.add_parser('run', help='Send one build line per edit on standard input')
    live.add_argument('dest', type=Path)
    live.add_argument('source', type=Path)
    live.add_argument('-o', '--output', type=Path, required=True)
    live.add_argument('--mode', choices=OPTIONS, default='off')
    live.add_argument('--builtin', action='store_true', help='Enable the projection builtin name filter')
    live.add_argument('--reap', action='store_true', help='Enable the projection worker shutdown order')
    args = parser.parse_args()
    if args.action == 'restore':
        restore(args.dest, args.name)
    else:
        return run(args.dest, args.source, args.output, args.mode, args.builtin, args.reap)


if __name__ == '__main__':
    sys.exit(main())
