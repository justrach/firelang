export type ChangeCategory =
  | 'Formal Proofs'
  | 'Pure-Fire CLIs'
  | 'Compiler'
  | 'Runtime'
  | 'Audit & Safety';

export interface ChangeHighlight {
  category: ChangeCategory;
  title: string;
  detail: string;
}

export interface ReleaseEntry {
  version: string;
  tag: string;
  date: string;
  isoDate: string;
  latest?: boolean;
  title: string;
  summary: string;
  note?: string;
  metrics?: { label: string; value: string }[];
  highlights: ChangeHighlight[];
  releaseUrl: string;
}

const RELEASES_BASE = 'https://github.com/justrach/firelang/releases/tag/';

export const changelog: ReleaseEntry[] = [
  {
    version: '0.0.3.15',
    tag: 'v0.0.3.15',
    date: '28 December 2026',
    isoDate: '2026-12-28',
    latest: true,
    title: 'Checked mixing of 64-byte blocks',
    summary: 'The native compiler now supports simdMix8 on ARM64 and x86-64. For example, you can average two blocks of bytes and round halves up.',
    highlights: [
      {
        category: 'Compiler',
        title: 'Combine up to 32 weighted inputs',
        detail: 'Fire checks that every 64-byte input and the output fit their slices. Each sum wraps at 16 bits before shifting.',
      },
      {
        category: 'Formal Proofs',
        title: 'Check arithmetic and bounds',
        detail: 'A Lean model covers the arithmetic for each byte and the bounds of each block. Regression tests include exact fits and calls that exceed a slice by one byte.',
      },
      {
        category: 'Audit & Safety',
        title: 'Test the compiler people install',
        detail: 'Release checks now use each installed compiler to build and run the zero-bit counting regression in both default and release modes.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3.15',
  },
  {
    version: '0.0.3.14',
    tag: 'v0.0.3.14',
    date: '28 December 2026',
    isoDate: '2026-12-28',
    title: 'Hotfix for zero-bit counts with a changing loop bound',
    summary: 'Fire 0.0.3.13 could silently return the wrong count on ARM64 and Linux x64-v3 when the count also determined the last bit to examine.',
    note: 'Upgrade the compiler, recompile affected objects and relink the program.',
    highlights: [
      {
        category: 'Compiler',
        title: 'Check the loop bound before optimizing',
        detail: 'The compiler now verifies that the upper bound stays fixed. The regression test covers three code layouts.',
      },
      {
        category: 'Pure-Fire CLIs',
        title: 'More reliable directory traversal and disk usage',
        detail: 'ffd handles paths near the system limit. On macOS, fdu now accounts for resource forks and rounds apparent sizes per item.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3.14',
  },
  {
    version: '0.0.3.13',
    tag: 'v0.0.3.13',
    date: '25 December 2026',
    isoDate: '2026-12-25',
    title: 'Native code fixes and incremental proof checking',
    summary: 'Fire fixed incorrect code generation on x86-64 and ARM64 and added proof reuse for checks, tests and builds.',
    note: 'Rebuild existing programs and native objects with the compiler, runtime and headers from the same kit.',
    highlights: [
      {
        category: 'Runtime',
        title: 'More file timestamps',
        detail: 'The larger Stat record includes access, modification and change timestamps.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3.13',
  },
  {
    version: '0.0.3.12',
    tag: 'v0.0.3.12',
    date: '21 December 2026',
    isoDate: '2026-12-21',
    title: 'Cross-OS SIMD byte idioms, Slice/ByteBuf register-loop promotion & inlining, and 180 audited Lean 4 proofs',
    summary:
      'Lands generic x86-64 SSE2 and ARM64 NEON byte-slice/fill lowering across all six OS/CPU targets, Slice/MutSlice and linear ByteBuf register-loop promotion with zero-frame inner-loop inlining and destination coalescing, a thread-local ByteBuf pool with ByteBuf.fill/reserve/push64 and bytesWordsLt, zero-frame volatile-only register safety fixes on x86-64, and six new Lean 4 soundness modules (180 audited compiler-pass theorems across 11 modules; 14 proofs/*.lean files total).',
    metrics: [
      { label: 'Lean 4 theorems', value: '180 audited' },
      { label: 'Lean modules', value: '14 / 14' },
      { label: 'Drop-in parity', value: '192 / 192' },
      { label: 'SIMD & loop targets', value: '6 OS×CPU' },
    ],
    highlights: [
      {
        category: 'Compiler',
        title: 'Cross-OS x86-64 SSE2 and ARM64 NEON byte-slice & fill lowering',
        detail:
          'Adds bootstrap/xbytes.fire for generic SSE2 byteFind, byteFindEither, byteEqual, byteCopy, and 32B-unrolled fill64 with Win64 volatile XMM0..XMM5 discipline, alongside ARM64 NEON byte/word fill parity across macOS, Linux, and Windows on x64 and ARM64.',
      },
      {
        category: 'Compiler',
        title: 'Slice/MutSlice and linear ByteBuf register-loop promotion, inner-loop inlining & coalescing',
        detail:
          'Adds a 16-bit cell(259) busy GPR mask, secondary %r14 slice pinning, preheader invariant hoisting with cell(283) pin mask, transitive scale-8 alias liveness, conditional caller-save framing, zero-frame promoted-ByteBuf inner loop inlining with peeled capacity guards, and destination coalescing. Also fixes in-place axpy2 SSE2 mulpd/movupd dispatch (lqLM) and hardens xlF/xlFreeAD so zero-frame x86-64 loops only allocate volatile registers.',
      },
      {
        category: 'Runtime',
        title: 'Thread-local ByteBuf pool, ByteBuf.fill/reserve/push64 & bytesWordsLt',
        detail:
          'Adds a bounded _Thread_local LIFO ByteBuf pool (with zero-frame warm len==0 fast path), ByteBuf.fill, ByteBuf.reserve, and ByteBuf.push64 to runtime/os.{h,c} (439 lines) and the merged full Win32 runtime/os_win.c, preserving all v0.0.3.10/v0.0.3.11 features (#106, #108, #109).',
      },
      {
        category: 'Formal Proofs',
        title: 'Six new model-level Lean 4 modules (180 audited compiler-pass theorems across 14 files)',
        detail:
          'Adds SimdBytes.lean, LoopReg.lean, LoopInline.lean, LoopBranchBuf.lean, LoopCoalesce.lean, and SliceBufLoop.lean alongside LoopLowering.lean (180 Lean.collectAxioms-audited compiler-pass theorems across 11 modules; 14 proofs/*.lean files with 234 total theorem declarations and zero sorry/admit/axiom).',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3.12',
  },
  {
    version: '0.0.3.11',
    tag: 'v0.0.3.11',
    date: '20 December 2026',
    isoDate: '2026-12-20',
    title: 'Native Fire tools for macOS, Linux and Windows',
    summary: 'The x64 and ARM64 kits now build fgrep, ffd, fdu, fjq and fawk from the same checked Fire sources. The utilities run without a Fire installation.',
    highlights: [
      {
        category: 'Pure-Fire CLIs',
        title: 'One implementation across six targets (#109)',
        detail: 'The release replaces the separate Go implementations, adds a Windows file and directory shim, and tests each archive on its target platform.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3.11',
  },
  {
    version: '0.0.3.10',
    tag: 'v0.0.3.10',
    date: '20 December 2026',
    isoDate: '2026-12-20',
    title: 'Imperative --system blocks & signed ops, general loop/select lowering, Linux ELF GC, and 65 Lean 4 proofs',
    summary:
      'Ships first-class --system { ... } blocks, signed ordering operators (<?/<=?/>?/>=?), prefix -x, single-eval subscript compound assignments, and SSA if-select with non-duplicating guard returns; lands general ARM64/x86-64 loop lowering (exact backward while liveness, returning nested while helpers, 64-bit magic div/mod, short-circuit logic, constant-peer signed unbiasing, pure min/max, and flag-preserving x64 leaf select); splits Linux static-syscall ELF stubs for --gc-sections while keeping -z separate-code; and expands Lean 4 compiler-pass proofs to 65 audited theorems across 8 files.',
    metrics: [
      { label: 'Drop-in parity', value: '192 / 192' },
      { label: 'Real-world fuzz', value: '2,037 cases' },
      { label: 'Lean 4 theorems', value: '65 audited' },
      { label: 'Security suite', value: '13 / 13' },
    ],
    highlights: [
      {
        category: 'Compiler',
        title: 'General while/loop lowering, 64-bit magic div/mod, short-circuit logic & 0/96 x64 loop bailouts (#106)',
        detail:
          'Adds exact 1-bit backward while liveness and returning 0/1-output nested/sequential while helpers, short-circuit ! / !! / && and rotated || back-edges, 64-bit Granlund-Montgomery constant unsigned / and % (UMULH on ARM64, MUL on x86-64) plus frame-free runtime DIV, two\'s-complement 2^63-bias signed compare folding, pure min/max CSEL/CMOV deduplication, and scaled SIB memory lowering with NEG+ADD destination-RHS subtraction.',
      },
      {
        category: 'Compiler',
        title: 'First-class --system { ... } blocks, signed ordering (<?/<=?/>?/>=?), prefix -x, single-eval subscript += & SSA if-select (#108)',
        detail:
          'Adds def f(x) { ... } (omitted partial, : u64, :=), { ... } block expressions with optional semicolons and optional then before {, signed comparisons <?, <=?, >?, >=? using a pre-interned synthetic 2^63 token, prefix unary -x, single-evaluation subscript compound assignments (a[i] += v, a[[i]] += v), hygienic let alpha-renaming in whCopy, non-duplicating guard returns (whFalls), and single-variable SSA if-select conversion.',
      },
      {
        category: 'Compiler',
        title: 'Constant-peer signed unbiasing and x86-64 flag-preserving branchless CMOVcc / SETcc+MOVZX+ADD leaf select (#108)',
        detail:
          'Extends signed-bias folding to constant-peer comparisons via unbiasPair (x <? 0 -> CMP x, 0) and adds xlLeafSelect to emit branchless SETcc+MOVZX+ADD conditional increments and flag-preserving MOV+CMOVcc leaf/immediate selects on x86-64 (including REX 0x40 encoding for r = 4..7).',
      },
      {
        category: 'Formal Proofs',
        title: 'Linux static-syscall ELF per-symbol GC & proofs/LoopLowering.lean (31 audited theorems; 65 total) (#106, #108)',
        detail:
          'Splits bootstrap/linux_rt.py stubs, nullstr, and heap BSS into per-symbol sections with --gc-sections (preserving -z separate-code hardening) and sizes the initial malloc anonymous mmap chunk to max(req, 64 KiB). Adds proofs/LoopLowering.lean (31 soundness and negative counterexample theorems audited via Lean.collectAxioms with zero sorry/admit/axiom, bringing the repo total to 65 across 8 files) plus bench/check_loop_lowering.py.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3.10',
  },
  {
    version: '0.0.3.9',
    tag: 'v0.0.3.9',
    date: '20 December 2026',
    isoDate: '2026-12-20',
    title: 'Compiled-binary hardening, Metal 4 compute & timestamps, scalar proof routing, and --system ergonomics',
    summary:
      'Hardens compiled ARM64/x86-64/Linux-x64 binaries, OS/heap runtimes, and all five pure-Fire drop-in CLIs with a new Lean 4 CodegenSafety module and 13-check security suite; ships Metal 4 private buffers, copyBuf, 256B setParams, dispatchIndirect, ordered parameter rollover, and GPU phase timestamps; adds is-qfbv scalar range proof routing alongside services, --system while/indexing ergonomics, and Linux x86-64 static syscall ELFs.',
    metrics: [
      { label: 'Drop-in parity', value: '192 / 192' },
      { label: 'Real-world fuzz', value: '2,037 cases' },
      { label: 'Lean 4 theorems', value: '34 audited' },
      { label: 'Security suite', value: '13 / 13' },
    ],
    highlights: [
      {
        category: 'Audit & Safety',
        title: 'Compiled-binary, runtime, and pure-Fire CLI hardening (#99)',
        detail:
          'Fixes Z3/codegen soundness gaps (mapFile grow/append, ARM64 NaN compare, Disk slot bound, --lib canonical bool/nat ABI, x86-64 byteSet), adds FD-hijack and stdio-close guards in runtime/os.c, enables PIE/Full RELRO/NX stack/separate-code/-fstack-protector-strong across linkers, adds smix64 hash-DoS hardening and recursion/regex caps across fdu/ffd/fgrep/fjq/fawk (plus unified faHK fast-path hashing in fawk), adds proofs/CodegenSafety.lean (7 audited theorems), and ships bench/check_compiled_security.py.',
      },
      {
        category: 'Runtime',
        title: 'Metal 4 compute primitives, ordered rollover, GPU timestamps & 512 KiB source cap (#98, #103, #104)',
        detail:
          'Raises checked and system source limits to 512 KiB and expands Metal context limits (32 libs, 512 PSOs, 8,192 buffers, 256 mmaps) with .metallib fast-load and async commit/poll. Adds Metal.allocPrivate, Metal.copyBuf, GPU fillBuffer, 256B Metal.setParams (param index < 64), Metal.dispatchIndirect, blit/dispatch barrier tracking, GPU-ordered parameter-ring rollover, and Metal.stat GPU phase timestamps (indices 0..63).',
      },
      {
        category: 'Compiler',
        title: '--system while/indexing ergonomics and Linux x86-64 static syscall ELFs (#91–#93)',
        detail:
          'Adds parse-time while/:=/return, compound assignment (+=/-=/*=//=%), byte/word indexing (e[i]/e[[i]]), and optional :u64/:bool annotations in trusted --system mode, alongside standalone static syscall ELF linking on Linux x86-64 (bootstrap/linux_rt.py) with no glibc or ld-linux dependency.',
      },
      {
        category: 'Compiler',
        title: 'Scalar proof routing, axioms nm guard, Windows --lib path fix, and Zig numeric exports (#100–#102, #105)',
        detail:
          'Routes scalar goals inside files using native services through Z3 is-qfbv before the integer-BV tactic, fails firec axioms when nm cannot read an object, preserves requested --lib output paths on Windows targets, and routes scalar Float.*/Bit.* calls in fire zig-lib through native firec --lib checking. Packages linux_rt.py, os_win.c, while.fire, CodegenSafety.lean, and sys_* service runtimes in release kits.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3.9',
  },
  {
    version: '0.0.3.8',
    tag: 'v0.0.3.8',
    date: '19 December 2026',
    isoDate: '2026-12-19',
    title: 'Pure-Fire drop-in CLIs, Lean 4 pass soundness proofs, and Wave 3 codegen',
    summary:
      'Migrates fdu, ffd, fgrep, fjq, and fawk to standalone checked pure Fire atop a thin generic OS runtime, adds three zero-sorry Lean 4 compiler-soundness proof modules with a hard Lean.collectAxioms CI gate, fixes nine compiler bugs plus Z3 5.x version detection, and ships cross-platform hbench compiler rounds.',
    note: 'Supersedes the unpublished v0.0.3.7 tag, whose macOS CI run hit Z3 5.5.0 wall-clock contention while compiling five pure-Fire CLIs in parallel.',
    metrics: [
      { label: 'Drop-in parity', value: '192 / 192' },
      { label: 'Real-world fuzz', value: '2,037 cases' },
      { label: 'Lean 4 theorems', value: '27 audited' },
      { label: 'Bootstrap limit', value: '< 512 KiB' },
    ],
    highlights: [
      {
        category: 'Pure-Fire CLIs',
        title: 'Standalone drop-ins off tools_os.c',
        detail:
          'fdu, ffd, fgrep, fjq, and fawk now compile directly via firec build --release from examples/tools/pure/*.fire atop runtime/os.c, runtime/heap.c, and runtime/float.c. Per-binary --axioms reports 14/24/22/18/19 standard imports with zero non-standard symbols. Zero-normalizer differential suites pass 192/192 and bench/dropin/test_realworld_fuzz.py adds 2,037 adversarial cases (739 under --quick in CI).',
      },
      {
        category: 'Formal Proofs',
        title: 'Zero-sorry Lean 4 pass models and axiom gate',
        detail:
          'Added proofs/JumpThread.lean (6 theorems), proofs/BranchCse.lean (12 theorems), and proofs/X64Probe.lean (9 theorems) covering both soundness invariants and concrete negative counterexamples. Every theorem is checked via Lean.collectAxioms to depend only on {propext, Classical.choice, Quot.sound}. Wired .github/workflows/proofs.yml and bench/check_audit_policy.py --lean-only --require-lean, and packaged all six proofs/*.lean files in tools/package_code.sh.',
      },
      {
        category: 'Compiler',
        title: 'Nine compiler bug fixes and Z3 5.x tactic fix',
        detail:
          'Fixed helper inlining in bootstrap/fold.fire, loopReset and top-level cell(165) jump-threading guards in bootstrap/loop.fire, deferred loopSlicePtr / branch CSE isolation preserving f64 LICM, loopFloatD/loopFloatLoad d-register live-range clobber in bootstrap/bytebuf.fire (fixing negative float accumulation in fawk), xInvoke GPR-home Nat-slot guard in bootstrap/xgenerate.fire (fixing x64 call-arg shifting on 8-param framed self-tails), xlSH/xlPK handle pinning, xlProbe failure stack pops, and xlProbe/xlEH multi-bound header probing in bootstrap/xloop.fire, top-level-only x64 jump-threading and catch-all landing (#88), and #eval printf formats in bootstrap/generate.fire. Updated bootstrap/proof.fire to enable the integer-BV tactic on Z3 5.x (-6 B stripped size) and raise query timeout to 15s, stripped comment lines in tools/package_native.sh and bootstrap/cross-x64.sh to stay under 512 KiB, and defaulted examples/tools/build.sh to sequential builds in CI.',
      },
      {
        category: 'Runtime',
        title: 'Wave 3a–3d primitives and checked services (PR #28)',
        detail:
          'Includes checked u64 bitwise ops, inline ByteBuf/Float ops, Io.getcwd/mapFile/Dir.readbulk, general multi-branch loopStateBody, loopStateStart hoisting, generic nbByteFindEither NEON byte search, and checked Store, Clock, F32, Console.Read, and Metal 3+4 services alongside macOS ARM64 (Rounds 1–24), Linux x64 (Rounds 5–19), and Windows x64 (Rounds 8–19) hbench optimizations.',
      },
      {
        category: 'Audit & Safety',
        title: 'AGENTS.md Rules 1–13 and automated policy checks',
        detail:
          'Enforces the C-runtime boundary (runtime/os.c, heap.c, float.c only), zero tracked assembly for kernels and drop-ins, retired synthetic harness guards (tools_blood.py / scale_blood.py), honest --axioms + nm/otool disclosure, matched-concurrency benchmarking, and explicit model-level vs full-compiler TCB separation following anthropics/rattle.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3.8',
  },
  {
    version: '0.0.3.6',
    tag: 'v0.0.3.6',
    date: '18 December 2026',
    isoDate: '2026-12-18',
    title: 'Checked byte/word slices, AtomicWords, and 12 NEON/SWAR kernels',
    summary:
      'Migrated the five CLI utilities and eleven Files.* / #eval tools.* operations off --system and hand-written assembly onto Z3-proved --lib core Fire modules with compiler-emitted checked ARM64 NEON/SWAR kernels.',
    highlights: [
      {
        category: 'Runtime',
        title: 'Checked Bytes, MutBytes, Words, MutWords, and AtomicWords',
        detail:
          'Added Z3-proved slice primitives in bootstrap/slice.fire and bootstrap/atomics.fire with uninterpreted slice sorts to eliminate bit-blasting stalls and accurate AtomicWords effect tracking.',
      },
      {
        category: 'Compiler',
        title: '12 compiler-emitted checked ARM64 NEON/SWAR kernels',
        detail:
          'Added generic checked kernels in bootstrap/neon_bytes.fire plus differential NEON/SWAR (check_bytes_neon.py) and 8-thread contention (check_checked_bytes_atomics.py) verification across macOS ARM64, Linux ARM64, and Linux x86-64.',
      },
      {
        category: 'Pure-Fire CLIs',
        title: 'Zero---system, zero-.s transition step',
        detail:
          'Rebuilt fgrep, ffd, fdu, fjq, and fawk onto Z3-proved --lib modules paired with the transitional tools_os.c wrapper (subsequently replaced by pure-Fire standalone CLIs in 0.0.3.8).',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3.6',
  },
  {
    version: '0.0.3.4',
    tag: 'v0.0.3.4',
    date: '18 December 2026',
    isoDate: '2026-12-18',
    title: 'Linux x64 and ARM64 Files.*, #eval tools.*, and CLI utilities',
    summary:
      'Brought checked Files.* operations, #eval tools.*, and native CLI builds to Linux x86-64 and ARM64 alongside full checked language atomics across all six native targets.',
    highlights: [
      {
        category: 'Runtime',
        title: 'Linux OS abstractions and packaged runtime/tools.a',
        detail:
          'Added O_NOFOLLOW/fstatat/fdopendir scanning, SSE2/NEON line counting, and POSIX pthread worker fan-out for Linux x64 and ARM64.',
      },
      {
        category: 'Pure-Fire CLIs',
        title: 'Zero third-party C JSON dependencies on Linux',
        detail:
          'Enabled examples/tools/build.sh on Linux x86-64 and ARM64 for fgrep, ffd, fdu, fjq, fawk, and fnav, with live Atomic/parFor and Files.* CI smoke checks.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3.4',
  },
  {
    version: '0.0.3.3',
    tag: 'v0.0.3.3',
    date: '18 December 2026',
    isoDate: '2026-12-18',
    title: 'Complete checked atomics, inline parFor, and pure-Fire JSON',
    summary:
      'Completed checked atomic primitives across all six targets, added inline frame-free ARM64 RangeFn loops, exposed seven checked Files.* functions, and replaced libcjson with a native Fire RFC 8259 JSON engine.',
    highlights: [
      {
        category: 'Runtime',
        title: 'Full checked atomics and macOS dispatch_apply_f',
        detail:
          'Added atomicStore, atomicSwap, atomicSub, atomicAnd, atomicOr, and atomicXor alongside atomicLoad, atomicAdd, atomicMax, atomicMin, and atomicCas.',
      },
      {
        category: 'Runtime',
        title: 'Seven checked Files.* functions under uses [Files.Read]',
        detail:
          'Exposed thread-safe countLines, sumColumn, sumCsv, fileBytes, countFiles, jsonCount, and jsonSum, callable inside parFor workers.',
      },
      {
        category: 'Pure-Fire CLIs',
        title: 'Native Fire RFC 8259 JSON parser and serializer',
        detail:
          'Replaced libcjson across fjq, tools.selectJson, Files.jsonCount, and Files.jsonSum using a 64 KiB slab arena and buffered serializer.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3.3',
  },
  {
    version: '0.0.3.2',
    tag: 'v0.0.3.2',
    date: '17 December 2026',
    isoDate: '2026-12-17',
    title: 'x64 SSE2 byte sums and BSR threshold lookups',
    summary:
      'Improved x64 code generation (#22) with 16-byte SSE2 byte-sum loops in --system builds and direct bit-scan indexing for validated integer threshold tables.',
    highlights: [
      {
        category: 'Compiler',
        title: '16-byte SSE2 interleaved byte sums on x64',
        detail:
          'Vectorizes eligible one-, two-, and four-accumulator loops without requiring AVX2, keeping the scalar path for short tails.',
      },
      {
        category: 'Compiler',
        title: 'Highest-set-bit threshold lookups',
        detail:
          'Indexes validated threshold tables via bit scan while preserving zero semantics, benefiting checked Windows x64 code as well.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3.2',
  },
  {
    version: '0.0.3.1',
    tag: 'v0.0.3.1',
    date: '17 December 2026',
    isoDate: '2026-12-17',
    title: 'Checked errors, crash-recovery storage tests, and incremental checks',
    summary:
      'Added throws/try/defer checked error handling, deterministic fault-injecting Disk storage testing, and SQLite-backed incremental proof caching.',
    highlights: [
      {
        category: 'Compiler',
        title: 'Checked errors with throws, try, and defer',
        detail:
          'Native functions returning u64, bool, nat, or Buffer can declare throws; Z3 proves unreachable error branches and defer runs cleanup on both normal and error exits.',
      },
      {
        category: 'Runtime',
        title: 'Deterministic Disk crash testing (macOS and Linux)',
        detail:
          'In-memory fault injection at individual byte offsets with optional persistent storage via FIRE_DISK_DIR inside a dedicated private directory.',
      },
      {
        category: 'Audit & Safety',
        title: 'Incremental proof caching (fire check --incremental --json)',
        detail:
          'Reuses eligible cached proofs and reports hit/miss counts while keeping builds independently proof-checked.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3.1',
  },
  {
    version: '0.0.3',
    tag: 'v0.0.3',
    date: '17 December 2026',
    isoDate: '2026-12-17',
    title: 'Default checked Words/MutWords slices and --lib C ABI defenses',
    summary:
      'Promoted borrowed Words and MutWords slices, FireResult { value, ok } ABI guards, Zig bindings, and checked ARM64 NEON lowering into default checked Fire (#19, #20).',
    highlights: [
      {
        category: 'Runtime',
        title: 'Zero-copy checked slices and non-aliasing proofs',
        detail:
          'Enforces wordLen/wordGet/wordSet bounds and pairwise (MutWords, slice) disjointness in Z3.',
      },
      {
        category: 'Audit & Safety',
        title: 'Checked --lib ABI and fire zig-lib --symbol',
        detail:
          'Emits non-null, length-limit, non-wraparound, disjointness, and runtime requires guards returning FireResult { value, ok }.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.3',
  },
  {
    version: '0.0.2.2',
    tag: 'v0.0.2.2',
    date: '17 December 2026',
    isoDate: '2026-12-17',
    title: '32-lane ARM64 NEON kernels and safety fuzzing',
    summary:
      'Folded ARM64 frame binary immediates and [xReg, #offset] accesses (#15), widened NEON search/argmax to 32 lanes with 4-lane accept (#16), added dual guard-page and callee-saved canary tests (#17), and lowered 32-float NEON fcmgt.4s scans (#18).',
    highlights: [
      {
        category: 'Compiler',
        title: 'Frame folding and widened NEON lowering',
        detail:
          'General ARM64 addressing folds and 32-lane search, argmax, word accept, and FP32 threshold scans.',
      },
      {
        category: 'Audit & Safety',
        title: 'Guard-page, canary, and differential fuzz checks',
        detail:
          'Verified emitted NEON loops against scalar references with dual guard pages and AAPCS64 callee-saved register canaries.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.2.2',
  },
  {
    version: '0.0.2.1',
    tag: 'v0.0.2.1',
    date: '17 December 2026',
    isoDate: '2026-12-17',
    title: '32-bit rtWord intrinsics and initial NEON loops',
    summary:
      'Added 32-bit rtWord and rtSetWord memory operations on ARM64 and x64 (#11), indexed ARM64 addressing (#12), register-resident parameters across calls (#13), and initial NEON word search and FP32 argmax loops (#14).',
    highlights: [
      {
        category: 'Compiler',
        title: 'rtWord / rtSetWord and register-resident parameters',
        detail:
          'Reduced memory traffic across ARM64 and x64 while laying groundwork for checked slice lowering.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.0.2.1',
  },
  {
    version: '0.2.0',
    tag: 'v0.2.0',
    date: '17 December 2026',
    isoDate: '2026-12-17',
    title: 'Multi-platform native CLI kits',
    summary:
      'Shipped self-contained fire-VERSION-OS-ARCH kits with bundled Z3 across macOS, Linux, and Windows (x64 and ARM64), alongside fire init, lint --strict, rules, and transpile.',
    highlights: [
      {
        category: 'Compiler',
        title: 'Offline native kits and SHA256SUMS',
        detail:
          'Packaged the native compiler and pinned Z3 solver with offline install.sh / install.ps1 installers.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.2.0',
  },
  {
    version: '0.1.0',
    tag: 'v0.1.0',
    date: '16 December 2026',
    isoDate: '2026-12-16',
    title: 'Initial public release',
    summary:
      'First tagged release of Fire with the Apple Silicon fire-executables bundle (firelang, firecode, and ACP v2 adapter) and standalone fire-tools archives.',
    highlights: [
      {
        category: 'Pure-Fire CLIs',
        title: 'Apple Silicon agent bundle and standalone utilities',
        detail:
          'Published fire-executables-0.1.0-macos-arm64.tar.gz and cross-platform fire-tools archives verified by SHA256SUMS.',
      },
    ],
    releaseUrl: RELEASES_BASE + 'v0.1.0',
  },
];
