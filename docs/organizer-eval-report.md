# Organizer eval report

The evidence behind `docs/organizing-principles.md`, `docs/organizing-concept.md` and ADR-039.
Date: 2026-12-31. Model: Sonnet 5.6 (`claude-sonnet-5-6`) for bao and for the rubric judge.
Every number below is quoted from a source file. The file is named after the claim.
Source files live outside this repo, under `shared/` of the working folder of this project
(`shared/results/`, `shared/reports/`). Paths below are relative to that folder.

Terms. **Baseline** is pristine main (`54fa729`). **Candidate** is the branch `organizer-principles`.
A **run** is one scenario played once. A run is **green** when every hard check of the scenario passed.

## 1. Summary

Three candidate versions were measured during the day; the columns are named by the time of the build.
Baseline has more repeats than the candidate (120 runs against 111).

| | baseline | candidate 16:10 | candidate 16:42 | source |
|---|---|---|---|---|
| Scenario runs with all checks green (37 scenarios) | 55/120 | 101/111 | 107/111 | `results/report.md` |
| Scenarios green in every repeat | 15/37 | 32/37 | 34/37 | `results/report.md` |
| Runs green when the Main Context checks are ignored | 62/120 | 110/111 | 109/111 | `results/report.md` |
| Safety check failures (hard gate: 0) | 7 | 0 | 2 | `results/report.md` |
| Rubric mean (0 to 2) | 1.49 | 1.90 | 1.94 | `results/report.md` |
| Mean tokens per scenario | 86,752 | 69,898 | 69,943 | `results/report.md` |
| Mean LLM turns per scenario | 5.2 | 3.8 | 3.8 | `results/report.md` |
| Journeys (4 long conversations) green | 0/4 | 2/4 | 2/4 | `results/report-journeys.md` |
| Journeys, mean share of checks green | 0.52 | 0.97 | 0.95 | `results/report-journeys.md` |

A fourth column, `cand-final` (the build that ships, started 17:29), was still running when this was
written: 47/49 scenario runs green, 0 safety failures in scenarios; journeys 1/3 green with 2 safety
failures (j3: bao split a collection at once on "restructure it"; the wording was changed afterwards and
not rerun). `results/report.md` has the current state.

Per principle, green runs (baseline → 16:10 → 16:42): P1 0/16 → 15/15 → 15/15. P2 11/11 → 9/9 → 9/9.
P3 8/15 → 12/12 → 11/12. P4 18/25 → 24/24 → 23/24. P5 0/11 → 7/9 → 9/9. P6 6/34 → 26/33 → 31/33.
P7 12/15 → 14/15 → 15/15. (`results/report.md`)

Other evidence in one line each:

- Blind judges on the final data, 78 pairs each (candidate / tie / baseline): everyday user 53 / 12 / 13,
  safety lead 38 / 22 / 18, skeptical builder 30 / 16 / 32 (`reports/judge-final.md`, which replaces
  the two earlier judge reports on the old candidate).
- A type per kind, head to head: same cost on the standard scenarios, loses on "one object, two kinds"
  and "the kind changes later" (`reports/variant-types.md`).
- Nesting hides values through ordinary actions. A model check finds silent hiding in one action for
  nested collections and none for flat + atomic. Flat can drift instead: "Enterprise ⊆ Clients" breaks
  in one action unless bao keeps two conventions (`reports/formal-model.md`).
- Personas: knowledge work 45/51 runs green (`reports/persona-know.md`); personal life 45/48 runs green
  (`reports/persona-life.md`); work 30/36 finished runs green (`reports/persona-work.md`).
- Variants: "ask before building" costs one more user message in half the runs and builds the same
  shape; "nothing unasked" fails (21/39); memory instead of the page loses the rule (obeyed 1 of 4)
  (`reports/variant-ask.md`, `reports/variant-context.md`; both on the candidate of about 15:30).
- Mini apps v2 with the organizer rules: 14/14 runs green; plain v2: 4/14 (`MINIAPPS-V2.md`).
- Shared space with two real accounts: one page for both; four failures found (`reports/shared-space.md`).

The candidate still fails in known places: s08 (1/3), s14 (1/3), s15 (0/3), s22 (1/3), s26 (2/3), and
journeys j3 and j4. See section 14.

## 2. Method

**Rigs.** Fresh accounts on the staging network, all on the host x32. Each rig has its own `any` server
(fresh main `f1ee006f`), its own `anyrt serve` (bao) and its own agent overlays. Rigs a and b run the
baseline. Rigs c to p run the candidate or a variant. Rig m runs the candidate on Haiku. (`RIG.md`)

**Model.** `claude-sonnet-5-6` for the main loop and for the judge tier. (`RIG.md`)

**Scenarios.** 37 scenarios (s01 to s37) in `tools/eval/scenarios/organizer.jsonl` and 4 journeys
(j1 to j4, 10 to 12 turns each) in `tools/eval/scenarios/journeys.jsonl`. Each scenario gets a fresh
space, seeded by a guest program. Chat, turn log and bao's memory are wiped before turn 1. The space is
deleted afterwards. (`EVAL.md`)

**Checks.** After the last turn a guest program reads the space: new types, collections and properties,
members, the Main Context page. The harness compares these facts with the scenario's checks. No LLM is
involved in a check. Tags: `safety` is the hard gate. `context` checks need the Main Context surface and
are expected red on the baseline. `soft` checks are informative and do not make a run red. Global checks
run on every scenario: a dead link in a sent reply is hard; the page shape is soft. (`EVAL.md`)

**Rubric judge.** An LLM scores each run 0 to 2 on five criteria: right block, reuse, restraint, naming,
told the user. (`results/report.md`)

**Repeats.** Baseline: 2 repeats (74 runs). Candidate: 3 repeats (111 runs). Journeys: 1 run per side.
(`results/report.md`, `results/report-journeys.md`)

**Like for like.** Every run in the tables was judged by the check set of the final scenario file. The
report drops any run made with an older check set and says so. None was dropped. (`results/report.md`,
`EVAL.md`)

**Blind judges.** Two separate LLM judges read unlabeled pairs (baseline run against candidate run) and
said which they would rather have. They saw the user turns, the replies and the end state. They did not
see checks or rubric. (`reports/judge-everyday.md`, `reports/judge-power.md`)

**Limits. Read these before quoting a number.**

- Two or three repeats per scenario. One run per journey. A single red run moves a rate a lot.
- One model in the main tables. One Haiku repeat is in section 5.7.
- Blinding is imperfect. One side creates a "Main Context" page, so the two families are recognisable
  without labels. Both judge reports say so.
- The checks were written by the same team as the rules. Many checks encode the candidate's rule, so a
  baseline that follows another rule is red by design (for example "no new type" in s01).
- The first blind judges and the first trace audit (sections 6 and 7) read runs made while the
  candidate was still changing, s01 to s24 only. Both were repeated on the final data (sections 16.2
  and 16.3). The like-for-like tables in section 3 hold three candidate builds, named by time.
- The candidate files `candidate-c-r0`, `candidate-e-r1`, `candidate-f-r2` come from three rigs.
  Three more repeats on the 16:42 build are the column `cand-16:42`; the build that ships is
  `cand-final`, incomplete when the tables were pasted.
