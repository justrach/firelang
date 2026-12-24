"""Inputs for torus-blit: gen.py hidden SEED | gen.py perf SEED | gen.py public"""
import json
import random
import sys

U64 = 1 << 64
TOP = U64 - 1

PUBLIC = [
    ['example-1', '5 3 2 1\n0001020304\n1011121314\n2021222324\n3 1 4 2 3 2\n0 0 1 0 5 1\n'],
    ['example-2', '3 3 5 2\na0a1a2\nb0b1b2\nc0c1c2\n'
                  '18446744073709551615 0 1 18446744073709551615 2 2\n'
                  '1 1 0 0 0 9\n'
                  '0 0 1 0 7 1\n'
                  '2 2 2 2 3 3\n'
                  '0 0 0 1 1 18446744073709551615\n'],
]


def render(W, H, K, cells, cmds):
    rows = [bytes(cells[y * W:(y + 1) * W]).hex() for y in range(H)]
    body = [' '.join(map(str, c)) for c in cmds]
    return '\n'.join([f'{W} {H} {len(cmds)} {K}'] + rows + body) + '\n'


def noise(r, W, H):
    return r.randbytes(W * H)


def counted(r, W, H):
    """Neighbours always differ, so that a shift by one is visible."""
    base = r.randrange(256)
    return bytes((base + x + 37 * y) % 256 for y in range(H) for x in range(W))


def big(r, m):
    """A coordinate far outside the grid, usually next to a power of two."""
    k = r.randrange(5)
    if k == 0:
        return TOP - r.randrange(min(3 * m, TOP))
    if k == 1:
        return (1 << 63) - m + r.randrange(2 * m)
    if k == 2:
        return (1 << 32) - m + r.randrange(2 * m) if m < 1 << 32 else r.randrange(m)
    if k == 3:
        return r.randrange(U64)
    return m * r.randrange(1, 1000) + r.randrange(m)


def size(r, m):
    """0..m, with a preference for the ends."""
    return r.choice([m, m, max(m - 1, 0), 1, r.randrange(m + 1), r.randrange(m + 1), r.randrange(m + 1)])


def any_cmd(r, W, H, far=0.0):
    def c(m):
        return big(r, m) if r.random() < far else r.randrange(m)
    return (c(W), c(H), c(W), c(H), size(r, W), size(r, H))


