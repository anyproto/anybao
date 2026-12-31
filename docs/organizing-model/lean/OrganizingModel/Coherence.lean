/-
Flat + atomic collections: subset coherence under the two conventions.

No bound on the number of objects, collections or recorded pairs: `O` and
`C` are arbitrary types, the recorded pairs are an arbitrary relation.
Core Lean 4 only (no Mathlib).

Server facts encoded (reports/nesting-semantics.md, organizing.qnt):
a filing is a pair (object, collection); deleting a collection keeps the
filings stored but the collection no longer counts (`alive`); a deleted
collection cannot be restored, a new one has a fresh id (no filings, no
recorded pair points at it).
-/
namespace Organizing
universe u v

structure State (O : Type u) (C : Type v) where
  /-- object `o` is filed into collection `c` -/
  filed : O → C → Prop
  /-- the collection exists (not deleted) -/
  alive : C → Prop
  /-- recorded pairs in the Main Context: `sub x y` = "every x is a y" -/
  sub : C → C → Prop

variable {O : Type u} {C : Type v}

/-- P3 by meaning: for every recorded pair of live collections, every
object filed into the narrower one is filed into the wider one. -/
def Coherent (s : State O C) : Prop :=
  ∀ x y o, s.sub x y → s.alive x → s.alive y → s.filed o x → s.filed o y

/-! ## Actions (as state transformers) -/

