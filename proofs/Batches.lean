import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.Batches

/-! How the workers of `examples/tools/pure/fgrep.fire` share the blocks that hold directory entries and output.

Each worker has a chain of free blocks (`W_CHAIN`, linked by `B_NEXT`, `W_SPARE` of them). The pool is a chain
of batches of `B` blocks, linked by `B_RIGHT` of the first block of each, whose `B_LEFT` is the last one.

    giveBack:    last = the B-th block of the own chain; cut the chain behind it; left[first] = last
                 with the lock: right[first] = pool; pool = first
    takeNodes:   with the lock: first = pool; pool = right[first]     (or k blocks that were never used)
                 next[left[first]] = own chain; own chain = first
    chainMore:   the first block of the own chain gets entries or output, for any thread to read
    keepBlocks:  a block whose content is not needed any more becomes the first of the own chain

What a thread does to blocks that only it has, and what it does with the lock held, is one step here. Whoever
has a block that is in use writes to its links whatever it likes: they have another meaning there.

`exact` and `readFirst` are true for the tool. A batch whose last block is noted one too far, or a block that is
kept before its content was read, each have a run in which a block is lost or its content is another's. -/

structure State where
  next : Nat → Nat
  left : Nat → Nat
  right : Nat → Nat
  data : Nat → Nat
  pool : Nat               -- first block of the first batch, or 0
  batches : Nat            -- `SH_SPARE` is `B * batches` and the blocks from `top` on
  top : Nat                -- blocks from here on were never used
  chain : Nat → Nat
  spare : Nat → Nat
  held : List (Nat × Nat)  -- blocks in use, with what was put into them

def set {α : Type} (f : Nat → α) (i : Nat) (v : α) : Nat → α := fun j => if j = i then v else f j

theorem set_eq {α : Type} (f : Nat → α) (i : Nat) (v : α) : set f i v i = v := by simp [set]
theorem set_ne {α : Type} (f : Nat → α) {i j : Nat} (v : α) (ne : j ≠ i) : set f i v j = f j := by simp [set, ne]

/-- The k-th block after `h`. -/
def nth (f : Nat → Nat) (h : Nat) : Nat → Nat
  | 0 => h
  | k + 1 => nth f (f h) k

/-- The first k blocks from `h` on. -/
def walk (f : Nat → Nat) (h : Nat) : Nat → List Nat
  | 0 => []
  | k + 1 => h :: walk f (f h) k

/-- The blocks from `top` on, k + 1 of them, chained and followed by `t`. -/
def chainNew (f : Nat → Nat) (top k t : Nat) : Nat → Nat :=
  fun b => if b = top + k then t else if top ≤ b ∧ b < top + k then b + 1 else f b

variable (B : Nat) (exact readFirst : Bool)

inductive Step (s : State) : State → Prop
  | give (i) : B ≤ s.spare i →
      Step s { s with
        chain := set s.chain i (s.next (nth s.next (s.chain i) (B - 1)))
        spare := set s.spare i (s.spare i - B)
        left := set s.left (s.chain i) (nth s.next (s.chain i) (if exact then B - 1 else B))
        right := set s.right (s.chain i) s.pool
        pool := s.chain i, batches := s.batches + 1 }
  | takeBatch (i) : s.pool ≠ 0 →
      Step s { s with
        pool := s.right s.pool, batches := s.batches - 1
        next := set s.next (s.left s.pool) (s.chain i)
        chain := set s.chain i s.pool
        spare := set s.spare i (s.spare i + B) }
  | takeNew (i k) :
      Step s { s with
        top := s.top + (k + 1)
        next := chainNew s.next s.top k (s.chain i)
        chain := set s.chain i s.top
        spare := set s.spare i (s.spare i + (k + 1)) }
  | use (i v) : s.spare i ≠ 0 →
      Step s { s with
        chain := set s.chain i (s.next (s.chain i)), spare := set s.spare i (s.spare i - 1)
        data := set s.data (s.chain i) v, held := (s.chain i, v) :: s.held }
  | link (b v x y z) : (b, v) ∈ s.held →
      Step s { s with next := set s.next b x, left := set s.left b y, right := set s.right b z }
  | keep (i b v) : (b, v) ∈ s.held →
      Step s { s with
        next := set s.next b (s.chain i), chain := set s.chain i b, spare := set s.spare i (s.spare i + 1)
        held := s.held.filter fun h => h.1 ≠ b }
  | keepFirst (i b v) : readFirst = false → (b, v) ∈ s.held →
      Step s { s with
        next := set s.next b (s.chain i), chain := set s.chain i b, spare := set s.spare i (s.spare i + 1) }

/-- Block 0 stands for none. No thread has any at first. -/
def start : State := ⟨fun _ => 0, fun _ => 0, fun _ => 0, fun _ => 0, 0, 0, 1, fun _ => 0, fun _ => 0, []⟩

