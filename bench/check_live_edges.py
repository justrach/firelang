#!/usr/bin/env python3
"""Compare ordered proof dependency walks in real resident compilations."""
import os
from pathlib import Path
import re
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver
from check_resident import session


# DFS enters A, B and then C. C refers twice to the unfinished A and
# once to B. orNa prepends its links, so smFirst must see B, A, A.
# D adds a separate owner with a self edge.
GRAPH = '''partial def edgeA(n: u64) : u64 requires n <= 32 :=
  if n = 0 then 1 else edgeB(n - 1)
partial def edgeB(n: u64) : u64 requires n <= 32 :=
  if n = 0 then 2 else edgeC(n - 1)
partial def edgeC(n: u64) : u64 requires n <= 32 :=
  if n = 0 then 3 else if n = 1 then edgeA(0)
  else if n = 2 then edgeA(1) else edgeB(n - 1)
partial def edgeD(n: u64) : u64 :=
  if n = 0 then 0 else edgeD(n - 1)
partial def main() : u64 := if edgeD(3) = 0 then edgeA(12) else 0
'''
CHANGED = GRAPH.replace('edgeA(1)', 'edgeB(1)')
BROKEN = CHANGED.replace('edgeB(1)', 'edgeB(33)')
TARGETS = ('macos-arm64', 'linux-x64', 'windows-x64')
TRACE = re.compile(rb'^test-edge ([01]) (edge[A-D]) (edge[A-D])$', re.MULTILINE)


def instrument(path):
    # Only the disposable host gets probes. Observe visits immediately
    # before smFirst, including duplicate calls whose callee is already open.
    # Inject failure at the one optional allocation, leaving the compiler's
    # arena, ordinary allocation paths and all proof obligations untouched.
    source = path.read_text()
    call = 'smFirst(e1(l))'
    alloc = 'sys_calloc(1,8+(4093+n)*16)'
    assert source.count(call) == 2 and source.count(alloc) == 1
    source = source.replace(call, 'testEdgeVisit(l,0)', 1).replace(call, 'testEdgeVisit(l,1)', 1)
    source = source.replace(alloc, 'if liveFlag("FIRE_TEST_EDGE_OOM")then'
                            '(let note:=say("test-edge-oom")+pNL();0)else ' + alloc)
    path.write_text(source + '''
def testEdgeVisit(l,path):=
let a:=say("test-edge ")+Ct(path)+say(" ")+say(toS(e1(ce(l))))+say(" ")+say(toS(e1(e1(l))))+pNL();
smFirst(e1(l))
''')


def visits(fire, target, enabled, fail):
    expected = b'1' if enabled and not fail else b'0'
    with patch.dict(os.environ, FIRE_LIVE_EDGES=str(int(enabled)), FIRE_TEST_EDGE_OOM=str(int(fail))), \
            session(fire, 'build', 1, GRAPH, '--target', target, library=True) as edit:
        for text, calls in ((GRAPH, [b'edgeB', b'edgeA', b'edgeA']),
                            (CHANGED, [b'edgeB', b'edgeB', b'edgeA'])):
            log = edit(text)
            assert log.splitlines().count(b'test-edge-oom') == int(fail), log
            rows = TRACE.findall(log)
            assert {mode for mode, _, _ in rows} == {expected}, log
            assert [(owner, callee) for _, owner, callee in rows] == (
                [(b'edgeC', callee) for callee in calls] + [(b'edgeD', b'edgeD')]), log
        edit(BROKEN, error=b'cannot prove call requirement')
        edit(GRAPH)


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident checking requires macOS or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-edges-') as tmp, patch.dict(
            os.environ, FIRE_LIVE_EDGES='1', FIRE_LIVE_PROOFS='1', FIRE_CACHE_VERIFY='1'):
        fire = driver(ROOT, Path(tmp) / 'tree')
        # Exercise the unmodified host and worker snapshot path first.
        # session compares each object/diagnostic with a fresh compiler and
        # verifies that a failed edit preserves the previous output.
        for target in TARGETS:
            with session(fire, 'build', 4, GRAPH, '--target', target, library=True) as edit:
                edit(GRAPH)
                edit(CHANGED)
                edit(BROKEN, error=b'cannot prove call requirement')
                edit(GRAPH)
        instrument(fire.parent / 'bootstrap/live/edges.fire')
        for target in TARGETS:
            visits(fire, target, enabled=False, fail=False)
            visits(fire, target, enabled=True, fail=False)
            visits(fire, target, enabled=True, fail=True)
    print('Resident dependency order, duplicates, mutations and allocation fallback passed.')


if __name__ == '__main__':
    main()
