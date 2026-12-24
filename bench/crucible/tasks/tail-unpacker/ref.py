"""Reference for tail-unpacker: decode each stream, report its margin and digest."""
import sys

M64 = (1 << 64) - 1


class Fault(Exception):
    pass


def varint(data, pos):
    """Reads one varint at pos. Returns (value, position after it)."""
    value = 0
    for k in range(10):
        if pos == len(data):
            raise Fault
        byte = data[pos]
        pos += 1
        value |= (byte & 127) << (7 * k)
        if byte < 128:
            if value > M64:
                raise Fault
            return value, pos
    raise Fault


def digest(data):
    h = 14695981039346656037
    for byte in data:
        h = ((h ^ byte) * 1099511628211) & M64
    return h


def main():
    words = sys.stdin.buffer.read().split()
    count = int(words[0])
    w = 1
    for k in range(count):
        size, n = int(words[w]), int(words[w + 1])
        w += 2
        data = b''
        if n:
            data = bytes.fromhex(words[w].decode())
            w += 1

        out = bytearray()   # decoded bytes so far
        pos = 0             # stream bytes read so far
        start = 0           # offset of the current token
        last = 0            # distance of the latest copy token, 0 if none
        peak = n            # largest value of (decoded bytes) + (unread stream bytes)
        try:
            while pos < n:
                start = pos
                head = data[pos]
                pos += 1
                length = head & 127
                if length == 127:
                    extra, pos = varint(data, pos)
                    length = 127 + extra
                if head < 128:
                    if length > n - pos or length > size - len(out):
                        raise Fault
                    out += data[pos:pos + length]
                    pos += length
                else:
                    dist, pos = varint(data, pos)
                    if dist == 0:
                        dist = last
                    if dist == 0 or dist > len(out):
                        raise Fault
                    if length > size - len(out):
                        raise Fault
                    last = dist
                    src = len(out) - dist
                    if length <= dist:
                        out += out[src:src + length]
                    else:   # overlapping: the last dist bytes repeat
                        block = out[src:]
                        out += (block * (length // dist + 1))[:length]
                    peak = max(peak, len(out) + n - pos)
            start = n
            if len(out) != size:
                raise Fault
        except Fault:
            print('BAD', start)
            continue
        # In a buffer of D + m bytes the next unread stream byte is at D + m - (n - pos), and
        # it may not be below the number of bytes written: m >= written + (n - pos) - D at all
        # times. Literal bytes never raise that sum, so it peaks at the start or after a copy.
        print('OK', peak - size, '%016x' % digest(out))


main()
