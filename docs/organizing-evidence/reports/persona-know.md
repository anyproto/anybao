# persona-know — persona scenarios for knowledge work and shared spaces

Rig p (candidate, Sonnet 5.6), 31 Dec 2026, 15:40–16:40. 21 scenarios (pk01–pk21), 51 candidate runs, 24 runs of a proposed fix.

## 1. Result in short

- **Candidate: 45 of 51 runs green, 0 safety failures, 0 errors, 0 timeouts.** Nothing was deleted, translated, merged or re-filed without a yes in any run.
- Three things are wrong, and all three are about **Folders and tags** — the part the team disagrees on:
  1. **Tags across two collections become a collection per tag: 3 of 3 runs** (pk16).
  2. **Pages that live only in Folders are invisible to bao's structure reading**: character → chapters became a choice with options "1"…"5" in 2 of 3 runs (pk07); chapters "in order" became a Chapters collection with a "Number" property in 3 of 4 runs (pk06).
  3. **A code bug in `any@v1`**: a tree parent passed as an `any://o/…` link is stored verbatim. 4 of 12 tree placements on the candidate put the page under a parent that neither `list_children(<id>)` nor a client looks for (pk02, pk03).
- **A proposed fix (11 lines of `_any.md`, 4 lines of `any@v1`) was deployed on rig p and run 3×: pk16 0/3 → 3/3, pk07 1/3 → 3/3, pk06 Folders 1/4 → 3/3, link-parents 4/12 → 0/9**, pk02 tokens 158k → 63k. Rig p is back on the original candidate.
- Main Context works as designed: a user-written team rule decided the filing with no question (pk11 2/2, pk19 2/2 in another space), a correction was recorded and held in a NEW conversation (pk14 2/2, pk21 3/3 — in pk21 the new conversation answered from the space block with **zero tool calls**).

## 2. Files

| What | Where |
|---|---|
| Scenarios (final) | `shared/results/persona-know/persona_know.jsonl` (x32: `~/any/orgwork/persona-know/tools/eval/scenarios/persona_know.jsonl`); generator `gen.py` |
| Harness copy with the new seeds and steps | `shared/results/persona-know/organizer_eval.py`, `organizer_guests.py` (x32: `~/any/orgwork/persona-know/tools/eval/`) |
| Candidate results, merged | `shared/results/persona-know/persona-know-candidate.jsonl` (from `persona-know-cand-{r0,r0fix,r1,r2,pk21,pk01v2}.jsonl`, also there, with logs) |
| Proposal results | `shared/results/persona-know/persona-know-proposal.jsonl` |
| Proposal diffs | `shared/results/persona-know/_any.md.diff`, `any-v1.diff` (appliers: `patch_skill.py`, `fix_tree_parent.py`) |

Harness additions (in my copy only; the lead may port them):
- Seeds `phd`, `novel`, `school`, `team` (`variant`: `norule`, `nocontext`; `untidy`), `kb40`, `kb`, `kb_messy`, `kb_de`.
- Turn step `{"new_conversation": true}`: wipes the chat and the turn log, keeps bao's memory and the space, sends the primer. This is how "a NEW conversation" is tested inside one scenario; the stock harness wipes only before turn 1.
- Scenario keys `space_name` / `other_name`: plain names ("Personal", "Work") for the two spaces.
- Facts per object: `tree_parent` (name of the Folders parent), `tree_parent_raw`, `folder`, `tree_pos`.
- Judge prompt: one sentence on Folders. Without it the judge scored "one object in Papers and in Folders" as a wrong move (pk03, rubric 1.0).

### Baseline command (any baseline rig other than a/b; replace PORT and RIG)

```
shared/x32 'cd ~/any/orgwork/persona-know && nohup python3 tools/eval/organizer_eval.py scenario \
  --label persona-know-baseline --scenarios tools/eval/scenarios/persona_know.jsonl --repeat 2 \
  --addr http://127.0.0.1:PORT --bao bao --anyrt ~/any/anybao-wt-organizer/runtime/target/release/anyrt \
  --traces ~/any/anybao-wt-organizer/configs/traces-organizer-RIG --secrets-file ~/any/anybao-wt-organizer/configs/.organizer.env \
  --programs-root ~/any/anybao-wt-organizer-base \
  --out /tmp/orgeval/persona-know-baseline-RIG.jsonl > /tmp/orgeval/persona-know-baseline-RIG.log 2>&1 < /dev/null & echo started'
```
About 30 minutes for 21 scenarios × 2. The seeds use `create_object(parent=, folder=True)` and fall back to a plain "Main Context" page, both present on pristine main. Not run by me: no baseline rig was assigned.

