partial def fill(b: ByteBuf, i: u64, n: u64, x: u64, y: u64): ByteBuf := if i >= n then b else fill(push64(b, i *% x +% y), i + 1, n, x, y)
partial def dot(a: Bytes, b: Bytes, i: u64, j: u64, k: u64, n: u64, t: u64): u64 :=
  if k >= n then t else dot(a, b, i, j, k + 1, n, t +% item(a, i *% n +% k) *% item(b, k *% n +% j))
partial def cols(a: Bytes, b: Bytes, i: u64, j: u64, n: u64, c: ByteBuf): ByteBuf :=
  if j >= n then c else cols(a, b, i, j + 1, n, push64(c, dot(a, b, i, j, 0, n, 0)))
partial def rows(a: Bytes, b: Bytes, i: u64, n: u64, c: ByteBuf): ByteBuf := if i >= n then c else rows(a, b, i + 1, n, cols(a, b, i, 0, n, c))
partial def hash(c: Bytes, i: u64, h: u64): u64 := if i >= count(c) then h else hash(c, i + 1, h *% 31 +% item(c, i))
def main(): u64 := let n := 200; let a := fill(byteBuf(0), 0, n *% n, 7, 3); let b := fill(byteBuf(0), 0, n *% n, 5, 1);
  let c := rows(a, b, 0, n, byteBuf(0)); hash(c, 0, 0) % 251