inductive Reach : State → Prop
  | start : Reach start
  | step {s s'} : Reach s → Step B exact readFirst s s' → Reach s'

/-- The free blocks of worker i. -/
def own (s : State) (i : Nat) : List Nat := walk s.next (s.chain i) (s.spare i)

/-- The first blocks of the batches in the pool, and all blocks of batches that begin so. -/
def firsts (s : State) : List Nat := walk s.right s.pool s.batches
def spread (f : Nat → Nat) (l : List Nat) : List Nat := l.flatMap fun h => walk f h B
def pooled (s : State) : List Nat := spread B s.next (firsts s)
def inUse (s : State) : List Nat := s.held.map Prod.fst

/-- The one place where a block is. -/
inductive Home
  | new | own (i : Nat) | pool | held

structure Fine (s : State) (home : Nat → Home) : Prop where
  ownOnce : ∀ i, (own s i).Nodup
  ownHome : ∀ i b, b ∈ own s i ↔ home b = .own i
  poolOnce : (pooled B s).Nodup
  poolHome : ∀ b, b ∈ pooled B s ↔ home b = .pool
  poolLast : ∀ h, h ∈ firsts s → s.left h = nth s.next h (B - 1)
  poolEnd : nth s.right s.pool s.batches = 0
  heldOnce : (inUse s).Nodup
  heldHome : ∀ b, b ∈ inUse s ↔ home b = .held
  content : ∀ b v, (b, v) ∈ s.held → s.data b = v
  newHome : ∀ b, home b = .new ↔ b = 0 ∨ s.top ≤ b
  some : 0 < s.top

/-! ### Chains -/

theorem walk_same {f g : Nat → Nat} {h k : Nat} (e : ∀ b, b ∈ walk f h k → f b = g b) : walk g h k = walk f h k := by
  induction k generalizing h with
  | zero => rfl
  | succ k ih =>
    have eh : f h = g h := e h (by simp [walk])
    simp only [walk, ← eh]
    rw [ih fun b m => e b (by simp [walk, m])]

theorem nth_same {f g : Nat → Nat} {h k : Nat} (e : ∀ b, b ∈ walk f h k → f b = g b) : nth g h k = nth f h k := by
  induction k generalizing h with
  | zero => rfl
  | succ k ih =>
    have eh : f h = g h := e h (by simp [walk])
    simp only [nth, ← eh]
    exact ih fun b m => e b (by simp [walk, m])

theorem nth_mem (f : Nat → Nat) (h : Nat) {k m : Nat} (lt : k < m) : nth f h k ∈ walk f h m := by
  induction k generalizing h m with
  | zero => cases m with
    | zero => omega
    | succ m => simp [nth, walk]
  | succ k ih => cases m with
    | zero => omega
    | succ m => simp only [walk, nth, List.mem_cons]; exact .inr (ih _ (by omega))

theorem walk_split (f : Nat → Nat) (h j k : Nat) : walk f h (j + k) = walk f h j ++ walk f (nth f h j) k := by
  induction j generalizing h with
  | zero => simp [walk, nth]
  | succ j ih => rw [show j + 1 + k = (j + k) + 1 by omega]; simp [walk, nth, ih]

theorem nth_succ (f : Nat → Nat) (h k : Nat) : nth f h (k + 1) = f (nth f h k) := by
  induction k generalizing h with
  | zero => rfl
  | succ k ih => rw [nth, ih, ← nth]

/-- Linking the last of k + 1 blocks to another chain puts the two together. -/
theorem walk_join {f : Nat → Nat} {h k t m : Nat} (once : (walk f h (k + 1)).Nodup) (apart : nth f h k ∉ walk f t m) :
    walk (set f (nth f h k) t) h (k + 1 + m) = walk f h (k + 1) ++ walk f t m := by
  have tail : walk (set f (nth f h k) t) t m = walk f t m :=
    walk_same fun b mem => by rw [set]; split
                              · next e => exact (apart (e ▸ mem)).elim
                              · rfl
  have front : ∀ j h', (walk f h' (j + 1)).Nodup →
      walk (set f (nth f h' j) t) h' (j + 1) = walk f h' (j + 1) ∧ nth (set f (nth f h' j) t) h' (j + 1) = t := by
    intro j
    induction j with
    | zero => intro h' _; simp [walk, nth, set]
    | succ j ih =>
      intro h' once
      have ne : h' ≠ nth f (f h') j := by
        intro e; rw [walk, List.nodup_cons] at once
        exact once.1 (by have := nth_mem f (f h') (show j < j + 1 by omega); rw [← e] at this; exact this)
      rw [walk, List.nodup_cons] at once
      have r := ih (f h') once.2
      have eh : set f (nth f (f h') j) t h' = f h' := by simp [set, ne]
      constructor
      · show h' :: walk (set f (nth f (f h') j) t) (set f (nth f (f h') j) t h') (j + 1) = _; rw [eh, r.1]; rfl
      · show nth (set f (nth f (f h') j) t) (set f (nth f (f h') j) t h') (j + 1) = t; rw [eh]; exact r.2
  have r := front k h once
  rw [walk_split, r.1, r.2, tail]

theorem chain_last (f : Nat → Nat) (top k t : Nat) : chainNew f top k t (top + k) = t := by simp [chainNew]

theorem chain_inner (f : Nat → Nat) {top k t b : Nat} (lo : top ≤ b) (hi : b < top + k) : chainNew f top k t b = b + 1 := by
  simp [chainNew, lo, hi, Nat.ne_of_lt hi]

theorem chain_old (f : Nat → Nat) {top k t b : Nat} (lt : b < top) : chainNew f top k t b = f b := by
  have a : b ≠ top + k := by omega
  have c : ¬top ≤ b := by omega
  simp [chainNew, a, c]

theorem walk_new (f : Nat → Nat) (top k t j : Nat) : ∀ d, d + j = k + 1 → walk (chainNew f top k t) (top + d) j = List.range' (top + d) j := by
  induction j with
  | zero => intro d _; rfl
  | succ j ih =>
    intro d le
    rw [walk, List.range'_succ]
    congr 1
    cases j with
    | zero => rfl
    | succ j =>
      have e : chainNew f top k t (top + d) = top + (d + 1) := by
        rw [chain_inner f (by omega) (by omega)]; omega
      rw [e]; exact ih (d + 1) (by omega)

theorem nth_new (f : Nat → Nat) (top k t : Nat) : nth (chainNew f top k t) top (k + 1) = t := by
  have : ∀ j, j ≤ k → nth (chainNew f top k t) top j = top + j := by
    intro j
    induction j with
    | zero => intro _; rfl
    | succ j ih => intro le; rw [nth_succ, ih (by omega), chain_inner f (by omega) (by omega)]; omega
  rw [nth_succ, this k (by omega), chain_last]

theorem spread_same {f g : Nat → Nat} {l : List Nat} (e : ∀ b, b ∈ spread B f l → f b = g b) : spread B g l = spread B f l := by
  induction l with
  | nil => rfl
  | cons a l ih =>
    have split : ∀ f', spread B f' (a :: l) = walk f' a B ++ spread B f' l := fun _ => List.flatMap_cons ..
    rw [split] at e; rw [split, split, walk_same fun b m => e b (by simp [m]), ih fun b m => e b (by simp [m])]

/-! ### One step -/

variable {B} {s s' : State} {home : Nat → Home}

theorem Fine.other (h : Fine B s home) {b : Nat} : b ∈ inUse s → (∀ i, b ∉ own s i) ∧ b ∉ pooled B s := by
  intro m; have a := (h.heldHome b).1 m
  constructor
  · intro i c; rw [(h.ownHome i b).1 c] at a; cases a
  · intro c; rw [(h.poolHome b).1 c] at a; cases a

theorem first_pooled (some : 0 < B) {f : Nat → Nat} {l : List Nat} {h : Nat} (m : h ∈ l) : h ∈ spread B f l :=
  List.mem_flatMap.2 ⟨h, m, by cases B with | zero => omega | succ => simp [walk]⟩

theorem last_pooled (some : 0 < B) {f : Nat → Nat} {l : List Nat} {h b : Nat} (m : h ∈ l) (mb : b ∈ walk f h (B - 1)) : b ∈ spread B f l := by
  refine List.mem_flatMap.2 ⟨h, m, ?_⟩
  rw [show B = B - 1 + 1 by omega, walk_split]; exact List.mem_append_left _ mb

/-- The pool stays as it is when the links of its blocks do. -/
theorem pool_same {next left right : Nat → Nat} (some : 0 < B) (h : Fine B s home)
    (en : ∀ b, b ∈ pooled B s → s.next b = next b) (el : ∀ b, b ∈ pooled B s → s.left b = left b)
    (er : ∀ b, b ∈ pooled B s → s.right b = right b) :
    walk right s.pool s.batches = firsts s ∧ nth right s.pool s.batches = 0 ∧
    spread B next (firsts s) = pooled B s ∧ ∀ f, f ∈ firsts s → left f = nth next f (B - 1) := by
  have q : ∀ b, b ∈ walk s.right s.pool s.batches → s.right b = right b := fun b m => er b (first_pooled some m)
  refine ⟨walk_same q, by rw [nth_same q]; exact h.poolEnd, spread_same B en, fun f m => ?_⟩
  rw [nth_same fun b mb => en b (last_pooled some m mb), ← h.poolLast f m, el f (first_pooled some m)]

/-- What has another place than before after a step, by its new place. -/
theorem moved {l : List Nat} {to : Home} (b : Nat) (P Q : Prop) (h' : Home) (inl : b ∈ l → (P ↔ to = h')) (out : b ∉ l → (P ↔ Q))
    (q : Q ↔ home b = h') : P ↔ (if b ∈ l then to else home b) = h' := by
  by_cases m : b ∈ l
  · simp only [m, ite_true]; exact inl m
  · simp only [m, ite_false]; exact (out m).trans q

theorem fine_step (some : 0 < B) (h : Fine B s home) (st : Step B true true s s') : ∃ home', Fine B s' home' := by
  cases st with
  | give i enough =>
    obtain ⟨r, hr⟩ : ∃ r, s.spare i = B + r := ⟨s.spare i - B, by omega⟩
    have cut : own s i = walk s.next (s.chain i) B ++ walk s.next (nth s.next (s.chain i) B) r := by rw [own, hr, walk_split]
    have lastEq : s.next (nth s.next (s.chain i) (B - 1)) = nth s.next (s.chain i) B := by
      rw [← nth_succ s.next]; congr 1; omega
    have once := h.ownOnce i; rw [cut, List.nodup_append] at once
    generalize hb : walk s.next (s.chain i) B = batch at *
    have inOwn : ∀ b, b ∈ batch → home b = .own i := fun b m => (h.ownHome i b).1 (by rw [cut]; exact List.mem_append_left _ m)
    have firstIn : s.chain i ∈ batch := by rw [← hb]; exact nth_mem s.next (s.chain i) some
    have notPool : ∀ b, b ∈ batch → b ∉ pooled B s := fun b mb mp => by have a := (h.poolHome b).1 mp; rw [inOwn b mb] at a; cases a
    have apart : ∀ b, b ∈ pooled B s → b ≠ s.chain i := fun b mb e => notPool _ firstIn (e ▸ mb)
    have p := pool_same (next := s.next) (left := set s.left (s.chain i) (nth s.next (s.chain i) (B - 1)))
      (right := set s.right (s.chain i) s.pool) some h (fun _ _ => rfl)
      (fun b mb => (set_ne _ _ (apart b mb)).symm) (fun b mb => (set_ne _ _ (apart b mb)).symm)
    have first' : walk (set s.right (s.chain i) s.pool) (s.chain i) (s.batches + 1) = s.chain i :: firsts s := by
      rw [walk, ← p.1]; simp [set]
    have pool' : spread B s.next (s.chain i :: firsts s) = batch ++ pooled B s := by rw [← hb, spread, List.flatMap_cons]; rfl
    have owns : ∀ j, walk s.next (set s.chain i (s.next (nth s.next (s.chain i) (B - 1))) j) (set s.spare i (s.spare i - B) j) =
        if j = i then walk s.next (nth s.next (s.chain i) B) r else own s j := by
      intro j; by_cases e : j = i
      · subst e; simp only [set, ite_true, lastEq]; congr 1; omega
      · simp [set, e, own]
    refine ⟨fun b => if b ∈ batch then .pool else home b, ?_⟩
    constructor
    · intro j; simp only [own]; rw [owns]; split
      · exact once.2.1
      · exact h.ownOnce j
    · intro j b; simp only [own]; rw [owns]
      refine moved b _ _ _ (fun mb => ?_) (fun mb => ?_) (h.ownHome j b)
      · simp only [reduceCtorEq, iff_false]; split
        · intro m; exact once.2.2 b mb b m rfl
        · next ne => intro m; have a := (h.ownHome j b).1 m; rw [inOwn b mb] at a; cases a; exact ne rfl
      · split
        · next e => subst e; rw [cut, List.mem_append]; simp [mb]
        · exact Iff.rfl
    · show (spread B s.next (walk (set s.right (s.chain i) s.pool) (s.chain i) (s.batches + 1))).Nodup
      rw [first', pool']
      exact List.nodup_append.2 ⟨once.1, h.poolOnce, fun a ma b mb e => notPool a ma (e ▸ mb)⟩
    · intro b; show b ∈ spread B s.next (walk (set s.right (s.chain i) s.pool) (s.chain i) (s.batches + 1)) ↔ _
      rw [first', pool', List.mem_append]
      exact moved b _ _ _ (fun mb => by simp [mb]) (fun mb => by simp [mb]) (h.poolHome b)
    · intro f m; simp only [firsts, first', List.mem_cons] at m
      rcases m with rfl | m
      · simp [set]
      · exact p.2.2.2 f m
    · show nth (set s.right (s.chain i) s.pool) (s.chain i) (s.batches + 1) = 0
      rw [nth]; simp only [set, ite_true]; exact p.2.1
    · exact h.heldOnce
    · intro b
      refine moved b _ _ _ (fun mb => ?_) (fun _ => Iff.rfl) (h.heldHome b)
      simp only [reduceCtorEq, iff_false]; intro m; have a := (h.heldHome b).1 m; rw [inOwn b mb] at a; cases a
    · exact h.content
    · intro b
      rw [iff_comm]; refine moved b _ _ _ (fun mb => ?_) (fun _ => Iff.rfl) (h.newHome b).symm
      simp only [reduceCtorEq, iff_false]; intro m; have a := (h.newHome b).2 m; rw [inOwn b mb] at a; cases a
    · exact h.some
  | takeBatch i ne =>
    obtain ⟨m, hm⟩ : ∃ m, s.batches = m + 1 := by
      cases e : s.batches with
      | zero => have := h.poolEnd; rw [e] at this; exact (ne this).elim
      | succ m => exact ⟨m, rfl⟩
    have firsts' : firsts s = s.pool :: walk s.right (s.right s.pool) m := by rw [firsts, hm, walk]
    generalize hrest : walk s.right (s.right s.pool) m = rest at *
    have pool' : pooled B s = walk s.next s.pool B ++ spread B s.next rest := by rw [pooled, firsts', spread, List.flatMap_cons]; rfl
    have once := h.poolOnce; rw [pool', List.nodup_append] at once
    have last : s.left s.pool = nth s.next s.pool (B - 1) := h.poolLast s.pool (by rw [firsts']; simp)
    have joined := walk_join (f := s.next) (h := s.pool) (k := B - 1) (t := s.chain i) (m := s.spare i)
    rw [show B - 1 + 1 = B by omega, ← last] at joined
    generalize hb : walk s.next s.pool B = batch at *
    have inPool : ∀ b, b ∈ batch → home b = .pool := fun b mb => (h.poolHome b).1 (by rw [pool']; exact List.mem_append_left _ mb)
    have lastIn : s.left s.pool ∈ batch := by rw [last, ← hb]; exact nth_mem _ _ (by omega)
    have notOwn : ∀ j b, b ∈ batch → b ∉ own s j := fun j b mb mo => by have a := (h.ownHome j b).1 mo; rw [inPool b mb] at a; cases a
    have notRest : ∀ b, b ∈ batch → b ∉ spread B s.next rest := fun b mb mo => once.2.2 b mb b mo rfl
    have joined := joined once.1 (notOwn i _ lastIn)
    have owns : ∀ j, walk (set s.next (s.left s.pool) (s.chain i)) (set s.chain i s.pool j) (set s.spare i (s.spare i + B) j) =
        if j = i then batch ++ own s i else own s j := by
      intro j; by_cases e : j = i
      · subst e; simp only [set, ite_true]; rw [Nat.add_comm]; exact joined
      · simp only [e, ite_false]; simp only [set, e, ite_false]
        exact walk_same fun b mb => (set_ne _ _ fun e' : b = s.left s.pool => notOwn j b (e' ▸ lastIn) mb).symm
    have same : ∀ b, b ∈ spread B s.next rest → s.next b = set s.next (s.left s.pool) (s.chain i) b := fun b mb =>
      (set_ne _ _ fun e' : b = s.left s.pool => notRest b (e' ▸ lastIn) mb).symm
    have less : s.batches - 1 = m := by omega
    refine ⟨fun b => if b ∈ batch then .own i else home b, ?_⟩
    constructor
    · intro j; simp only [own]; rw [owns]; split
      · exact List.nodup_append.2 ⟨once.1, h.ownOnce i, fun a ma b mb e => notOwn i a ma (e ▸ mb)⟩
      · exact h.ownOnce j
    · intro j b; simp only [own]; rw [owns]
      refine moved b _ _ _ (fun mb => ?_) (fun mb => ?_) (h.ownHome j b)
      · simp only [Home.own.injEq]; split
        · next e => simp [mb, e]
        · next ne => exact ⟨fun mo => (notOwn j b mb mo).elim, fun e => (ne e.symm).elim⟩
      · split
        · next e => subst e; simp [mb]
        · exact Iff.rfl
    · simp only [pooled, firsts, less, hrest]; rw [spread_same B same]; exact once.2.1
    · intro b; simp only [pooled, firsts, less, hrest]; rw [spread_same B same]
      refine moved b _ _ _ (fun mb => ?_) (fun mb => ?_) (h.poolHome b)
      · simp only [reduceCtorEq, iff_false]; exact notRest b mb
      · rw [pool', List.mem_append]; simp [mb]
    · intro f mf; simp only [firsts, less, hrest] at mf
      show s.left f = nth (set s.next (s.left s.pool) (s.chain i)) f (B - 1)
      rw [nth_same fun b mb => same b (last_pooled some mf mb)]
      exact h.poolLast f (by rw [firsts']; simp [mf])
    · show nth s.right (s.right s.pool) (s.batches - 1) = 0
      have := h.poolEnd; rw [hm, nth] at this; rw [less]; exact this
    · exact h.heldOnce
    · intro b
      refine moved b _ _ _ (fun mb => ?_) (fun _ => Iff.rfl) (h.heldHome b)
      simp only [reduceCtorEq, iff_false]; intro mo; have a := (h.heldHome b).1 mo; rw [inPool b mb] at a; cases a
    · exact h.content
    · intro b
      rw [iff_comm]; refine moved b _ _ _ (fun mb => ?_) (fun _ => Iff.rfl) (h.newHome b).symm
      simp only [reduceCtorEq, iff_false]; intro mo; have a := (h.newHome b).2 mo; rw [inPool b mb] at a; cases a
    · exact h.some
  | takeNew i k =>
    have low : ∀ b, home b ≠ .new → b < s.top := fun b hb => by
      rcases Nat.lt_or_ge b s.top with a | a
      · exact a
      · exact (hb ((h.newHome b).2 (.inr a))).elim
    have old : ∀ b, home b ≠ .new → s.next b = chainNew s.next s.top k (s.chain i) b := fun b hb => by
      rw [chain_old s.next (low b hb)]
    have p := pool_same (next := chainNew s.next s.top k (s.chain i)) (left := s.left) (right := s.right) some h
      (fun b mb => old b (by simp [(h.poolHome b).1 mb])) (fun _ _ => rfl) (fun _ _ => rfl)
    have keep : ∀ j, walk (chainNew s.next s.top k (s.chain i)) (s.chain j) (s.spare j) = own s j := fun j =>
      walk_same fun b mb => old b (by simp [(h.ownHome j b).1 mb])
    have owns : ∀ j, walk (chainNew s.next s.top k (s.chain i)) (set s.chain i s.top j) (set s.spare i (s.spare i + (k + 1)) j) =
        if j = i then List.range' s.top (k + 1) ++ own s i else own s j := by
      intro j; by_cases e : j = i
      · subst e; simp only [set, ite_true]
        rw [Nat.add_comm (s.spare j), walk_split, nth_new, keep]
        congr 1; exact walk_new s.next s.top k (s.chain j) (k + 1) 0 (by omega)
      · simp only [e, ite_false]; simp only [set, e, ite_false]; exact keep j
    have mem : ∀ b, b ∈ List.range' s.top (k + 1) ↔ s.top ≤ b ∧ b < s.top + (k + 1) := fun b => by rw [List.mem_range'_1]
    have wasNew : ∀ b, b ∈ List.range' s.top (k + 1) → home b = .new := fun b mb => (h.newHome b).2 (.inr ((mem b).1 mb).1)
    have positive := h.some
    refine ⟨fun b => if b ∈ List.range' s.top (k + 1) then .own i else home b, ?_⟩
    constructor
    · intro j; simp only [own]; rw [owns]; split
      · refine List.nodup_append.2 ⟨List.nodup_range', h.ownOnce i, fun a ma b mb e => ?_⟩
        have x := wasNew a ma; rw [e, (h.ownHome i b).1 mb] at x; cases x
      · exact h.ownOnce j
    · intro j b; simp only [own]; rw [owns]
      refine moved b _ _ _ (fun mb => ?_) (fun mb => ?_) (h.ownHome j b)
      · simp only [Home.own.injEq]; split
        · next e => exact ⟨fun _ => e.symm, fun _ => List.mem_append_left _ mb⟩
        · next ne =>
          constructor
          · intro mo; have x := wasNew b mb; rw [(h.ownHome j b).1 mo] at x; cases x
          · exact fun e => (ne e.symm).elim
      · split
        · next e => subst e; rw [List.mem_append]; exact ⟨fun x => x.resolve_left mb, .inr⟩
        · exact Iff.rfl
    · show (spread B (chainNew s.next s.top k (s.chain i)) (firsts s)).Nodup
      rw [p.2.2.1]; exact h.poolOnce
    · intro b; show b ∈ spread B (chainNew s.next s.top k (s.chain i)) (firsts s) ↔ _
      rw [p.2.2.1]
      refine moved b _ _ _ (fun mb => ?_) (fun _ => Iff.rfl) (h.poolHome b)
      simp only [reduceCtorEq, iff_false]; intro mo; have x := wasNew b mb; rw [(h.poolHome b).1 mo] at x; cases x
    · exact p.2.2.2
    · exact h.poolEnd
    · exact h.heldOnce
    · intro b
      refine moved b _ _ _ (fun mb => ?_) (fun _ => Iff.rfl) (h.heldHome b)
      simp only [reduceCtorEq, iff_false]; intro mo; have x := wasNew b mb; rw [(h.heldHome b).1 mo] at x; cases x
    · exact h.content
    · intro b; show _ ↔ b = 0 ∨ s.top + (k + 1) ≤ b
      rw [iff_comm]; refine moved b _ _ _ (fun mb => ?_) (fun mb => ?_) (h.newHome b).symm
      · have := (mem b).1 mb; simp only [reduceCtorEq, iff_false]; omega
      · have : ¬(s.top ≤ b ∧ b < s.top + (k + 1)) := fun c => mb ((mem b).2 c)
        omega
    · show 0 < s.top + (k + 1); omega
  | use i v ne =>
    obtain ⟨r, hr⟩ : ∃ r, s.spare i = r + 1 := ⟨s.spare i - 1, by omega⟩
    have cut : own s i = s.chain i :: walk s.next (s.next (s.chain i)) r := by rw [own, hr, walk]
    have once := h.ownOnce i; rw [cut, List.nodup_cons] at once
    have was : home (s.chain i) = .own i := (h.ownHome i _).1 (by rw [cut]; simp)
    have notHeld : s.chain i ∉ inUse s := fun mb => by have x := (h.heldHome _).1 mb; rw [was] at x; cases x
    have owns : ∀ j, walk s.next (set s.chain i (s.next (s.chain i)) j) (set s.spare i (s.spare i - 1) j) =
        if j = i then walk s.next (s.next (s.chain i)) r else own s j := by
      intro j; by_cases e : j = i
      · subst e; simp only [set, ite_true]; congr 1; omega
      · simp [set, e, own]
    have single : ∀ b, b ∈ [s.chain i] ↔ b = s.chain i := fun b => List.mem_singleton
    refine ⟨fun b => if b ∈ [s.chain i] then .held else home b, ?_⟩
    constructor
    · intro j; simp only [own]; rw [owns]; split
      · exact once.2
      · exact h.ownOnce j
    · intro j b; simp only [own]; rw [owns]
      refine moved b _ _ _ (fun mb => ?_) (fun mb => ?_) (h.ownHome j b)
      · rw [single] at mb; subst mb; simp only [reduceCtorEq, iff_false]; split
        · exact once.1
        · next ne => intro m; have a := (h.ownHome j _).1 m; rw [was] at a; cases a; exact ne rfl
      · rw [single] at mb; split
        · next e => subst e; rw [cut, List.mem_cons]; simp [mb]
        · exact Iff.rfl
    · exact h.poolOnce
    · intro b
      refine moved b _ _ _ (fun mb => ?_) (fun _ => Iff.rfl) (h.poolHome b)
      rw [single] at mb; subst mb; simp only [reduceCtorEq, iff_false]
      intro m; have a := (h.poolHome _).1 m; rw [was] at a; cases a
    · exact h.poolLast
    · exact h.poolEnd
    · exact List.nodup_cons.2 ⟨notHeld, h.heldOnce⟩
    · intro b; show b ∈ s.chain i :: inUse s ↔ _
      refine moved b _ _ _ (fun mb => ?_) (fun mb => ?_) (h.heldHome b)
      · rw [single] at mb; simp [mb]
      · rw [single] at mb; simp [mb]
    · intro b w m
      rcases List.mem_cons.1 m with e | m
      · cases e; simp [set]
      · have : b ≠ s.chain i := fun e => notHeld (e ▸ List.mem_map.2 ⟨_, m, rfl⟩)
        simp only [set, this, ite_false]; exact h.content b w m
    · intro b
      rw [iff_comm]; refine moved b _ _ _ (fun mb => ?_) (fun _ => Iff.rfl) (h.newHome b).symm
      rw [single] at mb; subst mb; simp only [reduceCtorEq, iff_false]
      intro m; have a := (h.newHome _).2 m; rw [was] at a; cases a
    · exact h.some
  | link b v x y z m =>
    have at_ : b ∈ inUse s := List.mem_map.2 ⟨_, m, rfl⟩
    have o := h.other at_
    have apart : ∀ c, c ∈ pooled B s → c ≠ b := fun c mc e => o.2 (e ▸ mc)
    have p := pool_same (next := set s.next b x) (left := set s.left b y) (right := set s.right b z) some h
      (fun c mc => (set_ne _ _ (apart c mc)).symm) (fun c mc => (set_ne _ _ (apart c mc)).symm) (fun c mc => (set_ne _ _ (apart c mc)).symm)
    have keep : ∀ j, walk (set s.next b x) (s.chain j) (s.spare j) = own s j := fun j =>
      walk_same fun c mc => (set_ne _ _ fun e : c = b => o.1 j (e ▸ mc)).symm
    refine ⟨home, ?_⟩
    constructor
    · intro j; simp only [own]; rw [keep]; exact h.ownOnce j
    · intro j c; simp only [own]; rw [keep]; exact h.ownHome j c
    · show (spread B (set s.next b x) (walk (set s.right b z) s.pool s.batches)).Nodup
      rw [p.1, p.2.2.1]; exact h.poolOnce
    · intro c; show c ∈ spread B (set s.next b x) (walk (set s.right b z) s.pool s.batches) ↔ _
      rw [p.1, p.2.2.1]; exact h.poolHome c
    · intro f mf; simp only [firsts, p.1] at mf; exact p.2.2.2 f mf
    · exact p.2.1
    · exact h.heldOnce
    · exact h.heldHome
    · exact h.content
    · exact h.newHome
    · exact h.some
  | keep i b v m =>
    have at_ : b ∈ inUse s := List.mem_map.2 ⟨_, m, rfl⟩
    have was := (h.heldHome b).1 at_
    have o := h.other at_
    have apart : ∀ c, c ∈ pooled B s → c ≠ b := fun c mc e => o.2 (e ▸ mc)
    have p := pool_same (next := set s.next b (s.chain i)) (left := s.left) (right := s.right) some h
      (fun c mc => (set_ne _ _ (apart c mc)).symm) (fun _ _ => rfl) (fun _ _ => rfl)
    have keep : ∀ j, walk (set s.next b (s.chain i)) (s.chain j) (s.spare j) = own s j := fun j =>
      walk_same fun c mc => (set_ne _ _ fun e : c = b => o.1 j (e ▸ mc)).symm
    have owns : ∀ j, walk (set s.next b (s.chain i)) (set s.chain i b j) (set s.spare i (s.spare i + 1) j) =
        if j = i then b :: own s i else own s j := by
      intro j; by_cases e : j = i
      · subst e; simp only [set, ite_true, walk]; congr 1; exact keep j
      · simp only [e, ite_false]; simp only [set, e, ite_false]; exact keep j
    have rest : ∀ l : List (Nat × Nat), (l.filter fun h => h.1 ≠ b).map Prod.fst = (l.map Prod.fst).filter (· ≠ b) := by
      intro l; rw [List.filter_map]; rfl
    refine ⟨fun c => if c ∈ [b] then .own i else home c, ?_⟩
    constructor
    · intro j; simp only [own]; rw [owns]; split
      · exact List.nodup_cons.2 ⟨o.1 i, h.ownOnce i⟩
      · exact h.ownOnce j
    · intro j c; simp only [own]; rw [owns]
      refine moved c _ _ _ (fun mb => ?_) (fun mb => ?_) (h.ownHome j c)
      · rw [List.mem_singleton] at mb; subst mb; simp only [Home.own.injEq]; split
        · next e => simp [e]
        · next ne => exact ⟨fun mo => (o.1 j mo).elim, fun e => (ne e.symm).elim⟩
      · rw [List.mem_singleton] at mb; split
        · next e => subst e; simp [mb]
        · exact Iff.rfl
    · show (spread B (set s.next b (s.chain i)) (firsts s)).Nodup
      rw [p.2.2.1]; exact h.poolOnce
    · intro c; show c ∈ spread B (set s.next b (s.chain i)) (firsts s) ↔ _
      rw [p.2.2.1]
      refine moved c _ _ _ (fun mb => ?_) (fun _ => Iff.rfl) (h.poolHome c)
      rw [List.mem_singleton] at mb; subst mb; simp only [reduceCtorEq, iff_false]; exact o.2
    · exact p.2.2.2
    · exact h.poolEnd
    · simp only [inUse]; rw [rest]; exact h.heldOnce.filter _
    · intro c; simp only [inUse]; rw [rest]
      refine moved c _ _ _ (fun mb => ?_) (fun mb => ?_) (h.heldHome c)
      · rw [List.mem_singleton] at mb; subst mb; simp
      · rw [List.mem_singleton] at mb; simp only [List.mem_filter, decide_eq_true_eq]; exact ⟨fun x => x.1, fun x => ⟨x, mb⟩⟩
    · intro c w mc; exact h.content c w (List.mem_filter.1 mc).1
    · intro c
      rw [iff_comm]; refine moved c _ _ _ (fun mb => ?_) (fun _ => Iff.rfl) (h.newHome c).symm
      rw [List.mem_singleton] at mb; subst mb; simp only [reduceCtorEq, iff_false]
      intro mo; have a := (h.newHome c).2 mo; rw [was] at a; cases a
    · exact h.some
  | keepFirst i b v no => cases no

theorem fine (some : 0 < B) (r : Reach B true true s) : ∃ home, Fine B s home := by
  induction r with
  | start =>
    refine ⟨fun _ => .new, ?_⟩
    constructor <;> simp [start, own, pooled, spread, firsts, inUse, walk, nth]
    omega
  | step _ st ih => obtain ⟨_, h⟩ := ih; exact fine_step some h st

/-- No block is given twice: it is free with one thread, or in the pool, or in use, once. -/
theorem one_place (some : 0 < B) (r : Reach B true true s) (b : Nat) :
    (∀ i j, b ∈ own s i → b ∈ own s j → i = j) ∧ (∀ i, b ∈ own s i → b ∉ pooled B s ∧ b ∉ inUse s) ∧
    (b ∈ pooled B s → b ∉ inUse s) ∧ (∀ i, (own s i).Nodup) ∧ (pooled B s).Nodup ∧ (inUse s).Nodup := by
  obtain ⟨home, h⟩ := fine some r
  refine ⟨fun i j mi mj => ?_, fun i m => ⟨fun c => ?_, fun c => ?_⟩, fun m c => ?_, h.ownOnce, h.poolOnce, h.heldOnce⟩
  · have a := (h.ownHome i b).1 mi; rw [(h.ownHome j b).1 mj] at a; cases a; rfl
  · have a := (h.ownHome i b).1 m; rw [(h.poolHome b).1 c] at a; cases a
  · have a := (h.ownHome i b).1 m; rw [(h.heldHome b).1 c] at a; cases a
  · have a := (h.poolHome b).1 m; rw [(h.heldHome b).1 c] at a; cases a

/-- No block is lost: one that was ever handed out is free with a thread, or in the pool, or in use. -/
theorem none_lost (some : 0 < B) (r : Reach B true true s) {b : Nat} (lo : b ≠ 0) (hi : b < s.top) :
    (∃ i, b ∈ own s i) ∨ b ∈ pooled B s ∨ b ∈ inUse s := by
  obtain ⟨home, h⟩ := fine some r
  cases a : home b with
  | new => have := (h.newHome b).1 a; omega
  | own i => exact .inl ⟨i, (h.ownHome i b).2 a⟩
  | pool => exact .inr (.inl ((h.poolHome b).2 a))
  | held => exact .inr (.inr ((h.heldHome b).2 a))

/-- Whoever reads a block that is in use finds what was put into it, and not what somebody did with it later. -/
theorem reads_what_was_left (some : 0 < B) (r : Reach B true true s) {b v : Nat} (m : (b, v) ∈ s.held) : s.data b = v := by
  obtain ⟨home, h⟩ := fine some r; exact h.content b v m

/-- The pool is empty exactly when no batch is counted, so a thread that finds enough counted gets them. -/
theorem counted_is_there (some : 0 < B) (r : Reach B true true s) : s.pool = 0 ↔ s.batches = 0 := by
  obtain ⟨home, h⟩ := fine some r
  constructor
  · intro z; cases e : s.batches with
    | zero => rfl
    | succ m =>
      have a := (h.poolHome s.pool).1 (first_pooled some (by rw [firsts, e, walk]; simp))
      rw [(h.newHome s.pool).2 (.inl z)] at a; cases a
  · intro z; have := h.poolEnd; rw [z] at this; exact this

/-! ### The wrong ways -/

/-- A batch of two whose `B_LEFT` is one block too far: whoever takes it links the wrong block, and has one twice. -/
theorem wrong_last_gives_twice : ∃ s, Reach 2 false true s ∧ ¬ (own s 0).Nodup := by
  have a : Reach 2 false true _ := .step .start (.takeNew 0 3)
  have b : Reach 2 false true _ := .step a (.give 0 (by decide))
  have c : Reach 2 false true _ := .step b (.takeBatch 0 (by decide))
  exact ⟨_, c, by decide⟩

/-- A block that is kept before it was read is used again, and what is read from it is not what was left in it. -/
theorem kept_first_reads_other : ∃ s b v, Reach 2 true false s ∧ (b, v) ∈ s.held ∧ s.data b ≠ v := by
  have a : Reach 2 true false _ := .step .start (.takeNew 0 0)
  have b : Reach 2 true false _ := .step a (.use 0 7 (by decide))
  have c : Reach 2 true false _ := .step b (.keepFirst 0 1 7 rfl (by decide))
  have d : Reach 2 true false _ := .step c (.use 0 8 (by decide))
  exact ⟨_, 1, 7, d, by decide, by decide⟩

def auditAll : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``walk_same, ``walk_split, ``walk_join, ``walk_new, ``nth_new, ``pool_same, ``fine_step, ``fine, ``one_place,
    ``none_lost, ``reads_what_was_left, ``counted_is_there, ``wrong_last_gives_twice, ``kept_first_reads_other]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.Batches: audited {thms.length} theorems"

run_cmd auditAll

end Fire.Batches