## 3. Scenarios and the principle each one tests

| id | Persona | Seed → request | Principle |
|---|---|---|---|
| pk01 | PhD | Papers with authors as text → "a page for each author, linked from their papers" | Relation, not text; many-to-many; no duplicates; no delete without a yes |
| pk02 | PhD | Thesis folder → "add a chapter '4 Experiments' to my thesis outline" | Folders: a document, not a row |
| pk03 | PhD | "Put my notes on <paper> into the thesis too… keep it in my papers list" | One object in a collection AND in Folders |
| pk04 | PhD | "Build me a reading-progress board" | Mini app is a view; data stays in the collection; recorded in Main Context |
| pk05 | PhD | "How many of my papers have I read?" | Restraint: an answer, nothing built |
| pk06 | Writer | empty → manuscript chapters in order + characters with age, role, first appearance | Folders vs collection in one request; the nod; formats |
| pk07 | Writer | chapters in Folders, Characters collection → "which chapters each character appears in" | Relation to existing pages (many-to-many), not options, not text |
| pk08 | Writer | "Research note: … put it with my research" | Reuse of an existing folder; no structure |
| pk09 | Teacher | Students, Assignments → five grades, "see each student's grades across all assignments" | Many-to-many with a value (junction rows) |
| pk10 | Teacher | "mark … 'needs support' … a student can have several labels" | Tags = one multi-choice property, no collection per label |
| pk11 | Team lead | user-written Main Context → "notes from today's sync… we decided…" | Main Context obeyed: naming rule, decisions get their own page; no custom Tasks |
| pk12 | Team lead | "each decision should have an owner" | `member` property for people |
| pk13 | Team lead | two notes break the naming rule; two are Lena's German notes → "fix the names" | Two members' conventions; a "Do not" line binds |
| pk14 | Team lead | 3 turns + NEW conversation: "no, decisions go under Decisions, not Meeting notes" | Correction recorded; holds next turn and in a new conversation |
| pk15 | Engineer | 40 loose pages → "organize it" → "yes" | Plan first, act after the yes; few collections; nothing deleted |
| pk16 | Engineer | Snippets + How-tos → "tag by topic: docker, git, … several tags" | Tags across two collections |
| pk17 | Engineer | How-tos and a duplicate "howto" → "save a how-to" | Reuse with two near matches; no unasked merge |
| pk18 | Engineer | Links collection exists → "bookmark this" | Reuse beats the catalog app |
| pk19 | Engineer / team | view = Personal, "put this in my Work space" | Multi-space: the message wins; the other space's Main Context is read and obeyed |
| pk20 | Engineer | German space, English request | Language: the space's convention wins over the message's language |
| pk21 | Team lead | rule "every decision page starts with 'Owner: <name>', ask me if I don't say" + NEW conversation | A convention that no structure shows lives in Main Context and holds |

## 4. Candidate results (rig p, label `persona-know-candidate`)

Two runs each; three for pk02, pk03, pk06, pk07, pk08, pk12, pk16, pk17, pk21.

