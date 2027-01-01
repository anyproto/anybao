/-
"One object, one type" (exclusive) against additive collections.

`T` = the things in the user's world, `K` = kinds. `R t k` = "thing t is
a k" (what the user means). A design represents R with objects `O`.
Core Lean 4 only.
-/
namespace Exclusivity
universe u v w
variable {T : Type u} {K : Type v} {O : Type w}

/-- Exclusive design: each object stands for one thing and has ONE kind.
Faithful: t is a k exactly when some object of t has kind k. -/
structure ExclRep (R : T → K → Prop) (O : Type w) where
  thing : O → T
  kind : O → K
  faithful : ∀ t k, R t k ↔ ∃ o, thing o = t ∧ kind o = k

/-- no duplicates: one thing, one object -/
def ExclRep.NoDup {R : T → K → Prop} (r : ExclRep R O) : Prop :=
  ∀ o o', r.thing o = r.thing o' → o = o'

/-- **One thing is two kinds.** Under exclusivity every faithful
representation holds the thing twice. -/
theorem excl_two_kinds_needs_duplicate {R : T → K → Prop} (r : ExclRep R O)
    {t : T} {k k' : K} (h : R t k) (h' : R t k') (ne : k ≠ k') : ¬ r.NoDup := by
  intro nd
  obtain ⟨o, ht, hk⟩ := (r.faithful t k).1 h
  obtain ⟨o', ht', hk'⟩ := (r.faithful t k').1 h'
  have e : o = o' := nd o o' (ht.trans ht'.symm)
  subst e
  exact ne (hk.symm.trans hk')

/-- Exclusivity is enough exactly when every thing has one kind. -/
theorem excl_ok_when_one_kind (kindOf : T → K) :
    ∃ r : ExclRep (fun t k => kindOf t = k) T, r.NoDup :=
  ⟨⟨id, kindOf, fun t k => ⟨fun h => ⟨t, rfl, h⟩, fun ⟨_, e, h⟩ => by subst e; exact h⟩⟩,
   fun _ _ e => e⟩

/-- Additive design: one object per thing, any set of kinds
(collections). Every R is represented with no duplicate. -/
structure AddRep (R : T → K → Prop) (O : Type w) where
  thing : O → T
  kinds : O → K → Prop
  faithful : ∀ t k, R t k ↔ ∃ o, thing o = t ∧ kinds o k

theorem additive_represents_all (R : T → K → Prop) :
    ∃ r : AddRep R T, ∀ o o', r.thing o = r.thing o' → o = o' :=
  ⟨⟨id, R, fun t k => ⟨fun h => ⟨t, rfl, h⟩, fun ⟨_, e, h⟩ => by subst e; exact h⟩⟩,
   fun _ _ e => e⟩

/-! ## Kind changes later

A value is stored per (object, kind that owns the field) and is shown
while the object has that kind. -/

/-- exclusive: the object's one kind -/
def exclShown (kind : O → K) (stored : O → K → Prop) (o : O) (k : K) : Prop :=
  stored o k ∧ kind o = k
/-- additive: the object's kinds -/
def addShown (kinds : O → K → Prop) (stored : O → K → Prop) (o : O) (k : K) : Prop :=
  stored o k ∧ kinds o k

/-- retype: the one action exclusivity has for "the kind changed" -/
def retype [DecidableEq O] (kind : O → K) (o : O) (k' : K) : O → K :=
  fun x => if x = o then k' else kind x

/-- Exclusive: the object keeps its identity, but in the same step every
value of the old kind stops being shown. -/
theorem excl_retype_hides_old [DecidableEq O] (kind : O → K) (stored : O → K → Prop)
    (o : O) (k' : K) (ne : kind o ≠ k') :
    ¬ exclShown (retype kind o k') stored o (kind o) := by
  intro h
  have : retype kind o k' o = k' := by simp [retype]
  exact ne (h.2.symm.trans this)

/-- Exclusive: no state shows the values of two kinds on one object, so
"was a lead, is a client, keep both sets of fields" has no state. -/
theorem excl_never_both (kind : O → K) (stored : O → K → Prop) (o : O) {k k' : K}
    (ne : k ≠ k') : ¬ (exclShown kind stored o k ∧ exclShown kind stored o k') :=
  fun h => ne (h.1.2.symm.trans h.2.2)

/-- Additive: adding the new kind hides nothing; the old kind is taken
away later, as its own step, or never. -/
theorem additive_add_hides_nothing (kinds : O → K → Prop) (stored : O → K → Prop)
    (o : O) (k' : K) (x : O) (k : K) (h : addShown kinds stored x k) :
    addShown (fun y c => kinds y c ∨ (y = o ∧ c = k')) stored x k :=
  ⟨h.1, Or.inl h.2⟩

/-- Additive: there IS a state that shows both. -/
theorem additive_can_show_both (o : O) (k k' : K) :
    addShown (fun _ c => c = k ∨ c = k') (fun _ _ => True) o k ∧
    addShown (fun _ c => c = k ∨ c = k') (fun _ _ => True) o k' :=
  ⟨⟨trivial, Or.inl rfl⟩, ⟨trivial, Or.inr rfl⟩⟩

end Exclusivity
