import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveSliceOwnership

abbrev NameBytes := List UInt8

-- P[7] is the ownership flag. Both 1 and 2, and any other nonzero
-- value, prevent the shortcut. Keep the actual parameter order.
structure Param where
  name : Nat
  flag : Nat
  deriving DecidableEq

def gN : List Param → Bool
  | [] => false
  | p :: ps => p.flag != 0 || gN ps

theorem no_flags (ps : List Param) : gN ps = false ↔ ∀ p ∈ ps, p.flag = 0 := by
  induction ps with
  | nil => simp [gN]
  | cons p ps ih => simp [gN,ih]

-- The visible environment includes declarations that do not occur in
-- the ordered list. Lookup follows full collision chains. The std.
-- fallback hashes the unqualified spelling from the precomputed seed.
structure Binding where
  spelling : NameBytes
  position : Nat
  params : List Param
  deriving DecidableEq

abbrev Table := Nat → List Binding

def bucket (seed : Nat) (name : NameBytes) :=
  (name.foldl (fun h b => (h * 31 + b.toNat) % 509) seed) % 509

theorem bucket_range (seed : Nat) (name : NameBytes) : bucket seed name < 509 :=
  Nat.mod_lt _ (by decide)

def findName (name : NameBytes) : List Binding → Option Binding
  | [] => none
  | d :: ds => if d.spelling = name then some d else findName name ds

theorem lookup_member (name : NameBytes) (chain : List Binding) (d : Binding)
    (found : findName name chain = some d) : d ∈ chain ∧ d.spelling = name := by
  induction chain with
  | nil => contradiction
  | cons x xs ih =>
    by_cases hit : x.spelling = name
    · simp [findName, hit] at found
      subst x
      exact ⟨by simp,hit⟩
    · simp [findName, hit] at found
      exact ⟨List.mem_cons_of_mem _ (ih found).1,(ih found).2⟩

structure Query where
  spelling : NameBytes
  position : Nat
  cutoff : Nat
  trusted : Bool
  deriving DecidableEq

def tyD (table : Table) (q : Query) : Option Binding :=
  let direct := findName q.spelling (table (bucket 0 q.spelling))
  let allowed := direct.any (fun d => q.cutoff == 0 || q.position < q.cutoff ||
    d.position > q.cutoff)
  if allowed || q.trusted then direct
  else findName ([115,116,100,46] ++ q.spelling) (table (bucket 492 q.spelling))

def visibleClear (table : Table) : Bool :=
  (List.range 509).all (fun i => (table i).all (fun d => !gN d.params))

theorem every_bucket (table : Table) :
    visibleClear table = true ↔ ∀ i < 509, ∀ d ∈ table i, gN d.params = false := by
  simp [visibleClear]

theorem visible_callee (table : Table) (ok : visibleClear table = true)
    (q : Query) (d : Binding) (found : tyD table q = some d) : gN d.params = false := by
  have checked := (every_bucket table).mp ok
  unfold tyD at found
  dsimp only at found
  split at found
  · exact checked _ (bucket_range 0 q.spelling) d (lookup_member _ _ _ found).1
  · exact checked _ (bucket_range 492 q.spelling) d (lookup_member _ _ _ found).1

structure Node where
  address : Nat
  kind : Nat
  field8 : Nat
  call : Query
  blocked : Bool
  deriving DecidableEq

def escape (e : Node) := e.kind == 7 && e.field8 == 32

def gU (table : Table) (e : Node) : Bool :=
  e.kind == 6 && e.field8 == 0 &&
    (tyD table e.call).any (fun d => gN d.params && !e.blocked)

theorem quiet_call (table : Table) (ok : visibleClear table = true) (e : Node) :
    gU table e = false := by
  cases found : tyD table e.call with
  | none => simp [gU,found]
  | some d => simp [gU,found,visible_callee table ok e.call d found]

-- A finite expansion of gR. zero is the null pointer. sequence
-- is a chain of catch-arm bodies (gvRC). For a node, second
-- contains this chain for tag 47 and the ordinary e3 expression otherwise.
-- The extra child belongs only to tag 24. The last child is e5.
inductive Tree where
  | zero
  | sequence (first rest : Tree)
  | node (e : Node) (args second third extra next : Tree)