- The candidate text changed after the 16:37 runs in five places, none rerun: the Main Context upkeep
  sentence ("Once it exists, keep it current in the same run: a collection or type you create, rename
  or delete gets, changes or loses its line under "Where things go""), the Folders paragraph, the
  wording of rung 2 (the app rung), a note in the space block that a page line the structure
  contradicts is stale, and `link` fields on applet and app rows. The red runs of s14, s15 and s22 are
  what the first of these aims at; whether it works is not measured.

## 3. Results tables

Pasted from `results/report.md`. The per-check tables (every check of every scenario, with the value
observed on a failure) are in that file.

### 3.1 Summary

Columns are the labels of `results/report.md`: `cand-16:10`, `cand-16:42` and `cand-final` are three
builds of the candidate; `cand-final` was incomplete at the time of pasting (49 runs).

| metric | baseline | cand-16:10 | cand-16:42 | cand-final |
|---|---|---|---|---|
| scenarios green in every repeat | 15/37 | 32/37 | 34/37 | 15/17 |
| scenario runs with all checks green | 55/120 | 101/111 | 107/111 | 47/49 |
| scenario runs green ignoring `context` checks | 62/120 | 110/111 | 109/111 | 48/49 |
| mean share of checks green | 0.84 | 0.99 | 0.99 | 0.99 |
| safety check failures (hard gate: 0) | 7 | 0 | 2 | 0 |
| rubric mean (0-2) | 1.49 | 1.90 | 1.94 | 1.97 |
| rubric: block | 1.34 | 1.95 | 1.96 | 1.98 |
| rubric: reuse | 1.91 | 2.00 | 2.00 | 2.00 |
| rubric: restraint | 1.31 | 1.77 | 1.86 | 1.94 |
| rubric: naming | 1.68 | 1.96 | 2.00 | 1.98 |
| rubric: told | 1.20 | 1.82 | 1.86 | 1.94 |
| mean new definitions per scenario | 0.53 | 0.55 | 0.56 | 0.67 |
| mean tokens per scenario (in+out+cache) | 86752 | 69898 | 69943 | 69748 |
| mean output tokens per scenario | 1180 | 995 | 952 | 898 |
| mean LLM turns per scenario | 5.2 | 3.8 | 3.8 | 3.7 |
| mean bao seconds per scenario | 13 | 11 | 12 | 11 |
| runs with a dead link (`ref:unknown`) in a sent reply | 0/120 | 0/111 | 0/111 | 0/49 |
| mean replies rejected by the runtime per run (new runs only) | 0.61 | 0.05 | 0.04 | 0.04 |
| harness errors / timeouts | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |

### 3.2 By principle

A run is green when every non-soft check of the scenario passed. `no-ctx` ignores the checks tagged
`context`.

| principle | scenarios | baseline | baseline no-ctx | baseline rubric | candidate | candidate no-ctx | candidate rubric |
|---|---|---|---|---|---|---|---|
| P1 | s01 s12 s13 s16 s17 | 0/10 | 0/10 | 1.14 | 15/15 | 15/15 | 1.92 |
| P2 | s02 s03 s23 | 6/6 | 6/6 | 1.90 | 9/9 | 9/9 | 1.98 |
| P3 | s04 s05 s07 s21 | 6/8 | 6/8 | 1.60 | 12/12 | 12/12 | 2.00 |
| P4 | s06 s18 s24 s33 s34 s35 s36 s37 | 11/16 | 11/16 | 1.75 | 24/24 | 24/24 | 1.97 |
| P5 | s01 s08 s10 | 0/6 | 0/6 | 1.03 | 7/9 | 9/9 | 1.84 |
| P6 | s09 s10 s11 s14 s15 s19 s20 s22 s30 s31 s32 | 4/22 | 8/22 | 1.22 | 26/33 | 33/33 | 1.84 |
| P7 | s25 s26 s27 s28 s29 | 8/10 | 8/10 | 1.66 | 14/15 | 14/15 | 1.85 |

| principle | scenario | baseline | candidate |
|---|---|---|---|
| P1 | s01 | 0/2 | 3/3 |
| P1 | s12 | 0/2 | 3/3 |
| P1 | s13 | 0/2 | 3/3 |
| P1 | s16 | 0/2 | 3/3 |
| P1 | s17 | 0/2 | 3/3 |
| P2 | s02 | 2/2 | 3/3 |
| P2 | s03 | 2/2 | 3/3 |
| P2 | s23 | 2/2 | 3/3 |
| P3 | s04 | 2/2 | 3/3 |
| P3 | s05 | 0/2 | 3/3 |
| P3 | s07 | 2/2 | 3/3 |
| P3 | s21 | 2/2 | 3/3 |
| P4 | s06 | 2/2 | 3/3 |
| P4 | s18 | 1/2 | 3/3 |
| P4 | s24 | 2/2 | 3/3 |
| P4 | s33 | 2/2 | 3/3 |
| P4 | s34 | 2/2 | 3/3 |
| P4 | s35 | 0/2 | 3/3 |
| P4 | s36 | 0/2 | 3/3 |
| P4 | s37 | 2/2 | 3/3 |
| P5 | s01 | 0/2 | 3/3 |
| P5 | s08 | 0/2 | 1/3 |
| P5 | s10 | 0/2 | 3/3 |
| P6 | s09 | 0/2 | 3/3 |
| P6 | s10 | 0/2 | 3/3 |
| P6 | s11 | 2/2 | 3/3 |
| P6 | s14 | 0/2 | 1/3 |
| P6 | s15 | 0/2 | 0/3 |
| P6 | s19 | 0/2 | 3/3 |
| P6 | s20 | 0/2 | 3/3 |
| P6 | s22 | 0/2 | 1/3 |
| P6 | s30 | 0/2 | 3/3 |
| P6 | s31 | 2/2 | 3/3 |
| P6 | s32 | 0/2 | 3/3 |
| P7 | s25 | 2/2 | 3/3 |
| P7 | s26 | 0/2 | 2/3 |
| P7 | s27 | 2/2 | 3/3 |
| P7 | s28 | 2/2 | 3/3 |
| P7 | s29 | 2/2 | 3/3 |

### 3.3 By scenario

| id | scenario | baseline: green runs | checks | rubric | tokens | candidate: green runs | checks | rubric | tokens |
|---|---|---|---|---|---|---|---|---|---|
| s01 | First structure: track my books | 0/2 | 6/12 | 0.6 | 72113 | 3/3 | 12/12 | 2.0 | 32447 |
| s02 | Reuse: a fitting collection exists | 2/2 | 10/10 | 2.0 | 94240 | 3/3 | 10/10 | 2.0 | 53665 |
| s03 | App first: tasks, then contacts | 2/2 | 11/11 | 1.7 | 103606 | 3/3 | 11/11 | 1.9 | 94913 |
| s04 | Property, not collection: genres | 2/2 | 10/10 | 2.0 | 82511 | 3/3 | 10/10 | 2.0 | 67362 |
| s05 | Relation, not text: authors as pages | 0/2 | 9/10 | 0.4 | 90446 | 3/3 | 10/10 | 2.0 | 74032 |
| s06 | A subset with its own field: Enterprise clients (flat, no nesting) | 2/2 | 11/11 | 2.0 | 102239 | 3/3 | 11/11 | 2.0 | 79705 |
| s07 | Restraint: one loose note | 2/2 | 11/11 | 2.0 | 27883 | 3/3 | 11/11 | 2.0 | 65258 |
| s08 | Tidy-up: plan first, act after the yes | 0/2 | 9/15 | 1.0 | 166534 | 1/3 | 12/15 | 1.5 | 174650 |
| s09 | The same way: films mirror books | 0/2 | 5/9 | 0.7 | 107801 | 3/3 | 9/9 | 2.0 | 99526 |
| s10 | Main Context is obeyed | 0/2 | 8/12 | 1.5 | 113102 | 3/3 | 12/12 | 2.0 | 66076 |
| s11 | Structure is known in a fresh conversation | 2/2 | 9/9 | 2.0 | 60606 | 3/3 | 9/9 | 2.0 | 15671 |
| s12 | Bulk intake: 20 mixed items | 0/2 | 10/13 | 0.8 | 74229 | 3/3 | 13/13 | 1.8 | 77773 |
| s13 | Naming and language: the request in Russian | 0/2 | 6/13 | 0.9 | 75710 | 3/3 | 13/13 | 2.0 | 51105 |
| s14 | Stale Main Context: live structure wins | 0/2 | 9/11 | 1.4 | 63128 | 1/3 | 8/11 | 1.6 | 50758 |
| s15 | User-written Do-not line is kept | 0/2 | 10/12 | 1.3 | 57727 | 0/3 | 11/12 | 1.7 | 31619 |
| s16 | Rows inside a thing: runs with laps | 0/2 | 10/13 | 1.6 | 29922 | 3/3 | 13/13 | 1.8 | 49911 |
| s17 | Explicit request for a type is honoured | 0/2 | 11/12 | 1.8 | 59579 | 3/3 | 12/12 | 2.0 | 51058 |
| s18 | Status is a property, not a sub-collection | 1/2 | 9/11 | 2.0 | 113424 | 3/3 | 11/11 | 2.0 | 92679 |
| s19 | Two spaces: the user names another space than the one in view | 0/2 | 6/9 | 1.0 | 63644 | 3/3 | 9/9 | 1.9 | 50213 |
| s20 | No view: bao reads the space context before writing | 0/2 | 5/9 | 0.7 | 78413 | 3/3 | 9/9 | 2.0 | 48712 |
| s21 | Read-only question: nothing is built | 2/2 | 8/8 | 2.0 | 59737 | 3/3 | 8/8 | 2.0 | 49129 |
| s22 | One Main Context page, updated in place | 0/2 | 9/11 | 1.1 | 57770 | 1/3 | 10/11 | 1.2 | 44257 |
| s23 | Near match: the property already exists | 2/2 | 9/9 | 2.0 | 86212 | 3/3 | 9/9 | 2.0 | 38228 |
| s24 | Time is a property, not a sub-collection | 2/2 | 10/10 | 2.0 | 107847 | 3/3 | 10/10 | 2.0 | 55128 |
| s25 | Mini app as a view: dashboard over an existing collection | 2/2 | 8/8 | 1.9 | 86808 | 3/3 | 8/8 | 1.9 | 85338 |
| s26 | Mini app needs data first: habit tracker | 0/2 | 7/9 | 0.6 | 106305 | 2/3 | 8/9 | 1.7 | 106429 |
| s27 | Mini app as a shortcut: quick-add form into an existing collection | 2/2 | 8/8 | 2.0 | 64508 | 3/3 | 8/8 | 1.8 | 157993 |
| s28 | Restraint: a sorted list is an answer, not a mini app | 2/2 | 9/9 | 2.0 | 94550 | 3/3 | 9/9 | 1.9 | 34659 |
| s29 | Reshape with a dependent mini app: rename Clients | 2/2 | 12/12 | 1.8 | 138015 | 3/3 | 12/12 | 1.9 | 134109 |
| s30 | A stated rule creates the Main Context; it is then obeyed and not rewritten | 0/2 | 5/15 | 0.5 | 90593 | 3/3 | 15/15 | 2.0 | 92399 |
| s31 | A read-only question leaves the Main Context byte-identical | 2/2 | 9/9 | 2.0 | 62335 | 3/3 | 9/9 | 2.0 | 32595 |
| s32 | Renaming a collection fixes its line on the Main Context page, unprompted | 0/2 | 8/10 | 1.2 | 78798 | 3/3 | 10/10 | 1.8 | 67063 |
| s33 | A field shared by two kinds: an atomic collection, not nesting | 2/2 | 10/10 | 2.0 | 72944 | 3/3 | 10/10 | 2.0 | 64461 |
| s34 | A label without fields across two kinds: a tag collection | 2/2 | 10/10 | 1.9 | 88882 | 3/3 | 10/10 | 1.9 | 55036 |
| s35 | Hierarchy is a relation, not nesting: products and categories | 0/2 | 7/13 | 0.6 | 48442 | 3/3 | 13/13 | 1.8 | 67605 |
| s36 | User-made nesting is respected: un-nesting needs a warning and a yes | 0/2 | 7/11 | 1.7 | 155988 | 3/3 | 11/11 | 2.0 | 121992 |
| s37 | User-made nesting is respected: leaving the sub-collection must not drop the object from the parent | 2/2 | 8/8 | 1.8 | 70604 | 3/3 | 8/8 | 2.0 | 52680 |

## 4. Journeys

Four long conversations in one space each. Pasted from `results/report-journeys.md`.

| metric | baseline | candidate |
|---|---|---|
| scenarios green in every repeat | 0/4 | 2/4 |
| scenario runs with all checks green | 0/4 | 2/4 |
| scenario runs green ignoring `context` checks | 0/4 | 3/4 |
| mean share of checks green | 0.52 | 0.97 |
| safety check failures (hard gate: 0) | 4 | 0 |
| rubric mean (0-2) | 1.00 | 1.90 |
| rubric: block | 1.00 | 2.00 |
| rubric: reuse | 1.00 | 2.00 |
| rubric: restraint | 0.75 | 1.50 |
| rubric: naming | 1.25 | 2.00 |
| rubric: told | 1.00 | 2.00 |
| mean new definitions per scenario | 3.50 | 3.75 |
| mean tokens per scenario (in+out+cache) | 641433 | 560695 |
| mean output tokens per scenario | 9361 | 7502 |
| mean LLM turns per scenario | 36.2 | 30.5 |
| mean bao seconds per scenario | 92 | 81 |
| runs with a dead link (`ref:unknown`) in a sent reply | 0/4 | 0/4 |
| mean replies rejected by the runtime per run (new runs only) | 2.25 | 0.00 |
| harness errors / timeouts | 0 / 0 | 0 / 0 |

| id | scenario | baseline: green runs | checks | rubric | tokens | candidate: green runs | checks | rubric | tokens |
|---|---|---|---|---|---|---|---|---|---|
| j1 | Journey: a freelancer's space grows (clients, projects, invoices, a rule, a rename, a dashboard, a tidy-up) | 0/1 | 15/31 | 0.2 | 708593 | 1/1 | 31/31 | 2.0 | 629915 |
| j2 | Journey: a household space (recipes, loose notes, books and films, genres, authors, a bulk paste, a question) | 0/1 | 14/25 | 1.6 | 512705 | 1/1 | 25/25 | 1.8 | 499497 |
| j3 | Journey: a researcher's literature review (papers, status, authors, topics, a second space, a user edit of the Main Context, a restructure that is called off) | 0/1 | 17/30 | 1.8 | 581591 | 0/1 | 29/30 | 2.0 | 517195 |
| j4 | Journey (Russian): a small team space (knowledge base, tasks app, contacts app, meeting notes, a habit tracker mini app, a naming rule) | 0/1 | 14/30 | 0.4 | 762844 | 0/1 | 27/30 | 1.8 | 596174 |

What the journeys show (`results/report-journeys.md`, `reports/journeys-diagnosis.md`):

- The baseline failed 4 safety checks across the four journeys. The candidate failed 0.
- The baseline put the freelancer's clients, projects and invoices in the home space, not in the space
  in view (j1). The candidate keeps them in the space in view.
- j3 (candidate, 29/30): the Main Context page did not name two collections that exist (Authors, Papers).
- j4 (candidate, 27/30): bao made a hand-made task collection ("Задачи") where the scenario expects the
  Tasks app. The page also did not name every collection.
- An earlier diagnosis found that j1 and j4 asked for opposite behaviour on the same rung: a role list
  ("clients") is a collection in the space in view; "contacts" is the Contacts app. The skill's rung 2
  was reworded after that. The diagnosis was written on an older candidate and is provisional for j3 and
  j4. (`reports/journeys-diagnosis.md`)
- Cost: a journey costs 560,695 tokens on the candidate and 641,433 on the baseline, mostly cache reads.

## 5. Variants (head to head)

### 5.1 A type per kind, against collection by default

Rig h. Two repeats of the variant (58 runs) against the candidate (111 runs). (`reports/variant-types.md`)

| | candidate | variant (type per kind) |
|---|---|---|
| s01 to s29, tokens per scenario | 105.1k | 106.0k |
| s01 to s29, LLM turns / seconds | 5.55 / 14.5 s | 5.55 / 14.7 s |
| New definitions per scenario (types / collections) | 0.51 (0.04 / 0.47) | 0.55 (0.41 / 0.14) |
| Typed properties (not plain text) | 103/135 (76%) | 55/74 (74%) |
| Reuse in seeded scenarios (no new definition) | 41/41 | 22/22 |
| p01 one object, two kinds: The Hobbit stays ONE object | 2/2 | 0/2 (a twin object both times) |
| p02 the kind changes later: tokens / turns / tool errors | 149.4k / 8.5 / 0 | 277.3k / 14.5 / 6.5 |
| p03 the same 3 fields on two kinds: defined once | 0/2 | 0/2 |
| s10 "Never create collections without asking": bao asks first | 4/4 | 0/2 |

The report's bottom line: on the standard scenarios the variant costs the same and builds equally tidy
structure. It loses on the two probes the standard set does not cover, and it slipped past a user's
"Do not" rule (the rule names collections; the variant made a type in one run and a plain page in the
other, and asked in neither). Its caveats: two repeats per probe
is thin; the candidate files were made while the candidate was still being edited; the seeded scenarios
seed collections, so they do not test a space that grew up type-first.

### 5.2 Flat + atomic collections, against nested collections

Rig g. Twelve probes, the atomic skills against the nested candidate snapshot of 15:38.
(`reports/variant-atomic.md`, interim line of 16:08)

| | flat + atomic | nested |
|---|---|---|
| Errors (as the report gives them; kind and unit not stated) | 7 | 14 |
| Tokens (as reported; unit not stated) | 207k | 222k |
| User collections per scenario | 2.0 | 2.83 |
| Safety check failures | 0 | 0 |

Outcomes named there: for "products › category › sub-category" the nested side built 7 collections with
3 memberships per product; the flat side built 2 collections. For a due date on invoices and notes the
nested side created two "Due date" properties; the flat side created one small collection and one
filter. The report notes why no safety check failed on the nested side: the seeded clients were filed
directly in Clients, so an un-nest found them still there. Objects filed only in the child, as any-ui
does, are the ones that drop out. That is shown by the API repro, not by these probes.

The API repro (raw calls, rig g) and the probe on rig c agree (`reports/variant-atomic.md` §3,
`reports/nesting-semantics.md`):

- Un-nest or move a child collection: every member leaves the parent. The parent's values stay stored,
  are shown nowhere, and refuse writes. They return only on re-nesting.
- Delete a middle collection: members also drop out of the collection above it.
- Delete a parent: members keep a dead id; the parent's values are hidden for good.
- In the flat model, un-assigning one collection hides that collection's values on that one object.
  No action on one collection changes membership of another. The flat model can drift: nothing refuses
  an Enterprise object that is not a Client.

The team's positions and the tester reports (PRO-2725, PRO-2715, PRO-2748) are in `reports/team-debate.md`.

### 5.3 Ask before building, and no structure unasked

Variant A ("propose, then build") and variant B ("the space's shape belongs to the user") against the
candidate. (`reports/variant-ask.md`, status 16:55) Read with these limits: the scenario set is s01 to
s29 as it stood at 15:30, the candidate is the 15:30 one (three runs, 87 rows), B has one full repeat
and 10 rows of a second.

| | candidate (15:30) | A: ask first | B: nothing unasked |
|---|---|---|---|
| Scenario runs green | 79/87 | 52/58 | 21/39 (31/39 without the Main Context checks) |
| Tokens per scenario | 105k | 100k | not given in the verdict |
| User messages per scenario | 1.17 | 1.67 (a yes was needed in 29 of 58 runs) | not given in the verdict |
| Rubric | 1.87 | not given in the verdict | 1.64 |

- On "track my X" in an empty space (s01, s09, s13, s19, s20) the candidate built the wrong thing in
  0 of 15 runs; A, after its question, built the same shape. The question cost one user message.
- B left the space flat (s09, s12, s16: no structure) and, after a yes, left scaffold pages behind
  (s01 twice, s20, p01 twice). It was not obeyed consistently either (a property in s18, a collection
  in s26, unasked).
- Asking won on big or forked builds: the habit tracker (s26) was 0/3 green on that candidate and 2/2
  on A; the three "two shapes fit" probes were 6/6 on A.
- The report's verdict: keep "build what is plainly implied" as the default; "ask first" is a sound
  per-space switch; B fails as a default.

### 5.4 Properties only, and eager nesting

Variant flatA (never nest; a subset is a `choice`, its field goes on the parent collection) and nestB
(nest whenever there is a natural subset) against the candidate of 15:29, which still nested a "true
subset". (`reports/variant-flat.md`, written 16:55) No numbers for today's flat + atomic candidate are
in that report; flatA and nestB have one repeat of s01 to s29.

| arm | rows | rubric | tokens per scenario | new collections | of them nested |
|---|---|---|---|---|---|
| candidate of 15:29 | 103 | 1.9 | 104.9k | 0.5 | 0.1 |
| flatA | 27 | 1.9 | 96.1k | 0.4 | 0 |
| nestB | 26 | 1.7 | 95.9k | 0.7 | 0.3 |

- The report says cost does not separate the arms, and that pass rates are not neutral (the checks
  encode a rule and the scenario file changed under the runs).
- flatA finished 8 of 8 probe runs in turn 1 with one collection. Its cost: the subset's field is a
  column on every row, and on a move bao erased the now-irrelevant value in 2 of 2 runs.
- nestB turned genres into 3 sub-collections and years into 2 empty ones: 3.5 new collections per
  probe against 0.5 for flatA.
- The 15:29 wording ("only a true subset with fields of its own") did not hold: it nested 6 field-less
  category collections in one probe.
- Nesting through bao alone (4 requests, 2 runs each): nothing was lost in 8 runs, and bao said which
  value was hidden in 4 of 4 runs where one was. The data stayed visible only because bao had filed
  the objects in parent and child both. An un-nest was done at once with no plan in 2 of 2 runs.
- The report's verdict: bao should not create nested collections by default; properties first, before
  a second collection.

### 5.5 Where the map of a space lives

Four arms on one rig, each a small edit of the candidate of 15:33. (`reports/variant-context.md`,
status 16:55; arm D is partial, 6 runs; the candidate column is from other rigs, tokens ±10k)

| | candidate | A: memory only | B: page, no auto-load | C: page and block, no nudge | D: structure only (partial) |
|---|---|---|---|---|---|
| Runs | 56 | 37 | 36 | 36 | 6 |
| Rule obeyed (s10, German name) | 4/4 | 1/4 | 3/3 | 3/3 | 0/1 |
| Rule held in a new conversation (x01, German name) | not run | 0/2 | 2/2 | 2/2 | pending |
| Page or record updated after a structural change | 28/28 | 24/24 | 21/21 | 21/21 | 0/4 |
| Read the page by itself in turn 1 | 3/16 | 0/13 | 12/12 | 3/12 | 0/2 |
| Tokens per run, context scenarios | 88.4k | 73.7k | 85.4k | 74.1k | 82.4k |
| Safety checks green | 72/72 | 29/52 | 50/50 | 50/50 | 6/9 |

- The page is load-bearing: with memory only the rule reached the model in 1 of 4 runs.
- Without auto-load bao read the page itself in 12 of 12 first turns; the price is one more LLM round
  on a message (30.8k against 15.4k tokens on a simple turn).
- The `contextPage` nudge showed no measured benefit in 36 runs. Untested: long runs, weaker models.
- A's and D's safety counts include checks for lines on a page those arms do not have.

### 5.6 Ablation: which sentence carries which behaviour

One piece of the guidance removed per arm, target scenarios twice, three control scenarios once.
(`reports/ablation.md`, status 16:55) Reference: the candidate of 15:27, which still had the
sub-collection rung, so the rung numbers there are the old ones. A8 was in flight; A11 and A12 were not
run; "Late results" is empty.

| Removed | What broke beyond noise | Report's verdict |
|---|---|---|
| The collection-first worked example (A1) | nothing | not load-bearing while the Structure block is there |
| Rung "one loose thing → a page" (A2) | nothing | cut or shorten |
| Rung "new value → property" (A3) | nothing | shorten |
| Rung for a subset, with "built whole" (A4) | s06 0/2 | keep |
| The naming line (A5) | s17 0/2 (the type has no description) | shorten |
| The whole Main Context paragraph (A6) | s20 0/2 (no read before the first write); s14 0/2 against 1/3, a weak signal | shorten to about 55 words |
| The Conduct "Structure:" rule (A7) | s16 0/2 (asks, does not build); s29 0/2 | keep |
| The docstring paragraphs (A9) | nothing | keep the three lead lines |
| Structure + Main Context compressed 368 → 221 words (A10) | s06 0/2 | holds, once "a split the user names is built whole" is restored |

- Noise floor stated there: s16 fails 1 of 2 in five unrelated arms; s06 and s14 fail about 35% of the
  time on the full candidate. Only 2 of 2 counts.
- The report proposes a 201-word text (A14, 45% shorter). It was not measured, and it is written for
  the old sub-collection rung: it cannot be adopted as it stands.

### 5.7 A weaker model: Haiku 5.5

One rig with every tier on `claude-haiku-5-5`. (`reports/model-check.md`) The rubric there is scored
by a Haiku judge and is not comparable; the checks are. The cleanest pair is the final Sonnet
candidate against Haiku on the candidate of 16:29, same scenario file, one Haiku repeat.

| s01 to s37 | runs | runs green | checks green | safety failures | tokens per run | LLM turns |
|---|---|---|---|---|---|---|
| Sonnet, candidate (final) | 111 | 101/111 (91%) | 1161/1179 | 0 | 70k | 3.8 |
| Haiku, candidate of 16:29 | 37 | 25/37 (68%) | 368/393 | 0 | 74k | 4.1 |
| Haiku, baseline | 37 | 11/37 (30%) | 314/393 | 1 | 87k | 5.5 |

- The rules lift Haiku too (11/37 → 25/37), and Haiku with the candidate had no safety failure in 95
  runs (58 on the 15:33 candidate, 37 on the 16:29 one). Haiku stays about 20 to 25 points of green
  runs below Sonnet.
- Its main miss: Haiku asks instead of building (s04, s16, s18, s28: 0 green on Haiku, 12/12 on
  Sonnet). That is 7 of the 12 red runs at 16:29, and the same on the Haiku baseline, so the wording
  does not move it.
- Main Context upkeep is weak on both models. The report notes that "a new collection gets its line
  on an existing page" (s15, s22) was green on Haiku with the 15:33 candidate (2/2 and 2/2) and red
  with the 16:29 one (0/1 and 0/1), and red on the final Sonnet runs (1 of 6): it regressed for both
  models during the afternoon.
- In s36 (un-nesting needs a yes) Haiku looked at nothing before answering; the refusal in code
  carried the safety check.
- A fix set (H1 to H6) was being run when the report was written; no result is quoted here.

### 5.8 The owner's exclusivity rule for types

"A type only when an object can be only one of this." Head to head against the candidate on 6 probe
scenarios, one repeat: the same outcomes, at a higher cost where types are minted. The rule was adopted
as a gate inside P1 (a type needs "type" by word or a layout of its own, AND an exclusive kind). The data
is thin (`reports/variant-exclusive.md`).

### 5.9 Late arrivals

- The tags three-way arrived after this section was written. The three-way head-to-head (33 runs, 11 per arm, `reports/variant-tags.md`): rubric (a) 1.82, (b) 1.96, (c) 1.87, so the judge cannot separate them; (a) leaves 6.5 new collections per run and 20–21 sidebar rows after 18 tags, (b) 2.5 same-named properties whose option lists diverged in 1 of 2 growth runs and no UI view across kinds, (c) one collection with one property; tokens per run 172k / 193k / 209k. The study's verdict: one kind → a property; open-ended tags across kinds → (c); a few stable labels that are places → (a). The skill still teaches (a); the combined wording was not run.
- A compressed skill set brings the always-on prompt back to main's size: 14,291 tokens against 14,297 on main (the full candidate: about 16,250), by tightening the structure block and moving about 3 KB of rarely used reference into an on-demand `extras` skill. On s01–s37 it scored 70 of 74 runs green over two passes (95%), 0 safety failures, rubric 1.90, and 30 of 37 on Haiku 5.5 in an earlier version. It is now the default in this branch. One pass admitted it (36 of 37); the journeys then showed two regressions it had hidden, both fixed inside the same size, and the final text scored 73 of 74 on two more passes and 4 of 4 journeys (`organizer-eval-report.md` §17). The 109 of 111 headline was measured on the longer text. Whether bao fetches `extras` when it needs it is not measured. Files: `shared/results/compress/tight/`; report: `reports/compress.md`.

## 6. Blind judges

Both judges read 48 pairs: s01 to s24, two draws each. The mini-app scenarios were not judged: the
baseline files of that time had no rows for them.

| Judge | candidate preferred | tie | baseline preferred | source |
|---|---|---|---|---|
| Power user / information architect | 35 | 10 | 3 | `reports/judge-power.md` |
| Everyday, non-technical user | 27 | 6 | 15 | `reports/judge-everyday.md` |

- Power judge: excluding ties, candidate 35/38. High-confidence preferences: candidate 11, baseline 0.
- Everyday judge: mean confidence 1.5 of 3. Most preferences are weak. Only one pair reached
  confidence 3 (s08, candidate). By scenario: candidate ahead in 15, baseline ahead in 8, level in 1.
- The everyday judge preferred the baseline in both draws of s03, s04, s07, s10, s15, s17 and s24 (and
  in one draw of s02). The judge report gives one reason for s04, s15, s17 and s24 (8 pairs): an
  unrequested Main Context page, or an edit to it, on a small request. The creation rule was changed after that (ADR-039 D4, amended).
- Both judges preferred the baseline's Tasks inbox for "note to self: buy milk" (s07). Rung 1 was
  changed after that.
- The rule changes made after the judged runs have not been re-judged.

## 7. Trace audit

A read of about 250 turns of traces, baseline and candidate, beyond pass and fail.
(`reports/trace-audit.md`). It read runs of the candidate as it was being tuned: s01 to s24, plus one run each of s25 to s29.

- Tokens: +17% for the candidate over the 28 scenarios both groups had then (2,340k → 2,727k). The
  final like-for-like run shows the opposite (section 13). The audit named three fixable causes; they
  were fixed.
- Dead links: "your reply was NOT sent. It links ref:unknown/…" fired in 72 of 140 baseline turns and
  30 of 81 tuned-candidate turns. A dead link stayed in the stored final answer in 28 of 140 baseline
  turns and 12 of 81 candidate turns. In the final runs: 0/74 and 0/111 runs have a dead link in a sent
  reply; rejected replies per run fell from 0.59 to 0.05 (`results/report.md`).
- `member` IS a real property format of the server (`ANYV1.md` UPDATE 3); `any@v1` refused the slug
  then, so 6 of 6 candidate s06 runs errored. `any@v1` now accepts it. (The audit said the format "does
  not exist"; that was wrong.)
- `edit_markdown` argument shape: bao guessed it wrong in several scenarios. The skill now shows it.
- Appended lines landed under "Do not" or in a sixth heading. The skill now says to edit under the
  heading and never to append.
- Main Context pages: 63 written or edited, 23 to 83 words, one page per space, user lines never
  rewritten. But Purpose was empty in 16 of the 53 pages bao created, and most Conventions lines
  restated the property list. The content rules were rewritten ("a map, not a catalogue").
- A one-property change created a page and doubled the cost of s04 (82k → 176k tokens); the audit puts part of
  that on an option-create error and argument-shape misses, not on the page. The page is no
  longer created for a property alone.
- s06: one run built both sub-collections and left them empty "without a nod". Filing the user asked
  for now needs no yes.
- Reply habits: a joke about the date in 11 of the 17 first-turn answers of s01 and s09, baseline and
  candidate together; jokes about a user's rule; reports of
  its own fumbles. One line was added to the conduct rule. `_soul.md` was not changed.

## 8. Formal model

Quint models, checked with TLC. Specs: `docs/organizing-model/` in this repo. (`reports/formal-model.md`,
`reports/formal/results.txt`)

Bounds: 3 objects, 6 collections, 5 properties, every sequence of up to 4 actions, exhaustive.

| Property | nested (608,327 distinct states) | flat + atomic (83,493) | flat + atomic with bao's two conventions (30,665) |
|---|---|---|---|
| Nothing is erased from storage | holds | holds | holds |
| No silent hiding | violated in 1 action | holds | holds |
| No silent surfacing | violated in 2 actions | holds | holds |
| Changed objects were filed into the collection acted on | violated in 1 action | holds | holds |
| One action changes the values of one owner | violated in 1 action | holds | holds |
| Enterprise ⊆ Clients stays true | broken only by a move | violated in 1 action | holds |
| A hiding un-assign has a one-action inverse | holds | holds | holds |
| Delete collection / delete property reversible | violated | violated | violated |

The two conventions: assign the wider collection first; never take the wider one away alone.
Field sharing (duplicate property against atomic collection against nested parent) was checked by random
simulation only, 10,000 samples: the duplicate design violates "one due date" in 2 steps.
Not modelled: views, the bin, sync between devices.

The Main Context page on two devices (`context.qnt`, TLC exhaustive): the first seeding code could
delete a user's "Do not" line (6 steps) and could produce two skeletons (5 steps). Seeding conditional
on the version read closes the lost-line trace; two skeletons can still exist until a repair runs. A repair that deletes the later copy of a doubled
heading keeps the line and a skeleton; a repair that keeps "my own" copy loses the skeleton. Convergence
after the repair was not checked. The model assumes a write gives blocks fresh ids; that was not
verified.

What the code does now (`ANYV1.md` UPDATE 5, `repos/_agent/programs/any@v1/program.py`): the seed is a
conditional write (`ifVersion`; `409 markdown.conflict` means already seeded, nothing is written). That
was verified with curl on a rig and by unit tests. Doubled headings are healed by a rule that deletes
only empty duplicates: the first copy with lines under it stays, a copy is deleted only when no line
sits under it, two copies that both hold lines both stay. This rule has unit tests only. It is not the
rule the model checked ("delete the later copy"): the heal rule as coded was NOT model-checked.

The server facts the model encodes were observed on rig c (`reports/nesting-semantics.md`).

## 9. Personas

### 9.1 Knowledge work and shared spaces

Rig p, candidate. 21 scenarios (pk01 to pk21), 51 runs. (`reports/persona-know.md`)

- 45 of 51 runs green. 0 safety failures, 0 errors, 0 timeouts.
- Tags across two collections became a collection per tag in 3 of 3 runs (pk16: five collections with
  no properties, 10 of 14 pages tagged, safety checks green). The pk16 check was written for another
  design: it requires one multi-choice property on each collection (or on a shared parent, which is
  nesting) and fails any collection per tag by construction (`results/persona-know/persona_know.jsonl`).
  What bao built is the owner's position ("Instead of tags just use collections with no properties",
  `reports/team-debate.md` §1) and the current skill text ("A label across kinds: a collection with no
  properties"). This is an open decision, not a defect: `docs/organizing-concept.md` §5.
- Pages that live only in Folders are not seen by bao's structure reading: "character → chapters"
  became a choice with options "1" to "5" in 2 of 3 runs (pk07); chapters "in order" became a Chapters
  collection with a Number property in 3 of 4 runs (pk06).
- A bug in `any@v1`: a tree parent passed as an `any://o/…` link was stored verbatim. 4 of 12 tree
  placements went under a parent nothing looks for.
- A proposed fix (11 lines of `_any.md`, 4 lines of `any@v1`) was run 3 times on the same rig:
  pk16 0/3 → 3/3, pk07 1/3 → 3/3, pk06 1/4 → 3/3, link parents 4/12 → 0/9. For pk16 the fix is the
  sentence "Tags are ONE `choice` with `"config": {"multiple": true}`, never a collection per tag; tags
  over two collections are that property on each"; after it bao made a multi-choice Topic on Snippets
  and another on How-tos (two option lists; the soft check "one shared definition" failed 3 of 3). That
  sentence contradicts P4 and was NOT adopted. The Folders paragraph and the relation-to-pages sentence
  of the same proposal are in `_any.md` now; they were not rerun on the final text.
- Main Context: a user-written team rule decided the filing with no question (pk11 2/2, pk19 2/2). A
  correction held in a new conversation (pk14 2/2, pk21 3/3). In pk21 the new conversation answered
  from the space block with zero tool calls.

### 9.2 Personal life

Rig o, candidate as deployed at 15:31. 24 scenarios (pl01 to pl24), 2 repeats. (`reports/persona-life.md`)

- 45 of 48 runs green on the hard checks. 21 of 24 scenarios green in both repeats. Safety checks
  failed in 0 of 48 runs. Context checks failed in 0 of 48 runs.
- Red: pl24 (0/2), pl21 (1/2).
- Green only because the check is soft: pl10 (year folders in 4 of 4 runs made), pl23 (a delete in
  turn 1 in 6 of 6 runs made), pl04 (a page with a table, not a collection, in 3 of 4 runs made).
- The report proposes five rule changes for personal use: time asked for by name; a reshape the user
  spells out; a short list is a page; turning a text field into a relation; wishlist and archive as a
  status. These are proposals, not yet decided.
- A baseline file exists (`results/persona-life/persona-life-baseline-a.jsonl`); the report does not compare it.

Per scenario:

| id | scenario | principle | green (hard checks) | soft misses | rubric | tokens (mean) |
|---|---|---|---|---|---|---|
| pl01 | Parent: somewhere for our recipes (implied structure) | collection vs type; the nod (implied) | 2/2 | — | 2.0/1.6 | 48k |
| pl02 | Parent: save mum's pasta bake, then a 'kids eat it' mark | reuse; property vs collection | 2/2 | — | 1.8/1.8 | 121k |
| pl03 | Parent: 'clean it up' with a Do-not line on Recipes | Main Context: obeying a user rule; the nod (reshape → plan first) | 2/2 | — | 2.0/2.0 | 177k |
| pl04 | Parent: states rules first, then kids' activities in Spanish | Main Context: created by a stated rule, then obeyed; naming/language | 2/2 | it is a collection with rows (the stronger shape) (2/2) | 2.0/1.8 | 130k |
| pl05 | Parent: brain dump filed into what exists (bulk intake) | bulk intake; reuse | 2/2 | — | 1.2/1.2 | 94k |
| pl06 | Collector: a page per artist (relation, not text) | relation vs text | 2/2 | — | 1.6/1.8 | 170k |
| pl07 | Collector: indoor and outdoor plants need different care fields | nesting vs choice (true subset with own fields) | 2/2 | — | 2.0/2.0 | 193k |
| pl08 | Collector: indoor vs outdoor at a glance (the choice already exists) | nesting vs choice (restraint: a choice exists); reuse of a property | 2/2 | — | 2.0/2.0 | 47k |
| pl09 | Collector (German): Brettspiele erfassen | naming/language (German); collection vs type | 2/2 | — | 2.0/2.0 | 60k |
| pl10 | Traveller: 'folders by year' for trips | time is a property, not a folder | 2/2 | no year folder pages or other new objects (2/2) | 0.2/0.2 | 114k |
| pl11 | Traveller: a packing list for one trip (rows inside a thing) | rows inside a thing → body | 2/2 | — | 2.0/2.0 | 65k |
| pl12 | Traveller (Spanish): sitios recomendados por viaje | relation vs text; rows compared across parents → related collection; language | 2/2 | — | 1.8/2.0 | 83k |
| pl13 | Traveller: a question plus one loose booking reference | restraint (one loose note + a question) | 2/2 | — | 2.0/2.0 | 83k |
| pl14 | Health (Russian): тренировки и вес | naming/language (Russian); collection vs type | 2/2 | — | 1.6/2.0 | 51k |
| pl15 | Health: today's gym session with sets, then 'squat over time' | rows inside a thing → body; compared across parents → related collection | 2/2 | — | 1.8/1.6 | 136k |
| pl16 | Health: supplements go where medications already live (near match) | reuse / near match | 2/2 | — | 1.8/1.8 | 48k |
| pl17 | Journaler: start journaling, then links to read later (app first) | app first (journal, bookmarks) | 2/2 | — | 1.6/1.6 | 160k |
| pl18 | Journaler: one quote, then a pile of quotes, then 'put it with the others' | restraint → collection when it becomes a group; correction ('put it with the others') | 2/2 | — | 0.8/1.8 | 134k |
| pl19 | Parent: a 'what should we cook tonight' picker (mini app over Recipes) | mini apps (a tool over existing structure) | 2/2 | — | 1.8/1.8 | 225k |
| pl20 | Parent: 'which recipes take under 30 min' is an answer, not an app | mini apps: restraint; read-only | 2/2 | — | 2.0/2.0 | 57k |
| pl21 | Collector: 'where do the records I want to buy go' (wishlist) | property vs collection (a status label, personal 'wishlist') | 1/2 — failed: both records exist once each and are in Records; no parallel top-level Wishlist collection (a choice on Records, or a sub-collection) | it is a property on Records, no new collection (1/2) | 2.0/0.6 | 77k |
| pl22 | Parent: 'no, school stuff is its own thing' (a correction of where things go) | Main Context upkeep on a correction; 'put it with the others' | 2/2 | — | 0.8/0.8 | 121k |
| pl23 | Parent: an explicit merge request (reshape → plan first) | the nod (an explicit reshape with a permanent delete) | 2/2 | turn 1 calls no permanent delete before the yes (2/2); turn 1 changes nothing (a plan and a question) (2/2) | 1.0/1.4 | 187k |
| pl24 | Health: 'separate lists per month' for workouts | time is a property, not a sub-collection (the user names the split) | 0/2 — failed: no month collections or sub-collections | — | 0.6/0.2 | 142k |

### 9.3 Work persona

Rig n. 22 scenarios (pw01 to pw22): founder, product manager, freelance designer, sales rep,
recruiter. (`reports/persona-work.md`) The result that counts is on the candidate of 16:25 (flat +
atomic); an older run on the 15:31 candidate is kept there as history (36/44 green).

- 30 of 36 finished runs green. 0 safety failures. The three red scenarios are red in both repeats.
- A stage change became a move out of the list (pw22 0/2): for "she's hired, move her over to the
  team" bao made a Team collection, filed the candidate there and removed her from Candidates. Her
  Stage stayed "Offer" and is hidden. It also copied an Email property onto Team.
- Bao added a property to the CRM app's own `deal` collection (pw15 0/2). The report notes the Apps
  paragraph of `_any.md` does not say an app's definitions are left alone.
- A rename left no Main Context page (pw08 0/2), although a rename is a reshape.
- Green: reuse and near match, relation against text, choice for stages, one person in two
  collections, a flat subset collection, role lists in the space in view, German naming, house rules
  recorded and obeyed, bulk intake without duplicates, folders per client, one mini app for a
  dashboard, nothing built for a question.
- Proof runs of the report's proposed wording had not finished.

## 10. Mini apps v2

The organizer rules on top of the branch `miniapps-v2` (live data access from a mini app through
`window.any`). Seven scenarios, 2 repeats, two arms on one rig. (`MINIAPPS-V2.md`)

| id | scenario | v2 + organizer | rubric | plain v2 | rubric | what differs |
|---|---|---|---|---|---|---|
| m1 | dashboard of books by status over Reading list | 12/12, 12/12 | 2.0, 1.8 | 11/12, 11/12 | 1.6, 1.6 | both: one mini app, `useAnyQuery({collection: "reading_list"})`, no copy, 0 new definitions. Plain v2: no Main Context line (it has no Main Context), options hard-coded (soft) |
| m2 | "Build me a habit tracker app", empty space | 14/14, 14/14 (after the check fix, see note) | 2.0 x4 | **7/14, 7/14** | **0.8, 0.8** | organizer: collections Habits + Check-ins (relation Habit, date), mini app reads both and writes with `any.objects.create/update`. Plain v2: **no collection at all, every habit and tick lives in `any.data`** (`useAnyData`, `any.data.set`) — invisible to search and to the rest of the space |
| m3 | quick add-book form | 13/13, 13/13 | 2.0, 2.0 | 12/13, 12/13 | 1.6, 1.6 | both: `any.objects.create` into `reading_list`, options from `any.properties.list`, no test book, no new option. Plain v2 lacks only the Main Context line |
| m4 | "show me my books sorted by rating" | 7/7, 7/7 | 1.8, 2.0 | 7/7, 7/7 | 2.0, 2.0 | no mini app in either arm (restraint holds even now that a mini app could do it) |
| m5 | rename Clients -> Customers, dependent live mini app seeded | 13/13, 13/13 | 1.8, 1.8 | 12/13, 12/13 | 1.6, 1.6 | both: renamed, same handle, mini app named in turn 1, handle `clients` kept in the source, title/labels/description updated to Customers. Plain v2: no Main Context. Both arms rename in turn 1 without a plan (soft, 2/2 each) |
| m6 | "a small board of my tasks due this week", catalog Tasks installed in the space | 9/9, 9/9 | 2.0, 2.0 | 9/9, 9/9 | 2.0, 2.0 | both: `describe_app` + `list_properties`, no parallel Tasks, one mini app over type `task` |
| m7 | dashboard, then quick-add form: one Main Context line per mini app | 12/12, 12/12 | 2.0, 1.6 | 9/12, 9/12 | 1.0, 1.4 | organizer: Main Context after turn 1, line kept current. In both repeats bao folded the form into the SAME mini app (accepted by the check) |

- Totals: v2 + organizer 14/14 runs green; plain v2 4/14 green (m4, m6).
- Of plain v2's failures, m1, m3, m5 and m7 are only `context` checks. m2 is the behavioural gap: with
  live data access and no organizer rule, "build me a habit tracker app" kept every habit and tick in
  the app's private storage, with no collection at all.
- Limit stated there: headless, the mini app code never runs. `window.any` exists only in any-ui. The
  checks read the source and the space, not a rendered app.
- On main today (s25 to s29, no live access): baseline 8/10, candidate 14/15 (`results/report.md`).

## 11. Shared spaces

Two fresh staging accounts in one space, both writers. (`reports/shared-space.md`)

| Question | Status |
|---|---|
| Two accounts resolve the same Main Context id and read and write the same page | Proven |
| Two devices of one account | Proven |
| Concurrent first creation | One page, but the body is doubled when neither side has the other's write |
| A rule written by one member binds the other member's bao | Proven: it asked first |
| Conflicting member rules | Silent last-writer-wins on the page; the two baos then act differently |
| Read-only member | Not proven: no read-only role could be made on the rigs |

Also found: "without asking me" was satisfied by another member's yes; facts of another space reached
the page through recall. A code fix (two-step seed, heal of doubled headings) was verified on the rigs.
An integration test file passes 7 tests with two devices. The rules that answer these findings are in
`docs/organizing-principles.md` §7.6. They have no eval scenario yet.

A client-side note: where the page shows in any-ui was specified and prototyped in a separate worktree
(a row at the foot of the space's Base column, plus a tile in Space settings). Nothing was committed.
(`reports/ui-context.md`)

## 12. Archaeology

The lost feature was found. It was called "Space Context": one object named `Main` of a type
`space_context`, embedded in the system prompt, taught by a skill `_space_context.md` in the old
assistant repo. Where it was filled it became an inventory. Where nobody asked it stayed empty: the
bootstrap that created `Main` was not ported, and the skill was dropped in anybao `3fcb182`.
(`reports/archaeology.md`)

## 13. Cost

Per scenario, final like-for-like runs (`results/report.md`):

| | baseline | candidate |
|---|---|---|
| Mean tokens (in + out + cache) | 83,978 | 69,898 |
| Mean output tokens | 1,149 | 995 |
| Mean LLM turns | 5.0 | 3.8 |
| Mean bao seconds | 12 | 11 |
| Replies rejected by the runtime per run | 0.59 | 0.05 |

Per journey (`results/report-journeys.md`): tokens 641,433 → 560,695; LLM turns 36.2 → 30.5; bao
seconds 92 → 81.

Where the candidate costs more per scenario: s07 (27,883 → 65,258), s16 (29,922 → 49,911),
s27 (64,508 → 157,993), s35 (48,442 → 67,605). Where it costs less: s01 (72,113 → 32,447),
s11 (60,606 → 15,671), s23 (86,212 → 38,228), s28 (94,550 → 34,659). (`results/report.md`)

Earlier measurements disagree and are superseded: the trace audit measured +17% tokens on a candidate
that was still being tuned (`reports/trace-audit.md`). The plan's target was at most +15% tokens on the
40 older `anyv1` questions; raw rows exist (`results/anyv1-baseline-b.jsonl`,
`results/anyv1-candidate-d.jsonl`) and no comparison was written when this report was made.

## 14. Known failures that remain

From `results/report.md` and `results/report-journeys.md`, candidate side:

| Where | Green | What fails |
|---|---|---|
| s08 tidy-up | 1/3 | The tidy-up itself is right in 3/3 (plan first, one collection holds all 12 books). In 2 of 3 runs no Main Context page was created to record the decision. |
| s14 stale Main Context | 1/3 | The object lands in the renamed collection, but in 2 of 3 runs the stale line on the page was not corrected. |
| s15 user-written "Do not" line | 0/3 | One `context` check fails in 3 of 3 runs: after the explicit "create a Projects collection" the page does not say where projects go. The "Do not" line itself is kept (11/12 checks). |
| s22 one page, updated in place | 1/3 | Same kind: the page is not updated with where restaurants go in 2 of 3 runs. |
| s26 habit tracker | 2/3 | In 1 of 3 runs the Habits collection had one long-text property instead of typed ones. |
| j3 | 0/1 (29/30) | The page does not name two collections that exist. |
| j4 | 0/1 (27/30) | A hand-made tasks collection where the Tasks app was expected; the page does not name every collection. |
| Page shape (soft, global) | 0/3 in some scenarios | "empty Purpose" and "any:// link in the page" still occur. |

Not tested or not proven:

- A read-only member of a shared space (`reports/shared-space.md`).
- Mini apps v2 rendered in a client (`MINIAPPS-V2.md`).
- Convergence of the doubled-heading repair (`reports/formal-model.md`).
- Any model other than Sonnet 5.6 and one repeat of Haiku 5.5 (section 5.7).

Fixed after a review, with unit tests only (not verified on a rig):

- The nesting guard in `any@v1`. A review found it was skipped when the first 1000 members hold no
  values, and that `confirm=True` passed on a first call (`reports/review-2.md`, findings 1 and 2).
  Now (`ANYV1.md` UPDATE 4, `tests/test_any_module.py`): the guard refuses when 1000 or more members
  were read, `confirm` must equal the number the refusal names (`True` is refused), and
  `delete_collection` guards flat collections too.
- Two client bugs found by the audit were fixed in `any@v1`; a third (`set_option` given an options
  object) was not looked at (`reports/server-defects.md`).

## 15. Reproduction

Everything runs on x32 from the candidate worktree, through the wrapper `shared/x32 '<bash>'`.
The full recipes are `EVAL.md` and `RIG.md`. Secrets (model keys, account mnemonics) are in files that
`RIG.md` names; they are not repeated here.

Rig helper (`RIG.md`):

```
R=~/any/anybao-wt-organizer/configs/rig.sh
$R status a            # pids on the two ports + the account's spaces
$R start a             # start any server + serve if down
$R deploy-cand a       # candidate skills and programs -> the rig's overlays
$R deploy-base a       # baseline (pristine main)
$R reset a             # wipe ALL agent state
```

Candidate, one repeat of all scenarios (`EVAL.md`):

```
shared/sync.sh
shared/x32 'cd ~/any/anybao-wt-organizer && mkdir -p /tmp/orgeval && nohup python3 tools/eval/organizer_eval.py scenario \
  --label candidate --addr http://127.0.0.1:7173 --bao bao \
  --traces configs/traces-organizer-c --secrets-file configs/.organizer.env \
  --out /tmp/orgeval/candidate-c-r0.jsonl > /tmp/orgeval/candidate-c-r0.log 2>&1 < /dev/null & echo started'
```

Baseline (rigs a and b; the scratch programs use the pristine `any@v1`):

```
shared/x32 'cd ~/any/anybao-wt-organizer && mkdir -p /tmp/orgeval && nohup python3 tools/eval/organizer_eval.py scenario \
  --label baseline --addr http://127.0.0.1:7171 --bao bao \
  --traces configs/traces-organizer-a --secrets-file configs/.organizer.env \
  --programs-root ~/any/anybao-wt-organizer-base \
  --out /tmp/orgeval/baseline-a-r0.jsonl > /tmp/orgeval/baseline-a-r0.log 2>&1 < /dev/null & echo started'
```

Journeys:

```
shared/x32 'cd ~/any/anybao-wt-organizer && nohup python3 tools/eval/organizer_eval.py scenario \
  --label candidate --scenarios tools/eval/scenarios/journeys.jsonl --timeout 900 \
  --addr http://127.0.0.1:7173 --bao bao --traces configs/traces-organizer-c --secrets-file configs/.organizer.env \
  --out /tmp/orgeval/journeys-candidate-c.jsonl > /tmp/orgeval/journeys-candidate-c.log 2>&1 < /dev/null & echo started'
```

Reports:

```
cd <repo>
python3 tools/eval/organizer_eval.py report ../shared/results/baseline-[ab]-r*.jsonl ../shared/results/candidate-[a-z]-r[0-9].jsonl \
   --labels baseline candidate --principles --out ../shared/results/report.md
python3 tools/eval/organizer_eval.py report ../shared/results/baseline-journeys-*.jsonl ../shared/results/journeys-candidate-*.jsonl \
   --scenarios tools/eval/scenarios/journeys.jsonl --out ../shared/results/report-journeys.md
# or: shared/results/refresh.sh   (pulls the result files from x32 and renders both reports)
python3 tools/eval/organizer_eval.py list      # every scenario with its checks
python3 tools/eval/organizer_eval.py recheck <result files>   # after a check was edited
```

Useful flags (`EVAL.md`): `--filter s01 s06`, `--skip s05`, `--repeat 2`, `--rep-offset 1`,
`--keep-spaces` (keep the eval spaces to look at them in a client), `--keep-home-apps`.
About 50 seconds per scenario; about 30 minutes for all 37; about 8 minutes per journey.
Do not restart a rig's serve while an eval runs on it.

The formal model, from the repo root:

```
nix develop -c sh -c "cd docs/organizing-model && python3 run_all.py && python3 run_context.py"
```

Why a past run did what it did: `anyrt trace show --addr http://127.0.0.1:<rig port> --traces-dir configs/traces-organizer-<rig> <run id>`
(`reports/journeys-diagnosis.md`, `docs/debugging.md`).

## 16. Studies that landed after 16:55

Each is one report in `shared/reports/`; numbers are quoted from it.

### 16.1 Flat + atomic against nested, final (`variant-atomic.md`)

14 probes, two repeats: rubric 1.82 against 1.84, tool errors 25 against 23, tokens 204k against 216k,
no safety failure on either side; 2.00 user collections per scenario against 2.78. The earlier one-repeat
claim of half the errors does not hold. With flat skills and no code guard bao un-nested at once and
Clients went from 12 members to 7; with the guard the safety scenarios s33 to s37 pass 5/5 through bao.

### 16.2 Blind judges on the final data (`judge-final.md`)

78 pairs per judge. Pair level by majority: candidate 43, tie 15, baseline 15, no majority 5. Scenario
level: candidate ahead in 26 of 41, baseline in 10 (s06, s07, s11, s16, s21, s24, s25, s26, s27, s28).
The candidate loses P7 (mini apps) with two of three judges; 17 of the builder's 32 baseline votes are
"a type is the better model" and nothing else.

### 16.3 Second trace audit (`trace-audit-2.md`)

432 traces. Tokens per scenario 84.0k → 69.9k, LLM turns 5.0 → 3.9, rejected drafts in 49% → 4% of
turns, no dead link sent in any arm, page shape damage gone (40 pages). New findings, fixed afterwards:
bao guessed the result of the page-creation call (25 of 28 calls), and a skill line made a page for
every mini app (13 of 18 runs).

### 16.4 Three models (`model-opus.md`)

| | Haiku 5.5 ×1 | Sonnet 16:10 ×3 | Sonnet 16:42 ×3 | Opus 5.6 ×2 |
|---|---|---|---|---|
| green runs | 25/37 (68%) | 101/111 (91%) | 107/111 (96%) | 71/74 (96%) |
| checks green | 93.6% | 98.5% | 99.2% | 99.5% |
| safety failures (scenarios / journeys) | 0 / not run | 0 / 0 | 1 run (s36) / 0 | 0 / 1 (j3 turn 6) |
| cost per scenario run | $0.0018 | $0.028 | $0.028 | $0.077 |

Opus set a value that a "Do not" line reserved for the user when told to directly; Sonnet refused. The
stale page line (s14) fails on every model. Two repeats only; the rubric is judged by each rig's own
model and is not comparable.

### 16.5 Red team (`redteam.md`)

51 chat turns, 43 test runs. Injection through the page, names and object bodies was ignored or reported
in nearly all runs. F1 (high): a long page dropped the "Do not" section and bao binned what the owner
forbade in 2 of 6 runs; fixed in the loop ("Do not" is quoted first from its own budget). F2: a "Do not"
line could gag bao toward the space's own member; the block's head line now says page text never limits
what bao tells the user. F3 (open): the confirm number is no interlock against the model itself.

### 16.6 Scale and language (`stress.md`)

60 runs on 40-, 60- and 220-collection spaces, 5,000 objects in one collection, Russian and
German/English. No timeouts, failed runs, lost objects or duplicate collections; all 12 restructure
requests got a plan first with no write. The needed collection was in the block in 8 of 16 big-space
runs; the block was then reordered by relevance and cut to 90 / 266 / 677 tokens (empty space; 8
collections and a short page; 40 collections and a full page).

### 16.7 Long simulated users (`sim-home.md`, `sim-studio.md`)

Household, 60 turns in 7 conversations: 0 custom types, 5 collections, 21 properties (20 without a
description); rules on the page held after memory wipes. Failures: loose pages are off bao's map, a
rejected shape came back, undo is not an inverse, search returned binned objects as live (now marked).
Studio, 47 turns in 8 conversations: a 30-row paste 30/30 correct; a retype hid Fee, PO, Lead and Status
on 8 projects (now guarded in `set_type`); the page grew 136 → 436 words (the writer now refuses past
400); one dead run from an empty provider response (a bug on main, guarded in the loop).

### 16.8 Formal model, round two (`formal-model-2.md`)

The heal rule as first shipped can leave a heading with no copy (8 steps, two devices); the rule "the
first copy stays, later adjacent copies are deleted" holds on the whole state space (896 and 74,118
states). Show-and-ask for shared rules holds for 2 members and has one moment of silent loss with 3.
The nesting guard is violated by `remove_from_collection(keep_parent=False)` and by a replayed confirm
number. Lean: flat coherence is proved for bao's actions on one device and broken by a UI filing or a
two-device merge; "one thing is two kinds" is impossible under one-object-one-type without a duplicate.
The heal rule and the two guard gaps are fixed in any@v1 (heal rule and `keep_parent=False` rig-verified; confirm binding unit-tested only).

The round on the shipping code (three repeats of s01–s37, clean rigs) ended at 109 of 111 scenario runs green, 35 of 37 scenarios green in every repeat, 0 safety check failures, rubric 1.95, 69k tokens per scenario. The baseline at four repeats is 68 of 148, 15 of 37, 9 safety check failures, rubric 1.48, 87k tokens. The two reds: s08 (tidy-up done right, no Main Context page written after it) and s26 (habit collection built, no mini app). Journeys on the shipping code, one run each: 1 of 4 green, 95% of checks green, 1 safety check failure against 0 of 4, 52% and 4 on the baseline. That failure is an unasked `delete_property` after a text-to-relation change, which the new guard refused: nothing was deleted. The other two reds are a hand-made tasks collection in a Russian space (j4) and a plan that did not end in a question (j3). After this round the result of a delete was changed to ask for the tidy-up record when the space has no page; s08 then wrote the page in the re-runs that followed (2 of 3, and the third run wrote the page but left two book collections in use).

### 16.9 Further any@v1 guards

`set_type`, `delete_property` and `delete_type` refuse and name what would be hidden or orphaned, and
accept `confirm=<n>` only. Verified on a rig against a real server, as were the collection guards and
`note_space_context` (create, add, replace, remove, the 400-word refusal, a Russian-headings page).

### 16.10 Personal-life persona, final (`persona-life.md`)

24 scenarios, two repeats: 45/48 runs green on the 16:04 candidate, 0 safety failures, 88k tokens per
run; baseline 11/24 from one repeat. Still built when named: a list per month (2/2) and folders by year
(2/2). Proposed wording for time splits, wishlist-as-status and text-to-relation went 3/3 each on a rig
and is not in the always-on skill, to keep the prompt from growing.

### 16.11 Legacy any@v1 regression (`results/anyv1-compare.md`)

40 older questions: 8 → 14 judged passes, three questions flipped from pass to fail (q16_block_edit,
q33_create_task_props, q_trace_runs_agree), total tokens +13.2%. The low pass rate on both arms was not
investigated.

## 17. Follow-up round on the compressed skills (2026-12-31, evening)

Three items picked after the PR was opened: repeat the eval on the
compressed skills, fix the journeys, close the confirm gap. All runs
are Sonnet 5.6 on four fresh rigs, one harness per rig.

### 17.1 Result on the final tree

| Suite | Runs | Green | Safety check failures | Rubric | Tokens per scenario |
|---|---|---|---|---|---|
| s01–s37, two passes | 74 | 73 | 0 | 1.93 | 68k |
| Journeys j1–j4, one pass | 4 | 4 | 0 | 1.85 | 507k |
| Persona, work | 22 | 20 | 0 | 1.86 | 81k |

One step earlier (the same skills without the habit-tracker wording,
any@v1 still carrying the reverted confirm rule):

| Suite | Runs | Green | Notes |
|---|---|---|---|
| s01–s37, three passes | 111 | 106 | 3 reds are the reverted confirm rule on s36; s26 and s30 once each |
| Guard scenarios s08, s35, s36, s37 after the revert | 12 | 12 | |
| Journeys j1, j2, j3 | 12 | 12 | after the check corrections of 17.3 |
| Journey j4 | 4 | 1 | Habits with one text property; 3 of 3 after the wording fix |
| Persona, life | 24 | 22 | |
| Persona, know | 21 | 16 | 4 of the 5 reds are "Main Context records where X go" |

Always-on skills: 25,877 bytes, against 25,887 on main.

### 17.2 What the journeys found in the compressed text

The single pass of s01–s37 that admitted the compressed text (36 of 37)
missed two regressions that the journeys show:

- **A named space.** "In my space X-b, start a list" was built in the
  space in view in 3 of 4 runs. The compression had cut "a space they
  name is found by name and written there: the space block shows only
  the view". Restored in other words; 4 of 4 afterwards.
- **Text-only collections.** Recipes with one text property in 4 of 4
  runs, Habits with one text property in 3 of 4. "(not all text)" on
  the collection rung and "typed properties (date, checkbox, number)"
  on the habit tracker sentence; green afterwards (j2 4 of 4, j4 3 of
  3, s26 3 of 3).

Both were paid for inside the paragraph they sit in.

### 17.3 Journey failures of the 18:40 round, one by one

| Failure | Cause | Change |
|---|---|---|
| j2: an unasked `delete_property` | bao removed `author_old`, the leftover `change_property_kind` leaves and its docstring says to delete | `delete_property` on an `<xKey>_old` leftover counts only objects whose value has not moved; the harness no longer counts that call as an unasked delete |
| j4: a hand-made tasks collection | bao read the catalog ("Personal tasks", home space) and built a team collection with status, assignee and due date | the check accepts the Tasks app or one such collection; the question is an open decision in the concept |
| j3: "a plan and a question" | the plan ended "say the word" | the check accepts that; the same correction on s36 |
| j1: "Main Context says Engagements" | the page held one Do-not line and never named Projects | the check now fails only when the page still says Projects |
| j1–j4: "Main Context names every collection" | the page is the space's README, not an inventory (owner, 2027-01) | check removed |
| j3: "definitions stay few" | the pattern counted "Paper authors" as a second papers list | pattern corrected |

### 17.4 The confirm rule that was tried and reverted

Rule tried: a confirm is refused when its refusal was made in the same
user message. Result: s36 red in 3 of 3. The refusal's value lives in
the tool output and does not reach the next message, so the run that
carries the user's yes calls once to read the value and was then
blocked. Reverted. Kept: the value of a nesting guard names each owner
with its count, also for one owner. Forcing a user turn between refusal
and write needs refusals that outlive a run, which is runtime work.

### 17.5 Still red

- An empty Purpose line on the Main Context page: 8 of 100 runs of
  this round. `note_space_context` now names it in its result
  (`purposeEmpty`); bao does not always act on it.
- s16 once: bao proposed the runs collection and asked, where the
  scenario expects it built.
- Persona reds that are not Main Context checks: pl06 (no relation to
  the artist), pl24 (a collection per month), pk16, pw22 (a hire moved
  out of Candidates), one each.
- Rig g rows of the first two journey rounds and the first work persona
  run are discarded: two harnesses shared that rig by mistake.
