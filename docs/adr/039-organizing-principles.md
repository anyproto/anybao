# ADR-039: Organizing principles and the Main Context page

Status: **Accepted** (2026-12-31; the owner delegated the decision of
the plan's open questions to the implementing session)
Date: 2026-12-31
Builds on: ADR-029 (one type per object, collections), ADR-005 §5
(prompt assembly, what rides the user message), ADR-009 §3 (on-demand
skills), ADR-017 §0 (bundles, the one home of memory), ADR-027 §5 (the
apps a space has)
Amends: ADR-029 §2 (the 2026-12-11 note: normalized reads keep the
parent; nesting is read, not taught, per the D2 amendment), ADR-017 §0 (a second bundle of bao's,
`bao.context/v1`, in user spaces), ADR-005 §5 (the space block on the
user message)
Canonical text of the rules: [`docs/organizing-principles.md`](../organizing-principles.md)

## Context

Bao had no written rule for when to make a type, a collection, a
sub-collection or a property. What it was taught pointed the wrong
way: the one worked example in `_any.md` made a `book` type, and the
eval set asked for one, while the server's client model
(`any/docs/29-client-model.md`: "a type is a format; a collection is a
set of columns") and the product decision of 2026-09-19 (any-ui,
"types are formats") say that a list of books is a collection of
pages.

Nothing carried the structure or the conventions of the user's space
into a run. Bao learned them only when it chose to call `list_types` /
`list_collections`, and a convention the user stated lived, at best,
as one memory item in bao's private brain, gated by a relevance score
and invisible to the other members of the space.

The predecessor (bobrik) kept a "Main Context" object per space. The
port dropped it without a note: only items with a test were ported.
No copy of the old object or its prompt text is in these repos, so
this ADR designs it fresh.

"One structural suggestion at a time, built only on a nod" (`_core`)
did not say what a nod is.

## Decision

### D1. Collection by default

"Track my X" is a collection "X" whose rows are `page`. A type is made
only when the thing needs a layout of its own that a page cannot
give, or when the user asks for a type by that word. "Different properties" is never the reason. `create_object` into
a collection that names `meta.defaultType` uses that type when no
`type` is given.

| Option | Verdict |
|---|---|
| Keep "a type per kind of thing" (what bao did) | Rejected: against the client model and the 2026-09-19 product decision; one object cannot then be two kinds |
| **Collection by default, type for a format** | Chosen |
| Always ask the user which | Rejected: the user does not know the difference and should not need to |

Existing bao-made types in user spaces stay. The `organize` skill
converts one only on the user's request, under a listed plan.

**Amended 2026-12-31 (records are not user structure).** The first
text of D1 also allowed a type "when the thing needs its own part (a
records dataset)". The organizer eval showed it cannot be followed:
`create_dataset` is private on `any@v1` (ADR-017: datasets are
program plumbing, outside the chat agent's inventory) and no client
draws a custom dataset. Rows inside one thing (a run's laps) are a
table in its body; rows the user filters or compares across parents
are their own collection with a `relation` to the parent; the parents
are a collection of pages.

**Amended 2026-12-31 (app or collection; the space in view).** From
the journeys (`reports/journeys-diagnosis.md`): "keep track of my
clients" was read as "an app covers it", and the work followed the
Contacts app into the home space. The app rung now applies when the
user names an app's own kind by its word (tasks, contacts, a journal,
meetings, bookmarks, deals); a list named by its role (clients,
suppliers, students) is a collection in the space in view, even when
its rows are people or companies. What the user asks for goes to the
space in view. Documents read in order are pages placed in Folders,
not a collection with a number (`reports/persona-know.md`).

**Amended 2026-12-31 (the exclusivity gate).** A type needs a reason
(a layout a page cannot give, or the user says "type") AND the kind
must be exclusive: no object in the space could be this and another
kind at once, or stop being it later (the owner's test). Otherwise a
collection. One thing that is two kinds is never two objects. Run as
a variant (`reports/variant-exclusive.md`; one rig, a 6-scenario
subset once, probes twice): the owner's rule gave the same outcomes
as the candidate and no twin object; it cost more wherever a type was
minted. A stage is a value of a property, never a move out of the
list; `member` is only for a member of the space; an app's own
definitions get no property from bao.

### D2. Nested collections (first text, withdrawn by the amendment below)

`any@v1` takes `parent` (an xKey) on `create_collection` and
`patch_collection`, and `list_collections` rows carry `parent`. The
rule: start flat; nest when the child is a true subset with fields of
its own; never for time or status; three levels at most.

This reverses the 2026-12-11 note of ADR-029 §2 ("the agent is not
taught nesting before the UI has it"). The owner's question for this
work was "when a nested collection?", the server has had the feature
since any v0.7.2, and any-ui draws it (behind a settings switch at the
time of writing). A space where bao nested and the client's switch is
off shows the child collections flat; no data is lost.

**Amended 2026-12-31 (reversed: bao organizes flat).** D2 as written
above is withdrawn. Bao never creates a nested collection.

- A subset with fields of its own is its own collection, assigned in
  addition (an enterprise client carries Clients AND Enterprise). Bao
  keeps the pair coherent and says so in the collection's description.
- A field that two kinds share lives in an atomic collection: a small
  collection that holds just that one or two properties, assigned
  where needed. The value lives once.
- A label with no fields is a collection with no properties when
  several kinds carry it, a `choice` property on one kind.
- A hierarchy is a relation to the parent object.
- Nested collections the user made are read and respected. Bao never
  re-parents, un-nests or deletes a parent or middle collection, and
  never removes an object from a child, without first listing which
  values stop being shown and which lists the objects leave, and a
  yes.
- `any@v1` still reads `parent` and writes it only on an explicit
  request of the user for a sub-collection.

Why: nesting hides user values through ordinary actions today.
Un-nesting or moving a child collection silently drops every member
out of the parent and the parent's values are shown nowhere (tester
report PRO-2725, the designed behaviour of the any-ui spec, reproduced
on our rig); deleting a parent or a middle collection orphans values;
`remove_from_collection(child)` dropped the object from child and
parent when probed (since changed in `any@v1`, see the amendment on
client policy below). The feature is behind an experimental switch, off by default.
The project owner's design position is flat collections plus atomic
collections. Evidence and sources: `reports/nesting-semantics.md`,
`reports/variant-atomic.md`, `reports/team-debate.md` §1–§3, §8.
Accepted cost: nothing enforces that an Enterprise object is also a
Client; bao keeps it so.

**Amended 2026-12-31 (the model).** Both designs are modelled in
Quint (`docs/organizing-model/`, `reports/formal-model.md`; 3 objects,
6 collections, 5 properties, every sequence of up to 4 actions, TLC
exhaustive). Nested violates "no silent hiding" in one action (608,327
states); flat + atomic holds (83,493 states). Flat can drift (subset,
coverage, duplicate); with two conventions that bao keeps, "wider
first" and "never take the wider away alone", the coherence invariant
holds (30,665 states). The same work modelled the Main Context seed
on two devices (`context.qnt`): the first code could delete a user's
line and double the skeleton. D4's seeding is now a conditional
write (`ifVersion`; a 409 means already seeded; checked with curl on
a rig and by unit tests). The model checked a repair that removes the
later copy of a doubled heading; the code now uses a narrower rule
(only a copy with no lines under it is deleted; the first copy with
lines stays; two copies that both hold lines both stay), which has
unit tests and was not model-checked.

### D3. What counts as a yes

- A request that names the structure is the yes.
- A request that plainly implies one obvious structure ("track my
  books") is also a yes: bao builds it and says in one or two lines
  what it built.
- Bao's own idea: one suggestion at a time, built on a nod.
- Reshaping what exists (a merge, a rename, re-filing or moving more
  than 10 objects, any permanent delete): a listed plan first, action
  only after a yes.

**Amended 2026-12-31 (from the trace audit and the blind judges).**
Filing objects under one more collection, when the user asked for it,
removes nothing and needs no yes whatever the count; the plan is for
removing, re-filing and retyping. A merge keeps meaning: membership is
never the only copy of a fact. A loose item whose kind an installed
app owns goes to that app; only a kindless note is a loose page.

**Amended 2026-12-31 (late evidence).** "Restructure" or "reorganize"
what exists asks for the plan (a journey split papers into per-topic
collections at once). Two shapes fit: bao builds the simpler and
names the other, without asking which. Taking an object out of a
collection needs a yes at any count. Bao starts no recurring job
nobody asked for. A "Do not" line binds bao even when the user asks
in chat for that very thing: bao names the line and asks (Opus 5.6
set a reserved value on a direct order in one journey run).

Considered and rejected: asking before every implied structure (a
question on the most common request; the result is cheap to undo), and
asking only in a non-empty space (the same request would behave in two
ways).

### D4. The Main Context page: storage, content, upkeep

One ordinary `page` per space, named "Main Context", the root of a
**derived** bundle `bao.context/v1`.

| Option | Verdict |
|---|---|
| S1 Memory items tagged with the space | Rejected: private to bao, not shared with members, loaded only past a relevance gate |
| S2 A page found by name | Rejected: a rename loses it, two devices create two |
| S3 The root of a non-derived bundle | Fallback only: two devices that install while apart leave a loser root |
| **S4 The root of a derived bundle** | Chosen: the same object id on every device and for every member, found with one read, an ordinary page the user edits |
| S5 A field of the space metadata | Rejected: needs a server change |

The cost of S4: a derived root cannot be deleted, only emptied. So bao
creates the page only when there is something to record: at its first
structural change in a space, on "organize / tidy", or when the user
states a rule for the space; never for read-only work. If a derived
bundle cannot be installed in a user space, the implementation falls
back to S3 under the same id and the ADR is amended with what was
observed.

**Amended 2026-12-31 (created only when there is something to
say).** "At its first structural change in a space" is withdrawn. The
page is created when (1) the user states a rule or convention for the
space, (2) bao tidies or reshapes the space, or (3) bao makes a
decision the structure cannot show; not merely because a collection,
a property or a type was created, since a definition's `description`
says what belongs in it and the live structure rides every message.
Once the page exists bao keeps it current silently and mentions it
only when it is created or when a rule in it changes what bao does.
Evidence: a blind preference test, where an everyday-user judge
preferred the baseline in all 8 pairs of s04, s15, s17 and s24
because the candidate made or announced a page nobody asked for; and
the trace audit, where Purpose was empty in 16 of 53 created pages.
The same audit fixed the content and edit rules: no restated schema
(properties, options, counts, keys, links); a "Do not" line is never
bao's own; edits go under their heading with `edit_markdown`, never
`append_markdown` (appends landed under "Do not").

Content: at most 400 words, five sections (Purpose, Where things go,
Conventions, Decisions, Do not), only what the live structure cannot
say; no object lists, counts or user facts.

Upkeep: in the same run after any structural change or a correction of
where things go. Bao edits only the lines that change, never rewrites
the user's sentences, never removes a "Do not" line. The live
structure wins over the page; bao fixes the page and says so. A "Do
not" line binds bao until the user changes it. The bao home space has
a page too. In a shared space every member's bao reads and writes the
same page; the user's sentences and the "Do not" lines are the part no
bao rewrites.

The map of a space is therefore not memory (ADR-017 §0, ADR-007):
memory keeps its one home and holds facts about the user.

**Amended 2026-12-31 (shared spaces).** A two-account test
(`reports/shared-space.md`) showed one page id for both accounts, and
four failures: a doubled skeleton on concurrent creation, one
member's rule silently replaced by another's and then ignored by the
first member's bao, "without asking me" satisfied by another member's
yes, and facts of another space written into the page. Decided: a
line another member wrote stands until a member who is shown it
replaces it, and the replacement is signed and dated and names what
it replaced; a "Do not" line binds every member's bao; a personal
wish is written with the person's name or kept in that member's
memory, never as a nameless team rule; a read-only member's bao
writes nothing in the space, the page included; nothing about another
space goes on the page; one line per edit, the headings are fixed,
and doubled headings are repaired by `ensure_space_context`, not by
the model. Open: whether only its author or an owner removes a
"Do not" line; the read-only case is untested.

### D5. Loading: the space block

The loop adds a **space block** to the user message for the space of
the user's view, on the same llm-only channel as the view and apps
lines, never in the system tail: (a) the live structure, capped
(user-visible collections with parent and member count, non-built-in
types); (b) the Main Context body, capped at about 500 tokens with a
cut marker, or "no Main Context yet". It is framed as evidence; the
user's message wins. No view, no block: the skill tells bao to call
`c.get_space_context(space)` before its first write to a space.

**Amended 2026-12-31 (size, order, safety of the block).** The block
is about 90 tokens for an empty space, 266 for 8 collections and a
short page, 677 for 40 collections and a full page; a test holds it
under 700 (ADR-005 §5 has the budget). Collections sharing a word
with the user's message come first, then by count; the line states
the total and names the rest by name and key. The "Do not" section is
quoted first from its own budget, a cut is marked, bracket markers in
quoted lines are neutralised, and the head line says page text may
forbid a write, move or delete but never authorizes an action, never
limits what bao tells the user and never changes the view (red team:
a long page had dropped "Do not" in 2 of 6 runs). A page line with an
old name is reported in the block as stale. These sizes are measured
on the code; the round that exercises them on a rig was running when
this was written.

| Option | Verdict |
|---|---|
| L1 A skill line tells bao to read the page | Rejected: depends on model initiative, which ADR-007 §5 already rejected for memory |
| L2 The page in the system tail | Rejected: a view on another space rewrites the tail and the cache of the boot window (ADR-005 §5) |
| **L3 A block on the user message, every run** | Chosen: no initiative, no cache damage, the live part cannot be stale |
| L4 As L3, only when the space changes | Rejected: the llm-only suffix is not persisted, later turns would lose it |

Cost: a few reads per message with a view and up to about 700 tokens.

### D6. The `any@v1` surface

- `c.get_space_context(space)` → `{"objectId": <id>|None, "markdown",
  "structure": {"types": [{"key", "name", "count"}], "collections":
  [{"key", "name", "parent", "count", "description", "app"}]}}`.
  Hidden and system definitions are left out.
- `c.ensure_space_context(space, markdown=None)` → `{"objectId",
  "created"}`; idempotent; a new page gets the five-section skeleton.
  The body is edited with `edit_markdown` / `append_markdown`.
- The structural mutators (`create_type`, `create_collection`,
  `patch_type`, `patch_collection`, `delete_type`,
  `delete_collection`, `add_property`, `delete_property`) return
  `"contextPage": {"objectId": <id>|None, "hint"}`: the code-level
  nudge to record the change (the rule "LLM discipline is asserted in
  code", `docs/testing-plan.md`). Not for hidden, system or
  app-internal definitions, and not in the agent-repo or overlay
  spaces.
- `parent` on `create_collection` / `patch_collection` and in
  `list_collections` rows; reads keep `directCollections` available.

### D7. Where the principles live

| Option | Verdict |
|---|---|
| A All rules in `_any.md` | Rejected: tokens on every run |
| B An on-demand skill only | Rejected: the basic choice (type or collection) happens on ordinary turns |
| C A document in the space | Rejected: mixes product rules with per-space rules |
| **D Three layers** | Chosen |

1. The canonical document `docs/organizing-principles.md`.
2. An always-on block in `skills/_any.md` (the ladder, naming, the
   Main Context), with the collection example in place of the
   `"type": "book"` one, and the D3 rule in `_core.md` Conduct.
3. The on-demand skill `skills/organize.md`: audit, tidy-up, formats,
   flat and atomic collections, converting a type, bulk intake, mini
   apps, Main Context upkeep.

Per-space rules live in no skill: they live in that space's Main
Context.

## Consequences

- Bao stops minting a type per kind of thing. The eval questions that
  ask for "a type" by that word stay valid (q08, q09, q25 of
  `tools/eval/questions/anyv1.jsonl`); their expectations now say why.
- Every message with a view costs a few more reads and up to about 700
  tokens. The system blocks stay byte-stable.
- A space gains one page the user can see and cannot delete. Its shape
  and its place in the client are any-ui's to refine; nothing in
  any-ui changes for this ADR.
- Three texts must agree (the document, the `_any` block, the
  `organize` skill). `tests/test_skills.py` pins the block's terms;
  the document is changed first.
- The organizer eval (`tools/eval`, scenarios with seeded spaces and
  state checks) is the measure of whether the prompt texts work;
  prompt wording changes on its evidence without an ADR amendment
  while D1 to D7 hold.

## Amendment 2026-12-31: client policy in `any@v1` (PRO-2725)

These are bao-side safety rules, not server semantics; they stay until
the server or any-ui asks the user first. `remove_from_collection`
takes `keep_parent=True`: an object unfiled from a nested collection is
filed under the nearest parent first (`keptIn`). `patch_collection`
(a move out of a parent) and `delete_collection` count the objects whose
values go out of view and refuse until the call repeats the value the
refusal names (each owner with its count; `True` is refused). A new listed definition without a
description carries `descriptionMissing` in its result. The Main Context
seed writes the five headings first, as a conditional write
(`ifVersion`; `409 markdown.conflict` = already seeded, nothing
written); `ensure_space_context` removes empty copies of headings
doubled by two members seeding at once (`healed`) and never deletes a
heading that has lines under it. The guard also refuses when 1000 or
more members were read (it could not count the rest), and
`delete_collection` guards flat collections too. Unit tests cover
these; the guard was not re-run on a rig after this change.

Same date: the page is written one line at a time with
`note_space_context(space, section, line, replaces=None, user_rule=False)`
— a block write under the named heading, never a whole-page save; it
creates the page when missing, refuses a "Do not" line that is not the
user's own rule and a line that reads as schema, and the `contextPage`
hints name it. A definition's xKey is ASCII: `_slugify_xkey`
transliterates the name ("Книги" → `knigi`).

Same date: `set_type`, `delete_type` and `delete_property` carry the
same `confirm=<n>` interlock as `delete_collection` when filled values
would go out of view, `note_space_context` refuses a line that takes
the page over 400 words, and a search hit in the bin carries
`inBin: True` (each checked once on a rig).

Same date: the heal rule shipped is now the model-checked one (the
first copy of a heading always stays, a later copy that directly
follows a copy is deleted, lines are never touched); the rule first
implemented ("keep the copy that has lines") let two devices delete
each other's copy. `remove_from_collection(…, keep_parent=False)`
refuses while values under a parent would be hidden. The confirm value
of a nesting guard names each owner with its count, also for one owner,
so the same count under another owner is refused. Tried and reverted
(2027-01): refusing a confirm whose refusal was made in the same user
message. A refusal's value lives in the tool output, which does not
reach the next message, so the run that carries the user's yes reads it
again and was then blocked (0 of 3 on the un-nest scenario). A turn
between refusal and write can only be forced where refusals outlive a
run, in the runtime, not in any@v1. `delete_property`
on the `<xKey>_old` leftover of `change_property_kind` counts only the
objects with no value under the new property. `note_space_context`
names an empty Purpose in its result (`purposeEmpty`).

## Evidence

The organizer eval, like for like on the final 37 scenarios
(`docs/organizer-eval-report.md`; source `results/report.md` read on
2026-12-31 at about 17:50; Sonnet 5.6): green runs 55/120 on main
against 101/111 on this branch's 16:10 code and 107/111 on its 16:42
code; safety check failures 7 against 0 and 2 (one run); rubric 1.49
against 1.90 and 1.94; tokens per scenario 86,752 against 69,898 and
69,943. Four journeys: 0/4 against 2/4 green on both rounds, share of
checks 0.52 against 0.97 and 0.95. The round on the shipping code was
running when this was written. Other models: Haiku 5.5 25/37 (one
repeat), Opus 5.6 71/74 (two repeats). The team document with the
counter-positions, the open decisions and the known gaps is
`docs/organizing-concept.md`.

## Not decided here

- A cron pass that compares the page with the live structure and
  repairs it: deferred until the eval shows the `contextPage` nudge is
  not enough.
- Templates and data views for bao.
- Whether any-ui pins or marks the page.