-- Independent projection of exactly the fields inspected by gR in mode 0.
def inspect : Tree → List Node
  | .zero => []
  | .sequence head rest => inspect head ++ inspect rest
  | .node e a b c d n =>
    if e.kind = 126 then [] else
      e :: ((if e.kind < 6 then [] else inspect a ++ inspect b ++ inspect c ++
              (if e.kind = 24 then inspect d else [])) ++ inspect n)

structure Decl where
  kind : Nat
  field13 : Nat
  params : List Param
  body : Tree

def selected (d : Decl) := d.kind != 3 && d.field13 == 0


-- A read-only traversal of the live body. Completeness of the native
-- decoding, including the depth and fuel limits, is checked separately.
def quiet : Tree → Bool
  | .zero => true
  | .sequence head rest => quiet head && quiet rest
  | .node e a b c d n =>
    if e.kind = 126 then true else
      !escape e && (if e.kind < 6 then true else
        quiet a && quiet b && quiet c && (if e.kind = 24 then quiet d else true)) &&
        quiet n

theorem traversal (t : Tree) : quiet t = !(inspect t).any escape := by
  induction t with
  | zero => rfl
  | sequence x y ih jh => simp [quiet,inspect,ih,jh]
  | node e a b c d n ha hb hc hd hn =>
    by_cases stop : e.kind = 126
    · simp [quiet,inspect,stop]
    by_cases leaf : e.kind < 6
    · simp [quiet,inspect,stop,leaf,hn]
    by_cases loop : e.kind = 24 <;>
      simp [quiet,inspect,stop,leaf,loop,ha,hb,hc,hd,hn,Bool.and_assoc]

theorem precise_clear (t : Tree) (ok : quiet t = true) :
    ∀ e ∈ inspect t, escape e = false := by
  simpa [traversal] using ok

-- All starts, including the first and last, are visited. Scanning an
-- untyped arena can yield a hit even when no body contains a marker.
structure Arena where
  mem : Nat → Nat
  top : Nat
  table100 : Nat
  table295 : Nat

def validArea (a : Arena) : Bool :=
  1024 ≤ a.top && a.top ≤ 8380000 && 1024 ≤ a.table100 &&
  a.table100 + 509 ≤ a.top && a.table100 == a.table295

theorem area_exact (a : Arena) : validArea a = true ↔
    1024 ≤ a.top ∧ a.top ≤ 8380000 ∧ 1024 ≤ a.table100 ∧
    a.table100 + 509 ≤ a.top ∧ a.table100 = a.table295 := by
  simp [validArea,and_assoc]

def starts (top : Nat) := (List.range (top - 1032)).map (fun j => 1024 + j)

theorem scan_bounds (top i : Nat) :
    i ∈ starts top ↔ 1024 ≤ i ∧ i + 8 < top := by
  simp only [starts,List.mem_map,List.mem_range]
  constructor
  · rintro ⟨j,h,rfl⟩
    omega
  · intro h
    exact ⟨i-1024, by omega, by omega⟩

def hit (a : Arena) := (starts a.top).any fun i =>
  a.mem i == 7 && a.mem (i+8) == 32

theorem hit_iff (a : Arena) : hit a = true ↔
    ∃ i, (1024 ≤ i ∧ i + 8 < a.top) ∧ a.mem i = 7 ∧ a.mem (i+8) = 32 := by
  simp [hit,List.any_eq_true,scan_bounds]

-- The only representation premise needed by the no-hit argument is
-- about final let nodes. It does not constrain their allocation history.
def represented (a : Arena) (e : Node) : Prop :=
  e.kind = 7 → 1024 ≤ e.address ∧ e.address + 8 < a.top ∧
    a.mem e.address = e.kind ∧ a.mem (e.address+8) = e.field8

