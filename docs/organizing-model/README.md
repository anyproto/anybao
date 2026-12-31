# The organizing model

Quint models and Lean proofs behind `docs/organizing-principles.md`
§2.3 and §7.6 and `docs/organizing-concept.md` P4, P6, P8 (ADR-039 D2,
D4). Summaries: `reports/formal-model.md` (round 1),
`reports/formal-model-2.md` (round 2).

- `organizing.qnt`: objects, collections, properties, values; nested
  against flat + atomic (modules `nested`, `flat`, `reports`,
  `sharing`, `guarded`). Start state:
  Clients › Enterprise › Key, Projects, an atomic Due; 3 objects, 6
  collections, 5 properties.
- `context.qnt`: the Main Context page seeded from two devices (round
  1: the unconditional seed against the conditional one).
- `heal.qnt`: the conditional seed plus the heal rule for doubled
  headings, 2 and 3 devices.
- `lean/`: proofs for any number of objects and collections.
- `results*.txt`: the verdicts with the shortest counterexamples, as
  last run (2026-12-31).
- `run_*.py`: rerun every check (they write `logs/` and `itf/` beside
  themselves).

Run, from the repo root (the dev shell has `quint`):

    nix develop -c sh -c "cd docs/organizing-model && python3 run_all.py && python3 run_context.py"

Bounds of `run_all.py`: every sequence of up to 4 actions, TLC
exhaustive. The server facts the model encodes were observed on a rig:
`reports/nesting-semantics.md`.

Run one check at a time. `quint verify` starts an Apalache server on
port 8822, so two checks at once collide (a second port can be given
with `--server-endpoint localhost:8833`; `run_heal.py` reads it from
`APALACHE`), and each TLC process takes up to 8 GB of heap plus 24
worker stacks.

## The heal rule for doubled Main Context headings (`heal.qnt`)

    nix develop -c sh -c "cd docs/organizing-model && python3 run_heal.py"

One check by hand:

    quint verify heal.qnt --main heal --backend tlc --init initImpl --step step --invariant neverZero

`--init` picks the rule: `initImpl` (as implemented in
`_heal_context`), `initFirst` (first copy stays, later copies deleted
only when empty), `initFirstAll` (first copy stays, every later copy
deleted: the proposed rule). `run_heal.py` writes `heal3.qnt` (3
devices, one heading) and `heal3w.qnt` (3 devices, two headings; too
large to finish in minutes, not run) from `heal.qnt`. Environment:
`MODS=heal,heal3`, `INITS=…`, `INVS=…`, `OUT=<file>`, and
`python3 run_heal.py render` rebuilds the result file from `logs/` and
`itf/`.

Invariants: `linesKept` (no line is ever deleted), `neverZero` (a
heading never has zero copies), `lineInSection` (a line stays under a
copy of its heading), `healIdempotent`, `endSafe` (healing the fully
synced page gives a safe page), `noEmptyDouble` and `noDouble` (once
every device holds the same page and heal has nothing to do, no empty
duplicate / no duplicate is left). TLC explores the whole reachable
state space, with no step bound; the bound is 2 headings and 2 lines
(2 devices) or 1 heading and 2 lines (3 devices). Results:
`results-heal.txt`.

## Shared-space rules and field sharing (`sharing2.qnt`)

    nix develop -c sh -c "cd docs/organizing-model && python3 run_sharing.py"

`fieldsharing` is round 1's `sharing` module restructured so that it
exports to TLA+ (now exhaustive). `nowinner` models rule conflicts in
a shared space: each member has a replica, a rule line is a
last-writer-wins register merged per line; `initLww2` is the observed
behaviour, `initAsk2` / `initAsk3` bao's show-and-ask protocol with 2
and 3 members. One check by hand:

    quint verify sharing2.qnt --main nowinner --backend tlc --init initAsk3 --step step --invariant noSilentWinnerAfterTurn

Whole state space, no step bound (679 states for 2 members, 524,134
for 3). Results: `results-sharing.txt`.

## The nesting guard (`organizing.qnt`, module `guarded`)

    nix develop -c sh -c "cd docs/organizing-model && python3 run_guard.py"

The nested model with the any@v1 `confirm=<n>` interlock and
`remove_from_collection` keeping the parent. `init` = bao only, as
implemented; `initUi` = bao plus unguarded user actions in the app;
`initFix` / `initUiFix` = the proposed confirm value that repeats the
per-collection counts. One check by hand:

    quint verify organizing.qnt --main guarded --backend tlc --init init --step go --invariant guardSound

Every sequence of up to 4 calls (about 792,000 states). Results:
`results-guard.txt`, which also lists the checks that were not run.

## Lean proofs (`lean/`), any number of objects and collections

    cd docs/organizing-model/lean && nix shell nixpkgs#lean4 -c lake build

Core Lean 4 (4.37.1), no Mathlib, no `sorry`; expected output `Build
completed successfully (9 jobs).`

- `OrganizingModel/Coherence.lean`: flat + atomic with the two
  conventions keeps "every member of the narrower collection is a
  member of the wider" (`coherent_invariant`). One unguarded UI
  filing, an unchecked pair, or a sync merge breaks it
  (`ui_assign_breaks`, `ui_unassign_breaks`,
  `unchecked_record_breaks`, `merge_breaks`). Deleting the middle of a
  chain drops the outer pair (`delete_middle_drops_chain`).
  Server-side implied membership makes it hold with no convention
  (`implied_always_coherent`).
- `OrganizingModel/Exclusivity.lean`: one object, one type against
  additive collections ("the kind changes later", "one thing is two
  kinds").
