import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

set_option autoImplicit false
set_option warningAsError true

namespace Fire.LiveEdges

-- The list at cell 359 is frozen during the proof walk. Each original
-- link carries (owner, callee). Model the host's head/tail links as lists,
-- assuming faithful pointer reads, writes and allocation bounds. smFirst
-- can change proof state, including the status of the callee itself.
abbrev Edge := Nat × Nat
abbrev Buckets := Nat → List Edge

def bucket (owner : Nat) : Nat := owner % 4093

def appendEdge (table : Buckets) (edge : Edge) : Buckets :=
  fun slot => if slot = bucket edge.1 then table slot ++ [edge] else table slot

def build (edges : List Edge) : Buckets :=
  edges.foldl appendEdge (fun _ => [])

def inSlot (slot : Nat) : List Edge → List Edge
  | [] => []
  | e :: rest =>
    if slot = bucket e.1 then e :: inSlot slot rest else inSlot slot rest

-- Appending one record for each link preserves every occurrence in order.
theorem stable_append (edges : List Edge) (table : Buckets) (slot : Nat) :
    (edges.foldl appendEdge table) slot = table slot ++ inSlot slot edges := by
  induction edges generalizing table with
  | nil => simp [inSlot]
  | cons e rest ih =>
    rw [List.foldl_cons, ih]
    by_cases h : slot = bucket e.1 <;> simp [appendEdge, inSlot, h]

def callees (owner : Nat) : List Edge → List Nat
  | [] => []
  | e :: rest =>
    if e.1 = owner then e.2 :: callees owner rest else callees owner rest

theorem exact_filter (owner : Nat) (edges : List Edge) :
    callees owner (inSlot (bucket owner) edges) = callees owner edges := by
  induction edges with
  | nil => rfl
  | cons e rest ih =>
    by_cases own : e.1 = owner
    · simp [inSlot, callees, own, ih]
    · by_cases same : bucket owner = bucket e.1
      · simp [inSlot, callees, own, ← same, ih]
      · simp [inSlot, callees, own, same, ih]

theorem ordered_calls (owner : Nat) (edges : List Edge) :
    callees owner (build edges (bucket owner)) = callees owner edges := by
  unfold build
  rw [stable_append, List.nil_append, exact_filter]

-- The original scan invokes step immediately on each owner match. Thread
-- all observable effects through σ, without assuming that steps commute,
-- are idempotent, or return the same answer on repeated visits.
def walk {σ : Type} (step : σ → Nat → σ) (owner : Nat) (state : σ) : List Edge → σ
  | [] => state
  | e :: rest =>
    walk step owner (if e.1 = owner then step state e.2 else state) rest

theorem walk_fold {σ : Type} (step : σ → Nat → σ) (owner : Nat) (state : σ)
    (edges : List Edge) :
    walk step owner state edges = (callees owner edges).foldl step state := by
  induction edges generalizing state with
  | nil => rfl
  | cons e rest ih =>
    by_cases own : e.1 = owner <;> simp [walk, callees, own, ih]

-- A failed allocation, unavailable index or unsupported input selects
-- the original list. The caller can make that decision on each lookup.
def candidates (ready : Bool) (edges : List Edge) (owner : Nat) : List Edge :=
  if ready then build edges (bucket owner) else edges

theorem state_sound {σ : Type} (step : σ → Nat → σ) (owner : Nat) (state : σ)
    (edges : List Edge) (ready : Bool) :
    walk step owner state (candidates ready edges owner) = walk step owner state edges := by
  cases ready
  · rfl
  · change walk step owner state (build edges (bucket owner)) = _
    rw [walk_fold, ordered_calls, walk_fold]

theorem owners_sound {σ : Type} (step : σ → Nat → σ) (owners : List Nat) (state : σ)
    (edges : List Edge) (ready : σ → Nat → Bool) :
    owners.foldl (fun s d => walk step d s (candidates (ready s d) edges d)) state =
      owners.foldl (fun s d => walk step d s edges) state := by
  simp only [state_sound]

theorem collision_counterexample :
    (build [(1024,7),(5117,9)] (bucket 1024)).map Prod.snd ≠
      callees 1024 [(1024,7),(5117,9)] := by decide

theorem order_counterexample :
    walk (fun s n => 10*s + n) 1024 0 [(1024,1),(1024,2)] ≠
      walk (fun s n => 10*s + n) 1024 0 [(1024,2),(1024,1)] := by decide

theorem duplicate_counterexample :
    walk (fun s n => s + n) 1024 0 [(1024,1),(1024,1)] ≠
      walk (fun s n => s + n) 1024 0 [(1024,1)] := by decide

run_cmd do
  for name in [``stable_append, ``exact_filter, ``ordered_calls, ``walk_fold, ``state_sound,
               ``owners_sound, ``collision_counterexample, ``order_counterexample,
               ``duplicate_counterexample] do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"

end Fire.LiveEdges
