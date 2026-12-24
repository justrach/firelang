#!/usr/bin/env python3
"""No two slots or areas of fgrep's arena overlap, and neither do those of the records and shared words in it.

fgrep.fire keeps everything in one arena with fixed offsets. The compiler proves that each access is inside the
arena, not that two names stand for different bytes. This script reads the offsets from the source, adds the sizes
from the table below, and fails on an overlap, on a slot it does not know, and on a literal offset without a name.

Usage: python3 bench/dropin/check_fgrep_layout.py [FILE.fire] [--list]
"""
import re
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / 'examples/tools/pure/fgrep.fire'
SCALARS = (65536, 67584)
# Names whose values are offsets of single words in the scalar area.
SLOT = re.compile(r'(O|P|N|C|L|F|G|W)_[A-Z0-9]+|Q_(TOP|END|FULL|ACC|FREE|PICK)|R_SEL|X_(POS|ROW|LAST|TRY|TRYROW)')

# Area, start, size in bytes. "build" areas are used while the patterns are compiled, "plan" areas only afterwards.
AREAS = '''
gram table            | 0                     | 65536                | search
automaton, selection  | M_SEL                 | 256                  | search
automaton, forward    | M_FWD                 | 256                  | search
automaton, reverse    | M_REV                 | 256                  | search
classes of case pairs | 68352                 | 26 * 8               | build
byte classes          | 68608                 | 3 * 256              | search
members of classes    | 69376                 | 3 * 256              | search
K_MAP                 | K_MAP                 | 256 * 4              | build
K_CLS                 | K_CLS                 | 256 * 4              | build
K_MAP2                | K_MAP2                | 512 * 4              | build
K_ONE                 | K_ONE                 | 256                  | build
BYTES                 | BYTES                 | 256 * 4              | search
scans                 | SCANS                 | 4 * 256              | search
RUN_SET               | RUN_SET               | 256                  | search
MASK_AT               | MASK_AT               | 4 * 256              | search
PICKS                 | PICKS                 | SRC_MAX * 4          | search
group separator       | SEP_LO                | SEP_CAP              | search
REFS                  | REFS                  | 2048 * 4             | search
block of characters   | CHARS_AT              | 512                  | search
bytes after a block   | KIDS_AT               | 64 * 4               | search
cases of characters   | CASES_AT              | 128 * 16             | search
sets with a name      | NAMED_AT              | 16 * 16              | build
forms of a letter     | FORMS_AT              | 8 * 4                | build
plan set aside        | KEPT                  | 9 * 256              | search
its scalars           | KEPT2                 | L_NS + 8 - L_MODE    | search
staged output         | OUT_LO                | OUT_CAP              | search
parser frames         | 262144                | 2002 * 40            | parse
names of groups (-P)  | NAMES                 | NAME_MAX * 12        | parse
ranges of a set (-P)  | PAIRS                 | (PAIR_MAX + 1) * 8   | parse
name of a property    | PROP_AT               | 64                   | parse
kinds of characters   | KINDS_AT              | 32                   | parse
items of a sequence   | 262144                | 24 + ITEM_MAX * 4    | build
PLACES                | PLACES                | SAMPLE_MAX * 4       | plan
WORDS                 | WORDS                 | SAMPLE_MAX * 4       | plan
SRC                   | SRC                   | SRC_MAX * 1024       | plan
MASKS                 | MASKS                 | SAMPLE_MAX * 8       | plan
BITS                  | BITS                  | 256 * 4              | plan
SCORES                | SCORES                | 3 * SRC_MAX * 256    | plan
SEEN_AT               | SEEN_AT               | RUN_MAX * 64 * 8     | plan
SAMPLES               | SAMPLES               | 64 * 8               | plan
CANDS                 | CANDS                 | COVER_MAX * CAND_MAX * 24 | plan
NCAND                 | NCAND                 | COVER_MAX * 16       | plan
TRY                   | TRY                   | 4 * 8                | plan
BEST                  | BEST                  | 4 * 8                | plan
NBEST                 | NBEST                 | 8                    | plan
COVER_COST            | COVER_COST            | 8                    | plan
HITS_RATE             | HITS_RATE             | 8                    | plan
HITS_KEPT             | HITS_KEPT             | 8                    | plan
HITS_TRIED            | HITS_TRIED            | 8                    | plan
OLD                   | OLD                   | 4 * 24               | plan
NOLD                  | NOLD                  | 8                    | plan
OLD_COST              | OLD_COST              | 8                    | plan
RUN_TRY               | RUN_TRY               | 3 * 8 + 32           | plan
HITS                  | HITS                  | 64 * 8               | plan
HITS_END              | HITS_END              | 8                    | plan
TRY_SET               | TRY_SET               | 5 * 8                | plan
RANGE_BEST            | RANGE_BEST            | 2 * 8                | plan
reachOf               | 593856                | 4 * 8                | plan
HALVES                | HALVES                | 4 * 64 * 8           | plan
state hash tables     | 655360                | 3 * 65536            | search
current name          | NAME_LO               | 65536                | search
open directories (-R) | LOOP_LO               | LOOP_MAX * 16        | search
directories held open | HELD_LO               | HELD_MAX * 16        | search
saved file scalars    | SAVE_LO               | G_HALT - F_KEEP      | search
transition rows       | 1048576               | 8388608 - 1048576    | search
marks                 | MARK_LO               | MARK_CAP             | search
output held back      | HOLD_LO               | HOLD_CAP             | search
'''
# Parsing ends before the automata are built, and both before anything is searched or planned.
APART = ({'parse', 'build'}, {'parse', 'plan'}, {'build', 'plan'})
# Fields that are longer than others, the size of the record, and names that are no fields. Fields of RECORDS have
# 8 bytes, those of HALVES 4.
RECORDS = {'M_': ({'M_STARTS': 48}, 256, ('M_SEL', 'M_FWD', 'M_REV')),
           'S_': ({'S_DIST': 32, 'S_USE': 64, 'S_SET': 40}, 256, ())}