theorem no_marker (a : Arena) (e : Node)
    (clear : hit a = false) (rep : represented a e) : escape e = false := by
  apply Bool.eq_false_iff.mpr
  intro bad
  have both : e.kind = 7 ∧ e.field8 = 32 := by simpa [escape] using bad
  obtain ⟨lo,hi,tag,field⟩ := rep both.1
  have found := (hit_iff a).mpr
    ⟨e.address,⟨lo,hi⟩,tag.trans both.1,field.trans both.2⟩
  simp [clear] at found

-- In mode 0 the count is a sum in word arithmetic. No branch allocates
-- or writes. Calls resolve in the final environment, including recursion.
def gR (table : Table) : List Node → Nat
  | [] => 0
  | e :: xs => ((if escape e || gU table e then 1 else 0) +
      gR table xs) % 18446744073709551616


theorem zero_count (table : Table) (xs : List Node)
    (global : visibleClear table = true) (none : ∀ e ∈ xs, escape e = false) :
    gR table xs = 0 := by
  induction xs with
  | nil => rfl
  | cons e xs ih =>
    have head := none e (by simp)
    have tail := ih (fun x mem => none x (List.mem_cons_of_mem _ mem))
    simp [gR,head,quiet_call table global e,tail]

variable {S : Type}

-- S contains the entire observable state, including allocations, ordered
-- writes, errors and name counters. Reads from a fixed S are stable.
-- On a nontrivial path the host callbacks stand for the exact original
-- operations including any changed body, parameter and callee views.
abbrev Step (S : Type) := Nat × S
structure Machine (S : Type) where
  read : S → Nat → Decl
  visible : S → Table
  rewrite : S → Nat → S
  make : S → Param → Nat → Nat → Step S
  finish : S → Nat → Nat → Step S
  cons : S → Nat → Nat → Nat → Step S
  close : S → Nat → Step S

def gvOw (m : Machine S) : List Param → Nat → S → Step S
  | [], _, s => (0,s)
  | p :: rest, i, s =>
    let tail := gvOw m rest (i+1) s
    if p.flag = 0 then tail else m.make tail.2 p i tail.1

theorem no_alloc (m : Machine S) (ps : List Param) (i : Nat) (s : S)
    (none : gN ps = false) : gvOw m ps i s = (0,s) := by
  induction ps generalizing i with
  | nil => rfl
  | cons p rest ih =>
    simp [gN] at none
    simp [gvOw,none.1,ih _ none.2]

def probe (m : Machine S) (s : S) (id : Nat) :=
  gR (m.visible s) (inspect (m.read s id).body)

def gvDf (m : Machine S) (id : Nat) (s : S) : Step S :=
  let q := if probe m s id == 0 && !gN (m.read s id).params then s else m.rewrite s id
  let o := gvOw m (m.read q id).params 0 q
  if o.1 == 0 && probe m o.2 id == 0 then (0,o.2) else m.finish o.2 id o.1

theorem def_inert (m : Machine S) (id : Nat) (s : S)
    (empty : gN (m.read s id).params = false) (zero : probe m s id = 0) :
    gvDf m id s = (0,s) := by
  simp [gvDf,zero,empty,no_alloc m _ 0 s empty]

def gK (m : Machine S) (r : Nat) (s : S) : Step S :=
  if r = 0 then (0,s) else m.close s r

def Ay (m : Machine S) : List Nat → Nat → S → Step S
  | [], r, s => gK m r s
  | id :: ids, r, s =>
    let a := if selected (m.read s id) then gvDf m id s else (0,s)
    let head := if a.1 = 0 then (r,a.2) else m.cons a.2 r id a.1
    Ay m ids head.1 head.2

theorem empty_close (m : Machine S) (s : S) : gK m 0 s = (0,s) := by rfl

theorem ordered_walk (m : Machine S) (ids : List Nat) (s : S) (r : Nat)
    (inert : ∀ id ∈ ids, selected (m.read s id) = true → gvDf m id s = (0,s)) :
    Ay m ids r s = gK m r s := by
  induction ids with
  | nil => rfl
  | cons id ids ih =>
    have step : (if selected (m.read s id) then gvDf m id s else (0,s)) = (0,s) := by
      split
      · exact inert id (by simp) (by assumption)
      · rfl
    have tail := ih (fun i mem => inert i (List.mem_cons_of_mem _ mem))
    simp [Ay,step,tail]