def near_cmd(r, W, H, reach=2):
    """Source and destination overlap: the offset is small on both axes."""
    sx, sy = r.randrange(W), r.randrange(H)
    dx = (sx + r.randint(-reach, reach)) % W
    dy = (sy + r.randint(-reach, reach)) % H
    return (sx, sy, dx, dy, r.randint(max(1, W // 2), W), r.randint(max(1, H // 2), H))


def hidden(seed):
    r = random.Random(f'torus-blit hidden {seed}')
    out = []

    def add(name, W, H, K, cells, cmds):
        out.append([f'{len(out):02d}-{name}', render(W, H, K, cells, cmds)])

    # Small random grids, one digest per command.
    for _ in range(6):
        W, H = r.randint(1, 9), r.randint(1, 9)
        add('small', W, H, 1, noise(r, W, H), [any_cmd(r, W, H) for _ in range(r.randint(1, 8))])
    for _ in range(4):
        W, H = r.randint(2, 40), r.randint(2, 40)
        add('mid', W, H, r.randint(1, 4), noise(r, W, H), [any_cmd(r, W, H, 0.3) for _ in range(r.randint(5, 25))])

    # Grids with a side of one, and one cell.
    n = r.randint(2, 60)
    add('one-row', n, 1, 1, counted(r, n, 1), [any_cmd(r, n, 1, 0.3) for _ in range(6)])
    n = r.randint(2, 60)
    add('one-column', 1, n, 1, counted(r, 1, n), [any_cmd(r, 1, n, 0.3) for _ in range(6)])
    add('one-cell', 1, 1, 2, noise(r, 1, 1), [(TOP, TOP, 0, TOP, TOP, TOP), (0, 0, 0, 0, 0, 0), (0, 5, 7, 0, 1, 1)])

    # Overlap in every direction, on and away from the seams.
    for _ in range(3):
        W, H = r.randint(6, 24), r.randint(6, 24)
        add('overlap', W, H, 1, counted(r, W, H), [near_cmd(r, W, H) for _ in range(6)])
    W, H = r.randint(7, 13), r.randint(7, 13)
    cmds = []
    for ox in (-1, 0, 1):
        for oy in (-1, 0, 1):
            sx, sy = r.randint(1, 2), r.randint(1, 2)
            cmds.append((sx, sy, sx + ox, sy + oy, W - 4, H - 4))
    r.shuffle(cmds)
    add('overlap-inside', W, H, 1, noise(r, W, H), cmds)
    cmds = [((c[0] + W - 3) % W, (c[1] + H - 3) % H, (c[2] + W - 3) % W, (c[3] + H - 3) % H, W - 2, H - 2) for c in cmds]
    add('overlap-seam', W, H, 1, noise(r, W, H), cmds)

    # The whole grid moves: every offset on one axis, then both axes with shared divisors.
    for name, W, H in (('turn-rows', r.randint(1, 5), 12), ('turn-columns', 12, r.randint(1, 5)), ('turn-both', 12, 18)):
        cmds = []
        for _ in range(8):
            sx, sy = r.randrange(W), r.randrange(H)
            ox = 0 if name == 'turn-rows' else r.randrange(1, W)
            oy = 0 if name == 'turn-columns' else r.randrange(1, H)
            cmds.append((sx, sy, (sx + ox) % W, (sy + oy) % H, W, H))
        add(name, W, H, 1, noise(r, W, H), cmds)
    W, H = r.randint(9, 20), r.randint(9, 20)
    cmds = []
    for _ in range(8):
        sx, sy = r.randrange(W), r.randrange(H)
        cmds.append((sx, sy, (sx + r.randint(1, 3)) % W, (sy + r.randint(1, 3)) % H, W - r.randint(0, 1), H - r.randint(0, 2)))
    add('almost-whole', W, H, 1, noise(r, W, H), cmds)

    # One row range onto itself.
    for side in (1, -1):
        W, H = r.randint(8, 40), r.randint(2, 6)
        cmds = []
        for _ in range(6):
            sx, y = r.randrange(W), r.randrange(H)
            cmds.append((sx, y, (sx + side * r.randint(1, 3)) % W, y, r.randint(W // 2, W), r.randint(1, H)))
        add('same-rows', W, H, 2, counted(r, W, H), cmds)

    # Rectangles that end exactly at the last column or row, one before it, one after it.
    for _ in range(2):
        W, H = r.randint(5, 30), r.randint(5, 30)
        cmds = []
        for e in (-1, 0, 1):
            w, h = r.randint(2, W - 1), r.randint(2, H - 1)
            far_x, far_y = (W - w + e) % W, (H - h + e) % H
            cmds.append((r.randrange(W), r.randrange(H), far_x, far_y, w, h))
            cmds.append((far_x, far_y, r.randrange(W), r.randrange(H), w, h))
        r.shuffle(cmds)
        add('edge-exact', W, H, 1, noise(r, W, H), cmds)

    # Coordinates of any 64-bit size. Odd sides: 2^64 is then not a multiple of the side.
    for _ in range(4):
        W, H = 2 * r.randint(1, 12) + 1, 2 * r.randint(1, 12) + 1
        cmds = [any_cmd(r, W, H, 0.8) for _ in range(6)]
        for k in range(4):
            c = [r.randrange(W), r.randrange(H), r.randrange(W), r.randrange(H), W - (W > 3), H - (H > 3)]
            c[k] = TOP - r.randrange([W, H][k % 2] // 2 + 1)
            cmds.append(tuple(c))
        r.shuffle(cmds)
        add('far', W, H, 1, noise(r, W, H), cmds)
    W, H = r.choice([3, 5, 7]), r.choice([3, 5, 7])
    add('far-corner', W, H, 1, noise(r, W, H),
        [(TOP, TOP, 0, 0, 2, 2), (0, 0, TOP, TOP, 2, 2), (1 << 63, 1 << 63, (1 << 63) - 1, (1 << 63) - 1, W, 2),
         (1 << 32, (1 << 32) - 1, (1 << 32) - 1, 1 << 32, 2, H), (TOP, 1, TOP - 1, 2, W, H)])

    # Sizes above the sides of the grid.
    for _ in range(3):
        W, H = r.randint(2, 15), r.randint(2, 15)
        cmds = []
        for i in range(8):
            w = r.choice([W + 1, 2 * W, 2 * W + 1, W, TOP, 1 << 63, r.randrange(W, U64)]) if i % 2 else size(r, W)
            h = r.choice([H + 1, 2 * H, 2 * H - 1, H, TOP, 1 << 32, r.randrange(H, U64)]) if i % 4 > 1 else size(r, H)
            cmds.append((r.randrange(W), r.randrange(H), r.randrange(W), r.randrange(H), w, h))
        cmds.insert(r.randrange(9), (0, 0, 1, 1, 1 << 32, 1 << 32))
        add('wide', W, H, 1, noise(r, W, H), cmds)

    # Empty rectangles are commands too.
    for _ in range(3):
        W, H, K = r.randint(3, 12), r.randint(3, 12), r.randint(2, 3)
        blank = [(1, 1, 0, 0, 0, H), (1, 1, 0, 0, W, 0), (TOP, 0, 1, TOP, 0, TOP), (0, TOP, TOP, 1, TOP, 0)]
        cmds = []
        for c in r.sample(blank, 4) + r.sample(blank, 2):
            cmds += [near_cmd(r, W, H), c]
        cmds.insert(r.randrange(len(cmds)), near_cmd(r, W, H))
        add('empty', W, H, K, noise(r, W, H), cmds)

    # When digests are printed.
    W, H = r.randint(3, 12), r.randint(3, 12)
    add('no-commands', W, H, r.randint(1, 5), noise(r, W, H), [])
    n = r.randint(2, 7)
    for name, count, K in (('period-exact', 3 * n, n), ('period-equal', n, n), ('period-longer', n, n + 1),
                           ('period-short-tail', 2 * n + 1, n), ('period-huge', n, TOP)):
        W, H = r.randint(3, 12), r.randint(3, 12)
        add(name, W, H, K, noise(r, W, H), [any_cmd(r, W, H) for _ in range(count)])

    # Row lengths around powers of two.
    for k in (3, 4, 5, 6, 8):
        W, H = (1 << k) + r.randint(-1, 1), r.randint(3, 9)
        cmds = [near_cmd(r, W, H, 9) if r.random() < 0.5 else any_cmd(r, W, H, 0.2) for _ in range(8)]
        add('row-length', W, H, 2, noise(r, W, H), cmds)

    # Somewhat larger grids with many commands.
    for name, W, H in (('large-wide', 401, 23), ('large-tall', 19, 503), ('large-square', 211, 190)):
        cmds = [near_cmd(r, W, H, 5) if r.random() < 0.1 else
                (r.randrange(W), r.randrange(H), r.randrange(W), r.randrange(H), r.randint(1, 12), r.randint(1, 12))
                for _ in range(150)]
        add(name, W, H, 40, noise(r, W, H), cmds)
    return out


def perf(seed):
    r = random.Random(f'torus-blit perf {seed}')
    W, H, N, K = 2039, 1031, 60000, 4999
    cmds = []
    for i in range(N):
        k = r.random()
        if i % 300 == 299:
            w, h = r.randint(W // 2, W), r.randint(H // 2, H)
        elif k < 0.45:
            w, h = r.randint(1, 8), r.randint(100, H)
        elif k < 0.80:
            w, h = r.randint(100, W), r.randint(1, 4)
        else:
            w, h = r.randint(16, 128), r.randint(16, 128)
        sx, sy = r.randrange(W), r.randrange(H)
        if r.random() < 0.5:
            dx, dy = (sx + r.randint(-9, 9)) % W, (sy + r.randint(-9, 9)) % H
        else:
            dx, dy = r.randrange(W), r.randrange(H)
        if r.random() < 0.25:
            sx, sy, dx, dy = (v + m * r.randrange((U64 - m) // m) for v, m in ((sx, W), (sy, H), (dx, W), (dy, H)))
        cmds.append((sx, sy, dx, dy, w, h))
    return render(W, H, K, noise(r, W, H), cmds)


def main():
    mode = sys.argv[1]
    if mode == 'public':
        print(json.dumps(PUBLIC))
    elif mode == 'hidden':
        print(json.dumps(hidden(int(sys.argv[2]))))
    elif mode == 'perf':
        sys.stdout.write(perf(int(sys.argv[2])))
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