/-- file object `o` into every collection of `cs` in one step -/
def assign (s : State O C) (o : O) (cs : C → Prop) : State O C :=
  { s with filed := fun o' c => s.filed o' c ∨ (o' = o ∧ cs c) }
/-- remove object `o` from every collection of `cs` in one step -/
def unassign (s : State O C) (o : O) (cs : C → Prop) : State O C :=
  { s with filed := fun o' c => s.filed o' c ∧ ¬(o' = o ∧ cs c) }
def deleteColl (s : State O C) (c : C) : State O C :=
  { s with alive := fun c' => s.alive c' ∧ c' ≠ c }
def createColl (s : State O C) (c : C) : State O C :=
  { s with alive := fun c' => s.alive c' ∨ c' = c }
def deleteObj (s : State O C) (o : O) : State O C :=
  { s with filed := fun o' c => s.filed o' c ∧ o' ≠ o }
/-- write "x ⊆ y" into the Main Context -/
def record (s : State O C) (x y : C) : State O C :=
  { s with sub := fun a b => s.sub a b ∨ (a = x ∧ b = y) }
def forget (s : State O C) (x y : C) : State O C :=
  { s with sub := fun a b => s.sub a b ∧ ¬(a = x ∧ b = y) }

/-! ## The two conventions -/

/-- Convention 1, "wider first": a narrower collection is assigned only
when each recorded live wider one is already filed or is filed in the
same step. -/
def WiderFirst (s : State O C) (o : O) (cs : C → Prop) : Prop :=
  ∀ x y, cs x → s.sub x y → s.alive y → s.filed o y ∨ cs y

/-- Convention 2, "never take the wider one away alone": a wider
collection is removed only when each recorded live narrower one the
object is filed into is removed in the same step. -/
def NotWiderAlone (s : State O C) (o : O) (cs : C → Prop) : Prop :=
  ∀ x y, cs y → s.sub x y → s.alive x → s.filed o x → cs x

/-- a new collection: fresh id, so nothing is filed into it and no
recorded pair names it as the wider side -/
def Fresh (s : State O C) (c : C) : Prop :=
  (∀ o, ¬ s.filed o c) ∧ (∀ x, ¬ s.sub x c)

/-- Every action bao takes through any@v1 that touches filings, live
collections or recorded pairs, with the conventions as preconditions.
(Values, properties, views and types do not touch these three fields.) -/
inductive BaoStep : State O C → State O C → Prop
  | assign (s o cs) : WiderFirst s o cs → BaoStep s (assign s o cs)
  | unassign (s o cs) : NotWiderAlone s o cs → BaoStep s (unassign s o cs)
  | deleteColl (s c) : BaoStep s (deleteColl s c)
  | createColl (s c) : Fresh s c → BaoStep s (createColl s c)
  | deleteObj (s o) : BaoStep s (deleteObj s o)
  /-- a pair is recorded only after checking (or back-filling) it -/
  | record (s x y) : (∀ o, s.filed o x → s.filed o y) → BaoStep s (record s x y)
  | forget (s x y) : BaoStep s (forget s x y)

/-- **Inductive step.** One convention-keeping action keeps coherence. -/
theorem step_preserves {s t : State O C} (h : Coherent s) (st : BaoStep s t) :
    Coherent t := by
  cases st with
  | assign o cs hw =>
    intro x y o' hs hax hay hf
    cases hf with
    | inl f => exact Or.inl (h x y o' hs hax hay f)
    | inr f =>
      obtain ⟨e, hc⟩ := f
      subst e
      cases hw x y hc hs hay with
      | inl f => exact Or.inl f
      | inr c => exact Or.inr ⟨rfl, c⟩
  | unassign o cs hn =>
    intro x y o' hs hax hay hf
    refine ⟨h x y o' hs hax hay hf.1, ?_⟩
    intro hc
    obtain ⟨e, cy⟩ := hc
    subst e
    exact hf.2 ⟨rfl, hn x y cy hs hax hf.1⟩
  | deleteColl c =>
    intro x y o' hs hax hay hf
    exact h x y o' hs hax.1 hay.1 hf
  | createColl c hfresh =>
    intro x y o' hs hax hay hf
    cases hax with
    | inr e => subst e; exact absurd hf (hfresh.1 o')
    | inl ax =>
      cases hay with
      | inr e => subst e; exact absurd hs (hfresh.2 x)
      | inl ay => exact h x y o' hs ax ay hf
  | deleteObj o =>
    intro x y o' hs hax hay hf
    exact ⟨h x y o' hs hax hay hf.1, hf.2⟩
  | record x y hchk =>
    intro a b o' hs hax hay hf
    cases hs with
    | inl hs => exact h a b o' hs hax hay hf
    | inr e => obtain ⟨e1, e2⟩ := e; subst e1; subst e2; exact hchk o' hf
  | forget x y =>
    intro a b o' hs hax hay hf
    exact h a b o' hs.1 hax hay hf

/-- any finite sequence of convention-keeping actions -/
inductive Reach : State O C → State O C → Prop
  | refl (s) : Reach s s
  | step {s t u} : Reach s t → BaoStep t u → Reach s u

/-- **Main theorem.** From a coherent state, every state reachable by any
number of convention-keeping actions, over any objects, collections and
recorded pairs, is coherent. -/
theorem coherent_invariant {s t : State O C} (h : Coherent s) (r : Reach s t) :
    Coherent t := by
  induction r with
  | refl => exact h
  | step _ st ih => exact step_preserves ih st

/-- The empty space is coherent, so the invariant holds on everything bao
builds from scratch. -/
theorem coherent_empty (alive : C → Prop) :
    Coherent (⟨fun _ _ => False, alive, fun _ _ => False⟩ : State O C) :=
  fun _ _ _ hs _ _ _ => hs.elim

/-- Chains come for free while the middle collection lives: Key ⊆
Enterprise ⊆ Clients gives Key ⊆ Clients without recording it. -/
theorem chain {s : State O C} (h : Coherent s) {x y z : C} {o : O}
    (hxy : s.sub x y) (hyz : s.sub y z)
    (ax : s.alive x) (ay : s.alive y) (az : s.alive z) (f : s.filed o x) :
    s.filed o z :=
  h y z o hyz ay az (h x y o hxy ax ay f)

/-! ## What breaks it: one unguarded action each

Three collections `key ⊆ ent ⊆ cli` and one object. -/

inductive K | key | ent | cli
  deriving DecidableEq

def pairs : K → K → Prop := fun a b => (a = .key ∧ b = .ent) ∨ (a = .ent ∧ b = .cli)

/-- nothing filed -/
def s0 : State Unit K := ⟨fun _ _ => False, fun _ => True, pairs⟩
/-- the object is an Enterprise client: filed into ent and cli -/
def s1 : State Unit K := ⟨fun _ c => c = .ent ∨ c = .cli, fun _ => True, pairs⟩
/-- the object is a Client only -/
def s2 : State Unit K := ⟨fun _ c => c = .cli, fun _ => True, pairs⟩

theorem s0_coherent : Coherent s0 := fun _ _ _ _ _ _ f => f.elim
theorem s1_coherent : Coherent s1 := by
  intro x y o hs _ _ hf
  cases hs with
  | inl e => obtain ⟨e1, _⟩ := e; subst e1; cases hf with
    | inl e => cases e
    | inr e => cases e
  | inr e => obtain ⟨_, e2⟩ := e; subst e2; exact Or.inr rfl
theorem s2_coherent : Coherent s2 := by
  intro x y o hs _ _ hf
  cases hs with
  | inl e => obtain ⟨e1, _⟩ := e; subst e1; cases hf
  | inr e => obtain ⟨_, e2⟩ := e; subst e2; exact rfl

/-- UI action 1: file into the narrower collection only (drag into
Enterprise, "new object" inside the Enterprise view, a template or a
default that files there). -/
theorem ui_assign_breaks : Coherent s0 ∧ ¬ Coherent (assign s0 () (· = K.ent)) := by
  refine ⟨s0_coherent, fun h => ?_⟩
  have := h .ent .cli () (Or.inr ⟨rfl, rfl⟩) trivial trivial (Or.inr ⟨rfl, rfl⟩)
  cases this with
  | inl f => exact f
  | inr f => cases f.2

/-- UI action 2: remove from the wider collection only. -/
theorem ui_unassign_breaks : Coherent s1 ∧ ¬ Coherent (unassign s1 () (· = K.cli)) := by
  refine ⟨s1_coherent, fun h => ?_⟩
  have := h .ent .cli () (Or.inr ⟨rfl, rfl⟩) trivial trivial
    ⟨Or.inl rfl, fun e => by cases e.2⟩
  exact this.2 ⟨rfl, rfl⟩

/-- Action 3: a pair written into the Main Context without checking the
members (the user edits the page; bao records without the query). -/
theorem unchecked_record_breaks :
    Coherent (⟨fun _ c => c = K.key, fun _ => True, fun _ _ => False⟩ : State Unit K) ∧
    ¬ Coherent (record (⟨fun _ c => c = K.key, fun _ => True, fun _ _ => False⟩ : State Unit K) .key .ent) := by
  refine ⟨fun _ _ _ hs _ _ _ => hs.elim, fun h => ?_⟩
  have := h .key .ent () (Or.inr ⟨rfl, rfl⟩) trivial trivial rfl
  cases this

/-- three-way merge of filings, per filing: kept when both sides have it,
added when one side added it (what a per-filing CRDT / LWW does when each
filing was changed on one side only) -/
def merge (base a b : State O C) : State O C :=
  { base with filed := fun o c =>
      (a.filed o c ∧ b.filed o c) ∨ (¬ base.filed o c ∧ (a.filed o c ∨ b.filed o c)) }

/-- Sync: two devices each take ONE convention-keeping action offline
(device A: "no longer a client", device B: "now an Enterprise client");
both results are coherent, the merge is not. The conventions are local
checks; they do not survive a merge. -/
theorem merge_breaks :
    BaoStep s2 (unassign s2 () (· = K.cli)) ∧
    BaoStep s2 (assign s2 () (· = K.ent)) ∧
    ¬ Coherent (merge s2 (unassign s2 () (· = K.cli)) (assign s2 () (· = K.ent))) := by
  refine ⟨BaoStep.unassign _ _ _ ?_, BaoStep.assign _ _ _ ?_, fun h => ?_⟩
  · intro x y cy hs _ hf
    subst cy
    cases hf
    cases hs with
    | inl e => cases e.2
    | inr e => cases e.1
  · intro x y cx hs _
    subst cx
    cases hs with
    | inl e => cases e.1
    | inr e => exact Or.inl e.2
  · have := h .ent .cli () (Or.inr ⟨rfl, rfl⟩) trivial trivial
      (Or.inr (And.intro (fun (e : K.ent = K.cli) => by cases e) (Or.inr (Or.inr (And.intro rfl rfl)))))
    cases this with
    | inl f => exact f.1.2 ⟨rfl, rfl⟩
    | inr f => exact f.1 rfl

/-- Deleting the middle of a chain: the invariant still holds (pairs with
a deleted side no longer count), but the meaning "Key ⊆ Clients" is no
longer enforced unless that pair was recorded itself: bao may then file a
Key account that is not a Client, keeping both conventions. -/
theorem delete_middle_drops_chain :
    ∃ t : State Unit K, Reach s0 t ∧ Coherent t ∧
      t.alive .key ∧ t.alive .cli ∧ t.filed () .key ∧ ¬ t.filed () .cli := by
  have hne : K.key ≠ K.ent := fun e => by cases e
  have hne' : K.cli ≠ K.ent := fun e => by cases e
  have r : Reach s0 (assign (deleteColl s0 .ent) () (· = K.key)) := by
    refine Reach.step (Reach.step (Reach.refl _) (BaoStep.deleteColl _ _)) (BaoStep.assign _ _ _ ?_)
    intro x y cx hs ay
    subst cx
    cases hs with
    | inl e => exact absurd e.2 ay.2
    | inr e => cases e.1
  refine ⟨_, r, coherent_invariant s0_coherent r, ⟨trivial, hne⟩, ⟨trivial, hne'⟩, Or.inr ⟨rfl, rfl⟩, ?_⟩
  intro f
  cases f with
  | inl f => exact f
  | inr f => cases f.2

/-! ## What a server-side "implied collections" feature buys

If the server computes membership as "filed into it, or into a live
collection recorded under it" (closure), coherence of what is SHOWN holds
in every state, whatever was filed by whom, with no convention at all. -/

/-- membership the server would show: reflexive-transitive closure of the
recorded pairs over live collections -/
inductive Member (s : State O C) (o : O) : C → Prop
  | direct {c} : s.filed o c → Member s o c
  | implied {x y} : Member s o x → s.sub x y → s.alive x → Member s o y

theorem implied_always_coherent (s : State O C) :
    ∀ x y o, s.sub x y → s.alive x → s.alive y → Member s o x → Member s o y :=
  fun _ _ _ hs ax _ m => Member.implied m hs ax

end Organizing
