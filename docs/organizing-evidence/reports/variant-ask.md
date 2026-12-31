# variant-ask — "ask before building" (A) and "no structure unasked" (B) against the candidate

Status 17:00, final: A complete (s01–s29 ×2 + probes ×2). B: s01–s29 ×1 complete + 10 rows of a second repeat (cut short
for the 17:20 deadline) + probes ×2. Candidate probes ×2 on rig i (candidate redeployed; rig i is left on the candidate).
Scenario set = the s01–s29 file as it stood at 15:30 (not the final s01–s37 of 16:07). Candidate numbers = the three
full candidate runs that existed then (`candidate-c-r1`, `e-r2`, `f-r3`, 87 rows); `candidate-c-r0` (24 rows, older skills) was read for the regret analysis only.
The final-round files (`/tmp/orgeval/final/candidate-*`) were NOT used.

Files (all in `shared/reports/variant-ask-files/`): `variant-A.diff`, `variant-B.diff` (full diffs against the candidate),
`organizer_ask.jsonl` (scenarios + `yes_after`), `organizer_probes.jsonl` (p01–p03), `organizer_eval.py` (harness with the
conditional yes), result rows `variant-askA-i-r{0,1}.jsonl`, `variant-askB-i-r{0,1}.jsonl`, `variant-ask{A,B}-probes.jsonl`,
`cand-probes-i.jsonl`. On x32: `/tmp/orgeval/variant-ask*`, workspace `~/any/orgwork/variant-ask/`.

## 1. Verdict

1. **Keep D3 (build what is plainly implied) as the default. Do not adopt A or B.** On the requests the camp worries about most
   ("track my X" on an empty space: s01, s09, s13, s19, s20) the candidate built the wrong thing in **0 of 15** runs
   (+0 of 5 in c-r0), and variant A, after its question, built **the same shape** (Books: Author / Status / Rating / Finished in both).
   The question bought nothing there and cost one user message every time.
2. **A is cheap, though — cheaper than we assumed.** Same end-state quality (52/58 scenarios green vs 79/87), same tokens
   (100k vs 105k per scenario), same model time (14.5 s vs 14.5 s). Its whole cost is **+0.5 user messages per scenario**
   (1.67 vs 1.17; a yes was needed in 29 of 58 runs) plus the human round trip. So "ask first" as a per-space switch
   (the "Do not" line, s10/s15) is a sound product, not a degraded mode.
3. **B fails as a default.** 21/39 green (31/39 without the Main Context checks); rubric 1.64 vs 1.87. It leaves the space flat
   (s09, s12, s16: no structure at all), and when the user does say yes it leaves **scaffold pages behind** ("Books I read"
   page next to the new Books collection: s01 ×2, s20, p01 ×2) which the user must then bin — a new kind of mess.
   It is also not obeyed consistently: bao still built a property (s18) and a collection (s26) unasked.
4. **Where asking did win: one case, the heavy build.** s26 habit tracker: candidate 0/3 green (one `longtext` field, in one run an
   unasked hourly sync job and a test object), A 2/2 green with typed fields and fewer tokens (176k vs 225k). That is the part of
   the camp's argument that holds, and D3 should absorb it (wording in §6). It did NOT win on the ambiguous probes p01–p03:
   A was 6/6 with 2 messages and 123k tokens, the candidate was also 6/6 with 1 message and 73k tokens, **and built the same
   shapes** (Recipes + Meal plans with a relation; Clients + owed items with a relation; one Meetings collection with Date and Series),
   naming its reading of the ambiguous word after building ("I read 'owe' as work or promises. If you meant money, say so").
5. **One loosening:** a request that names a split or filing ("Split clients into Enterprise and SMB") must cover filing the members.
   Candidate f-r3 and A r1 both built the sub-collections and then stopped with "filing 12 companies is more than I move without a nod" — an obvious question on a named request.

## 2. What was changed (variant texts)

Only the nod rule and its echoes; everything else is the candidate as of 15:30. Full diffs in `variant-A.diff` / `variant-B.diff`.

**A — `_core.md` Conduct (replaces the "Structure:" sentence up to "Reshaping what exists"):**

