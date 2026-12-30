import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveEpochSpelling

abbrev Bytes := Nat → UInt8
abbrev Compare := Bytes → Nat → Bytes → Nat → Nat → Bool

-- Equality only. The sign of a comparison is deliberately unobservable.
def equalBytes (x : Bytes) (p : Nat) (y : Bytes) (q n : Nat) : Prop :=
  ∀ i, i < n → x (p+i) = y (q+i)

def ordinary : Compare := fun x p y q n =>
  (List.range n).all fun i => x (p+i) == y (q+i)

theorem ordinary_exact (x : Bytes) (p : Nat) (y : Bytes) (q n : Nat) :
    ordinary x p y q n = true ↔ equalBytes x p y q n := by
  simp [ordinary,List.all_eq_true,equalBytes]

-- Model memcpy to an unsigned integer from arbitrary byte offsets in a
-- stable buffer. No alignment or disjointness hypothesis. Each step uses
-- the least significant byte first under the chosen native byte order.
def low (big : Bool) (p remaining : Nat) := if big then p + remaining else p
def rest (big : Bool) (p : Nat) := if big then p else p+1

def pack (big : Bool) (x : Bytes) (p : Nat) : Nat → Nat
  | 0 => 0
  | k+1 => (x (low big p k)).toNat + 256 * pack big x (rest big p) k

def touches (big : Bool) (p : Nat) : Nat → List Nat
  | 0 => []
  | k+1 => low big p k :: touches big (rest big p) k

theorem byte_injective (a b : UInt8) (u v : Nat) :
    a.toNat + 256*u = b.toNat + 256*v ↔ a = b ∧ u = v := by
  have x := UInt8.toNat_lt a
  have y := UInt8.toNat_lt b
  rw [← UInt8.toNat_inj]
  omega

theorem fits (big : Bool) (x : Bytes) (p w : Nat) : pack big x p w < 256^w := by
  induction w generalizing p with
  | zero => simp [pack]
  | succ k ih =>
    have bound := ih (rest big p)
    have val := UInt8.toNat_lt (x (low big p k))
    rw [pack,Nat.pow_succ]
    omega

theorem copy_range (big : Bool) (p w i : Nat) :
    i ∈ touches big p w ↔ p ≤ i ∧ i < p+w := by
  induction w generalizing p with
  | zero => simp [touches]
  | succ k ih =>
    rw [touches,List.mem_cons,ih]
    cases big <;> simp [low,rest] <;> omega

theorem pack_exact (big : Bool) (x : Bytes) (p : Nat) (y : Bytes) (q w : Nat) :
    pack big x p w = pack big y q w ↔ equalBytes x p y q w := by
  induction w generalizing p q with
  | zero => simp [pack,equalBytes]
  | succ k ih =>
    rw [pack,pack,byte_injective,ih]
    cases big with
    | false =>
      simp only [low,rest,Bool.false_eq_true,↓reduceIte]
      constructor
      · rintro ⟨head,tail⟩ i hi
        cases i with
        | zero => exact head
        | succ j =>
          have e := tail j (by omega)
          rw [show p+j.succ = (p+1)+j by omega,show q+j.succ = (q+1)+j by omega]
          exact e
      · intro h
        refine ⟨h 0 (by omega),?_⟩
        intro j hj
        rw [show p+1+j = p+(j+1) by omega,show q+1+j = q+(j+1) by omega]
        exact h (j+1) (by omega)
    | true =>
      simp only [low,rest,↓reduceIte]
      constructor
      · rintro ⟨last,first⟩ i hi
        by_cases h : i = k
        · exact h.symm ▸ last
        · exact first i (by omega)
      · intro h
        exact ⟨h k (by omega),fun i hi => h i (by omega)⟩

inductive Plan where
  | empty | single | pair (width : Nat) | full
  deriving DecidableEq

def plan (n : Nat) : Plan :=
  if n = 0 then .empty else if n = 1 then .single else
  if n ≤ 3 then .pair 2 else if n ≤ 8 then .pair 4 else .full

