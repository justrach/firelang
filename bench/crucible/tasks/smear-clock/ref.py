"""Reference for smear-clock: exact integers and one binary search per lookup."""
import sys
from bisect import bisect_right

MAX = 2**64 - 1


def main():
    lines = sys.stdin.read().split('\n')
    n, q, e = map(int, lines[0].split())
    T, C, P, D = [], [], [], []
    for line in lines[1:n + 1]:
        t, c, p, d = map(int, line.split())
        T.append(t)
        C.append(c)
        P.append(p)
        D.append(d)
    last = [t - 1 for t in T[1:]] + [e]     # last tick of every segment
    # low[j] is the smallest reading in segment j and everything after it. Readings never
    # decrease inside a segment, so C[j] is the smallest reading of segment j.
    low = C[:]
    for j in range(n - 2, -1, -1):
        low[j] = min(low[j], low[j + 1])

    def read(x):
        """The reading at tick x, for T[0] <= x <= e."""
        j = bisect_right(T, x) - 1
        return min(MAX, C[j] + (x - T[j]) * P[j] // D[j])

    def back(c):
        """The largest tick with a reading of at most c, or None."""
        j = bisect_right(low, c) - 1        # the last segment with a reading of at most c
        if j < 0:
            return None
        if P[j] == 0 or c == MAX:
            return last[j]
        # floor(y * p / d) <= r  <=>  y * p < (r + 1) * d
        y = ((c - C[j] + 1) * D[j] - 1) // P[j]
        return min(last[j], T[j] + y)

    out = []
    for line in lines[n + 1:n + 1 + q]:
        f = line.split()
        if f[0] == 'R':
            x = int(f[1])
            out.append(str(read(x)) if T[0] <= x <= e else 'none')
        elif f[0] == 'B':
            x = back(int(f[1]))
            out.append('none' if x is None else str(x))
        else:
            x, s, k = int(f[1]), int(f[2]), int(f[3])
            exact = widest = 0
            for _ in range(k):
                if x > e:
                    break
                if x >= T[0]:
                    slack = back(read(x)) - x
                    if slack == 0:
                        exact += 1
                    elif slack > widest:
                        widest = slack
                x += s
            out.append(f'{exact} {widest}')
    sys.stdout.write(''.join(line + '\n' for line in out))


main()