def orderedClear (m : Machine S) (s : S) (ids : List Nat) : Bool :=
  ids.all fun id => !(selected (m.read s id) && gN (m.read s id).params)

theorem every_decl (m : Machine S) (s : S) (ids : List Nat) :
    orderedClear m s ids = true ↔ ∀ id ∈ ids, selected (m.read s id) = true → gN (m.read s id).params = false := by
  simp [orderedClear]
  constructor
  · intro ok id mem yes
    simpa [yes] using ok id mem
  · intro ok id mem
    cases yes : selected (m.read s id) with
    | false => exact .inl rfl
    | true => exact .inr (ok id mem yes)


-- A false completion bit covers an invalid reference or an exceeded
-- budget. Disabling the optional second walk sets preciseDone to false.
structure Check where
  arena : Arena
  orderedDone : Bool
  chainsDone : Bool
  preciseDone : Bool


-- Count the successful path only. Early rejection need not finish the
-- list. A visited arm costs one additional unit before its body. Siblings
-- and successive arms share their input depth. A null child costs nothing.
def bodyWork : Tree → Nat
  | .zero => 0
  | .sequence head rest => 1 + bodyWork head + bodyWork rest
  | .node e a b c d n =>
    if e.kind = 126 then 1 else
      1 + (if e.kind < 6 then 0 else bodyWork a + bodyWork b + bodyWork c +
        (if e.kind = 24 then bodyWork d else 0)) + bodyWork n

def withinDepth : Tree → Nat → Bool
  | .zero, _ => true
  | .sequence head rest, depth => withinDepth head depth && withinDepth rest depth
  | .node e a b c d n, depth =>
    depth != 0 && (if e.kind = 126 then true else
      (if e.kind < 6 then true else
        withinDepth a (depth-1) && withinDepth b (depth-1) &&
        withinDepth c (depth-1) && (if e.kind = 24 then withinDepth d (depth-1) else true)) &&
      withinDepth n depth)

def visibleWork (t : Table) :=
  ((List.range 509).map fun j => ((t j).map fun d => 1 + d.params.length).sum).sum

def orderWork (m : Machine S) (s : S) (ids : List Nat) (possible : Bool) :=
  (ids.map fun id =>
    let d := m.read s id
    1 + (if selected d then d.params.length + (if possible then bodyWork d.body else 0)
         else 0)).sum

def depthOK (m : Machine S) (s : S) (ids : List Nat) : Bool :=
  ids.all fun id => !selected (m.read s id) || withinDepth (m.read s id).body 128

def limits (m : Machine S) (s : S) (ids : List Nat) (c : Check) : Bool :=
  let possible := hit c.arena
  visibleWork (m.visible s) + orderWork m s ids possible ≤ 262144 &&
    (!possible || depthOK m s ids)

theorem budgets (m : Machine S) (s : S) (ids : List Nat) (c : Check) :
    limits m s ids c = true ↔
      visibleWork (m.visible s) + orderWork m s ids (hit c.arena) ≤ 262144 ∧
      (hit c.arena = true → depthOK m s ids = true) := by
  cases h : hit c.arena <;> simp [limits,h]

def precise (m : Machine S) (s : S) (ids : List Nat) : Bool :=
  ids.all fun id => !selected (m.read s id) || quiet (m.read s id).body

def clear (m : Machine S) (s : S) (ids : List Nat) (c : Check) : Bool :=
  validArea c.arena && c.orderedDone && c.chainsDone && limits m s ids c &&
    orderedClear m s ids && visibleClear (m.visible s) &&
    (!hit c.arena || (c.preciseDone && precise m s ids))

theorem guards (m : Machine S) (s : S) (ids : List Nat) (c : Check) :
    clear m s ids c = true ↔
      validArea c.arena = true ∧ c.orderedDone = true ∧ c.chainsDone = true ∧ limits m s ids c = true ∧
      orderedClear m s ids = true ∧ visibleClear (m.visible s) = true ∧
      (hit c.arena = false ∨ (c.preciseDone = true ∧ precise m s ids = true)) := by
  simp [clear,and_assoc]