theorem terminal (n : Nat) :
    (plan n = .empty ↔ n = 0) ∧ (plan n = .single ↔ n = 1) := by
  unfold plan
  split
  · simp [*]
  split
  · simp [*]
  split
  · simp [*]
  split <;> simp [*]

theorem widths (n w : Nat) (h : plan n = .pair w) :
    (2 ≤ n ∧ n ≤ 3 ∧ w = 2) ∨ (4 ≤ n ∧ n ≤ 8 ∧ w = 4) := by
  unfold plan at h
  split at h
  · contradiction
  split at h
  · contradiction
  split at h
  · cases h; omega
  split at h
  · cases h; omega
  contradiction

theorem pair_bounds (n w : Nat) (h : plan n = .pair w) :
    0 < w ∧ w ≤ n ∧ n ≤ 2*w := by
  have := widths n w h
  omega

-- Both copies execute before combining the two equalities. Preserve
-- repeated positions in overlapping windows, including identical windows.
def footprint (big : Bool) (p n : Nat) : List Nat :=
  match plan n with
  | .empty => []
  | .single => [p]
  | .pair w => touches big p w ++ touches big (p+(n-w)) w
  | .full => (List.range n).map (p+·)

theorem exact_range (big : Bool) (p n i : Nat) :
    i ∈ footprint big p n ↔ p ≤ i ∧ i < p+n := by
  unfold footprint
  cases h : plan n with
  | empty =>
    have e := (terminal n).1.mp h
    simp [e]
  | single =>
    have e := (terminal n).2.mp h
    simp [e]; omega
  | pair w =>
    have := pair_bounds n w h
    simp only [List.mem_append,copy_range]
    omega
  | full =>
    simp only [List.mem_map,List.mem_range]
    constructor
    · rintro ⟨a,ha,e⟩
      omega
    · intro range
      exact ⟨i-p,by omega,by omega⟩

theorem no_overread (big : Bool) (p n limit i : Nat)
    (valid : p+n ≤ limit) (read : i ∈ footprint big p n) :
    p ≤ i ∧ i < limit := by
  have := (exact_range big p n i).mp read
  omega

def twoCopies (big : Bool) (w : Nat) : Compare := fun x p y q n =>
  pack big x p w == pack big y q w &&
  pack big x (p+(n-w)) w == pack big y (q+(n-w)) w

theorem pair_exact (big : Bool) (x : Bytes) (p : Nat) (y : Bytes) (q n w : Nat)
    (fitsWidth : w ≤ n) (cover : n ≤ 2*w) :
    twoCopies big w x p y q n = true ↔ equalBytes x p y q n := by
  simp only [twoCopies,Bool.and_eq_true,beq_iff_eq,pack_exact]
  constructor
  · rintro ⟨front,back⟩ i hi
    by_cases h : i < w
    · exact front i h
    · have e := back (i-(n-w)) (by omega)
      rw [show p+(n-w)+(i-(n-w)) = p+i by omega,
          show q+(n-w)+(i-(n-w)) = q+i by omega] at e
      exact e
  · intro h
    refine ⟨fun i hi => h i (by omega),?_⟩
    intro i hi
    rw [Nat.add_assoc,Nat.add_assoc]
    exact h (n-w+i) (by omega)

def fast (big : Bool) : Compare := fun x p y q n =>
  match plan n with
  | .empty => true
  | .single => x p == y q
  | .pair w => twoCopies big w x p y q n
  | .full => ordinary x p y q n

theorem spelling_equal (big : Bool) : fast big = ordinary := by
  funext x p y q n
  apply Bool.eq_iff_iff.mpr
  rw [ordinary_exact]
  simp only [fast]
  cases h : plan n with
  | empty =>
    have e := (terminal n).1.mp h
    simp [equalBytes,e]
  | single =>
    have e := (terminal n).2.mp h
    simp [equalBytes,e]
  | pair w =>
    obtain ⟨_,bound,cover⟩ := pair_bounds _ _ h
    exact pair_exact big x p y q n w bound cover
  | full => exact ordinary_exact _ _ _ _ _

