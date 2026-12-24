"""Reference for torus-blit: keeps a copy of the source rectangle, then writes it."""
import sys

MASK64 = (1 << 64) - 1
FNV_OFFSET = 14695981039346656037
FNV_PRIME = 1099511628211


def digest(grid):
    acc = FNV_OFFSET
    for row in grid:
        for byte in row:
            acc = (acc ^ byte) * FNV_PRIME & MASK64
    return '%016x' % acc


def cut(row, x, w):
    """The w cells that start at column x and go around the seam; needs x < len(row), w <= len(row)."""
    piece = row[x:x + w]
    if len(piece) < w:
        piece += row[:w - len(piece)]
    return piece


def paste(row, x, piece):
    """Writes piece at column x, going around the seam; the length of row does not change."""
    first = min(len(piece), len(row) - x)
    row[x:x + first] = piece[:first]
    row[:len(piece) - first] = piece[first:]


def blit(grid, W, H, sx, sy, dx, dy, w, h):
    # Cells that are W columns or H rows apart are the same cell, so larger sizes add nothing.
    w = min(w, W)
    h = min(h, H)
    sx = sx % W
    dx = dx % W
    saved = [cut(grid[(sy + j) % H], sx, w) for j in range(h)]
    for j in range(h):
        paste(grid[(dy + j) % H], dx, saved[j])


def main():
    lines = sys.stdin.read().split('\n')
    W, H, N, K = map(int, lines[0].split())
    grid = [bytearray.fromhex(lines[1 + y]) for y in range(H)]
    out = []
    count = 0
    for line in lines[1 + H:1 + H + N]:
        sx, sy, dx, dy, w, h = map(int, line.split())
        blit(grid, W, H, sx, sy, dx, dy, w, h)
        count += 1
        if count % K == 0:
            out.append(digest(grid))
    out.append(digest(grid))
    sys.stdout.write('\n'.join(out) + '\n')


if __name__ == '__main__':
    main()