theorem incomplete (m : Machine S) (s : S) (ids : List Nat) (c : Check)
    (bad : validArea c.arena = false ∨ c.orderedDone = false ∨ c.chainsDone = false ∨
      (hit c.arena = true ∧ c.preciseDone = false)) : clear m s ids c = false := by
  apply Bool.eq_false_iff.mpr
  intro ok
  obtain ⟨a,b,d,_,_,_,branch⟩ := (guards m s ids c).mp ok
  simp [a,b,d] at bad
  simp [bad.1,bad.2] at branch


theorem reject_exhausted (m : Machine S) (s : S) (ids : List Nat) (c : Check)
    (exhausted :
       262144 < visibleWork (m.visible s) + orderWork m s ids (hit c.arena) ∨
       (hit c.arena = true ∧ depthOK m s ids = false)) : clear m s ids c = false := by
  apply Bool.eq_false_iff.mpr
  intro accepted
  have enough := ((guards m s ids c).mp accepted).2.2.2.1
  obtain ⟨fuel,depth⟩ := (budgets m s ids c).mp enough
  rcases exhausted with many | ⟨seen,bad⟩
  · omega
  · simp [depth seen] at bad

def Covered (m : Machine S) (s : S) (ids : List Nat) (a : Arena) : Prop :=
  ∀ id ∈ ids, selected (m.read s id) = true →
    ∀ e ∈ inspect (m.read s id).body, represented a e

theorem skip_Ay (m : Machine S) (s : S) (ids : List Nat) (c : Check)
    (ok : clear m s ids c = true)
    (layout : hit c.arena = false → Covered m s ids c.arena) : Ay m ids 0 s = (0,s) := by
  obtain ⟨_,_,_,_,ordered,visible,branch⟩ := (guards m s ids c).mp ok
  have inert : ∀ id ∈ ids, selected (m.read s id) = true → gvDf m id s = (0,s) := by
    intro id mem chosen
    apply def_inert m id s ((every_decl m s ids).mp ordered id mem chosen)
    apply zero_count _ _ visible
    rcases branch with absent | ⟨_,walk⟩
    · intro e seen
      exact no_marker _ e absent (layout absent id mem chosen e seen)
    · apply precise_clear
      have checked := List.all_eq_true.mp walk id mem
      simpa [chosen] using checked
  rw [ordered_walk m ids s 0 inert,empty_close]

-- The observation is immutable. Only the call site with the empty
-- accumulator is eligible. Any other entry goes directly to Ay.
def fast (m : Machine S) (ids : List Nat) (r : Nat) (s : S) (c : Check) : Step S :=
  if r == 0 && clear m s ids c then (0,s) else Ay m ids r s

theorem fallback (m : Machine S) (ids : List Nat) (r : Nat) (s : S) (c : Check)
    (miss : r ≠ 0 ∨ clear m s ids c = false) : fast m ids r s c = Ay m ids r s := by
  rcases miss with nz | failed
  · simp [fast,nz]
  · simp [fast,failed]

theorem ownership_exact (m : Machine S) (ids : List Nat) (r : Nat) (s : S) (c : Check)
    (layout : clear m s ids c = true → hit c.arena = false → Covered m s ids c.arena) :
    fast m ids r s c = Ay m ids r s := by
  by_cases nz : r ≠ 0
  · exact fallback _ _ _ _ _ (.inl nz)
  have eq : r = 0 := by omega
  subst r
  cases ok : clear m s ids c with
  | false => exact fallback _ _ _ _ _ (.inr ok)
  | true => simp [fast,ok,skip_Ay m s ids c ok (layout ok)]

-- LiveOrder's unmarked-body optimization is independent. Its local trace
-- theorem must lift to the same entire marking state for this composition.
-- The fixed point and all prior phases are executed before testing clear.
def post (rev mark gvFi gvLo : S → S) (s : S) := gvLo (gvFi (mark (rev s)))

