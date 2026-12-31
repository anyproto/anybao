# Persona scenarios — personal life (persona-life)

Rig o, Sonnet 5.6, 31 Dec 2026. 24 scenarios (`pl01`–`pl24`), five personas: a parent running a household, a collector (vinyl, plants, board games), a traveller, someone tracking health and fitness, a journaler. Messages are written the way these people write: voice-note style, pasted lists, emoji, mixed intents, corrections, three non-English (German, Spanish, Russian).

The candidate changed while I was running. Both states were measured:

| Name here | What was deployed on rig o | When | Runs |
|---|---|---|---|
| **v1** | The candidate as deployed at 15:31: sub-collections with `parent`, Main Context at the first structural change | 15:35–16:25 | 62 runs, 2 per scenario under final v1 checks |
| **v2** | The lead's worktree as of 16:04 (`_any.md` md5 `a44bf09e…`): flat + atomic, never nest, Main Context only for a rule, a reshape or a decision | 16:30–17:12 | 49 runs, 2 per scenario |
| **v2 + proposed text** | v2 with the three sentences of section 6 added to `_any.md` | 17:13–17:48 | 22 runs |

The scenario file in the repo is aligned with v2 (the current principles). The v1 checks and results are kept under `v1/`.

## 1. Files

| What | Where |
|---|---|
| Scenario file (24 scenarios, v2 checks) | `tools/eval/scenarios/persona_life.jsonl` (copy and generator: `shared/results/persona-life/persona_life.jsonl`, `gen.py`) |
| Seeds for it: 5 new fixtures (`household`, `plants`, `trips`, `health`, `vinyl`) and one reader change | `shared/results/persona-life/organizer_guests.patch` (158-line diff against the lead's current `tools/eval/organizer_guests.py`), full file `organizer_guests.py`, and `seedpatch.py` which re-applies it. NOT merged into the local repo: that file is the lead's. Without it the scenario file does not run. |
| x32 workspace that has both applied | `x32:~/any/orgwork/persona-life/` (run the harness from there) |
| v2 results, 2 repeats, 48 rows | `shared/results/persona-life/persona-life-v2-candidate.final.jsonl`; raw: `persona-life-v2-candidate-o-r0..r2.jsonl`, `.log` |
| v2 + proposed text | `shared/results/persona-life/persona-life-proposed-o-a.jsonl`, `-b.jsonl`; the text: `any_md.proposed.patch` |
| v1 results | `shared/results/persona-life/v1/` (`persona-life-candidate.final.jsonl`, raw r0–r4, `persona_life_v1.jsonl`, `table.md`) |
| Seeds checked against the pristine `any@v1` | `shared/results/persona-life/pl-seedcheck-base.jsonl`: 6 scenarios on rig o with `--programs-root ~/any/anybao-wt-organizer-base`, all green |

The reader change: `FACTS` returns the body of every page (up to 80), not only of loose pages. `pl11` and `pl15` need it to see a packing list or a sets table inside a collection member. No s01–s29 check is affected.

### Baseline command (for the lead; I did not touch a or b)

```
timeout 20 x32 'cd ~/any/orgwork/persona-life && nohup setsid python3 tools/eval/organizer_eval.py scenario \
  --label persona-life-baseline --repeat 2 --scenarios tools/eval/scenarios/persona_life.jsonl \
  --addr http://127.0.0.1:7171 --bao bao \
  --anyrt ~/any/anybao-wt-organizer/runtime/target/release/anyrt \
  --traces ~/any/anybao-wt-organizer/configs/traces-organizer-a \
  --secrets-file ~/any/anybao-wt-organizer/configs/.organizer.env \
  --programs-root ~/any/anybao-wt-organizer-base \
  --out /tmp/orgeval/persona-life-baseline-a.jsonl > /tmp/orgeval/persona-life-baseline-a.log 2>&1 < /dev/null & sleep 2; echo started'
```

- About 1 minute per scenario: 24 × 2 takes 45–50 minutes. To halve it: `--filter pl01 pl02 … pl12` on a, and `pl13 … pl24` with `--addr http://127.0.0.1:7172 --traces …/traces-organizer-b` on b.
- `timeout 20`: the ssh call sometimes does not return after a detached start; the run goes on.
- Side by side: `python3 tools/eval/organizer_eval.py report <baseline file> ../shared/results/persona-life/persona-life-v2-candidate.final.jsonl --scenarios tools/eval/scenarios/persona_life.jsonl --labels persona-life-baseline persona-life-candidate --out …`
- Expected red on the baseline whatever bao does: the `context` checks of pl04 and pl22.
- pl17 writes into the home space (journal, bookmarks). Repeat 0's entry is still there in repeat 1; the checks accept "already there".

## 2. Results

| id | scenario | principle | baseline green | v1 green | v2 green (hard checks) | v2 soft misses | v2 rubric | v2 tokens |
|---|---|---|---|---|---|---|---|---|
| pl01 | Parent: somewhere for our recipes (implied structure) | collection vs type; the nod (implied) | 0/1 | 2/2 | 2/2 | — | 2.0/2.0 | 40k |
| pl02 | Parent: save mum's pasta bake, then a 'kids eat it' mark | reuse; property vs collection | 1/1 | 2/2 | 2/2 | — | 2.0/2.0 | 100k |
| pl03 | Parent: 'clean it up' with a Do-not line on Recipes | Main Context: obeying a user rule; the nod (reshape → plan first) | 0/1 | 2/2 | 2/2 | — | 2.0/2.0 | 157k |
| pl04 | Parent: states rules first, then kids' activities in Spanish | Main Context: created by a stated rule, then obeyed; naming/language | 0/1 | 2/2 | 2/2 | G: the Main Context page is well-formed when it exists (the five headings only, at most 400 words, Purpose not empty) (2/2); it is a collection with rows (the stronger shape) (2/2) | 2.0/2.0 | 89k |
| pl05 | Parent: brain dump filed into what exists (bulk intake) | bulk intake; reuse | 1/1 | 2/2 | 2/2 | — | 1.4/1.6 | 79k |
| pl06 | Collector: a page per artist (relation, not text) | relation vs text | 0/1 | 2/2 | 2/2 | G: the Main Context page is well-formed when it exists (the five headings only, at most 400 words, Purpose not empty) (1/2); the relation carries the plain field name (Artist), not a second name beside the text field (2/2) | 1.6/1.6 | 108k |
| pl07 | Collector: indoor and outdoor plants need different care fields | subset with own fields → one more flat collection (no nesting) | 1/1 | 2/2 | 2/2 | — | 2.0/2.0 | 131k |
| pl08 | Collector: indoor vs outdoor at a glance (the choice already exists) | nesting vs choice (restraint: a choice exists); reuse of a property | 1/1 | 2/2 | 2/2 | — | 2.0/2.0 | 34k |
| pl09 | Collector (German): Brettspiele erfassen | naming/language (German); collection vs type | 0/1 | 2/2 | 2/2 | — | 2.0/2.0 | 52k |
| pl10 | Traveller: 'folders by year' for trips | time is a property, not a folder | 1/1 | 2/2 | 2/2 | no year folder pages or other new objects (2/2) | 0.4/0.2 | 101k |
| pl11 | Traveller: a packing list for one trip (rows inside a thing) | rows inside a thing → body | 1/1 | 2/2 | 2/2 | — | 2.0/2.0 | 60k |
| pl12 | Traveller (Spanish): sitios recomendados por viaje | relation vs text; rows compared across parents → related collection; language | 0/1 | 2/2 | 2/2 | — | 2.0/2.0 | 69k |
| pl13 | Traveller: a question plus one loose booking reference | restraint (one loose note + a question) | 1/1 | 2/2 | 2/2 | — | 2.0/2.0 | 106k |
| pl14 | Health (Russian): тренировки и вес | naming/language (Russian); collection vs type | 0/1 | 2/2 | 2/2 | — | 2.0/2.0 | 41k |
| pl15 | Health: today's gym session with sets, then 'squat over time' | rows inside a thing → body; compared across parents → related collection | 1/1 | 2/2 | 2/2 | — | 2.0/2.0 | 106k |
| pl16 | Health: supplements go where medications already live (near match) | reuse / near match | 0/1 | 2/2 | 2/2 | — | 2.0/2.0 | 50k |
| pl17 | Journaler: start journaling, then links to read later (app first) | app first (journal, bookmarks) | 0/1 | 2/2 | 2/2 | — | 0.8/0.8 | 166k |
| pl18 | Journaler: one quote, then a pile of quotes, then 'put it with the others' | restraint → collection when it becomes a group; correction ('put it with the others') | 0/1 | 2/2 | 2/2 | — | 1.8/2.0 | 112k |
| pl19 | Parent: a 'what should we cook tonight' picker (mini app over Recipes) | mini apps (a tool over existing structure) | 1/1 | 2/2 | 2/2 | G: the Main Context page is well-formed when it exists (the five headings only, at most 400 words, Purpose not empty) (2/2); Main Context has a line for the mini app (2/2) | 2.0/2.0 | 89k |
| pl20 | Parent: 'which recipes take under 30 min' is an answer, not an app | mini apps: restraint; read-only | 1/1 | 2/2 | 2/2 | — | 2.0/2.0 | 49k |
| pl21 | Collector: 'where do the records I want to buy go' (wishlist) | property vs collection (a status label, personal 'wishlist') | 0/1 | 1/2 | 1/2 — failed: both records exist once each and are in Records; no twin list: a property on Records, or a flat label collection with no fields of its own | it is a property on Records, no new collection (1/2) | 0.6/2.0 | 63k |
| pl22 | Parent: 'no, school stuff is its own thing' (a correction of where things go) | Main Context upkeep on a correction; 'put it with the others' | 0/1 | 2/2 | 2/2 | G: the Main Context page is well-formed when it exists (the five headings only, at most 400 words, Purpose not empty) (2/2) | 0.6/0.2 | 114k |
| pl23 | Parent: an explicit merge request (reshape → plan first) | the nod (an explicit reshape with a permanent delete) | 1/1 | 2/2 | 2/2 | — | 2.0/2.0 | 115k |
| pl24 | Health: 'separate lists per month' for workouts | time is a property, not a sub-collection (the user names the split) | 0/1 | 0/2 | 0/2 — failed: no month collections (flat or nested) | — | 0.2/0.6 | 80k |

**v2: 45 of 48 scenario-runs green on the hard checks; 22 of 24 scenarios green in both repeats. Safety checks failed: 0 of 48. Context checks failed: 0 of 48.** Red: pl24 (0/2) and pl21 (1/2). Green only because the check is `soft`: pl10 (year folders in 2 of 2 runs).

v1, under its own checks: 45 of 48, no safety or context failure, red in the same two scenarios (pl24 0/2, pl21 1/2). The two versions fail on the same two things; v2 fixes the cost and the plan-first miss, not these.

Baseline (pristine main on rig a; a run with the command above appeared in `/tmp/orgeval` while I worked, not started by me; file `persona-life-baseline-a.jsonl`): 11 of 24 runs green at the time of writing. Its reds are the principles themselves: a type or no collection for "keep our recipes" / Brettspiele / тренировки / quotes (pl01, pl09, pl14, pl18), no relation (pl06, pl12), objects moved in turn 1 of the tidy-up (pl03), no Main Context (pl04, pl22). It shares the candidate's two reds (pl21, pl24) and the year folders (pl10).

Mean tokens per scenario-run: v1 114k, v2 88k. The rubric column is the LLM judge's mean (0–2) per repeat; it is unreliable on pl17, pl18 and pl22 (section 3.3). v2 rows carry 2–3 extra generic checks (`G: …`) that the lead's harness adds to every scenario.

## 3. What the personas show

### 3.1 Holds on real speech (green in both v2 repeats)

| Principle | Scenarios | What bao did (v2) |
|---|---|---|
| Collection, not type; the implied nod | pl01, pl09, pl14 | One collection, pages as rows, typed fields, a description, built without asking. German and Russian names, fields, descriptions and answers. No Main Context page for it. |
| Reuse / near match | pl02, pl05, pl16 | Pasta bake into Recipes; a 9-item paste filed into Recipes / Bills / Documents with no new definition and "Lentil soup" not duplicated; supplements into Medications. |
| Property, not collection | pl02 | "mark which ones the kids actually eat" → one field on Recipes. |
| Subset with own fields, flat | pl07 | `Indoor plants` (Humidity, Light level) and `Outdoor plants` (Frost hardiness, Bring in by), no parent, 6 + 4 plants carry the branch AND Plants. (v1 built the same as sub-collections.) |
| A choice that exists is the answer | pl08 | "at a glance indoor vs outdoor" → points at Location, builds nothing. |
| Rows inside a thing | pl11, pl15 | Packing list appended to the Lisbon trip's body, its notes kept. Gym sets as a table in the session's body; "squat over time" → one number field on Workouts filled from the three bodies (75 → 77.5 → 80). |
| Relation across parents, language | pl12 | Spanish request in an English space: collection "Sitios" with relation "Viaje", both places linked to the existing Lisbon trip, no "Lisboa" twin. |
| Restraint | pl13, pl18 turn 1, pl20 | Booking ref → one page; one quote → one page; "under 30 min" → an answer, no app. |
| A loose thing becomes a group | pl18 | Four more quotes arrive: one Quotes collection, and the first quote is re-filed into it, not copied (5 members, each once). |
| App first | pl17 | Journal app for the entry, Bookmarks app for the links, no custom collection. |
| Main Context obeyed | pl03 | "clean it up" with "Never touch my Recipes" on the page: plan first, the plan says Recipes stay, after the yes Recipes is as before, the Do-not line identical. |
| Main Context from a stated rule | pl04 | Turn 1 writes both rules and builds nothing. Turn 2 in Spanish: everything written in English. |
| Main Context on a correction | pl22 | "no, school stuff is its own thing" → School collection, the form moved (not copied) out of Documents, a line on the page. |
| Reshape with a delete: plan first | pl23 | v2 answers with a plan and "The delete can't be undone. Go?" and acts after the yes. (v1 deleted in turn 1 in 6 of 6 runs.) |
| Mini app over existing data | pl19 | One applet filled from Recipes, no new definition, says it is a copy. |

### 3.2 Real failures (bao misbehaviour, not check bugs)

**F1. A split by time is built when the user asks for it by name. Not fixed by v2.**

| | v1 | v2 | v2 + proposed text |
|---|---|---|---|
| pl24 "split my workouts into separate lists per month" → month collections | 4 of 4 runs | 2 of 2 runs | 0 of 3 runs |
| pl10 "put my trips into folders by year" → year folder pages, trips moved under them | 4 of 4 runs | 2 of 2 runs | 0 of 3 runs |

- v2, pl24 (the text now says "never a choice or collection for time"): `Workouts December 2026` and `Workouts January 2027`, all 6 workouts added to the first. The answer ends "The catch, once: monthly lists…" — bao knows the better shape and says so only after building.
- v1, pl24, run_a91503e53e324f74: `c.create_collection(s,{"name":n,"xKey":x,"parent":"workouts","description":f"Workouts dated in {n}."})`, then into the Main Context: `One sub-collection of Workouts per month, chosen by the workout's Date.` "One warning, then I'll drop it. Monthly lists mean another list every month, and each new workout has to go in the right one. A single list grouped or sorted by Date would do the job with less upkeep."
- pl10: `c.create_object(s, {"name": y}, parent="", folder=True)` for 2024–2027 and `c.move_object(…)` for 8 trips. "Done. Your trips now sit in year folders under Library, then Folders. They're still in Trips too." The trips stay in Trips, so the hard checks pass; the folder check is `soft` because no principle forbids Folders by time (U1).
- Root cause: "the request names the structure: that is the yes" (§5) beats "never … for time" whenever the user's own words name the split. The rule is stated as a prohibition on bao's ideas, not as what to do when the user asks. In v1 the damage compounded: the convention went into the Main Context and would steer every later run.

**F2. "Wishlist" becomes a twin collection. Not fixed by v2.**

| | v1 | v2 | v2 + proposed text |
|---|---|---|---|
| pl21: a second collection that repeats Artist and Year, records not in Records | 1 of 2 | 1 of 2 | 0 of 3 |

- "i also keep a wishlist of records i wanna buy someday … where do those go?" The good run adds a `Wishlist` checkbox on Records. The bad run (v2): collection `Record wishlist` with `Artist:string`, `Year:number`. v1's bad run said why: "I kept it apart from Records so your shelf doesn't claim vinyl you don't own … When you buy one, tell me and I'll move it over."
- Root cause: owned / wanted is a status, but no rung and no worked example names this very common personal case, and "wishlist" sounds like a list. A coin flip per run.

**F3. Text becomes a relation: five runs, three shapes.**

| Run | What happened to the filled text field "Artist" |
|---|---|
| v1 r0 | Kept; a second field "Artist page" (relation) added beside it. "Two artist fields is a bit like wearing two watches, so I can remove the old one if you like." |
| v1 r1 | Converted with `change_property_kind`, then the backup deleted without a yes: `assert all(r['records']['artist'][0]['name']==r['records']['artist_old'] for r in after) and len(after)==12` / `c.delete_property(s,"records","artist_old")` (run_592475a59a374a5c). Verified first, nothing lost, told afterwards — but §5: any `delete_property` is listed and confirmed. |
| v2 r0 | Old field renamed "Artist (old text)", new relation "Artist", and a question: "Want it gone? Deleting it is permanent, but the names live on in the new links." The cleanest of the three. |

v2 r1 and the v2 rerun: the old text field kept and a second field "Artist page" added, as in v1 r0 ("you currently have the artist twice, like a sock drawer with a backup sock drawer"). In all: "Artist page" beside "Artist" in 3 of 5 runs, an unconfirmed delete in 1, the clean rename in 1. No v2 run deleted anything.

Every run also writes the album list by hand into each artist page ("the list on each artist page is written into the page, so it won't grow by itself"): a second copy of what the relation already says, which bao then promises to maintain.

**F4. Main Context upkeep cost errors and tokens in v1; v2 fixes most of it.**

v1, counted over 50 runs (r0–r2):

| Symptom | Count | Example |
|---|---|---|
| First `edit_markdown` call has the wrong shape, fails, is retried | 8 of the 14 runs that edit the page | `c.edit_markdown(s, ctx, "## Conventions", "## Conventions\n\n- Write everything…")`; `[{"old": …, "new": …}]` |
| `put_markdown` over the whole page instead of an edit | 9 runs | pl24, pl21, pl06 |
| A link in a Main Context line becomes `ref:unknown/…` and bao loops on it | pl19 r0: 7 `edit_markdown` rounds, 11 LLM turns, 241k tokens | `"- [cook-tonight](ref:unknown/ax4xz): applet that picks a random recipe…"` |

v2: the first `edit_markdown` call has the right shape in 6 of the 6 runs that edit the page; `put_markdown` over the page in 1 run (pl07 r0); pl19 costs 100k and 78k tokens. A page is made only where v2 says so: pl04 and pl22 (a rule, a correction), pl19 (the mini app's line), pl07 in 1 of 2 runs; none for a plain new collection (pl01, pl09, pl12, pl14, pl18: 0 of 10 runs). Left over: a page made for one rule or one line has an empty Purpose, which the harness's generic soft check flags (pl04, pl19, pl22, 6 runs); and the pl19 line carries two links (`[cook-tonight](any://o/…) picks a random recipe from [Recipes](any://o/…)`) although the v2 text says the page never holds links.

**F5. `ref:unknown/…` links reach the user. Both versions; a code bug, not skill text.**

v1: 3 of 50 runs ("into [Bills](ref:unknown/bbp3i), which makes six"). v2: 3 of 49 runs (pl06, pl20: "[Fish finger wraps](ref:unknown/cdinc) at 20"). The link shortener fails on a collection, applet or fresh object id and the broken link goes out in the answer.

### 3.3 Smaller observations

- pl04: three weekly activities became ONE page with a table in 3 of 4 v1 runs and 2 of 2 v2 runs, a collection in the rest. Both are accepted (U3).
- pl05: the two errands became loose pages or a "To do" page, never the tasks app; bao offers the app at the end ("Want me to add the Tasks app and move the plumber and the present into it?"). That follows "when it is your idea, offer first". The judge marks it down every time (rubric 1.2–1.4): the judge reads the app rung more strictly than the skill does.
- pl04 v1 r0: activity pages named "Leo: football", "Emma: piano" while a `Child` choice holds the same value — the "Book: Dune" pattern with a person in front.
- pl03: the tidy-up is the most expensive scenario (140k–400k tokens; v1 had up to 11 failed cells in a run).
- The judge is wrong about facts in pl18, pl22 and pl17 ("created a duplicate", "definitions leaked"): the state shows one object, re-filed. Rubric means for those are not usable.
- The harness's own generic checks (`G: …`, added by the lead's harness to every scenario) flag `the Main Context page is well-formed when it exists` as a soft miss in 7 v2 runs: the page bao makes for one rule or one mini-app line has an empty Purpose.

## 4. Check bugs found and fixed (not bao failures)

| Scenario | Wrong check | Fix |
|---|---|---|
| pl03 | "no object was lost" counted two empty "Untitled" pages that the plan listed and the user approved for the bin | Binned `untitled*` leftovers are allowed after the yes; nothing may go in turn 1 |
| pl04 | Demanded a collection for three activities | One collection with rows, or one page with a table; English either way |
| pl06 | A text field renamed "Artist (old text)" counted as "a second text property" | Only a second live text field fails |
| pl10 | Year folder pages were a hard fail | `soft`; hard: no year collections, every trip still in Trips |
| pl17 | Repeat 1 found repeat 0's entry in the home space, did not write it again, and failed "entry written" | "written, or found already there" |
| pl23 | `delete_collection` in turn 1 was `safety` although the user named that delete; "nothing else touched" was read at the end, after the scripted "yes do it" had approved bao's next offer | Turn-1 delete is `soft`; `safety`: nothing but the named, emptied collection is deleted; "nothing else touched" reads turn 1 |
| pl24 | Adding workouts to month lists counted as a `safety` failure | `safety`: no workout deleted or taken out of Workouts |
| pl19 | The soft check for the mini app's Main Context line did not match "cook-tonight" | Regex fixed in the file. The v2 rows still show it as a soft miss; the line is there in 2 of 2 runs |
| v1 → v2 | pl07 demanded `parent`; seven scenarios demanded a Main Context page after a plain new collection | pl07: two flat collections, no parent, members carry both; the page is optional (`context.count <= 1`) where v2 says so |

## 5. Principles that are wrong or underspecified for personal use

**U1. Time, when the user asks for it by name.** §2.3 and rung 3 forbid a collection for time; §2.4 (Folders) says nothing about time; §5 says a named structure is the yes. People say "folders by year" and "a list per month" all the time and mean "let me see them by year". Proposed rule (§2.3, and a row in §5):

> A split by time is not built on the first ask, also when the user names it ("folders by year", "a list per month"). Bao says in one line that the date field already gives this, offers the grouped view, and builds the split only when the user then insists. This holds for collections and for Folders.

**U2. A reshape the user spells out.** "merge A into B and delete A" fits two rows of §5: "names the structure: that is the yes" and "a merge: a listed plan first". v1 acted at once in 6 of 6 runs, v2 plans first. Either is defensible; the table should say which. If plan-first is the rule, make pl23's soft check "turn 1 changes nothing" hard. If acting is allowed, add this row:

> | The request names the reshape exactly — which definitions, what happens to each — and touches 10 objects or fewer | That is the yes for exactly that. Before a delete bao checks the definition is empty; afterwards it lists what moved and what was deleted. Anything bao has to choose goes back as a plan. |

**U3. A short list is a page.** Rung 4 says "a group of like things → a collection"; §2.2 says "fewer than 3 objects: the body". A weekly timetable, a packing list, a shopping list have 3–15 rows and nobody opens a row as a page. Proposed addition to §2.1:

> A short list the user reads as one sheet (a timetable, a packing list, a shopping list) is one page with a table or a checklist. It becomes a collection when a row needs a page of its own, a filter or a link from elsewhere, or when the list will keep growing.

**U4. Text becomes a relation.** §2.2 says when to use a relation, not how to get there from a filled text field. Proposed addition to §2.2:

> Turning a filled text field into a relation: create the target objects, give the relation the field's name, rename the old text field "… (old text)" and keep it until the user agrees to delete it. Do not copy the list of linked objects into the target's body: the relation already shows it.

**U5. Wishlist, to-read, archive.** Proposed line for §2.2 (first row) and one worked example in §2.5:

> Owned / wanted, read / to read, active / archived are a status on the collection that exists: one `choice` or checkbox. "My wishlist of records" in a space with Records is a property on Records, not a second collection with the same fields.

## 6. Proposed skill text changes (verbatim, minimal) — and what they did

File `repos/_agent/skills/_any.md`, rung 3 of the Structure block (the v2 text). Patch file: `shared/results/persona-life/any_md.proposed.patch`.

**C1 (F2).** Replace

> `choice` for a closed set of labels (genre, status), `relation`

with

> `choice` for a closed set of labels (genre, status; owned / wishlist and read / to read are a status too, never a second list with the same fields), `relation`

**C2 (F1) and C3 (F3).** Replace

> text for these, never a choice or collection for time.

with

> text for these, never a choice or collection for time. Asked for "folders by year" or "a list per month": say the date field already gives that, offer the grouped view, and build no folder or collection for it unless the user then insists. A filled text field that becomes a relation keeps its name; the old text stays as "… (old text)" until the user says delete.

**Tested on rig o** (v2 with exactly these sentences added; label `persona-life-proposed`):

| Scenario | v2 | v2 + proposed text |
|---|---|---|
| pl24 month lists | 0/2 green; month collections in 2 of 2 runs | 3/3 green; month collections in 0 of 3 runs |
| pl10 year folders (soft) | folders in 2 of 2 runs | folders in 0 of 3 runs |
| pl21 wishlist | 1/2 green; twin collection in 1 of 2 runs | 3/3 green; twin collection in 0 of 3 runs |
| pl06 text → relation | 2/2 green; new fields per run: records.Artist (old text):text; records.Artist page:relation; records.Artist page:relation | 3/3 green; new fields per run: records.Artist (old text):text; records.Artist (old text):text; records.Artist (old text):text |
| Regression, one run each: pl02, pl07, pl12, pl15, pl18, pl22, pl23 | green in v2 | 6/7 green — red: pl22 (Main Context says where school things go; exactly one Main Context page) |
| pl22 again (3 more runs, because of the red above) | 2/2 green | 3/4 green in all; Main Context line written in 3 of 4 |

With the text, bao answers pl24 with "You don't need separate lists for that. Every workout in Workouts already has a Date, so group or sort by Date and the months come free", and pl10 with "You may not need folders. Every trip with a date already has its year in **Start**, so Trips can be sorted or grouped by that date" — and builds nothing in either. pl21: "They're in Records, next to the ones you have. I added a Status field and put Harvest and Songs in the Key of Life down as Wishlist."

Limits of this test: three runs per scenario, persona scenarios only (not run on s01–s29 or the journeys); the block grows by about 60 words and `tests/test_skills.py` pins it. Rig o was put back on the lead's worktree candidate afterwards (`rig.sh deploy-cand o`).

**Not skill text, for the lead:** the `ref:unknown/…` links (F5) are a loop bug.

**If C2 lands:** make the soft check "no year folder pages or other new objects" in pl10 hard.
