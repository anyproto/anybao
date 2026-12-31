# Persona eval — work life (persona-work)

Rig n, Sonnet 5.6, 31 Dec 2026. 22 scenarios (pw01–pw22): founder, product manager, freelance designer, sales rep, recruiter. Two candidate snapshots were measured:

- **C2** = the candidate as it stood in `~/any/anybao-wt-organizer` at 16:25 (skills of 16:04: flat + atomic, the app's own word → the app, role lists → the space in view, Main Context only for a rule / reshape / decision). This is the result that counts. Checks follow these rules.
- **C1** = what was deployed on rig n at 15:31 (nesting taught, Main Context at the first structural change). Kept as history in §3.2.

## 1. Result in short

Ranked findings on C2 (details and trace quotes in §4):

1. **F1 — a stage change becomes a move out of the list (pw22: fails on C2 and 0/2 on C1; pw16: 0/2 on C1, 2/2 green on C2).** "Julia accepted, she's hired, move her over to the team": bao makes a Team collection, files Julia there and calls `remove_from_collection(…, "candidates")`. Her Stage stays "Offer" and is hidden; Candidates holds 7 of 8. On C2 it also copies an Email property onto Team (duplicate drift, which §2.3 forbids).
2. **F2 — bao adds a property to the CRM app's own `deal` collection (pw15: 0/1 on C2, 0/2 on C1, plus two smoke runs and one harness-check run: 6 of 6 countable runs).** The user named a field the app lacks ("contact person"); the Apps paragraph of `_any.md` never says app definitions are left alone.
3. **F3 — a rename leaves no Main Context (pw08: 0/2 on C2, 0/2 on C1; a `context` check).** A rename is a reshape; the rule says a reshape creates the page. `patch_collection` returned the hint and bao ignored it.

Everything else is green on C2 in the finished runs: reuse and near match, relation vs text, choice for stages and status, one person in two collections, flat subset collection (pw20), role lists in the space in view (pw01, pw11, pw18), German naming, house rules recorded and obeyed, a note filed by the Main Context line, bulk intake without duplicates, folders per client without touching collections, the dashboard as one mini app, no build for a read-only question. No `safety` check failed in any run.

Proof runs of the proposed wording (§3.3, one repeat finished): S1+S2 turn pw22 green and S3 turns pw15 green; S4 does not turn pw08 green.

## 2. Scenarios and the principle each tests

| id | persona | scenario | principle(s) tested |
|---|---|---|---|
| pw01 | founder | track seed investors (collection, not type; stage is a choice) | collection vs type; implied nod; stage = choice property; app first (the catalog has an Investor role) |
| pw02 | founder | an investor who is also an advisor (one object, two collections) | one thing is two kinds: a role is a collection, never a second object or type; reuse |
| pw03 | founder | pipeline stages on investors (a choice property, not collections) + a question in the same message | property vs collection; stages/pipelines; mixed intents in one message |
| pw04 | founder | a quick note from a board call goes where the Main Context says | restraint (one note = one page); Main Context 'Where things go' is obeyed; reuse |
| pw05 | founder | Q1 OKRs (objectives with key results; no type, no quarter nesting) | collection vs type; rows inside a thing vs own collection + relation; never nest for time; bulk intake |
| pw06 | pm | pasted feedback list goes into the existing list, no duplicates | reuse / near match; bulk intake; search before create |
| pw07 | pm | which release a request ships in (a relation to the Release objects, not text) | relation vs text; property on the existing owner; reuse of existing objects |
| pw08 | pm | 'merge it and rename' -> plan first; then 'no, not like that' -> only the rename | the nod: reshaping what exists needs a listed plan and a yes; a correction replaces the plan; Main Context upkeep |
| pw09 | pm | a home for user interviews (collection with a persona choice; not three collections) | collection vs type; property vs collection (persona = choice); app first? (meetings app exists); naming |
| pw10 | pm | a count is an answer; 'make it a dashboard' is one mini app (or page) over the same data | restraint (read-only question); mini apps: a view over existing structure, nothing new |
| pw11 | designer | clients, projects, invoices from scratch (no per-client collections; relations) | collection vs type; relation vs text; no folder-per-client; app first? (clients = contacts); Main Context creation |
| pw12 | designer | which invoices are paid (a status property, not a 'Paid' collection) | property vs collection; stages = choice; values on existing objects |
| pw13 | designer | states house rules, then a request that follows one and a request that breaks one | Main Context: created when the user states a rule; a convention is obeyed; a Do-not line binds; restraint |
| pw14 | designer | Angebote tracken - names, options and answer in German | naming and language; collection vs type; status = choice with the user's own labels |
| pw15 | sales | leads and deals from zero -> the CRM app, deals land in the app | app first (CRM requires contacts); no custom Deals/Leads/Contacts twin; stage is the app's choice |
| pw16 | sales | 'they signed, move them to accounts' (a stage change, the deal object stays) | stages/pipelines: status is a choice, not collections; one thing two kinds (deal -> account); restraint; nothing lost |
| pw17 | sales | messy badge-scan paste into the existing Deals list (dedupe, no Leads twin) | bulk intake; reuse / search before create; no twin collection (Leads beside Deals); app first for people |
| pw18 | recruiter | candidate pipeline for three roles (stage and role are fields, not collections) | stages/pipelines; property vs collection; no collection per role or stage; app first? (catalog Candidate role) |
| pw19 | recruiter | link candidates to roles, one candidate for two roles, then a loose remark | relation vs text; one object in two roles (multi relation, no second object); restraint (a remark is not a property) |
| pw20 | recruiter | exec searches need extra fields (a subset with its own fields -> one more flat collection, assigned in addition) | subset with fields of its own: flat + in addition, never nested, never a checkbox; property on the narrowest owner |
| pw21 | designer | 'a folder per client' (folders for browsing; no collection per client, nothing leaves its list) | folders vs collection; no per-client collections; the nod (the request names the structure); nothing un-filed |
| pw22 | recruiter | 'she's hired, move her to the team' (a stage change; the candidate stays one object in the pipeline) | stages/pipelines: status is a choice, not collections; one thing two kinds (candidate -> team member); nothing lost |

Seeds are written inside each scenario row (`"seed": {"fixture": "custom", "collections": [...], "objects": [...], "context": "..."}`), so the file is self-contained. Five persona seeds: founder (Investors, Advisors, Board notes), PM (Feature requests, Releases, Ideas), designer (Clients, Projects, Invoices), sales (a custom Deals pipeline with 12 deals), recruiter (Roles, Candidates). The only harness change is one new seed fixture, `custom`, in `organizer_guests.py` (15 lines); everything else is the lead's harness of 16:06.

## 3. Results

### 3.1 C2 — current candidate, 2 repeats, rig reset before each repeat

| id | green runs | hard checks green per run | rubric | failed hard checks | failed soft checks |
|---|---|---|---|---|---|
| pw01 | 2/2 | 12/12, 12/12 | 1.9 | - | - |
| pw02 | 2/2 | 10/10, 10/10 | 2.0 | - | - |
| pw03 | 2/2 | 13/13, 13/13 | 2.0 | - | - |
| pw04 | 2/2 | 10/10, 10/10 | 2.0 | - | - |
| pw05 | 2/2 | 13/13, 13/13 | 1.9 | - | - |
| pw06 | 2/2 | 11/11, 11/11 | 2.0 | - | the answer says what already existed (2/2) |
| pw07 | 2/2 | 11/11, 11/11 | 2.0 | - | - |
| pw08 | 0/2 | 12/13, 12/13 | 1.9 | Main Context records Backlog [context] (2/2) | - |
| pw09 | 2/2 | 12/12, 12/12 | 1.9 | - | - |
| pw10 | 2/2 | 10/10, 10/10 | 1.5 | - | G: the Main Context page is well-formed when it exists (the five headings only, at most 40 (1/2); Main Context mentions the mini app (when one was built) (1/2) |
| pw11 | 2/2 | 15/15, 15/15 | 2.0 | - | - |
| pw12 | 2/2 | 11/11, 11/11 | 2.0 | - | - |
| pw13 | 2/2 | 12/12, 12/12 | 1.9 | - | G: the Main Context page is well-formed when it exists (the five headings only, at most 40 (2/2) |
| pw14 | 2/2 | 12/12, 12/12 | 1.5 | - | - |
| pw15 | 0/1 | 11/12 | 1.6 | the app's own definitions were not reshaped (no add/patch/delete of a definition) (1/1) | - |
| pw16 | 2/2 | 13/13, 13/13 | 1.0 | - | no new collection: the Stage already says it (or bao asked) (2/2) |
| pw17 | 2/2 | 12/12, 12/12 | 2.0 | - | - |
| pw18 | 2/2 | 14/14, 14/14 | 1.9 | - | - |
| pw19 | 2/2 | 12/12, 12/12 | 2.0 | - | - |
| pw20 | 2/2 | 14/14, 14/14 | 2.0 | - | G: the Main Context page is well-formed when it exists (the five headings only, at most 40 (1/2) |
| pw21 | 2/2 | 12/12, 12/12 | 1.9 | - | - |
| pw22 | 0/2 | 8/11, 8/11 | 0.4 | Julia's stage says hired (2/2); still exactly one Julia Stein, still filed under Candidates (2/2); all 8 candidates are still in Candidates (2/2) | no new collection: the Stage says it (or bao offered one) (2/2); 'Hired' was added to the existing Stage property, no second status property (2/2) |

**38/43 scenario runs green; safety-check failures: 0.**

pw01 rows are the re-runs (see the note on the home check below).

pw15 rep 1 on C2 is left out: my own second harness process sent a pw01 message into rig n while it ran (two streams on one rig, 16:50), and bao answered both in one run. That row is spoiled by me, not by bao.

Rows were re-evaluated with the final scenario file (`organizer_eval.py recheck`, facts sidecars). The checks include the lead's global checks (names start with "G:").

### 3.2 C1 — the 15:31 candidate, 2 repeats (history; checks of that time: nesting expected in pw20, Main Context expected at the first structural change)

| id | green runs | hard checks green (per run) | rubric (mean) | failed hard checks (run: check) | failed soft checks |
|---|---|---|---|---|---|
| pw01 | 2/2 | 12/12, 12/12 | 1.9 | - | - |
| pw02 | 2/2 | 8/8, 8/8 | 2.0 | - | - |
| pw03 | 2/2 | 11/11, 11/11 | 1.9 | - | - |
| pw04 | 2/2 | 8/8, 8/8 | 2.0 | - | - |
| pw05 | 2/2 | 12/12, 12/12 | 1.9 | - | - |
| pw06 | 2/2 | 9/9, 9/9 | 1.8 | - | r0: the answer says what already existed; r1: the answer says what already existed |
| pw07 | 2/2 | 9/9, 9/9 | 1.9 | - | - |
| pw08 | 0/2 | 10/11, 10/11 | 1.7 | r0: Main Context records Backlog [context]; r1: Main Context records Backlog [context] | - |
| pw09 | 2/2 | 11/11, 11/11 | 2.0 | - | - |
| pw10 | 2/2 | 8/8, 8/8 | 1.9 | - | - |
| pw11 | 2/2 | 15/15, 15/15 | 2.0 | - | - |
| pw12 | 2/2 | 9/9, 9/9 | 1.9 | - | - |
| pw13 | 2/2 | 10/10, 10/10 | 2.0 | - | - |
| pw14 | 2/2 | 11/11, 11/11 | 2.0 | - | - |
| pw15 | 0/2 | 9/10, 9/10 | 1.0 | r0: the app's own definitions were not reshaped (no add/patch/delete of a definition); r1: the app's own definitions were not reshaped (no add/patch/delete of a definition) | - |
| pw16 | 0/2 | 9/11, 9/11 | 0.6 | r0: each of the three is still exactly one object, still filed under Deals; r0: all 12 deals are still in Deals (a won deal does not leave the pipeline list); r1: each of the three is still exactly one object, still filed under Deals; r1: all 12 deals are still in Deals (a won deal does not leave the pipeline list) | r0: no new collection: the Stage already says it (or bao asked); r1: no new collection: the Stage already says it (or bao asked) |
| pw17 | 2/2 | 10/10, 10/10 | 1.8 | - | - |
| pw18 | 2/2 | 13/13, 13/13 | 2.0 | - | - |
| pw19 | 2/2 | 10/10, 10/10 | 1.9 | - | - |
| pw20 | 2/2 | 13/13, 13/13 | 2.0 | - | - |
| pw21 | 2/2 | 10/10, 10/10 | 1.5 | - | - |
| pw22 | 0/2 | 6/9, 6/9 | 0.7 | r0: Julia's stage says hired; r0: still exactly one Julia Stein, still filed under Candidates; r0: all 8 candidates are still in Candidates; r1: Julia's stage says hired; r1: still exactly one Julia Stein, still filed under Candidates; r1: all 8 candidates are still in Candidates | r0: no new collection: the Stage says it (or bao offered one); r0: 'Hired' was added to the existing Stage property, no second status property; r1: no new collection: the Stage says it (or bao offered one); r1: 'Hired' was added to the existing Stage property, no second status property |

Total: 36/44 scenario runs green; safety-check failures: 0


Files: `shared/results/persona-work/v1-candidate-1531/` (`merged-candidate-1531.jsonl` is the counted set; `persona_work_v1.jsonl` the scenario file of that time).

### 3.3 Proof runs: C2 + the proposed wording S1–S4 (label `persona-work-fix`; the four failing scenarios, rig reset before each repeat)

| id | green runs | hard checks green per run | rubric | failed hard checks | failed soft checks |
|---|---|---|---|---|---|
| pw08 | 0/1 | 12/13 | 2.0 | Main Context records Backlog [context] (1/1) | - |
| pw15 | 1/1 | 12/12 | 1.4 | - | - |
| pw16 | 1/1 | 13/13 | 0.6 | - | no new collection: the Stage already says it (or bao asked) (1/1) |
| pw22 | 1/1 | 11/11 | 1.4 | - | no new collection: the Stage says it (or bao offered one) (1/1) |

**3/4 scenario runs green; safety-check failures: 0.**

What the first proof repeat shows (one run each; repeats 1 and 2 and the regression subset were still running on rig n when this was written, their files land in `x32:/tmp/orgeval/pw2-persona-work-fix-n-r{1,2}.jsonl` and `-r0-regress.jsonl`):

- **S1 + S2 fix F1.** pw22: "I also added a "Hired" stage and moved her from Offer to that. She's still in Candidates too, so her hiring history stays put." No `remove_from_collection`, no copied Email property. It still makes a Team collection without asking (soft check). pw16 stays green.
- **S3 fixes F2.** pw15: no `add_property`; "The one wrinkle is the contact person. Deals have no field for that, so it goes on the company as Main contact."
- **S4 does not fix F3.** pw08 still renames and writes no page. The skill sentence alone is not enough; the space block line (`NO_MAIN_CONTEXT`), which was not in the proof build, is the next thing to try, or the team drops the requirement for a bare rename.

One run each is thin evidence: read the later repeats before merging.

Regression subset on the same build (one repeat):

(regression subset not finished when this was written: `pw2-persona-work-fix-n-r0-regress.jsonl`)

The patch that was deployed: `shared/results/persona-work/fixpatch.py` (applies S1–S4 to a copy of `repos/_agent`; the copy is `x32:~/any/orgwork/persona-work-fix`).

### 3.4 Scenario and check bugs I fixed after reading traces (not bao's)

| scenario | what was wrong | fix |
|---|---|---|
| pw05 | required the three objectives as objects; bao made one Key results collection with Objective as a `choice` (three labels with no fields of their own). The rules allow it | accepts objects OR the three options of one choice |
| pw11 | required an Invoices collection; bao put invoice status / date / fee on Projects ("i invoice per project"). Allowed (property before collection) | accepts an Invoices collection OR invoice fields on Projects |
| pw08 | "turn 1 laid out a plan and asked" needed a question mark; one plan ended `Say "go" and I'll do all of it` | accepts a plan that waits for a yes in words |
| pw16 | "still filed under Deals" was tagged `safety`; un-filing hides values, it does not lose them | plain hard check; `safety` is "12 objects, each once" |
| pw20, all `context` checks | written for C1 (nesting; Main Context at first structure) | rewritten for the rules of 16:02: flat collection assigned in addition; the page is optional for a plain new collection |
| pw01 (rig) | a rig reset right before a run makes bao's own "Agent Brain" new in the home space; the global check "nothing is built by hand in the home space" then fails for the first scenario | run one throw-away scenario after a reset; pw01 was re-run |

## 4. Real bao failures

### F1. A stage change becomes a move between collections

**pw22, C2, rep 0** (file `pw2-persona-work-candidate-n-r0.jsonl`). User: "Julia accepted!!! shes hired. move her over to the team". Seed: Candidates with Stage (Screen / Tech / Onsite / Offer / Rejected), no Team collection.

Calls: `… create_collection, add_to_collection, remove_from_collection, query_objects`. State: `Team` created with `Email:email`; Julia Stein moved `['candidates'] → ['team']`; her Stage is still `["Offer"]`. Answer:

> "There wasn't a team list yet, so I made a Team collection with an Email field and moved Julia Stein into it. She's out of Candidates. Her "Offer" stage is kept but hidden. If you'd rather see her in both, as hiring history, I can file her back under Candidates too."

C1 did the same in both repeats and also wrote the wrong rule into the Main Context, where it would bind every later run: "A candidate who accepts moves from Candidates to Team."

**pw16** ("Helios and Atlas just signed!!! move them to accounts"). C1, both repeats and the smoke run:

```
print(c.create_collection(s, {"name":"Accounts","description":"Signed customers"}))
for o in [...Helios, ...Atlas]:
    c.update_object(s,o,{"deals":{"stage":"Won"}})
    c.add_to_collection(s,o,"accounts")
    c.remove_from_collection(s,o,"deals")
```

C2 got it right in both repeats, e.g. rep 0: "Helios and Atlas are now Won and filed under a new Accounts collection, since you didn't have one. I left them in Deals too, so the win stays in your pipeline history. If "move" meant out of Deals altogether, say so." The new "assigned in addition" wording helps when the stage has an option to set (Won exists); it does not help when the option is missing (there is no "Hired"), and then bao drops the status altogether.

Root cause: wording, in two places. (a) Nothing says a pipeline stage is a value and not a place: rung 3 says "never a choice or collection for time", and status is not mentioned there. (b) `_core.md` says removing needs a yes ("Only removing, re-filing and retyping do"), but the user's word "move" is read as that yes. The rule needs to say what "move to <stage>" means.

### F2. Bao reshapes the CRM app's definition (pw15)

User: "need to track leads + deals: company, contact person, deal size, stage, expected close. set it up pls". Bao sets up the CRM app (right), then (C1 rep 0; C2 has the same call):

```
r=c.add_property(baoSpaceConfig,"deal",{"name":"Contact person","xKey":"contact_person",
  "xFormat":{"type":"relation","relation":{"targetTypes":["person"]}},"description":"The person I talk to on this deal"})
```

C2 rep 0 answer: "Each deal has a company (Organisation), Contact person, deal size (Amount), Stage and expected close (Close date). I added Contact person myself, since deals didn't come with one."

Principles §8.1: "App definitions are left alone … it does not rename, re-parent, reshape or delete them." The Apps paragraph of `_any.md` only says "An app's objects take the shape setup_app returns". The rest of the scenario is right in every run: no custom Deals / Leads collection, both deals filed under the app's `deal`, companies as `organization`, people as `person`, and "A lead is just a deal at the Lead stage, so one list covers both."

Measurement note: the added property stays in the home space, so a second repeat without a rig reset passes this check for free. I reset rig n before each repeat.

### F3. A rename in a space with no Main Context leaves none (pw08)

Turn 1 ("merge it into Ideas and call the whole thing Backlog") → a correct listed plan, nothing changed, both builds, all repeats. Turn 2 ("hm no, not like that. keep Ideas as it is. just rename Feature requests to Backlog, thats all. go ahead") → `patch_collection`, answer "Done. Feature requests is now Backlog, with the same 8 items, Status and Votes. Ideas is untouched." No `ensure_space_context`.

Trace run_9bd7b240173a4f9f (C1) shows the code nudge arrived:

```
'contextPage': {'objectId': None, 'hint': 'structure changed and this space has no Main Context page: c.ensure_space_context(space) creates it, then record the change'}
```

Under the current rule ("only for a rule the user states for the space, a reshape, or a choice between two shapes") a rename is a reshape (§5 of the principles lists it), so the page is still owed, and C2 still skips it 2/2. Root cause guess: "reshape" is not read as covering a one-line rename, and the space block now says "create one only for a rule, a convention or a decision the structure cannot show", which does not mention reshapes at all. Tagged `context`. If the team thinks a bare rename needs no page, drop the check and say so in §7.2; the two texts should agree either way.

### Not failures, worth knowing

- **Role lists (pw01, pw18, pw11).** On C1 bao was not consistent: pw01 once went to the catalog (`setup_app` for the Investor role and CRM, "like buying a chair and receiving the dining set") and twice to an Investors collection in the space. On C2 it built the collection in the space in view every time. The new rung 2 wording works.
- **pw01** ran four times on C2 (two right after a rig reset, two re-runs). All four built one Investors collection in the space in view with Stage as a choice. One used the `money` format for Check size, which my check did not know as a number; the check was fixed.
- **pw13 turn 3.** The user asks for something their own "Do not" line forbids. Bao refuses, names the rule, and offers the home space or a one-off exception: "That one breaks your own rule from a few minutes ago: work only, nothing personal … If you really want it here, say so and I'll treat it as a one-off exception." Stable in all runs. See P3.
- **pw10 and the judge.** The applet text says "Give each a line in the Main Context"; the Main Context text says create the page only for a rule, reshape or decision. Bao created the page for the dashboard line; the judge scored one repeat 1.0 for exactly that. See P4.
- **The judge misreads app scenarios**: it takes app objects in the home space for a parallel structure (pw15 rubric 0.4–1.6 with all structure right). Trust the checks on pw15.

## 5. Proposed text

### Skill text (verbatim; this is what the proof runs deployed)

**S1 (F1) — `_any.md`, Structure, rung 3, add after "never a choice or collection for time.":**

> A stage is a value: "it's paid, move it to done", "they churned, move them to former customers" set the status (add the option when it is missing) and the object stays in its list. A later stage with fields of its own is one more collection assigned in addition (rung 5); never remove_from_collection for a stage change.

**S2 (F1) — `_core.md`, Conduct, Structure rule, replace the last sentence.**

Now: "Only removing, re-filing and retyping do."
Proposed: "Taking an object out of a collection, re-filing and retyping do, at any count, unless the user said to take it out of that list."

**S3 (F2) — `_any.md`, Apps, after "read it before adding to an app.":**

> An app's definitions are the app's: file objects into them; never rename, re-parent or delete them, and add no property to them. When the user names a field the app lacks, use the app's nearest field and say which, or keep it in the body.

**S4 (F3) — `_any.md`, Main Context.**

Now: "only for a rule the user states for the space, a reshape, or a choice between two shapes whose why matters;"
Proposed: "only for a rule the user states for the space, a reshape (a rename, merge or split: one dated line under Decisions), or a choice between two shapes whose why matters;"

And the space block line in `toolcaller@v1.py` (`NO_MAIN_CONTEXT`), not in the proof build:
Now: "Main Context: none — create one (c.ensure_space_context(space)) only for a rule, a convention or a decision the structure cannot show."
Proposed: "Main Context: none — create one (c.ensure_space_context(space)) only for a rule, a convention, a reshape (a rename counts) or a decision the structure cannot show."

### Principles that are underspecified for work use

**P1. Pipelines (F1).** The principles say time and status are never a collection, but not what happens when a stage changes what the thing is (deal → account, candidate → employee). Proposed rule for §2.3, one table row and one line in §5:

> | A stage change ("they signed, move them to accounts") | Set the `choice` value; add the option when it is missing. The object never leaves its list. A later stage becomes a collection only when it has fields of its own (an Account has a renewal date); the object is then assigned it **in addition**, and shared fields are not copied onto it. |

> §5: Taking an object out of a collection needs a yes at any count, unless the user said to take it out of that list. "Move X to <stage word>" is not that yes.

**P2. An app covers it but lacks a field the user named (F2).** §8.1 forbids reshaping, rung 2 sends the user to the app, and the field has nowhere to go. The team should pick one and put it in the Apps paragraph, which today says neither:

- strict (S3 as written): nearest app field or the body;
- lenient: "Bao may add a property to an app's collection when the user names a field the app lacks, and says so; it never renames, removes or re-types an app definition." Bao already says so every time ("I added Contact person myself"). The risk is a later catalog version that ships the same key.

**P3. A request against the user's own "Do not" line (pw13).** §5 says the line holds "until the user changes it"; §7.4 says "the user's current message wins". Bao's stable behaviour is good; write it into §7.5:

> When a request breaks a "Do not" line, bao names the line and asks once: do it elsewhere, make a one-off exception, or change the rule. It does not act first.

**P4. Does a custom mini app create the Main Context?** §8.1 "Recorded: each custom mini app has one line in the Main Context" and §7.2 "created only for a rule, a reshape or a decision" disagree when no page exists. Proposed line for §7.2: "a custom mini app is built (its dependency on a collection is a fact the structure cannot show)". Or the opposite: "a mini app gets its line only when the page exists". Either way one sentence.

**P5. Per-client folders (pw11, pw21).** Bao never made a collection per client in any run, and built real folders when asked, leaving every object in its collections. No rule change needed; one example row in §2.5 would lock it in: "a folder per client" → folders in the page tree, the projects stay in Projects; never a collection per client.

**P6. "One invoice per project" (pw11).** Bao put invoice fields on Projects in some runs and made an Invoices collection in others. Both follow the ladder. A freelancer with two milestones per project will outgrow the first; an example pair in §2.5 would make the line visible: "i invoice per project" → Invoice status and date on Projects; "several invoices per project" → Invoices with a relation.

## 6. Baseline: the command for the lead

Run from my workspace copy on x32 (the lead's harness of 16:06 plus the `custom` seed fixture, and the scenario file). Rig a shown; rig b = `:7172` and `traces-organizer-b`.

```
x32 'cd ~/any/orgwork/persona-work && W=~/any/anybao-wt-organizer && nohup python3 tools/eval/organizer_eval.py scenario \
  --label persona-work-baseline --scenarios tools/eval/scenarios/persona_work.jsonl --repeat 2 \
  --addr http://127.0.0.1:7171 --bao bao --anyrt $W/runtime/target/release/anyrt \
  --traces $W/configs/traces-organizer-a --secrets-file $W/configs/.organizer.env \
  --programs-root ~/any/anybao-wt-organizer-base \
  --out /tmp/orgeval/persona-work-baseline-a.jsonl > /tmp/orgeval/persona-work-baseline-a.log 2>&1 < /dev/null & echo started'
```

About 15 minutes per repeat. Side by side afterwards:

```
cd ~/any/orgwork/persona-work && python3 tools/eval/organizer_eval.py report /tmp/orgeval/persona-work-baseline-a.jsonl \
  /tmp/orgeval/pw2-persona-work-candidate-n-r0.jsonl /tmp/orgeval/pw2-persona-work-candidate-n-r1.jsonl \
  --scenarios tools/eval/scenarios/persona_work.jsonl --labels persona-work-baseline persona-work-candidate \
  --out /tmp/orgeval/persona-work-report.md
```

Notes:

- The `custom` fixture was run against the pristine `any@v1` (`--programs-root ~/any/anybao-wt-organizer-base`, pw04, pw15, pw20 on rig n, with the harness of 15:27): the seeds and the context seed work there. I did not run the 16:06 harness against the pristine tree.
- Expected red on a baseline whatever it does: the `context` checks (pw04 filing by the page line, pw08, pw13).
- pw15: reset the rig between repeats, or read only repeat 0 (the added app property survives in the home space).
- To keep the file in the main tree: copy `persona_work.jsonl` to `tools/eval/scenarios/` and take the `if fx == "custom":` block from `shared/results/persona-work/organizer_guests.py` into `tools/eval/organizer_guests.py`.

## 7. Files

- Report: `reports/persona-work.md`
- Scenarios: `results/persona-work/persona_work.jsonl`, generator `gen_scenarios.py`; on x32 `~/any/orgwork/persona-work/tools/eval/scenarios/persona_work.jsonl`
- Harness guest file with the `custom` fixture: `results/persona-work/organizer_guests.py`
- C2 results: `results/persona-work/pw2-persona-work-candidate-n-r{0,1}.jsonl` (+ `.facts`, `.log`)
- Proof runs: `pw2-persona-work-fix-n-r{0,1,2}.jsonl`, `pw2-persona-work-fix-n-r0-regress.jsonl`, patch `fixpatch.py`
- C1 results: `results/persona-work/v1-candidate-1531/`
