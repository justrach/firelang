import Std
import Lean.Elab.Command
import Lean.Util.CollectAxioms

/-!
Single-exit register loops before an ordinary SysV x86-64 frame
(bootstrap/xloop.fire and bootstrap/xfunction.fire).

The existing loop generator must compute the next argument tuple on every
back edge. The only way to leave is the false guard. Model the continuation
as an arbitrary observation of the final arguments, including the owner
pointer used for cleanup. This model assumes the guard preserves its inputs
and the body satisfies that back-edge contract. It does not verify the
emitted instruction sequences or heap operations.
-/

namespace Fire.LoopPrefix

abbrev Regs := Nat → BitVec 64
abbrev Args := Fin 6 → BitVec 64

-- bB in x64.fire, excluding the Windows convention and stack arguments.
def arg (i : Fin 6) : Nat :=
  match i with
  | 0 => 7
  | 1 => 6
  | 2 => 2
  | 3 => 1
  | 4 => 8
  | 5 => 9

def args (r : Regs) : Args := fun i => r (arg i)

-- xlCn permits some subset of rbx, rbp, r12, r13 and r14.
def restore (save : Nat → Bool) (before after : Regs) : Regs :=
  fun r => if save r then before r else after r

def allowed (save : Nat → Bool) : Prop :=
  ∀ r, save r = true → r ∈ [3, 5, 12, 13, 14]

theorem restore_args {save : Nat → Bool} (ok : allowed save) (before after : Regs) :
    args (restore save before after) = args after := by
  funext i
  have separate : ∀ j : Fin 6, arg j ∉ [3, 5, 12, 13, 14] := by decide
  have h : save (arg i) ≠ true := fun e => separate i (ok _ e)
  simp [args, restore, h]

-- Fuel makes divergence explicit. The exit computation runs only once.
def run {S R : Type} (guard : S → Bool) (step : S → S) (finish : S → R) :
    Nat → S → Option R
  | 0, _ => none
  | n + 1, s => if guard s then run guard step finish n (step s) else some (finish s)

theorem prefix_sound {R : Type} {save : Nat → Bool} (ok : allowed save)
    (guard : Args → Bool) (step : Args → Args) (body : Regs → Regs)
    (back : ∀ r, args (body r) = step (args r)) (finish : Args → R)
    (entry r : Regs) (n : Nat) :
    run (guard ∘ args) body (fun s => finish (args (restore save entry s))) n r =
      run guard step finish n (args r) := by
  induction n generalizing r with
  | zero => rfl
  | succ n ih =>
    simp only [run, Function.comp_apply]
    rw [ih, back, restore_args ok]

-- Restoring an argument register overwrites its final value with its initial one.
theorem argument_restore_counterexample :
    ∃ (save : Nat → Bool) (entry final : Regs),
      args (restore save entry final) 0 ≠ args final 0 :=
  ⟨fun r => r == 7, fun _ => 1, fun _ => 2, by decide⟩

-- An early return in the body cannot jump past the continuation's cleanup.
theorem early_exit_counterexample :
    run (fun _ : Nat => false) id (fun x => (x, true)) 1 9 ≠ some (9, false) := by decide

def audit : Lean.Elab.Command.CommandElabM Unit := do
  let thms := [``restore_args, ``prefix_sound, ``argument_restore_counterexample, ``early_exit_counterexample]
  for name in thms do
    let some (.thmInfo _) := (← Lean.getEnv).find? name | throwError "missing theorem {name}"
    for ax in ← Lean.collectAxioms name do
      unless #[``propext, ``Classical.choice, ``Quot.sound].contains ax do
        throwError "{name} depends on forbidden axiom {ax}"
  Lean.logInfo m!"Fire.LoopPrefix: audited {thms.length} theorems"

run_cmd audit
end Fire.LoopPrefix