theorem longer (big : Bool) (x : Bytes) (p : Nat) (y : Bytes) (q n : Nat) (h : n > 8) :
    plan n = .full ∧ fast big x p y q n = ordinary x p y q n := by
  have f : plan n = .full := by
    unfold plan
    split
    · omega
    split
    · omega
    split
    · omega
    split
    · omega
    · rfl
  exact ⟨f,by simp [fast,f]⟩

-- This models the current arena only. Fuel bounds traversal of terminating
-- linked structures. The sentinel is the existing fallback to checked Fire.
abbrev Arena := Nat → Nat
abbrev limit : Nat := 8388608
abbrev slab : Nat := 1179648

def scopeName (cmp : Compare) (src : Bytes) (r : Arena) (t name : Nat) : Bool :=
  t == name || (r (t+1) != 0 && r (t+1) == r (name+1) &&
    cmp src (r t) src (r name) (r (t+1)))

theorem synthetic (cmp : Compare) (src : Bytes) (r : Arena) (t name : Nat)
    (zero : r (t+1) = 0) : scopeName cmp src r t name = true ↔ t = name := by
  simp [scopeName,zero]

def scopeWalk (cmp : Compare) (src : Bytes) (r : Arena) (t stop : Nat) (pairs : Bool) :
    Nat → Nat → Nat
  | 0,pos => if pos == 0 || pos == stop then 0 else limit
  | fuel+1,pos =>
    if pos == 0 || pos == stop then 0 else
    if pos ≥ limit then limit else
    let binding := !pairs && r pos == 7
    let next := if pairs then 1 else if binding then 11 else 5
    if pos + next ≥ limit then limit else
    let name := r (pos + (if binding then 1 else 0))
    if t == name then pos else
    if name+1 ≥ limit then limit else
    if scopeName cmp src r t name then pos else
    scopeWalk cmp src r t stop pairs fuel (r (pos+next))

def typeScope (cmp : Compare) (src : Bytes) (r : Arena)
    (t pos stop : Nat) (pairs : Bool) (fuel : Nat) : Nat :=
  if t+1 ≥ limit then limit else scopeWalk cmp src r t stop pairs fuel pos

theorem scope_exact (big : Bool) : typeScope (fast big) = typeScope ordinary := by
  rw [spelling_equal]

theorem token_guard (cmp : Compare) (src : Bytes) (r : Arena)
    (t pos stop fuel : Nat) (pairs : Bool) (bad : t+1 ≥ limit) :
    typeScope cmp src r t pos stop pairs fuel = limit := by simp [typeScope,bad]

theorem stop_exclusive (cmp : Compare) (src : Bytes) (r : Arena)
    (t pos fuel : Nat) (pairs : Bool) (ok : t+1 < limit) :
    typeScope cmp src r t pos pos pairs fuel = 0 := by
  cases fuel <;> simp [typeScope,scopeWalk,Nat.not_le.mpr ok]

-- The std. literal check remains independent of the candidate name comparison.
def stdDot (s : Bytes) (p : Nat) : Bool :=
  s p == 115 && s (p+1) == 116 && s (p+2) == 100 && s (p+3) == 46

def declWalk (cmp : Compare) (s : Bytes) (r : Arena) (off n : Nat) (qualified : Bool) :
    Nat → Nat → Nat
  | 0,d => if d = 0 then 0 else limit
  | fuel+1,d =>
    if d = 0 then 0 else
    if d+12 ≥ limit || r (d+1)+1 ≥ limit then limit else
    let token := r (d+1)
    let pos := r token
    let skip := if qualified then 4 else 0
    if r (token+1) != n+skip then declWalk cmp s r off n qualified fuel (r (d+12)) else
    if pos > slab || pos+n+skip > slab then limit else
    if (!qualified || stdDot s pos) && cmp s (pos+skip) s off n then d
    else declWalk cmp s r off n qualified fuel (r (d+12))

def typeDeclChain (cmp : Compare) (s : Bytes) (r : Arena) (off n : Nat)
    (qualified : Bool) (bucket fuel : Nat) : Nat :=
  let slot := r 100 + bucket
  if slot ≥ limit then limit else declWalk cmp s r off n qualified fuel (r slot)

theorem chain_exact (big : Bool) : typeDeclChain (fast big) = typeDeclChain ordinary := by
  rw [spelling_equal]