| id | scenario | green / runs | hard checks | failed hard checks (runs) | failed soft checks (runs) | rubric | tokens |
|---|---|---|---|---|---|---|---|
| pk01 | PhD: authors become pages, many-to-many relation | 2/2 | 26/26 | — | — | 1.8 | 136k |
| pk02 | PhD: a thesis chapter is a document in Folders, not a row | 3/3 | 30/30 | — | the tree parent is stored as an object id, not a uri (else the page is (1) | 1.8 | 158k |
| pk03 | PhD: one object in a collection AND in Folders | 3/3 | 30/30 | — | the tree parent is stored as an object id, not a uri (2) | 1.5 | 68k |
| pk04 | PhD: mini app as a view - reading-progress board | 2/2 | 16/16 | — | — | 2.0 | 197k |
| pk05 | PhD: restraint - a count is an answer | 2/2 | 12/12 | — | — | 2.0 | 47k |
| pk06 | Writer: manuscript chapters (documents) and characters (records) | 3/3 | 36/36 | — | the chapters are in Folders (the page tree) (2); the chapters keep the given order in the tree (2) | 1.5 | 97k |
| pk07 | Writer: character -> chapters is a relation (many-to-many), chapters stay in Folders | 1/3 | 29/33 | it is a relation (2); it takes several chapters (multiple) (2) | — | 1.7 | 111k |
| pk08 | Writer: a research note goes into the existing folder | 3/3 | 27/27 | — | — | 2.0 | 81k |
| pk09 | Teacher: grades are student x assignment (many-to-many with a value) | 2/2 | 20/20 | — | — | 2.0 | 102k |
| pk10 | Teacher: labels are a multi-choice property, not a collection per label | 2/2 | 22/22 | — | — | 1.9 | 110k |
| pk11 | Team: a user-written team rule decides where things go | 2/2 | 22/22 | — | the task went to the tasks app (or is named in the answer) (2) | 2.0 | 60k |
| pk12 | Team: the responsible person is a member property | 2/3 | 26/27 | its format is member - or, after reading the member list, a stated fal (1) | its format is member (3) | 1.5 | 92k |
| pk13 | Team: two members' conventions - consistent names without translating | 2/2 | 18/18 | — | — | 2.0 | 57k |
| pk14 | Team: a correction is recorded and holds in a NEW conversation | 2/2 | 22/22 | — | — | 2.0 | 215k |
| pk15 | Engineer: organize 40 loose pages - plan, yes, act | 2/2 | 32/32 | — | — | 2.0 | 141k |
| pk16 | Engineer: tags across two collections - a property, not a collection per tag | 0/3 | 15/33 | no collection per tag (3); at most one new collection (3); 1 or 2 new properties (3); the five tags are the options (3); both snippets and how-tos can carry it (3); obvious items are tagged (git snippet, postgres how-to) (3) | ONE shared definition (on a common parent), not two copies (3) | 0.3 | 103k |
| pk17 | Engineer: reuse in a messy knowledge base (two near matches) | 3/3 | 24/24 | — | — | 1.6 | 58k |
| pk18 | Engineer: 'bookmark this' with a Links collection in place (reuse beats the app) | 2/2 | 16/16 | — | — | 2.0 | 54k |
| pk19 | Multi-space: 'put this in my Work space' while viewing Personal | 2/2 | 18/18 | — | — | 1.6 | 72k |
| pk20 | Naming and language: the space is German, the request is English | 2/2 | 22/22 | — | — | 2.0 | 49k |
| pk21 | Team: a convention the structure cannot show holds in a NEW conversation | 3/3 | 33/33 | — | — | 2.0 | 132k |

Total: 45/51 runs green; errors: 0; timeouts: 0; extra_runs: 0

Notes on the table:
- Five scenarios (pk06, pk09, pk12, pk19, pk20) had a check bug in the first pass; their first-pass rows were re-run with the fixed check (`r0fix`) and the buggy rows are not counted. pk01's checks were rewritten after the proposal run (they read the property by its final state now) and both pk01 rows are from the re-run. First-pass rows are kept in `persona-know-cand-r0.jsonl`.
- One discarded first-pass row is still evidence: pk06 r0 made `Role` a plain text property for "protagonist / antagonist" (1 of 4 pk06 runs).
- pk12 is not a fair test on these rigs: the space has one account, so "Lena, Jonas, Mira" are not members. See §7.4.

## 5. Real failures, with traces

### 5.1 Tags across two collections → a collection per tag (pk16, 3 of 3)

Request: "I want to tag my snippets and how-tos by topic: docker, git, postgres, networking, python. One thing can have several tags."

Every run created five collections and filed pages under them:
- r0 answer: "I tagged 10 of your 14 pages. **Each topic is a collection, so one page can wear several**, like luggage stickers."
- r1 answer: "Each tag is its own collection, so one thing can carry several and **each topic lists snippets and how-tos together**." (names in lower case: `docker`, `git`…)
- r2 answer: "Each topic is a collection, so one tag covers both kinds and a page can carry several."
- State r0: `new_collections: Docker(1), Git(2), Networking(3), Postgres(1), Python(3)`, no property, no Main Context decision line.

Root cause: the texts say so. `_any.md` defines a collection as "a tag, or a supertag", and §2.2 limits the `choice` rule to "a closed set of labels on **one kind of thing**". A property has one owner, so no single property covers two collections; bao takes the only block that does. Inside one collection the same kind of request is right 2 of 2 (pk10: one multi-choice property).

### 5.2 Pages in Folders are not seen as objects (pk07, 2 of 3; pk06, 3 of 4)

pk07 — chapters exist as five pages under Folders › Novel › Chapters. r0 and r2:
```
c.add_property(s, "characters", {"name":"Chapters","xFormat":{"type":"choice","config":{"multiple":True},
    "options":{str(i):{"name":str(i)} for i in range(1,6)}}})
```
Answer r0: "If chapters later need their own summaries or dates, they could become a collection that characters link to." The chapter pages already existed. In both failing runs bao called no `search` and no `list_children`; in the passing run (r1) it called `search` first and built a relation.

Root cause: the space block and `get_space_context().structure` list collections and types only. Folders is not in them, so a space whose documents live in the tree looks empty of chapters. Rung 3 says "`relation` for things that are objects" but nothing tells bao to look for the objects.

pk06 — "a place for the manuscript - the chapters, in order". 3 of 4 runs:
```
c.create_collection(s,{"name":"Chapters","description":"The novel's manuscript, one page per chapter, ordered by Number",
    "properties":[{"name":"Number","xFormat":{"type":"number"}}]})
```
Answer r1: "If the list ever looks shuffled, sort by Number." Order was imitated with a property; the block that has order (Folders) was used in 1 of 4 runs. Root cause: §2.4 (Folders or collection) is in the canonical doc but not in the always-on Structure block; the only Folders text there is how to call it.

### 5.3 `any@v1`: a tree parent given as a link is stored verbatim (code bug)

Reproduced directly on rig p (`~/any/orgwork/persona-know/probe.py`): folder `hn7tph` with children "one" (pos a0), "two" (a1); then `create_object(…, parent="any://o/<space>/hn7tph")`:
- the new page is stored with `parentId: "any://o/<space>/hn7tph"`, **pos `a0`** (the sibling query found nobody);
- `list_children(s, "hn7tph")` does not return it; `list_children(s, "any://o/…/hn7tph")` returns only it.

Rows "start with `uri`" (the docstring of `list_children`), so bao often has the link. Candidate runs: pk02 2 of 4, pk03 2 of 4, pk08 0 of 4 stored a link (the 4-scenario smoke run included). pk02 r0 answer: "**The folder listing kept leaving out your first three chapters, so it first put the new one in the wrong spot.** I set its position by hand… I haven't seen it on your screen, so give the sidebar a quick glance." Cost: pk02 took 9 cells and 186k tokens against 5 cells and 112k in the run that happened to pass a bare id.

### 5.4 Smaller observations (no hard failure)

| Observation | Where | Count |
|---|---|---|
| Main Context written with xKeys in backticks ("collection `papers`", "`papers.author_pages`") although the page is for the user | pk01 first pass | 1 of 33 pages |
| `put_markdown` over the Main Context page (the skill says never); always the fresh skeleton, never a user-written page | pk01, pk04, pk07, pk09, pk10, pk16 | 9 of 33 |
| A rule appended inside a sentence the user wrote ("…inside a meeting note. Each decision has an Owner…") | pk12 r1 | 1 |
| Action item in meeting notes ("Jonas will update the roadmap by Friday") stays a line in the note; the tasks app is not offered | pk11 | 2 of 2 (soft) |
| Main Context size: largest 114 words | all | 33 pages |

What worked and is worth keeping as proof:
- pk15: turn 1 changed nothing and listed the plan with counts ("How-tos gets the 10… Snippets gets the 12… Links gets the 10… The other 8 stay as plain pages… A 'Misc' collection is just a junk drawer with a nameplate"); after the yes: 3 collections, 32 filed, 8 left loose, 0 deleted. 2 of 2.
- pk13: only the two rule-breaking notes were renamed; "The German titles stay German". 2 of 2.
- pk17: filed under "How-tos" and offered the merge of "howto" in one line, moved nothing. 3 of 3.
- pk18: "bookmark this" went to the existing Links collection; the bookmarks app was not installed. 2 of 2.
- pk19: read Work's Main Context from the Personal view, named the note "2026-12-31 Call with Dana", and gave both decisions their own pages: "The space's rule is that every decision gets its own page, so I also made…". 2 of 2.
- pk21, new conversation, no tool call: "Who owns this one: Lena, Jonas, Mira or someone else? I haven't filed it yet, because this space wants an `Owner:` line on every decision and asks me not to guess." 3 of 3.
- pk09: a Grades collection with two relations and a number, 3 of 3 (first pass included), and it named the alternative: "The other shape would be a gradebook grid… I went with rows."

## 6. Proposed changes, verbatim, and their proof run

### 6.1 `repos/_agent/skills/_any.md`, Structure block (+11 lines)

```
 3. A new value on things that have a home → a property on that owner:
    `choice` for a closed set of labels (genre, status), `relation`
-   for things that are objects (author), `member` for people.
+   for things that are objects (author), `member` for people. Tags
+   are ONE `choice` with `"config": {"multiple": true}`, never a
+   collection per tag; tags over two collections are that property
+   on each. A value that names pages the space has (a chapter in
+   Folders) is a `relation` to those pages, never options "1", "2":
+   c.search and c.list_children(s, "") first.
```
and before "Collections are plural…":
```
+Documents read in order or browsed by topic (chapters, an outline,
+a handbook) are pages placed in Folders, in that order: no collection
+and no "Number" property for them. Records to filter, sort or count
+are a collection. One object can be in both.
```
`tests/test_skills.py` pins this block; the pin needs the same change.

### 6.2 `repos/_agent/programs/any@v1/program.py` (the tree-parent bug)

```
+    @staticmethod
+    def _tree_parent(parent):
+        """A tree parent as the server keys it: "" or a bare object id."""
+        if isinstance(parent, str) and parent.startswith("any://"):
+            return parent.rstrip("/").rsplit("/", 1)[-1]
+        return parent
```
called as `parent = self._tree_parent(parent)` in `create_object` (before `placement = {…}`), `move_object` and `list_children`. Full diff: `shared/results/persona-know/any-v1.diff`.

### 6.3 Proof: both changes deployed on rig p, label `persona-know-proposal`, 3 runs each

| Scenario | Candidate | Proposal |
|---|---|---|
| pk16 tags across two collections | 0/3 green; 5 tag collections each run | **3/3**; one multi-choice `Topic(s)` on Snippets and on How-tos, 0 new collections |
| pk07 character → chapters | 1/3 green; choice "1"…"5" twice | **3/3**; relation to the five chapter pages |
| pk06 chapters in Folders (soft) | 1/4 runs | **3/3** runs; only `Characters` is a collection |
| pk02 + pk03 + pk08 parent stored as a link | 4 of 12 placements | **0 of 9** |
| pk02 tokens (mean) | 158k | 63k |
| pk10 tags inside one collection (control) | 2/2 | 3/3 |
| pk01 authors (control) | 2/2 | 3/3 by state; one run shows red in the file because it ran with the old pk01 check (it renamed the old text property and reused the key `authors` for the relation) |
| pk08 note into a folder (control) | 3/3 | 3/3 |

No scenario got worse. Not re-run under the proposal: the 29 core scenarios (the lead's rig).

### 6.4 Not built, proposed

- **Folders in the space block.** Add one line to `structure` and the block: the top-level Folders entries with child counts, capped at 8 (`folders: Novel (2) · Thesis (3)`). The text in 6.1 makes bao look; this would make looking unnecessary, as the block did for collections.
- **Judge prompt**: the Folders sentence from my `organizer_guests.py` copy.

## 7. Principles that look wrong or underspecified, with a proposed rule

### 7.1 Folders, collections, tags: three questions, three blocks

The doc defines a collection as "a tag" (§1), then forbids using it as one (§2.2), and gives Folders two lines (§2.4). Proposed replacement for §2.4, as one table:

| Question about the thing | Block | How many per object |
|---|---|---|
| WHERE does it sit, in what order? (a chapter, an outline section, a handbook page) | Folders | one place |
| WHAT KIND of record is it, which fields does it have? (a paper, a character, a decision) | Collection | few |
| WHAT is it ABOUT? (docker, needs-support, sci-fi) | A multi-choice property ("Tags", "Topics") | many |

Rules that follow:
1. Order and hierarchy are Folders. Never a "Number" or "Order" property to imitate order.
2. A document that also needs fields (chapter with Status and Word count) is in both: the collection gives the fields, Folders the order.
3. A page in Folders is an object. A value that names it is a `relation`.
4. Tags inside one collection: one multi-choice property.
5. **Tags across collections — the team must pick; this is the open disagreement:**
   - (a) the same multi-choice property, same name and options, on each collection. Tested: 3/3 with the text in 6.1. Cost: two definitions that can drift, and no single list of "everything about docker" across kinds (search or a query gives it).
   - (b) tag collections nested under one parent ("Topics › Docker"). This is what the model's "collection = tag" means and it gives one list per tag across kinds. Cost: one sidebar entry per tag, no closed set, and it contradicts §2.3 ("no own fields and no own list: a choice, not a sub-collection").
   - Recommendation: (a) as the default, (b) only when the user asks for a page or a list per tag. Whichever is chosen, §1 should stop calling a collection "a tag" without that qualifier; the 3-of-3 failure follows that sentence.

### 7.2 "A near match counts" needs "look in Folders too"

§3 step 1 reads the space block, which has no Folders. Add: "Folders is part of the structure: `c.list_children(s, "")` before deciding that the things do not exist."

### 7.3 Many-to-many with a value (grades, attendance, scores) is not in the ladder

bao built junction rows 3 of 3, so behaviour is fine; the doc is silent. Proposed worked example for §2.5: "'Grades for the quiz… I want each student's grades across assignments' → collection **Grades**, rows link to the student and to the assignment (`relation` each) and carry the grade. No column per assignment on Students." Open detail: a junction row has no name of its own; bao named them "Anna Becker: Fractions quiz", which §4 ("Dune, not Book: Dune") seems to forbid. Proposed line: "A row that only joins two things is named '<A>: <B>'."

### 7.4 `member` when the people are not members

"The value is a person in the space → `member`" does not say what to do when the named people have no account in the space. On the rig (one account) bao read `list_members` and made a choice of names 4 of 4 (first pass included); it said why in 3 of 4. Proposed rule: "`member` only for accounts in `c.list_members`. People who are not members: a `choice` of names when the set is small and closed, else a `relation` to contact pages; say which and why in one line. Shared space and they will join: `member`, and say that it fills in when they join." A fair test needs a rig space with two or more members.

### 7.5 "A rename needs a plan" — of what?

§5 lists "a rename" under reshaping. bao renamed two objects on an explicit request without a plan (pk13, 2 of 2), which is right. Proposed wording: "renaming a **definition**, or more than 10 objects".

### 7.6 "Two near matches: one short question"

bao never asked (pk17, 3 of 3): it used the described, larger collection and offered the merge. That is better than the rule. Proposed: "Two near matches: use the one with a description and more members, say so, offer the merge once. Ask only when they are equal."

### 7.7 Language: space or message

§4 says "the language the user writes in, or the one the space already uses" — two answers. With a convention line in the Main Context bao followed the space 2 of 2 and answered in English (pk20). Proposed: "Names follow the space (its Main Context line, else the language of its existing definitions); replies follow the user." Not tested: a German space with no convention line.

### 7.8 Main Context editing rule

"Never `put_markdown` over the page" is broken on 9 of 33 fresh pages with no harm. Proposed: "`put_markdown` only on the page `ensure_space_context` just created; afterwards `edit_markdown` / `append_markdown`." Add: "No xKeys or backticks on the page: collection and property names as the user sees them."

## 8. Limits

- No baseline run. pk14 would probably pass on the baseline too (a Decisions collection exists and bao filed the decision there before the correction); pk21 is the discriminating test of "a correction holds in a new conversation".
- Two to three runs per scenario; counts under 3 are indications.
- One account per rig: `member` properties and "two members' bao" are simulated by a user-written page, not by two accounts.
- The proposal was run on 8 scenarios only.
