"""Inline guarded arena accessors in the trusted resident compiler source only."""
import re
import sys


# The system-mode lexer uses ASCII identifiers. Ignore literals, comments,
# qualified names and anything more complex than one immutable local or
# a decimal cell number. In system mode Ly treats every double quote as a
# delimiter (backslashes only escape characters in single-quoted bytes).
CALL = re.compile(
    rb'''"[^"]*"|'(?:\\.|[^'\\])*'|--[^\n]*|'''
    rb'(?<![.a-zA-Z_0-9])(?:(ce|po|e[1-8DF]|Cl|On)\(([A-Za-z_]\w*|[1-9]\d{0,3})\)|put\(([1-9]\d{0,3}),)'
)
FIELDS = {b'ce': 0, b'po': 0, b'eD': 13, b'eF': 15, **{f'e{i}'.encode(): i for i in range(1, 9)}}
ACCESSORS = {
    b'ce': b'def ce(a):=if a>=8388608&&a>=arL(a4())then aC(0,"invalid arena read")else rtLoad(rtRoot()+a*8)',
    b'put': b'def put(a,b):=if a=0||a>=8388608&&a>=arL(a4())then aC(0,"invalid arena write")else rtStore(rtRoot()+a*8,b)',
    b'Cl': b'def Cl(a):=put(a,0)',
    b'On': b'def On(a):=put(a,1)',
    b'po': b'def po(a):=ce(a)',
    **{name: b'def ' + name + b'(a):=ce(a+' + str(off).encode() + b')'
       for name, off in FIELDS.items() if off},
}
# Keep space for the downstream transport redirections under the compiler
# source limit. Unexpanded calls still use the checked original definitions.
MAX_SOURCE = 1048576 - 1024


# Collapse disjoint sK literal groups over one immutable token. At most
# one spelling can match, so the sum equals its slot code, or zero.
# Only use the checked front overlay whose precise lookup we implement.
FRONT_SLOTS = b'def sK(a,b,c,d,e,f,g,h):=let k:=sys_fire_type_literals(rtRoot(),a,c,d,e,f,g,h);if k=7 then aC(0,"invalid arena read")else if k=0 then 0 else b+k-1'
SK = rb'sK\(([A-Za-z_]\w*),(\d+)((?:,(?:0|"[A-Za-z0-9_.]+")){6})\)'
GROUPS = re.compile(
    rb'''"[^"]*"|'(?:\\.|[^'\\])*'|--[^\n]*|'''
    rb'(?<![.a-zA-Z_0-9])' + SK + rb'(?:\+' + SK + rb')*')


def packed(match):
    if not match[1]:
        return match[0]
    # Refuse a group in a larger product, difference or unary expression.
    # Parentheses and the lower-precedence comparison operators are safe.
    before = match.string[:match.start()].rstrip()[-1:]
    after = match.string[match.end():].lstrip()[:1]
    if before in (b'-', b'*', b'/', b'%', b'!') or after in (b'*', b'/', b'%'):
        return match[0]
    names = {}
    mask = 0
    for arg, base, args in re.findall(SK, match[0]):
        if arg != match[1]:
            return match[0]
        for i, token in enumerate(args[1:].split(b',')):
            if token == b'0':
                continue
            word = token[1:-1]
            value = int(base) + i
            if word in names or len(word) > 25 or value >= 676:
                return match[0]
            names[word] = value
            mask |= 1 << ((word[0] + 17 * len(word)) % 64)
    if not names or match[1] == b'liveSet':
        return match[0]
    # A..Z encodes the length and two base-26 digits. All bytes are
    # printable, non-NUL, and valid within a system-mode string literal.
    table = b''.join(bytes((65 + len(k), 65 + v // 26, 65 + v % 26)) + k
                     for k, v in names.items())
    return (b'(let liveSet:=sys_fire_type_set(rtRoot(),' + match[1] + b',' +
            str(mask).encode() + b',"' + table + b'");if liveSet=8388608 then ' +
            match[0] + b' else liveSet)')


def expand(source):
    if b'def tyD(t):=let k:=sys_fire_type_decl(rtRoot(),t);' in source and FRONT_SLOTS in source.splitlines():
        lowered = GROUPS.sub(packed, source)
        if len(lowered) <= MAX_SOURCE:
            source = lowered
    # If the compiler ever rebinds the arena during a request, taking the
    # base address before evaluating a store's value could change its target.
    roots = (b'rtSetRoot(neB(67108864))', b'rtSetRoot(neB(arL(s||x)*8))')
    if len(re.findall(rb'\brtSetRoot\s*\(', source)) != 1 or not any(root in source for root in roots):
        raise ValueError('unexpected resident arena initialization')
    remaining = MAX_SOURCE - len(source)

    def rewrite(match):
        nonlocal remaining
        original = match[0]
        op, arg, dest = match.groups()
        if dest or op in (b'Cl', b'On', b'ce') and arg.isdigit():
            slot = int(dest or arg)
            if slot >= 1024:
                return original
            addr = b'rtRoot()+' + str(slot * 8).encode()
            if op == b'ce':
                text = b'rtLoad(' + addr + b')'
            else:
                text = b'rtStore(' + addr + b',' + {b'Cl': b'0)', b'On': b'1)', None: b''}[op]
        elif op in FIELDS and not arg.isdigit():
            # Wrap the addition in u64 before checking the index, just as
            # in e1..e8. The original accessor owns the error path.
            offset = FIELDS[op]
            index = arg + (b'+' + str(offset).encode() if offset else b'')
            text = (b'(if ' + index + b'>=8388608 then ' + original +
                    b' else rtLoad(rtRoot()+(' + index + b')*8))')
        else:
            return original
        extra = len(text) - len(original)
        if extra > remaining:
            return original
        remaining -= extra
        return text

    output = []
    seen = set()
    for line in source.splitlines(keepends=True):
        name = line[4:].partition(b'(')[0] if line.startswith(b'def ') else None
        if name in ACCESSORS:
            if line.rstrip() != ACCESSORS[name] or name in seen:
                raise ValueError('unexpected resident arena accessor ' + name.decode())
            seen.add(name)
            output.append(line)
        else:
            output.append(CALL.sub(rewrite, line))
    if seen != ACCESSORS.keys():
        raise ValueError('missing resident arena accessor')
    return b''.join(output)


if __name__ == '__main__':
    sys.stdout.buffer.write(expand(sys.stdin.buffer.read()))