theorem slot_guard (cmp : Compare) (s : Bytes) (r : Arena)
    (off n bucket fuel : Nat) (qualified : Bool) (bad : r 100 + bucket ≥ limit) :
    typeDeclChain cmp s r off n qualified bucket fuel = limit := by
  simp [typeDeclChain,bad]

-- Supply the same hash buckets as the original callers. Keep the current
-- visibility split, including the application vs std. declaration offsets.
def typeDecl (cmp : Compare) (s : Bytes) (r : Arena) (t bucket stdBucket fuel : Nat) : Nat :=
  if t+1 ≥ limit then limit else
  let off := r t
  let n := r (t+1)
  if off > slab || off+n > slab then limit else
  let d := typeDeclChain cmp s r off n false bucket fuel
  if d == limit || r 4 == 1 || r 4 == 3 then d else
  if d != 0 && (r 330 == 0 || off < r 330 || r (r (d+1)) > r 330) then d else
  typeDeclChain cmp s r off n true stdBucket fuel

theorem visibility_exact (big : Bool) : typeDecl (fast big) = typeDecl ordinary := by
  rw [spelling_equal]

structure Saved where
  off : Nat
  size : Nat
  found : Bool
  deriving DecidableEq

-- Low-arena queries are captured only for nonempty valid source or
-- synthetic-slab ranges. Assume the snapshot and high-arena slots are valid.
def recordable (r : Arena) (t : Nat) : Bool :=
  1024 ≤ t && t+1 < r 1 && r (t+1) != 0 && r t ≤ slab &&
  r t + r (t+1) ≤ slab && (r t + r (t+1) ≤ r 3 || r t ≥ r 71)

theorem no_empty_record (r : Arena) (t : Nat) (zero : r (t+1) = 0) :
    recordable r t = false := by simp [recordable,zero]

-- none terminates validation at this query. An actual failed search is
-- some false, which may still agree with a previously absent spelling.
def search (cmp : Compare) (src old : Bytes) (r : Arena) (name : Saved) :
    Nat → Nat → Option Bool
  | 0,i => if i == 0 || i ≥ limit then some false else none
  | fuel+1,i =>
    if i == 0 || i ≥ limit then some false else
    if r (i+3) != name.size then search cmp src old r name fuel (i+5) else
    let pos := r (i+2)
    if pos > r 3 || pos+name.size > r 3 then none else
    if cmp src pos old name.off name.size then some true
    else search cmp src old r name fuel (i+5)

def parseMatchingQueries (cmp : Compare) (src old : Bytes) (r : Arena) (fuel : Nat) :
    List Saved → Nat
  | [] => 0
  | name :: tail =>
    if search cmp src old r name fuel (r 343) == some name.found then
      1 + parseMatchingQueries cmp src old r fuel tail
    else 0

theorem queries_exact (big : Bool) :
    parseMatchingQueries (fast big) = parseMatchingQueries ordinary := by
  rw [spelling_equal]

theorem first_disagreement (cmp : Compare) (src old : Bytes) (r : Arena) (fuel : Nat)
    (q : Saved) (tail : List Saved) (bad : search cmp src old r q fuel (r 343) ≠ some q.found) :
    parseMatchingQueries cmp src old r fuel (q :: tail) = 0 := by
  simp [parseMatchingQueries,bad]
def flat : Bytes := fun _ => 0
def spike (i : Nat) : Bytes := fun j => if i = j then 1 else 0
def letters : Bytes
  | 1 => 115 | 2 => 116 | 3 => 100 | 4 => 46
  | 5 | 7 | 9 => 97 | 6 | 8 | 10 => 98 | _ => 0

def scopeArena (n : Nat) : Arena
  | 20 => 5 | 21 => n | 30 => 7 | 31 => n
  | 40 => 30 | 41 => 42 | 42 => 20 | 60 => 7 | 61 => 30 | _ => 0

def declArena (split : Nat) : Arena
  | 100 => 200 | 200 => 300 | 201 => 320 | 301 => 30 | 312 => 340
  | 341 => 20 | 321 => 50 | 50 => 1 | 51 => 6 | 330 => split
  | 20 => 9 | 21 => 2 | 30 => 7 | 31 => 2 | _ => 0