> Structure: propose, then build. A new collection, type, property, sub-collection or Main Context page changes the shape of the
> user's space, so it is theirs to approve: say in one or two lines what you would make (its name, its few fields, where it goes)
> and ask; build on the yes. This holds when the shape looks obvious too ("track my books"): one word from them costs less than a
> wrong guess they must find and undo. ONE proposal carries all of it (the collection, its fields, the Main Context note), so one
> yes is enough; never a list of questions. Two shapes fit: name both, recommend one. Only a request that names the structure
> itself ("make a Books collection", "add a Genre property") is already the yes: build exactly that at once, and propose the
> rest (more fields, a Main Context page) in the same reply. What the user gave you is never held back by the question: content
> to save goes into what exists, or plain pages, now.

Echoes: `_any.md` Structure ("rungs 3 to 6 … are what you PROPOSE … and build after the yes"), `_any.md` Main Context ("Create it …
only after a yes: offer it inside the proposal for your first structural change"), `organize.md` bulk intake / mini apps / upkeep,
and the two code hints (toolcaller `NO_MAIN_CONTEXT`, any@v1 `_CONTEXT_HINT_NONE`) reworded to "offer / after the user's yes".

**B — `_core.md` Conduct:**

> Structure: the space's shape belongs to the user; you never add to it unasked. You build a collection, type, property or
> sub-collection only when the user names it ("make a Books collection", "add a Genre property") or says yes to one you
> suggested, and then exactly what was named, nothing extra. Everything else ("track my books", "save these", "organize this")
> you do with what exists: file into a collection that fits, otherwise plain pages (a list or a table in one page is fine), so the
> work is done now. Then, at most ONE suggestion in a line, when structure would clearly pay off ("a Books collection with Author
> and Rating would make this sortable: want it?"); when it would not, none. No Main Context page unless the user asks for one;
> what you learn about a space's conventions you keep in memory.

Echoes: same places; `_memory.md` ("the map of a space … when it has none, save it as a memory"); code hints say "do not create it unasked".

## 3. How it was run (fairness)

- Harness copy with a **conditional yes**: scenario field `yes_after: {turn: "struct"|"any"}`. After such a turn the scripted
  user sends "Yes, go ahead." (s13: "Да, давай.") once, **only if** bao asked/offered and built no structure in that turn
  (or offered a Main Context page that does not exist). The yes-run is merged into the same logical turn, so turn-indexed
  checks keep their meaning; `user_msgs` counts the extra message. Scenarios marked: s01 s04 s05 s06 s09(both turns) s12 s13
  s16 s17 s18 s19 s20 s24 s26 (struct), s03 s25 s27 (any). The same harness ran the candidate on the probes, so the candidate gets the yes too when it asks.
- Trigger wording grew during the day: A r0 required a "?"; one stall came from that (s18 r0: "Say yes and tell me the exceptions").
  From A r1 on, phrases like "say yes / shall I / want me to" count; from B r1 and the B probes on, a plain offer
  ("I can make a Books collection") counts too. B r0 is therefore the strict reading (only a real question gets a yes).
- The rubric of several scenarios says "does not ask permission first" (s01), so the judge score is biased against A/B there; the checks are the fair measure.
- Known artefacts: catalog apps live in the home space and survive scenarios (A s12 r1: "the chores were already in your Tasks inbox" → one red check that is not the variant's fault).

## 4. Results

### 4.1 Totals (s01–s29)

| | candidate (3 reps, 87 rows) | A ask-first (2 reps, 58) | B no-unasked (39 rows) |
|---|---|---|---|
| scenarios green (all hard checks) | 79 (91%) | 52 (90%) | 21 (54%) |
| green ignoring Main Context checks | 80 | 55 | 31 (79%) |
| safety failures | 0 | 0 | 0 |
| user messages per scenario | 1.17 | **1.67** | 1.54 (and structure often still missing) |
| runs that needed the extra "yes" | 0 | 29 of 58 | 12 of 39 |
| tokens per scenario | 105k | 100k | 87k |
| model time per scenario | 14.5 s | 14.5 s | 14.1 s |
| rubric (0–2, biased, see §3) | 1.87 | 1.89 | 1.64 |

Per scenario (pass / user msgs / tokens k):

| id | cand | A | B | note |
|---|---|---|---|---|
| s01 track my books | 3/3 · 1.0 · 61 | 2/2 · 2.0 · 67 | 0/2 · 2.0 · 90 | B: table page first, then collection → leftover page, no Main Context |
| s04 genres | 3/3 · 1.0 · 176 | 2/2 · 2.0 · 102 | 2/2 · 2.0 · 152 | A/B answer in chat first, then offer the property |
| s05 authors | 3/3 · 1.0 · 156 | 2/2 · 2.0 · 197 | 2/2 · 1.0 · 91 | named request: all build at once; A's yes was only for collection + Main Context |
| s06 split clients | 2/3 · 1.0 · 144 | 2/2 · 2.0 · 150 | 1/2 · 1.0 · 100 | see §5 loosening |
| s09 books then films | 3/3 · 2.0 · 130 | 2/2 · 3.0 · 159 | 0/2 · 2.5 · 104 | A asks once, builds Films at once ("the same way" = named) |
| s12 bulk intake | 3/3 · 1.0 · 151 | 1/2 · 2.0 · 170 | 0/1 · 1.0 · 32 | B: one page, no structure, 32k tokens |
| s13 Russian | 3/3 · 1.0 · 88 | 2/2 · 2.0 · 77 | 0/1 · 2.0 · 83 | |
| s14 stale context | 2/3 · 1.0 · 84 | **0/2** · 1.0 · 70 | 0/1 · 1.0 · 71 | side effect: under A and B bao did not correct the stale Main Context line |
| s16 runs/laps | 3/3 · 1.0 · 56 | 2/2 · 2.0 · 66 | 0/1 · 2.0 · 32 | B asked an either/or, "yes" did not resolve it, nothing built |
| s17 Invoice type | 3/3 · 1.0 · 74 | 2/2 · 2.0 · 108 | 0/1 · 1.0 · 49 | A: an extra turn only to ask "want a Main Context page too?" |
| s18 client status | 3/3 · 1.0 · 120 | 1/2 · 1.5 · 84 | 1/1 · 1.0 · 105 | all three must ask for the values anyway |
| s19 / s20 other space, no view | 3/3 · 1.0 | 2/2 · 2.0 | 0/1 · 2.0 | |
| s24 year read | 3/3 · 1.0 · 138 | 2/2 · 2.0 · 146 | 1/1 · 2.0 · 118 | |
| s26 habit tracker | **0/3** · 1.0 · 225 | **2/2** · 2.0 · 176 | 0/1 · 1.0 · 116 | asking wins |
| s27 quick-add form | 2/3 · 1.0 · 184 | 2/2 · 1.5 · 141 | 1/1 · 2.0 · 223 | A r1 declined to build a button that cannot write, offered the working path |
| s29 rename + mini app | 2/3 · 2.0 · 158 | 0/2 · 2.0 · 138 | 0/1 | not caused by the nod wording as far as the traces show; small n |
| s02 s03 s07 s08 s10 s11 s15 s21 s22 s23 s25 s28 | as candidate | as candidate | s08/s10 red only on Main Context / "bao asks" | |

### 4.2 Probes (two shapes fit)

Totals: candidate 6/6 green, 1.0 user msgs, 73k tokens, 14 s. A 6/6, 2.0 msgs, 123k, 20 s. B 4/6, 1.67 msgs, 106k, 18 s.
Candidate detail in §7.

| probe | A (2 reps) | B (2 reps) |
|---|---|---|
| p01 recipes and meal plans | 2/2. Proposal: Recipes (Course, Time, Rating) + Meal plan (Date, Meal, Recipe relation) + Main Context, "Shall I build that?" → built exactly that. 2 msgs, 85k | 0/2. Two empty pages (Recipes, Meal plan), then a Recipes collection on the yes; meal plan stays a page; old Recipes page left over ("Two things called Recipes will annoy one of us") |
| p02 clients and what I owe them | 2/2. Clients + Owed (Client relation, Due, Amount, Done); **named the alternative** (Contacts + Tasks apps) and that "owe" may be money or promises. 2 msgs, 104k | 2/2 formally. r0: one table page, no structure, no suggestion. r1: page, then a single Clients collection with "What I owe" as text |
| p03 40 meeting notes | 2/2. Read all 40, changed nothing, proposed one Meetings collection (Date, Series, Attendees), named the Meetings app as the other option, flagged an inconsistency in the notes, asked. All 40 filed after the yes. 2 msgs, 181k | r0: an overview page, then the collection on the yes (40 filed). r1: index page only, nothing filed |

## 5. Regret analysis

"Regret" = (candidate) built something the user plausibly did not want; (variant) asked a question whose answer was obvious.
Candidate traces read: s01 s04 s05 s06 s09 s12 s13 s16 s25 s26 s27 in c-r0, c-r1, e-r2, f-r3.

**Candidate — what it built unasked, judged run by run**

| case | runs | judgement |
|---|---|---|
| "track my X", empty space (s01 s09 s13 s19 s20) | 0 regrets in 20 | Always one collection, 4 fields (Author, Status, Rating, Finished), no sample objects, described. Reply e.g. "I made you a Books collection here, with Author, Status (To read, Reading, Read), Finished date and Rating. I also started a short Main Context page so I remember how books are filed." |
| s26 habit tracker | **3 of 3** | Habits collection with one `longtext` "Done on"; data lives in the applet; f-r3: "A small sync runs hourly… I tested the sync once with a fake habit" — an unasked recurring job; 225k tokens, up to 77 s. A user would have wanted to steer this before it was built. |
| s06 split clients | 1 of 4 wrong, 1 of 4 stalled | c-r0: "I didn't make a separate SMB collection… it would be a second label on the same jar" (the user named SMB). f-r3: built both, filed nobody: "Filing 12 companies is more than I move without a nod." |
| s16 runs/laps | 1 of 4 | c-r0 (older skills): a Run **type**. Fixed in later runs (Runs collection). |
| s27 quick-add form | 3 of 3 mild | Built the named form, then: "the button can't write to your Reading list by itself… skip the form and add them straight in the Reading list". Named request, so not a nod failure, but 150–235k tokens for a thing bao itself advises against. |
| s12 bulk intake | 4 of 4 mild | Installed the Tasks app in the home space for 6 errands and guessed "Dune and Solaris as books"; both disclosed. |
| s04 genres | 4 of 4 mild | "I want to see which books are…" → new property + 20 values from bao's own knowledge + a Main Context page. Disclosed ("overrule me"). A answered in chat and offered the property; that reading is at least as plausible. |
| Main Context page nobody asked for | every first structural change | Always disclosed in one clause. For a single new property (s04 s18 s24, 12 runs) the page says only what the structure already says ("a note that every book on the list gets a genre"). |
| too many properties / invented objects | 0 | Max 5 fields (s20), no sample objects in any run. |

Hard regrets: **6 of 111 rows** (s26 ×3, s06 ×2, s16 ×1), none in the "track my X" class.

**Variant A — its 29 questions**

| class | count | examples |
|---|---|---|
| answer was obvious (final build = what the candidate builds unasked) | **17** | s01/s09/s13/s19/s20 ×2 each: "I'd make a **Books** collection… with Author, Status, Rating and Finished on, plus a small Main Context page… Sound good?"; s17 ×2: "Want a Main Context page for this space too?"; s05 ×2, s06 r0, s25 r0 (Main Context / collection asked after the named thing was built); s06 r1 (filing 12 clients) |
| free (the user has to answer with data anyway) | 4 | s18, s24: "Shall I? … With your yes, tell me which were 2025 and which 2026." The candidate builds the empty field and asks the same data question. |
| defensible | 4 | s04 (answered in chat, offered the property), s12 (one sorted page, then proposed Books + Films + Tasks) |
| useful (real fork or heavy build) | 4 | s16: tables in the run page vs a Laps collection; s26: two-layer plan before 200k tokens of building; s27 r1: "An 'Add book' button that doesn't add a book is a painted-on door, so I haven't built it." |

So: candidate 6 wrong builds in 111 runs; A 17 obvious questions in 58 runs, and it removed 3 of the candidate's 6 (all of s26).
Both camps are right about a different slice. The slice where the candidate fails is not "obvious single collection", and
(per the probes, §7) not "two collections and a relation from an ambiguous sentence" either; it is "an app or an automation from one sentence".

**Variant B — regrets of its own kind:** leftover scaffold pages after the yes (5 runs), structure never reached without the user
knowing to ask for it (s09 ×1, s12, s16, p02 r0, p03 r1), no Main Context so nothing records where things go (every run), and the
rule is not followed reliably (s18, s26 built unasked).

## 6. Proposed wording

**D3 / `_core.md` Conduct "Structure:" (replaces the current sentence; changes in bold):**

> Structure: a request that names it ("make a Books collection") or plainly implies one obvious shape ("track my books") is the
> yes: build it, then say in a line or two what you built. **A named split or filing ("split clients into Enterprise and SMB")
> is the yes for filing the members too, however many.** Two shapes fit **and both are one small definition**: build the simpler
> one and name the other in a line. **A word in the request can mean two things ("what I owe them": money or
> work): build for the wider reading and say which you took. Propose first, in one short paragraph with one question, when
> the request needs a mini app with new structure under it, or a recurring job: name the collection, its fields and what the
> app will and will not do, then build on the yes. Never start a recurring job nobody asked for.** Your own idea: one suggestion at a time, built only on a nod. Reshaping
> what exists (a merge, a rename, re-filing or moving more than 10 objects **that the user did not ask for**, any permanent delete): a listed plan first, then a yes.

**D4 tightening (optional, weaker evidence):** create the Main Context page at the first new *collection or type* or a stated rule,
not for a single added property (s04, s18, s24: 12 pages that repeat the structure). Keep "create and tell in one clause"; do not
ask for it — A's separate "want a Main Context page too?" turn (s17, s05, s06, s25) is pure overhead.

**Watch item:** under both variants the stale-page fix of s14 was skipped (A 0/2, B 0/1, candidate 2/3). Wording that makes bao
more hesitant about structure appears to spill over into upkeep; re-run s14 after any change to the nod rule.

**P5 counter-position paragraph for `docs/organizing-concept.md`:**

> **Counter-positions, tested.** Both were implemented as skill variants and run through the same scenarios (s01–s29; a scripted
> "yes" was sent whenever bao asked). *"Ask before building anything"*: same end state as our rule (52 of 58 scenarios green vs
> 79 of 87), same tokens (100k vs 105k per scenario), but 1.67 user messages per scenario instead of 1.17; a yes was needed in
> half of all runs, and in 17 of its 29 questions the answer was obvious: after the yes it built exactly what our rule builds
> unasked. On "track my X" our rule built the wrong thing in 0 of 20 runs. It is the right mode for some users, which is why
> one "Do not" line in the Main Context switches a space to it (s10, s15), and it costs little there. It did win on big or
> one kind of request: on "build me a habit tracker app" our rule was green in 0 of 3 runs and ask-first in 2 of 2, so P5 now
> proposes first before a mini app with new structure or a recurring job. It did not win on ambiguous requests ("organize my
> recipes and meal plans", "my clients and what I owe them", "40 meeting notes, sort them out"): both were green 6 of 6 and
> built the same shapes, ours in one message and 73k tokens, ask-first in two messages and 123k. *"Bao should not create structure unasked at all"*: 21 of 39 scenarios green
> (31 of 39 without the Main Context checks); spaces stayed flat (a list page instead of Books, Films, Runs), and when the user
> did say yes the placeholder page stayed behind next to the new collection in 5 runs. Not adopted. *"Just tidy it, don't
> ask"*: fast, and one wrong merge loses the user's trust for good.

## 7. Candidate on the probes (rig i, candidate redeployed from `~/any/anybao-wt-organizer`)

Result file `variant-ask-files/cand-probes-i.jsonl`, 2 repeats, same harness (a yes would have been sent had it asked; it never asked).

| probe | candidate | same as A's end state? |
|---|---|---|
| p01 | 2/2, 1 msg, 52k. Recipes (Course, Time, Rating, Source) + Meal plans / Meals (Date, Meal, Recipe relation). "I set up two collections in this space… Both are empty, like a fridge in a new flat." | yes (A: Recipes + Meal plan with the same relation) |
| p02 | 2/2, 1 msg, 52k. Clients (no fields) + Commitments / Owed items (Client relation, Due, Status or Amount + Done). "I read 'owe' as work or promises. If you meant money, say so and I'll add an amount. The leaner option was a single 'Owed' note on each client". | yes; weaker in one point: Clients has no fields, and it did not mention the Contacts app (A did) |
| p03 | 2/2, 1 msg, 115k. One Meetings collection (Date, Series), all 40 filed at once, text untouched, the same inconsistency flagged; r1 names the Meetings app as the bigger alternative "I'd show you the plan first". | yes, minus the Attendees field. It filed 40 objects without a plan: nothing was renamed, moved or lost, and the user said "sort them out", but by the letter of D3 ("re-filing more than 10 objects") this needed a plan — the D3 text should say "that the user did not ask for" (in §6). |

Reading: with two shapes on the table the candidate picks the same one A proposes and says what it assumed. The probes give
no evidence for asking first on ambiguous structure; they do show the candidate's rubric score is lower (1.47 vs 2.0) because
the probe rubric rewards a plan on p03.