HALVES = {'CS_': ({'CS_LEAD': 64 * 4}, 328, ('CS_SIZE',))}
WORDS = {'SH_': ({'SH_OPTIONS': 256, 'SH_DIRS': 512}, 1024, ('SH_MIN',)),
         'B_': ({'B_DATA': 488}, 512, ())}

# Constants in the range of offsets that are something else: sizes, limits and a position in the input buffer.
NUMBERS = {'MANY', 'WIDE', 'READ', 'BLOCK', 'IO_LO', 'PART', 'OVER', 'EXACT', 'SOON', 'LARGE', 'HUGE', 'MIDDLE'}


def overlaps(items):
    """Pairs of items (start, end, name, phase) that share a byte in the same phase."""
    items = sorted(items)
    for i, (_, end, name, phase) in enumerate(items):
        for start2, _, name2, phase2 in items[i + 1:]:
            if start2 >= end:
                break
            if {phase, phase2} not in APART:
                yield f'{name} (up to {end}) and {name2} (from {start2})'


def main():
    args = [arg for arg in sys.argv[1:] if arg != '--list']
    text = Path(args[0]).read_text() if args else SOURCE.read_text()
    code = re.sub(r'--.*', '', text)
    consts = {}
    for name, value in re.findall(r'^def ([A-Z][A-Z0-9_]*)\(\) : u64 := ([0-9]+)\s*$', code, re.M):
        if name in consts:
            sys.exit(f'{name} is defined twice')
        consts[name] = int(value)
    value = lambda expr: eval(expr, {'__builtins__': {}}, consts)

    bad = []
    items = [(consts[name], consts[name] + 8, name, 'search') for name in consts if SLOT.fullmatch(name)]
    slots = {item[0] for item in items}
    bad += [f'{name} is outside the scalar area' for start, _, name, _ in items if not SCALARS[0] <= start < SCALARS[1]]
    for line in AREAS.strip().splitlines():
        name, start, size, phase = (part.strip() for part in line.split('|'))
        items.append((value(start), value(start) + value(size), name, phase))
    bad += overlaps(items)
    if consts['HOLD_LO'] + consts['HOLD_CAP'] != consts['HOLD_END'] or consts['HOLD_LO'] != consts['AR']:
        bad.append('the output held back does not lie between AR and HOLD_END')

    for prefix, (long, size, others) in {**RECORDS, **HALVES, **WORDS}.items():
        unit = 8 if prefix in RECORDS else 4 if prefix in HALVES else 1
        fields = [(consts[name], consts[name] + long.get(name, unit), name, prefix) for name in consts
                  if name.startswith(prefix) and name not in others]
        bad += overlaps(fields)
        bad += [f'{name} ends after its record' for _, end, name, _ in fields if end > size]
        if '--list' in sys.argv:
            print(*(f'{prefix:4} {start:9} .. {end:9}  {name}' for start, end, name, _ in sorted(fields)), sep='\n')

    # A constant that could be an offset has to be in the table, unless it is known to be something else.
    named = set(re.findall(r'[A-Z][A-Z0-9_]*', AREAS)) | NUMBERS | {'AR'}
    for name, number in consts.items():
        if SCALARS[0] <= number < consts['HOLD_END'] and not SLOT.fullmatch(name) and name not in named:
            bad.append(f'{name} ({number}) is neither in the table of areas nor in the list of other numbers')

    # Offsets are spelled out where a call would cost too much: each has to be the start of something above.
    known = slots | {start for start, _, _, _ in items} | {start + 8 for start, _, name, _ in items if name == 'NCAND'}
    for number in re.findall(r'byte(?:Get|Set)(?:32|64)?\(a, ([0-9]{5,8})\b', code):
        if int(number) not in known:
            bad.append(f'the literal offset {number} is not the start of a slot or an area')

    if '--list' in sys.argv:
        print(*(f'{phase:6} {start:9} .. {end:9}  {name}' for start, end, name, phase in sorted(items)), sep='\n')
    if bad:
        sys.exit('\n'.join(bad))
    print(f'check_fgrep_layout: {len(slots)} slots and {len(items) - len(slots)} areas, none overlap')


if __name__ == '__main__':
    main()