def queryArena (pos : Nat) : Arena
  | 343 => 8388603 | 8388605 => pos | 8388606 => 2 | 3 => 11 | _ => 0

theorem boundary_plans :
    (List.range 10).map plan =
      [.empty,.single,.pair 2,.pair 2,.pair 4,.pair 4,.pair 4,.pair 4,.pair 4,.full] := by
  decide

theorem overlapping :
    fast false letters 5 letters 7 4 = true ∧ fast true letters 5 letters 7 4 = true ∧
    footprint false 5 5 = [5,6,7,8,6,7,8,9] ∧ footprint true 5 2 = [6,5,6,5] := by
  decide

theorem first_match :
    typeScope (fast false) letters (scopeArena 2) 20 40 0 true 2 = 40 ∧
    typeScope (fast true) letters (scopeArena 2) 20 60 0 false 1 = 60 ∧
    typeDecl (fast false) letters (declArena 0) 20 0 1 2 = 300 ∧
    typeDecl (fast true) letters (declArena 8) 20 0 1 2 = 320 := by
  decide

theorem matching_prefix :
    parseMatchingQueries (fast true) letters letters (queryArena 7) 1
      [⟨5,2,true⟩,⟨1,2,false⟩,⟨1,3,false⟩] = 3 := by
  decide

theorem gap_counterexample :
    twoCopies false 4 flat 0 (spike 4) 0 9 = true ∧
    fast false flat 0 (spike 4) 0 9 = false := by decide

theorem front_only_counterexample :
    pack true flat 0 2 = pack true (spike 2) 0 2 ∧
    fast true flat 0 (spike 2) 0 3 = false := by decide

theorem back_only_counterexample :
    pack false flat 4 4 = pack false (spike 0) 4 4 ∧
    fast false flat 0 (spike 0) 0 8 = false := by decide

theorem wide_counterexample :
    6 ∈ touches false 5 2 ∧ 6 ∉ footprint false 5 1 ∧ footprint false 5 0 = [] := by
  decide

theorem ordering_counterexample :
    (spike 0) 0 > (spike 1) 0 ∧ pack false (spike 0) 0 2 < pack false (spike 1) 0 2 := by
  decide

theorem synthetic_counterexample :
    fast false letters 5 letters 7 0 = true ∧
    typeScope (fast false) letters (scopeArena 0) 20 40 0 true 2 = 42 := by
  decide

theorem prefix_counterexample :
    let bad : Bytes := fun i => if i = 4 then 47 else letters i
    fast true bad 5 bad 9 2 = true ∧ typeDecl (fast true) bad (declArena 8) 20 0 1 2 = 0 := by
  decide

theorem malformed_counterexample :
    parseMatchingQueries (fast false) letters letters (queryArena 10) 1 [⟨1,2,false⟩] = 0 ∧
    parseMatchingQueries (fast false) letters letters (queryArena 10) 1 [⟨1,3,false⟩] = 1 := by
  decide

theorem changed_counterexample :
    parseMatchingQueries (fast false) letters letters (queryArena 7) 1
      [⟨1,2,false⟩,⟨5,2,false⟩,⟨5,2,true⟩] = 1 := by
  decide

run_cmd do
  let thms := [
    ``ordinary_exact, ``byte_injective, ``fits, ``copy_range,
    ``pack_exact, ``terminal, ``widths, ``pair_bounds,
    ``exact_range, ``no_overread, ``pair_exact, ``spelling_equal,
    ``longer, ``synthetic, ``scope_exact, ``token_guard,
    ``stop_exclusive, ``chain_exact, ``slot_guard, ``visibility_exact,
    ``no_empty_record, ``queries_exact, ``first_disagreement, ``boundary_plans,
    ``overlapping, ``first_match, ``matching_prefix, ``gap_counterexample,
    ``front_only_counterexample, ``back_only_counterexample, ``wide_counterexample, ``ordering_counterexample,
    ``synthetic_counterexample, ``prefix_counterexample, ``malformed_counterexample, ``changed_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveEpochSpelling: audited {thms.length} theorems"
end Fire.LiveEpochSpelling
