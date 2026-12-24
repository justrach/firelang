"""Reference for trap-vm.

check() and execute() follow the two tables of the specification, one instruction at a time.
After WARMUP instructions, compiled blocks do most of the work. A block is a straight piece of code
and all or nothing: if an instruction in it would trap, it changes nothing. So a block never reports
a trap or a result; what blocks cannot do is left to check() and execute().
"""
import sys

MAX = (1 << 64) - 1
WARMUP = 60000
BLOCK = 100
HALT, PUSH, GET, SET, PICK, ADD, SUB, MUL, DIV, MOD, LT, JMP, JZ, CALL, RET = range(15)
HAS_OPERAND = (PUSH, GET, SET, PICK, JMP, JZ, CALL)
PUSHES_ONLY = (PUSH, GET, PICK, CALL)
POPS = {HALT: 1, PUSH: 0, GET: 0, SET: 1, ADD: 2, SUB: 2, MUL: 2, DIV: 2, MOD: 2, LT: 2,
        JMP: 0, JZ: 1, CALL: 0, RET: 1}


class Run:
    def __init__(self, budget, values):
        self.budget = budget
        self.regs = values + [0] * (8 - len(values))
        self.stack = []
        self.pc = 0
        self.steps = 0


def check(code, size, run):
    """Code of the first check that fails for the next instruction, or 0."""
    pc, stack = run.pc, run.stack
    if run.steps == run.budget:
        return 1
    if pc >= len(code):
        return 2
    op = code[pc]
    if op > RET:
        return 3
    if op in HAS_OPERAND and pc + 1 >= len(code):
        return 3
    arg = code[pc + 1] if op in HAS_OPERAND else 0
    if op in (GET, SET) and arg > 7:
        return 3
    if len(stack) < (arg + 1 if op == PICK else POPS[op]):
        return 4
    if op in PUSHES_ONLY and len(stack) >= size:
        return 5
    if op == ADD and stack[-2] + stack[-1] > MAX:
        return 6
    if op == MUL and stack[-2] * stack[-1] > MAX:
        return 6
    if op == SUB and stack[-2] < stack[-1]:
        return 7
    if op in (DIV, MOD) and stack[-1] == 0:
        return 8
    if op in (JMP, CALL) and arg >= len(code):
        return 9
    if op == JZ and stack[-1] == 0 and arg >= len(code):
        return 9
    if op == RET and stack[-1] >= len(code):
        return 9
    return 0


