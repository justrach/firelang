# Round 4: Fire with checks at run time where a proof is missing

These are raw results, saved in a hurry. This is not an independent measurement: the authors of Fire wrote the tasks and ran the contest.

Agents of three sizes solved the 16 tasks in Fire. The compiler was a prototype that is not in this repository's compiler: where a proof is missing, it puts a test into the program instead of refusing it. The other languages keep their results of the earlier rounds.

- Solved: 48 of 48. Right on the first attempt: 42 of 48 (round 3: 32 of 48). Rust and Go had 46, Zig 41, Blood 30.
- Six first attempts were not right. Four did not compile. Two gave wrong results, one of them because of a fault in the prototype. With a later prototype the same programs give 45 of 48; that is not a new measurement.
- Planted mistakes that change the result: 96 of 144 stay silent (round 3: 101 of 143). Fire still hides more of them than it did in round 2.
- Fire is the slowest language here: the median is 1.8 to 2.4 times the fastest of Rust, Zig and Go. One program, trap-vm, takes 56 times as long, because a large function keeps every variable in memory.

The programs were written with a prototype and timed with a newer one.

## Tables

```
solved {'fire': '48/48 = 100% [93, 100]', 'blood': '45/48 = 94% [83, 98]', 'rust': '48/48 = 100% [93, 100]', 'zig': '47/48 = 98% [89, 100]', 'go': '48/48 = 100% [93, 100]'}
first 42/48 = 88% [75, 94]
examples at first 43/48 = 90% [78, 95]
attempts until 1.0 6 all 114 did not build 8
first attempts that did not build 4
small {'fire': 16, 'blood': 13, 'rust': 16, 'zig': 15, 'go': 16} first 13 round3 programs 16 fresh seed 202652737 13
medium {'fire': 16, 'blood': 16, 'rust': 16, 'zig': 16, 'go': 16} first 14 round3 programs 16 fresh seed 202652737 16
large {'fire': 16, 'blood': 16, 'rust': 16, 'zig': 16, 'go': 16} first 15 round3 programs 16 fresh seed 202652737 16

not solved
('small', 'blood', 'ouroboros-log') slow 0 of 57 timeout
('small', 'blood', 'smear-clock') wrong 29 of 49 None
('small', 'zig', 'span-ledger') wrong 5 of 49 None
('small', 'blood', 'tail-unpacker') wrong 1 of 58 None

first attempts not right
('small', 'quota-sift') rejected 0 of None no build None
('small', 'span-ledger') rejected 0 of None no build None
('small', 'trap-vm') wrong 4 of 52 built None
('medium', 'ouroboros-log') wrong 46 of 57 built None
('medium', 'span-ledger') rejected 0 of None no build None
('large', 'torus-blit') rejected 0 of None no build None

speed against the fastest of Rust, Zig, Go: median, geometric mean
small round 2 programs 2.49 3.74 (16) | Fire 2.29 3.20 (16) | Blood 1.62 3.38 (13) | Rust 1.10 1.26 (16) | Zig 1.00 1.12 (15) | Go 1.42 1.62 (16)
medium round 2 programs 2.30 2.29 (16) | Fire 1.79 2.13 (16) | Blood 1.28 1.42 (16) | Rust 1.07 1.11 (16) | Zig 1.00 1.13 (16) | Go 1.58 1.61 (16)
large round 2 programs 1.85 2.12 (16) | Fire 2.37 2.27 (16) | Blood 1.31 1.20 (16) | Rust 1.01 1.12 (16) | Zig 1.05 1.20 (16) | Go 1.55 1.63 (16)
```

## Speed

```
large {'fire': '2.37 2.27 (16)', 'blood': '1.31 1.20 (16)', 'rust': '1.01 1.12 (16)', 'zig': '1.05 1.20 (16)', 'go': '1.55 1.63 (16)'}
    chunk-redactor:212/107=2.0 edge-histogram:905/95=9.5 exact-total:178/73=2.5 leaky-hierarchy:263/81=3.3 one-slip:126/98=1.3 ouroboros-log:393/276=1.4 photo-finish:317/95=3.3 quarantine-shelf:163/123=1.3 quota-sift:239/82=2.9 residue-dividends:194/78=2.5 seam-calendar:127/76=1.7 smear-clock:383/216=1.8 span-ledger:274/96=2.8 tail-unpacker:157/156=1.0 torus-blit:400/175=2.3 trap-vm:491/175=2.8
    round 3 programs, old compiler 1.85 2.12
medium {'fire': '1.79 2.13 (16)', 'blood': '1.28 1.42 (16)', 'rust': '1.07 1.11 (16)', 'zig': '1.00 1.13 (16)', 'go': '1.58 1.61 (16)'}
    chunk-redactor:285/211=1.4 edge-histogram:403/237=1.7 exact-total:776/140=5.6 leaky-hierarchy:314/102=3.1 one-slip:147/117=1.2 ouroboros-log:515/360=1.4 photo-finish:476/157=3.0 quarantine-shelf:211/126=1.7 quota-sift:253/151=1.7 residue-dividends:238/87=2.7 seam-calendar:239/96=2.5 smear-clock:392/243=1.6 span-ledger:169/105=1.6 tail-unpacker:307/163=1.9 torus-blit:417/197=2.1 trap-vm:787/186=4.2
    round 3 programs, old compiler 2.30 2.29
small {'fire': '2.29 3.20 (16)', 'blood': '1.62 3.38 (13)', 'rust': '1.10 1.26 (16)', 'zig': '1.00 1.12 (15)', 'go': '1.42 1.62 (16)'}
    chunk-redactor:802/331=2.4 edge-histogram:586/659=0.9 exact-total:1789/148=12.1 leaky-hierarchy:640/143=4.5 one-slip:204/148=1.4 ouroboros-log:622/344=1.8 photo-finish:498/164=3.0 quarantine-shelf:1963/338=5.8 quota-sift:320/167=1.9 residue-dividends:224/108=2.1 seam-calendar:150/99=1.5 smear-clock:578/352=1.6 span-ledger:295/137=2.2 tail-unpacker:658/198=3.3 torus-blit:1496/248=6.0 trap-vm:24397/435=56.1
    round 3 programs, old compiler 2.49 3.74
```
