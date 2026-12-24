#!/usr/bin/env python3
"""Reference for chunk-redactor: mask patterns in a chunked text and report the decided bytes."""
import sys

STAR = 0x2A


def unhex(token):
    return b'' if token == '-' else bytes.fromhex(token)


def main():
    tokens = sys.stdin.read().split()
    pattern_count, chunk_count = int(tokens[0]), int(tokens[1])
    patterns = {unhex(t) for t in tokens[2:2 + pattern_count]}
    chunks = tokens[2 + pattern_count:2 + pattern_count + chunk_count]

    by_last = [[] for _ in range(256)]
    for p in sorted(patterns):
        by_last[p[-1]].append(p)
    prefixes = {p[:k] for p in patterns for k in range(1, len(p))}
    longest_prefix = max(map(len, prefixes), default=0)

    text = bytearray()
    best = []        # best[j]: length of the longest pattern found so far that starts at j, or 0
    out = bytearray()
    at = 0           # the scan has finished text[:at], and out holds its redaction
    lines = []

    def step(at):
        """Redacts one match or one plain byte at the scan position."""
        n = best[at]
        if n:
            out.extend(b'*' * n)
            return at + n
        out.append(text[at])
        return at + 1

    for token in chunks:
        begin = len(text)
        text += unhex(token)
        size = len(text)
        best.extend([0] * (size - begin))

        # Record every occurrence that ends in this chunk. For a fixed start, a later end is a
        # longer pattern, so the last value written is the longest.
        for end in range(begin + 1, size + 1):
            for p in by_last[text[end - 1]]:
                if text.endswith(p, 0, end):
                    best[end - len(p)] = len(p)

        # The match at the scan position can still change only if the rest of the text is a proper
        # prefix of a pattern.
        while at < size:
            if size - at <= longest_prefix and bytes(text[at:]) in prefixes:
                break
            at = step(at)

        # Some continuation makes a pattern cover text[at:] completely, which gives only stars.
        # Every other continuation follows the scan of the text as it is now, up to a point where
        # such a cover starts. So the outputs agree exactly as long as the current scan gives stars.
        decided = at
        while decided < size and (best[decided] or text[decided] == STAR):
            decided += best[decided] or 1
        lines.append(str(decided))

    while at < len(text):
        at = step(at)
    lines.append(out.hex() or '-')
    sys.stdout.write('\n'.join(lines) + '\n')


main()
