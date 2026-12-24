import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

-- Model-level Lean 4 soundness theorems and negative counterexamples for
-- Round 2 register-loop fixes, loop-invariant optimizations, and buffer pooling:
--   * bootstrap/xloop.fire (16-bit in-flight GPR bitmask in cell(259),
--     xlTR self-arm-only jump threading, preheader invariant-guard peeling,
--     and in-place unboxing of invariant Bytes/MutBytes slice headers)
--   * bootstrap/loop.fire (preheader invariant-guard peeling and invariant
--     slice data* pinning)
--   * runtime/os.c & runtime/os_win.c (bounded _Thread_local LIFO ByteBuf pool)
--
-- Scope: model-level proofs of the mathematical invariants and failure
-- counterexamples. They do NOT prove end-to-end machine-code refinement of
-- bootstrap/*.fire or the C runtime shims (see docs/formal-compiler-proofs.md).
set_option autoImplicit false
set_option warningAsError true

namespace Fire.LoopReg

/-! ## 1. 16-bit In-Flight GPR Bitmask (`cell(259)`) -/

/-- Exact predicate used by `xlBusy` in `bootstrap/xloop.fire`:
    `r < 16 && (mask / 2^r) % 2 = 1`. -/
def isBusyMask (mask : Nat) (r : Fin 16) : Bool :=
  (mask / 2 ^ r.val) % 2 == 1

/-- Protect an evaluated LHS temporary without discarding already-busy GPRs. -/
def protectMask (mask : Nat) (r : Fin 16) : Nat :=
  mask ||| 2 ^ r.val

private theorem isBusyMask_eq_testBit (mask : Nat) (r : Fin 16) :
    isBusyMask mask r = mask.testBit r.val := by
  unfold isBusyMask Nat.testBit
  rw [Nat.shiftRight_eq_div_pow, Nat.and_comm]
  have h1 : (mask / 2 ^ r.val) &&& 1 = (mask / 2 ^ r.val) % 2 := by
    rw [show (1 : Nat) = 2 ^ 1 - 1 by decide, Nat.and_two_pow_sub_one_eq_mod]
  rw [h1]
  cases hmod : (mask / 2 ^ r.val) % 2 with
  | zero => simp
  | succ k =>
    have hlt : (mask / 2 ^ r.val) % 2 < 2 := Nat.mod_lt _ (by decide)
    have hk : k = 0 := by omega
    subst hk
    simp

theorem isBusyMask_protect_self (mask : Nat) (q : Fin 16) :
    isBusyMask (protectMask mask q) q = true := by
  rw [isBusyMask_eq_testBit, protectMask, Nat.testBit_or, Nat.testBit_two_pow_self, Bool.or_true]

theorem isBusyMask_protect_mono (mask : Nat) (p q : Fin 16)
    (hp : isBusyMask mask p = true) :
    isBusyMask (protectMask mask q) p = true := by
  rw [isBusyMask_eq_testBit] at hp ⊢
  rw [protectMask, Nat.testBit_or, hp, Bool.true_or]

/-- First register in `cands` not marked busy. -/
def allocTemp (busy : Fin 16 → Bool) : List (Fin 16) → Option (Fin 16)
  | [] => none
  | r :: rest => if busy r then allocTemp busy rest else some r

private theorem allocTemp_not_busy (busy : Fin 16 → Bool) (cands : List (Fin 16))
    (t : Fin 16) (h : allocTemp busy cands = some t) :
    busy t = false := by
  induction cands with
  | nil => cases h
  | cons r rest ih =>
    simp only [allocTemp] at h
    by_cases hb : busy r = true
    · simp only [hb, ↓reduceIte] at h
      exact ih h
    · have hbf : busy r = false := by cases hbr : busy r <;> simp_all
      simp only [hbf, Bool.false_eq_true, ↓reduceIte, Option.some.injEq] at h
      subst h
      exact hbf

def writeReg (regs : Fin 16 → BitVec 64) (r : Fin 16) (v : BitVec 64) : Fin 16 → BitVec 64 :=
  fun k => if k == r then v else regs k

/-- Evaluates `Bit.or(Bit.shl(sVal, 32), Bit.and(eVal, 0xffffffff))` using `q` for LHS
    and `t` (allocated under `busyMask`) for RHS, writing `t` and combining into `q`. -/
def evalNestedOr (regs : Fin 16 → BitVec 64) (q t : Fin 16)
    (sVal eVal : BitVec 64) : BitVec 64 :=
  let r1 := writeReg regs q (sVal <<< 32)
  let r2 := writeReg r1 t (eVal &&& 0xFFFFFFFF#64)
  r2 q ||| r2 t

/-- Soundness 1: the 16-bit in-flight bitmask protects both the evaluated LHS temp `q`
    and any outer already-busy GPR `p`, so RHS allocation picks `t ≠ q` and `t ≠ p`,
    preserving the shifted high 32 bits in `Bit.or(Bit.shl(s, 32), Bit.and(e, 0xffffffff))`. -/
theorem busyMask_nested_binop_sound (mask : Nat) (regs : Fin 16 → BitVec 64)
    (p q t : Fin 16) (cands : List (Fin 16)) (sVal eVal : BitVec 64)
    (hp : isBusyMask mask p = true)
    (ht : allocTemp (isBusyMask (protectMask mask q)) cands = some t) :
    t ≠ q ∧ t ≠ p ∧
    evalNestedOr regs q t sVal eVal = (sVal <<< 32) ||| (eVal &&& 0xFFFFFFFF#64) := by
  have htfree : isBusyMask (protectMask mask q) t = false :=
    allocTemp_not_busy _ cands t ht
  have hnq : t ≠ q := by
    intro heq
    subst heq
    rw [isBusyMask_protect_self] at htfree
    cases htfree
  have hnp : t ≠ p := by
    intro heq
    subst heq
    rw [isBusyMask_protect_mono mask t q hp] at htfree
    cases htfree
  have hqne : (q == t) = false := beq_eq_false_iff_ne.mpr (Ne.symm hnq)
  refine ⟨hnq, hnp, ?_⟩
  simp [evalNestedOr, writeReg, hqne]

/-- Negative Counterexample 1 (x64 8-arg loop `%r13` bug): with single-slot tracking
    failing to protect LHS temp `q = %r13`, RHS evaluation reuses `%r13`, emits
    `orq %r13, %r13`, and drops the high 32 bits of `Bit.shl(sVal, 32)`. -/
theorem singleSlot_nested_binop_clobber_unsound :
    let r13 : Fin 16 := ⟨13, by omega⟩
    let regs : Fin 16 → BitVec 64 := fun _ => 0#64
    let sVal : BitVec 64 := 0x12345678#64
    let eVal : BitVec 64 := 0x9ABCDEF0#64
    let spec := (sVal <<< 32) ||| (eVal &&& 0xFFFFFFFF#64)
    let bad := evalNestedOr regs r13 r13 sVal eVal
    bad = 0x000000009ABCDEF0#64 ∧
    (bad >>> 32) = 0#64 ∧
    bad ≠ spec := by
  decide

/-! ## 2. Jump-Threading Self-Arm-Only Invariant (`xlTR` / `xlCm`) -/

/-- State of a 2-parameter tail-recursive loop `(x, y)` modeling `loop_swap`. -/
structure SwapState where
  x : Nat
  y : Nat
  deriving DecidableEq, Repr

/-- Records a jump-threading `(param = 0, target = thenArm)` entry only when
    the `then` arm actually contains a self-call (state-machine arm). -/
def recordJumpThread (thenHasSelf : Bool) (guardVal : Nat) : Option Nat :=
  if thenHasSelf then some guardVal else none

/-- Parameter commit step matching `xlCm`: skips updating `x` iff `x` was
    jump-threaded directly into an arm that already knows `x = nextX`. -/
def commitX (threaded : Option Nat) (curX nextX : Nat) : Nat :=
  if threaded == some nextX then curX else nextX

/-- One iteration of `loop_swap(x, y) := if x = 0 then y else loop_swap(0, x)`
    parameterized by whether `xlTR` records the exit arm `x = 0 -> y`. -/
def runSwap (thenHasSelfFlag : Bool) : Nat → SwapState → Option Nat
  | 0, _ => none
  | fuel + 1, st =>
    if st.x = 0 then some st.y
    else
      let threaded := recordJumpThread thenHasSelfFlag 0
      let nextX := commitX threaded st.x 0
      runSwap thenHasSelfFlag fuel { x := nextX, y := st.x }

/-- Soundness 2: when `xlTR` records `(p, val)` only for self-calling arms
    (`thenHasSelf = false` on exit guard `if x = 0 then y else main(0, x)`),
    `commitX` always commits `x := 0`, so `loop_swap` terminates with `y` when
    `x = 0` and with `x` when `x ≠ 0`. -/
theorem jumpThread_selfArm_only_sound (st : SwapState) (fuel : Nat) (hfuel : fuel ≥ 2) :
    recordJumpThread false 0 = none ∧
    runSwap false fuel st = some (if st.x = 0 then st.y else st.x) := by
  refine ⟨rfl, ?_⟩
  cases fuel with
  | zero => omega
  | succ f1 =>
    cases f1 with
    | zero => omega
    | succ f2 =>
      by_cases hx : st.x = 0
      · simp [runSwap, hx]
      · simp [runSwap, recordJumpThread, commitX, hx]

/-- Negative Counterexample 2 (`loop_swap` infinite loop on x86-64): recording
    `(x, 0)` on the non-self-calling exit arm causes `xlCm` to skip `x := 0`,
    so `runSwap true` loops forever with nonzero `x` for every `fuel`. -/
theorem jumpThread_exitArm_skipCommit_unsound (x y fuel : Nat) (hx : x ≠ 0) :
    recordJumpThread true 0 = some 0 ∧
    runSwap true fuel { x := x, y := y } = none := by
  refine ⟨rfl, ?_⟩
  induction fuel generalizing y with
  | zero => rfl
  | succ f ih =>
    simp [runSwap, recordJumpThread, commitX, hx, ih x]

/-! ## 3. Preheader Loop-Invariant Exit-Guard Peeling -/

inductive StepRes (σ Val : Type) where
  | done (v : Val)
  | cont (next : σ)

/-- Original loop checking `exitCond` at the top of every iteration. -/
def execLoopWithGuard {σ Val : Type} (exitCond : σ → Bool) (exitVal : σ → Val)
    (body : σ → StepRes σ Val) : Nat → σ → Option Val
  | 0, _ => none
  | fuel + 1, s =>
    if exitCond s then some (exitVal s)
    else match body s with
      | .done v => some v
      | .cont s' => execLoopWithGuard exitCond exitVal body fuel s'

/-- Inner body loop after peeling `exitCond` into the preheader. -/
def execBodyOnly {σ Val : Type} (body : σ → StepRes σ Val) : Nat → σ → Option Val
  | 0, _ => none
  | fuel + 1, s =>
    match body s with
    | .done v => some v
    | .cont s' => execBodyOnly body fuel s'

/-- Peeled loop: evaluates `exitCond` once in the preheader, then runs `execBodyOnly`. -/
def execPeeledLoop {σ Val : Type} (exitCond : σ → Bool) (exitVal : σ → Val)
    (body : σ → StepRes σ Val) : Nat → σ → Option Val
  | 0, _ => none
  | fuel + 1, s =>
    if exitCond s then some (exitVal s)
    else execBodyOnly body (fuel + 1) s

private theorem execLoopWithGuard_eq_bodyOnly {σ Val : Type}
    (exitCond : σ → Bool) (exitVal : σ → Val) (body : σ → StepRes σ Val)
    (hinv : ∀ s s', body s = .cont s' → exitCond s' = exitCond s)
    (fuel : Nat) (s : σ) (hfalse : exitCond s = false) :
    execLoopWithGuard exitCond exitVal body fuel s = execBodyOnly body fuel s := by
  induction fuel generalizing s with
  | zero => rfl
  | succ f ih =>
    simp only [execLoopWithGuard, execBodyOnly, hfalse, Bool.false_eq_true, ↓reduceIte]
    cases hb : body s with
    | done v => rfl
    | cont s' =>
      have hnext : exitCond s' = false := by rw [hinv s s' hb, hfalse]
      exact ih s' hnext

/-- Soundness 3: peeling a loop-invariant exit guard `if invCond then exitVal else body`
    into the preheader preserves exact loop semantics for every fuel and initial state. -/
theorem peelInvariantExit_sound {σ Val : Type}
    (exitCond : σ → Bool) (exitVal : σ → Val) (body : σ → StepRes σ Val)
    (hinv : ∀ s s', body s = .cont s' → exitCond s' = exitCond s)
    (fuel : Nat) (s : σ) :
    execPeeledLoop exitCond exitVal body fuel s =
      execLoopWithGuard exitCond exitVal body fuel s := by
  cases fuel with
  | zero => rfl
  | succ f =>
    simp only [execPeeledLoop, execLoopWithGuard]
    by_cases hc : exitCond s = true
    · simp [hc]
    · have hcf : exitCond s = false := by cases h : exitCond s <;> simp_all
      simp only [hcf, Bool.false_eq_true, ↓reduceIte]
      cases hb : body s with
      | done v => simp [execBodyOnly, hb]
      | cont s' =>
        have hnext : exitCond s' = false := by rw [hinv s s' hb, hcf]
        simp only [execBodyOnly, hb]
        exact (execLoopWithGuard_eq_bodyOnly exitCond exitVal body hinv f s' hnext).symm

/-- Negative Counterexample 3: peeling a loop-variant exit guard (`s ≥ 2` while body
    increments `s`) misses the exit condition on later iterations and diverges. -/
theorem peelVariantExit_unsound :
    let cond : Nat → Bool := fun s => s ≥ 2
    let exitVal : Nat → Nat := fun s => s
    let body : Nat → StepRes Nat Nat := fun s => .cont (s + 1)
    execLoopWithGuard cond exitVal body 4 0 = some 2 ∧
    execPeeledLoop cond exitVal body 4 0 = none ∧
    execPeeledLoop cond exitVal body 4 0 ≠ execLoopWithGuard cond exitVal body 4 0 := by
  decide

/-! ## 4. In-Place Unboxing of Invariant Slice Headers -/

structure SliceState where
  hdr : Nat
  idx : Nat
  acc : Nat
  deriving DecidableEq, Repr

/-- Boxed iteration: reloads `data* = hdrPtr st.hdr` from `[hdr]` on every step. -/
def execBoxedSlice (hdrPtr : Nat → Nat) (mem : Nat → Nat → Nat)
    (step : SliceState → StepRes SliceState Nat) (usesByteLen : Bool) :
    Nat → SliceState → Option Nat
  | 0, _ => none
  | fuel + 1, st =>
    let ptr := hdrPtr st.hdr
    let val := if usesByteLen then mem ptr st.idx + st.hdr else mem ptr st.idx
    match step { st with acc := st.acc + val } with
    | .done v => some v
    | .cont st' => execBoxedSlice hdrPtr mem step usesByteLen fuel st'

/-- Unboxed iteration: loads `data* = hdrPtr st0.hdr` once in the preheader and
    reuses `pinnedPtr` directly in every iteration without reloading `[hdr]`. -/
def execUnboxedSlice (pinnedPtr : Nat) (mem : Nat → Nat → Nat)
    (step : SliceState → StepRes SliceState Nat) :
    Nat → SliceState → Option Nat
  | 0, _ => none
  | fuel + 1, st =>
    let val := mem pinnedPtr st.idx
    match step { st with acc := st.acc + val } with
    | .done v => some v
    | .cont st' => execUnboxedSlice pinnedPtr mem step fuel st'

/-- Soundness 4: when a slice header has zero `byteLen` reads (`usesByteLen = false`)
    and is forwarded unchanged in every self-call, unboxing `data* = hdrPtr st.hdr`
    once in the preheader is equivalent to reloading `[hdr]` on every iteration. -/
theorem unboxInvariantSlice_sound (hdrPtr : Nat → Nat) (mem : Nat → Nat → Nat)
    (step : SliceState → StepRes SliceState Nat)
    (hforward : ∀ st st', step st = .cont st' → st'.hdr = st.hdr)
    (fuel : Nat) (st : SliceState) :
    execUnboxedSlice (hdrPtr st.hdr) mem step fuel st =
      execBoxedSlice hdrPtr mem step false fuel st := by
  have aux : ∀ p f s, p = hdrPtr s.hdr →
      execUnboxedSlice p mem step f s = execBoxedSlice hdrPtr mem step false f s := by
    intro p f s hp
    induction f generalizing s with
    | zero => rfl
    | succ f' ih =>
      simp only [execUnboxedSlice, execBoxedSlice, Bool.false_eq_true, ↓reduceIte, hp]
      cases hs : step { s with acc := s.acc + mem (hdrPtr s.hdr) s.idx } with
      | done v => rfl
      | cont s' =>
        have hhdr : s'.hdr = s.hdr := by
          simpa using hforward { s with acc := s.acc + mem (hdrPtr s.hdr) s.idx } s' hs
        dsimp only
        rw [← hp]
        exact ih s' (by rw [hhdr]; exact hp)
  exact aux (hdrPtr st.hdr) fuel st rfl

/-- Negative Counterexample 4: unboxing a slice parameter that is rebound in a
    self-call (e.g. swapping between header `0` and header `1`) keeps reading
    `hdrPtr 0` instead of `hdrPtr 1` and returns the wrong sum. -/
theorem unboxReboundSlice_unsound :
    let hdrPtr : Nat → Nat := fun h => if h = 0 then 10 else 20
    let mem : Nat → Nat → Nat := fun ptr _ => ptr
    let step : SliceState → StepRes SliceState Nat := fun st =>
      if st.idx = 0 then .cont { hdr := 1, idx := 1, acc := st.acc }
      else .done st.acc
    let s0 : SliceState := { hdr := 0, idx := 0, acc := 0 }
    execBoxedSlice hdrPtr mem step false 3 s0 = some 30 ∧
    execUnboxedSlice (hdrPtr s0.hdr) mem step 3 s0 = some 20 ∧
    execUnboxedSlice (hdrPtr s0.hdr) mem step 3 s0 ≠
      execBoxedSlice hdrPtr mem step false 3 s0 := by
  decide

/-! ## 5. Bounded Thread-Local LIFO `ByteBuf` Recycling Pool -/

/-! The pool as a list: which buffers it takes and what one of it looks like to its next owner. The states of a
    buffer, with mapped files and the large mappings that `os.c` takes for 1 MiB of zeros and more on Linux, are in
    `SliceBufLoop.lean`. -/

def poolLimit : Nat := 8
/-- A new buffer of more bytes than this never comes from the pool. -/
def maxPoolCap : Nat := 65536

structure Buf where
  cap    : Nat
  len    : Nat
  data   : Nat → UInt8
  isMmap : Bool

def freshCalloc (reqLen : Nat) : Buf :=
  { cap := reqLen, len := reqLen, data := fun _ => 0, isMmap := false }

/-- `keep` is the largest capacity that the pool takes: 131072 in `os.c`, 65536 in `os_win.c`. -/
def poolFree (keep : Nat) (slots : List Buf) (b : Buf) : List Buf :=
  if !b.isMmap && 0 < b.cap && b.cap ≤ keep && slots.length < poolLimit then
    b :: slots
  else
    slots

def poolAllocZeroed (slots : List Buf) (reqLen : Nat) : Buf × List Buf :=
  if reqLen ≤ maxPoolCap then
    match slots with
    | [] => (freshCalloc reqLen, [])
    | b :: rest =>
      let newCap := max b.cap reqLen
      let newData := fun i => if i < reqLen then 0 else b.data i
      ({ cap := newCap, len := reqLen, data := newData, isMmap := false }, rest)
  else
    (freshCalloc reqLen, slots)

def poolAllocUnzeroed (slots : List Buf) (reqLen : Nat) : Buf × List Buf :=
  if reqLen ≤ maxPoolCap then
    match slots with
    | [] => (freshCalloc reqLen, [])
    | b :: rest =>
      let newCap := max b.cap reqLen
      ({ cap := newCap, len := reqLen, data := b.data, isMmap := false }, rest)
  else
    (freshCalloc reqLen, slots)

/-- Soundness 5: `poolFree` keeps pool depth `≤ 8` (ignoring mappings, empty buffers and
    `cap > keep`), and `poolAllocZeroed` (zeroing `[0, reqLen)` on pop) returns a buffer
    of length `reqLen` with `reqLen ≤ cap` whose bytes across `[0, reqLen)` are
    indistinguishable from fresh zeros, and no mapping if the pool may serve that size. -/
theorem poolAlloc_zeroed_equiv_calloc (keep : Nat) (slots : List Buf) (reqLen : Nat)
    (hbound : slots.length ≤ poolLimit) :
    let res := poolAllocZeroed slots reqLen
    res.1.len = reqLen ∧
    (reqLen ≤ maxPoolCap → res.1.isMmap = false) ∧
    reqLen ≤ res.1.cap ∧
    (∀ i, i < reqLen → res.1.data i = (freshCalloc reqLen).data i) ∧
    res.2.length ≤ poolLimit ∧
    (∀ b, (poolFree keep slots b).length ≤ poolLimit) ∧
    (∀ b, b.isMmap = true → poolFree keep slots b = slots) ∧
    (∀ b, b.cap > keep → poolFree keep slots b = slots) := by
  refine ⟨?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩
  · unfold poolAllocZeroed
    split
    · cases slots <;> rfl
    · rfl
  · intro _
    unfold poolAllocZeroed
    split
    · cases slots <;> rfl
    · omega
  · unfold poolAllocZeroed
    split
    · cases slots with
      | nil => simp [freshCalloc]
      | cons b rest => simp [Nat.le_max_right]
    · simp [freshCalloc]
  · intro i hi
    unfold poolAllocZeroed
    split
    · cases slots with
      | nil => rfl
      | cons b rest => simp [freshCalloc, hi]
    · rfl
  · unfold poolAllocZeroed
    split
    · cases slots with
      | nil => simp [poolLimit]
      | cons b rest =>
        dsimp only
        simp only [List.length_cons] at hbound
        omega
    · exact hbound
  · intro b
    unfold poolFree
    by_cases hcond : (!b.isMmap && 0 < b.cap && b.cap ≤ keep && slots.length < poolLimit) = true
    · simp only [hcond, ↓reduceIte, List.length_cons]
      simp only [Bool.and_eq_true, decide_eq_true_eq] at hcond
      omega
    · simp [hcond, hbound]
  · intro b hm
    simp [poolFree, hm]
  · intro b hcap
    have hle : ¬ (b.cap ≤ keep) := by omega
    simp [poolFree, hle]

/-- Negative Counterexample 5: omitting `memset(b->data, 0, reqLen)` on pool pop
    exposes stale `0xA5` bytes from the previous owner, violating `calloc` equivalence. -/
theorem poolAlloc_unzeroed_stale_unsound :
    let dirty : Buf := { cap := 792, len := 792, data := fun _ => 0xA5, isMmap := false }
    let pooled := poolFree 65536 [] dirty
    let popped := (poolAllocUnzeroed pooled 16).1
    popped.data 0 = 0xA5 ∧
    (freshCalloc 16).data 0 = 0 ∧
    popped.data 0 ≠ (freshCalloc 16).data 0 := by
  decide

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [
    ``isBusyMask_protect_self,
    ``isBusyMask_protect_mono,
    ``busyMask_nested_binop_sound,
    ``singleSlot_nested_binop_clobber_unsound,
    ``jumpThread_selfArm_only_sound,
    ``jumpThread_exitArm_skipCommit_unsound,
    ``peelInvariantExit_sound,
    ``peelVariantExit_unsound,
    ``unboxInvariantSlice_sound,
    ``unboxReboundSlice_unsound,
    ``poolAlloc_zeroed_equiv_calloc,
    ``poolAlloc_unzeroed_stale_unsound
  ]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LoopReg: audited {thms.length} theorems"

run_cmd auditAll

end Fire.LoopReg
