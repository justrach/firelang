partial def cross(a: ByteBuf, j: u64, i: u64, n: u64): ByteBuf := if j >= n then a else cross(setAt(a, j, 0), j +% i, i, n)
partial def go(a: ByteBuf, i: u64, n: u64, c: u64): u64 :=
  if i >= n then c else
  if at(a, i) = 1 then go(cross(a, i *% i, i, n), i + 1, n, c +% 1) else go(a, i + 1, n, c)
def main(): u64 := go(pushMany(byteBuf(0), 1, 20000000), 2, 20000000, 0) % 100
