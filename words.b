partial def go(s: Bytes, i: u64, n: u64, start: u64, lines: u64, words: u64, longest: u64, h: u64): ByteBuf :=
  if i >= n then
    let w := if start < i then 1 else 0; let l := i -% start; let longest := if w = 1 && l > longest then l else longest;
    let b := push(pushNumber(byteBuf(0), lines), ' '); let b := push(pushNumber(b, words +% w), ' ');
    push(pushNumber(push(pushNumber(b, longest), ' '), h), '\n')
  else let c := at(s, i);
  if c > 32 then go(s, i +% 1, n, start, lines, words, longest, h *% 31 +% c)
  else let l := i -% start;
    go(s, i +% 1, n, i +% 1, if c = 10 then lines +% 1 else lines, if start < i then words +% 1 else words, if start < i && l > longest then l else longest, h)
def main(): u64 uses [Io] := let s := readStdin(); print(go(s, 0, len(s), 0, 0, 0, 0, 0))