theorem combined (m : Machine S) (ids : List Nat) (rev mark guarded gvFi gvLo : S → S)
    (observe : S → Check) (s : S) (same : guarded (rev s) = mark (rev s))
    (layout : let z := post rev mark gvFi gvLo s
              clear m z ids (observe z) = true → hit (observe z).arena = false →
                Covered m z ids (observe z).arena) :
    let actual := post rev guarded gvFi gvLo s
    fast m ids 0 actual (observe actual) = Ay m ids 0 (post rev mark gvFi gvLo s) := by
  have eq : post rev guarded gvFi gvLo s = post rev mark gvFi gvLo s := by
    simp [post,same]
  dsimp only
  rw [eq]
  exact ownership_exact _ _ _ _ _ layout

theorem std_bucket (name : NameBytes) :
    bucket 0 ([115,116,100,46] ++ name) = bucket 492 name := by rfl

theorem flagged_call_rejects (table : Table) (site : Node) (effectful : gU table site = true) :
    visibleClear table = false := by
  cases check : visibleClear table with
  | false => rfl
  | true => simp [quiet_call table check site] at effectful

private def bare : List Param := [⟨8,0⟩,⟨9,0⟩]
private def owned : List Param := [⟨8,0⟩,⟨9,2⟩]
private def q : Query := ⟨[103],601,500,false⟩
private def caller : Node := ⟨2222,6,0,q,false⟩
private def moved : Node := ⟨3000,7,32,q,false⟩
private def leaf (e : Node) := Tree.node e .zero .zero .zero .zero .zero
private def empty : Table := fun _ => []
private def hidden : Binding := ⟨q.spelling,100,bare⟩
private def recDecl : Binding := ⟨q.spelling,700,owned⟩
private def library : Binding := ⟨[115,116,100,46,103],700,owned⟩
private def recursive : Table := fun i =>
  if i = bucket 0 q.spelling then [⟨[99],77,bare⟩,recDecl] else []
private def external : Table := fun i =>
  if i = bucket 0 q.spelling then [hidden] else
  if i = bucket 492 q.spelling then [⟨[98],55,bare⟩,library] else []

-- A nontrivial path changes the observed state on each callback.
private def machine (d : Decl) (table : Table) : Machine Nat where
  read := fun _ _ => d
  visible := fun _ => table
  rewrite := fun s _ => s+1
  make := fun s _ _ _ => (1,s+4)
  finish := fun s _ o => (o,s+2)
  cons := fun s _ _ _ => (1,s+6)
  close := fun s _ => (0,s+8)

private def plain : Decl := ⟨1,0,bare,leaf caller⟩
private def nested : Tree :=
  .node {caller with kind := 24} .zero .zero .zero
    (.node {caller with kind := 47} .zero (.sequence .zero (leaf moved))
      .zero .zero .zero) .zero

theorem marked_counterexample :
    (inspect nested).map Node.kind = [24,47,7] ∧ quiet nested = false ∧
    gR empty (inspect nested) = 1 ∧
    Ay (machine {plain with body := nested} empty) [1] 0 0 = (0,3) ∧
    Ay (machine plain empty) [1] 0 0 = (0,0) := by decide


theorem depth_counterexample :
    let siblings := Tree.node caller .zero .zero .zero .zero (leaf caller)
    let args := Tree.node caller (leaf caller) .zero .zero .zero .zero
    bodyWork siblings = 2 ∧ bodyWork args = 2 ∧ bodyWork nested = 4 ∧
    withinDepth siblings 1 = true ∧ withinDepth args 1 = false ∧
    withinDepth nested 2 = false ∧ withinDepth nested 3 = true := by decide

theorem sibling_counterexample :
    let t := Tree.node {caller with kind := 5} .zero .zero .zero .zero (leaf moved)
    let z := Tree.node {caller with kind := 126} .zero .zero .zero .zero (leaf moved)
    quiet t = false ∧ quiet z = true ∧
    Ay (machine {plain with body := t} empty) [1] 0 0 ≠ (0,0) ∧
    Ay (machine {plain with body := z} empty) [1] 0 0 = (0,0) := by decide

