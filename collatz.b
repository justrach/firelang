partial def steps(x: u64, c: u64): u64 := if x = 1 then c else steps(if x % 2 = 0 then x / 2 else x *% 3 +% 1, c +% 1)
partial def go(n: u64, best: u64, arg: u64): u64 :=
  if n >= 3000000 then arg else
  let c := steps(n, 0);
  if c > best then go(n + 1, c, n) else go(n + 1, best, arg)
def main(): u64 := if go(1, 0, 0) = 2169 then 1 else 0