def execute(code, run):
    """Does the next instruction, which passed all checks. HALT returns its value."""
    pc, stack, regs = run.pc, run.stack, run.regs
    op = code[pc]
    arg = code[pc + 1] if op in HAS_OPERAND else 0
    run.pc = pc + (2 if op in HAS_OPERAND else 1)
    run.steps += 1
    if op == HALT:
        return stack.pop()
    if op == PUSH:
        stack.append(arg)
    elif op == GET:
        stack.append(regs[arg])
    elif op == SET:
        regs[arg] = stack.pop()
    elif op == PICK:
        stack.append(stack[-1 - arg])
    elif op == JMP:
        run.pc = arg
    elif op == JZ:
        if stack.pop() == 0:
            run.pc = arg
    elif op == CALL:
        stack.append(pc + 2)
        run.pc = arg
    elif op == RET:
        run.pc = stack.pop()
    else:
        b = stack.pop()
        a = stack.pop()
        if op == ADD:
            stack.append(a + b)
        elif op == SUB:
            stack.append(a - b)
        elif op == MUL:
            stack.append(a * b)
        elif op == DIV:
            stack.append(a // b)
        elif op == MOD:
            stack.append(a % b)
        else:
            stack.append(1 if a < b else 0)
    return None


def build(code, start):
    """Translates the code from start up to the next JZ, RET, HALT or invalid instruction.

    Returns (function, instructions, need, grow): the block reads at most need values that were on
    the stack before it, and at most grow values are on top of them. The function gets the registers
    and the stack and returns the next position, or -1 without any change if an instruction traps.
    """
    n = len(code)
    body = []            # Python statements
    top = []             # names of the values that the block has pushed
    regs = {}            # register -> name of its current value
    written = set()
    low = need = grow = count = names = 0    # low: how many older values were popped
    pc = start
    target = None

    def fresh(text):
        nonlocal names
        names += 1
        body.append('v%d = %s' % (names, text))
        return 'v%d' % names

    def pop():
        nonlocal low, need
        if top:
            return top.pop()
        low += 1
        need = max(need, low)
        return fresh('s[-%d]' % low)

    while count < BLOCK and pc < n:
        op = code[pc]
        if op == HALT or op > RET or (op in HAS_OPERAND and pc + 1 >= n):
            break
        arg = code[pc + 1] if op in HAS_OPERAND else 0
        if (op in (GET, SET) and arg > 7) or (op in (JMP, CALL) and arg >= n):
            break
        count += 1
        after = pc + (2 if op in HAS_OPERAND else 1)
        if op == PUSH:
            top.append(str(arg))
        elif op == GET:
            if arg not in regs:
                regs[arg] = fresh('r[%d]' % arg)
            top.append(regs[arg])
        elif op == SET:
            regs[arg] = pop()
            written.add(arg)
        elif op == PICK:
            if arg < len(top):
                top.append(top[-1 - arg])
            else:
                deep = low + arg - len(top) + 1
                need = max(need, deep)
                top.append(fresh('s[-%d]' % deep))
        elif op == JMP:
            after = arg
        elif op == CALL:
            top.append(str(after))
            after = arg
        elif op == JZ:
            cond = pop()
            if arg < n:
                target = '%d if %s else %d' % (after, cond, arg)
            else:
                body.append('if %s == 0: return -1' % cond)
        elif op == RET:
            target = pop()
            body.append('if %s >= %d: return -1' % (target, n))
        else:
            b = pop()
            a = pop()
            if op == LT:
                top.append(fresh('1 if %s < %s else 0' % (a, b)))
            elif op == DIV or op == MOD:
                body.append('if %s == 0: return -1' % b)
                top.append(fresh('%s %s %s' % (a, '//' if op == DIV else '%', b)))
            else:
                c = fresh('%s %s %s' % (a, {ADD: '+', SUB: '-', MUL: '*'}[op], b))
                body.append('if %s %s: return -1' % (c, '< 0' if op == SUB else '> %d' % MAX))
                top.append(c)
        grow = max(grow, len(top) - low)
        pc = after
        if op == JZ or op == RET:
            break
    if low:
        body.append('del s[-%d:]' % low)
    if top:
        body.append('s += (%s,)' % ', '.join(top))
    for reg in sorted(written):
        body.append('r[%d] = %s' % (reg, regs[reg]))
    body.append('return %s' % (target or pc))
    space = {}
    exec('def block(r, s):\n ' + '\n '.join(body), space)
    return space['block'], count, need, grow


def hurry(code, size, blocks, run):
    """Runs whole blocks. It stops at a block in which the run ends, before that block."""
    regs, stack, pc, steps, budget = run.regs, run.stack, run.pc, run.steps, run.budget
    while True:
        if pc not in blocks:
            blocks[pc] = build(code, pc)
        function, count, need, grow = blocks[pc]
        steps += count
        if count == 0 or steps > budget or need > len(stack) or len(stack) + grow > size:
            break
        after = function(regs, stack)
        if after < 0:
            break
        pc = after
    run.pc, run.steps = pc, steps - count


def main():
    data = list(map(int, sys.stdin.buffer.read().split()))
    n, size, runs = data[:3]
    code = data[3:3 + n]
    at = 3 + n
    blocks = {}
    used = 0
    out = []
    for _ in range(runs):
        budget, given = data[at:at + 2]
        run = Run(budget, data[at + 2:at + 2 + given])
        at += 2 + given
        while True:
            if used == WARMUP:
                hurry(code, size, blocks, run)
            else:
                used += 1
            fault = check(code, size, run)
            if fault:
                out.append('TRAP %d %d %d\n' % (fault, run.pc, run.steps))
                break
            value = execute(code, run)
            if value is not None:
                out.append('HALT %d %d\n' % (value, run.steps))
                break
    sys.stdout.write(''.join(out))


if __name__ == '__main__':
    main()