-- A tag exactly at top - 9 must be included. Even a perfectly clear
-- parameter environment does not rule out a generated escaping binding.
private def lastWord : Arena :=
  ⟨fun i => if i = 1524 then 7 else if i = 1532 then 32 else 0,1533,1024,1024⟩

theorem endpoint_counterexample :
    validArea lastWord = true ∧ hit lastWord = true ∧
    1524 ∉ starts 1532 ∧ 1024 ∈ starts 1033 ∧ 1024 ∉ starts 1032 ∧
    validArea {lastWord with table295 := 1025} = false := by
  refine ⟨by decide,(hit_iff _).mpr ⟨1524,by decide,by decide,by decide⟩,?_,?_,?_,by decide⟩ <;>
    simp [scan_bounds]

theorem stale_counterexample :
    let body := fun (s : Nat) => if s = 0 then plain else {plain with body := nested}
    let m := {machine plain empty with read := fun s _ => body s}
    let z := post id id id Nat.succ 0
    quiet (m.read 0 1).body = true ∧ quiet (m.read z 1).body = false ∧
    Ay m [1] 0 z ≠ (0,z) := by decide

theorem parameter_counterexample :
    let d := {plain with params := owned}
    let m := machine d empty
    gN owned = true ∧ orderedClear m 0 [1] = false ∧
    Ay m [1] 0 0 = (0,21) ∧ Ay m [1] 0 0 ≠ (0,0) ∧
    orderedClear (machine {d with kind := 3} empty) 0 [1] = true ∧
    orderedClear (machine {d with field13 := 1} empty) 0 [1] = true ∧
    Ay (machine {d with kind := 3} empty) [1] 0 0 = (0,0) ∧
    Ay (machine {d with field13 := 1} empty) [1] 0 0 = (0,0) := by decide

theorem recursion_counterexample :
    tyD recursive q = some recDecl ∧ gU recursive caller = true ∧
    gU recursive {caller with blocked := true} = false ∧
    gU recursive {caller with field8 := 1} = false ∧
    gR recursive (inspect (leaf caller)) = 1 ∧
    visibleClear recursive = false := by
  exact ⟨by decide,by decide,by decide,by decide,by decide,
    flagged_call_rejects recursive caller (by decide)⟩

theorem external_counterexample :
    tyD external q = some library ∧ tyD external {q with trusted := true} = some hidden ∧
    orderedClear (machine plain external) 0 [1] = true ∧
    visibleClear external = false ∧
    Ay (machine plain external) [1] 0 0 = (0,3) := by
  exact ⟨by decide,by decide,by decide,flagged_call_rejects external caller (by decide),by decide⟩

theorem excluded_callee_counterexample :
    let excluded := {plain with kind := 3, params := owned}
    orderedClear (machine excluded recursive) 0 [1] = true ∧
    visibleClear recursive = false ∧ gU recursive caller = true := by
  exact ⟨by decide,flagged_call_rejects recursive caller (by decide),by decide⟩

theorem accumulator_counterexample :
    let m := machine plain empty
    Ay m [1] 2 5 = (0,13) ∧ Ay m [1] 0 5 = (0,5) ∧
    gK m 2 5 ≠ gK m 0 5 := by decide

run_cmd do
  let thms := [
    ``no_flags, ``bucket_range, ``lookup_member,
    ``every_bucket, ``visible_callee, ``quiet_call,
    ``traversal, ``precise_clear, ``area_exact,
    ``scan_bounds, ``hit_iff, ``no_marker,
    ``zero_count, ``no_alloc, ``def_inert,
    ``empty_close, ``ordered_walk, ``every_decl,
    ``budgets, ``guards, ``incomplete,
    ``reject_exhausted, ``skip_Ay, ``fallback,
    ``ownership_exact, ``combined, ``std_bucket,
    ``flagged_call_rejects, ``marked_counterexample, ``depth_counterexample,
    ``sibling_counterexample, ``endpoint_counterexample, ``stale_counterexample,
    ``parameter_counterexample, ``recursion_counterexample, ``external_counterexample,
    ``excluded_callee_counterexample, ``accumulator_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LiveSliceOwnership: audited {thms.length} theorems"
end Fire.LiveSliceOwnership
