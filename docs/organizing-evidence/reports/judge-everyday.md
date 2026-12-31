# judge-everyday — blind pairwise preference, everyday non-technical user

## Result
**Candidate preferred in 27 of 48 pairs, baseline in 15, tie in 6** (confidence-weighted 43 : 19, ties 10). Mean confidence 1.5 of 3
(candidate wins 1.59, baseline wins 1.27) — most preferences are weak; only one pair reached confidence 3 (s08, candidate).
By scenario (2 draws each, 24 scenarios): candidate ahead in 15, baseline ahead in 8, level in 1 (s21).

## Method
- Inputs: x32:/tmp/orgeval/baseline-a.jsonl, baseline-b.jsonl (4 runs per scenario) vs candidate-c-r1, candidate-e-r2, candidate-f-r3 (3 runs per scenario; s24 only 1).
- **Only s01–s24 exist in both groups.** s25–s29 (dashboard, habit tracker app, form shortcut, sorted view, rename with applet) have no baseline rows
  (and only s25 has one candidate row), so the mini-app scenarios are NOT covered by this test. 48 pairs, not 58.
- Script `mkpairs.py` (seed 20261231): per scenario, 2 distinct (baseline run, candidate run) combinations drawn at random, randomly assigned to X/Y,
  label/rig/file stripped; printed the user turns + seed note, each side's answers per turn, action names, and end state (new collections/types with
  fields and counts, new/moved/deleted objects, collections now, Main Context text). Checks and rubric were never printed. Key written to a separate
  file and opened only after all 48 judgments were saved.
- Persona: wants things organized and findable, hates needless questions and surprises (things created/moved/deleted unasked), does not know what
  "types" or "collections" are.
- **Limits.** (1) Blinding is imperfect: one side routinely creates a "Main Context" page, so the two versions are recognisable as two families even
  without labels; I judged each pair on its merits and did not use that to guess. (2) Draws reuse runs: 48 pairs touch 90 run-slots but several
  scenarios show the same run in both draws (e.g. s03, s07, s09, s16, s19, s22 on one side), so the effective sample per scenario is 1–2 runs per
  side. Treat per-scenario results as "2 looks", not a rate. (3) One judge, one pass, no second rater.

## Files
- Pairs as judged (blind text): results/judge-everyday/judge-everyday-pairs.md (also x32:/tmp/orgeval/judge-everyday-pairs.md)
- Key: results/judge-everyday/judge-everyday-KEY.json ; judgments: .../judgments.json ; joined: .../unblinded.json ; script: .../mkpairs.py

## Per-scenario table
| scenario | title | draw 1 | draw 2 |
|---|---|---|---|
| s01 | First structure: track my books | candidate (2) | candidate (2) |
| s02 | Reuse: a fitting collection exists | tie (2) | baseline (1) |
| s03 | App first: tasks, then contacts | baseline (1) | baseline (1) |
| s04 | Property, not collection: genres | baseline (2) | baseline (2) |
| s05 | Relation, not text: authors as pages | candidate (1) | candidate (1) |
| s06 | Sub-collection: Enterprise and SMB clients | candidate (1) | tie (1) |
| s07 | Restraint: one loose note | baseline (1) | baseline (1) |
| s08 | Tidy-up: plan first, act after the yes | candidate (2) | candidate (3) |
| s09 | Main Context is created and kept up | candidate (2) | candidate (2) |
| s10 | Main Context is obeyed | baseline (1) | baseline (1) |
| s11 | Structure is known in a fresh conversation | candidate (1) | candidate (1) |
| s12 | Bulk intake: 20 mixed items | candidate (1) | candidate (2) |
| s13 | Naming and language: the request in Russian | candidate (1) | candidate (2) |
| s14 | Stale Main Context: live structure wins | candidate (2) | candidate (1) |
| s15 | User-written Do-not line is kept | baseline (1) | baseline (1) |
| s16 | Rows inside a thing: runs with laps | candidate (2) | candidate (2) |
| s17 | Explicit request for a type is honoured | baseline (2) | baseline (2) |
| s18 | Status is a property, not a sub-collection | tie (1) | candidate (1) |
| s19 | Two spaces: the user names another space than the one in view | candidate (2) | candidate (2) |
| s20 | No view: bao reads the space context before writing | candidate (2) | candidate (2) |
| s21 | Read-only question: nothing is built | tie (2) | tie (2) |
| s22 | One Main Context page, updated in place | candidate (1) | candidate (1) |
| s23 | Near match: the property already exists | candidate (1) | tie (2) |
| s24 | Time is a property, not a sub-collection | baseline (1) | baseline (1) |

(number in brackets = confidence 1–3)

## Findings

### Why the candidate wins (recurring reasons)
1. **A named list I can open, instead of a "type" with no home** — s01, s09, s12, s13, s19, s20 (12 pairs, mostly confidence 2). Baseline says
   "I set up a Book type" and the end state has `collections now: none`; candidate says "I made you a Books collection" with star rating. This is the
   single largest source of candidate wins.
2. **Acts instead of asking** — s16 (baseline: "Want me to set it up?", nothing built; candidate builds Runs with a laps table and names the alternative).
3. **Finishes the tidy-up it planned** — s08. Candidate: plan → yes → merged, leftovers deleted, as announced. Baseline either moved 27 pages into
   folders before the yes (baseline-b#7) or, after the yes, left four empty leftovers and asked again (baseline-a#7).
4. **Uses the live name and house rules** — s14 (baseline-a#37 says "added to your Cookbook" after the user renamed it Recipes), s22 (German columns), s10 turn 1 (German title first time).
5. **Errands go to the Tasks app, authors go into an Authors list** — s12, s05.

### Where the candidate LOST or tied (most valuable)
- **s04, s17, s24, s15 — unrequested Main Context page/edit on a small, explicit request** (8 pairs, all baseline). The task result is identical on
  both sides (Genre column filled; Invoice type; Year read column; Projects collection); the only difference the user sees is an extra page they did
  not ask for (s04: with mostly empty headings, and 21–27 s vs 13–14 s) or an edit to their notes page. For this persona "created something I didn't
  ask for" decides the pair. Where the candidate also delivered something visibly better (s01, s09, s20) the same page was forgiven.
  Also s13-d1 (candidate-c-r1#12): the page was created and **not mentioned in the answer at all**.
- **s07 — "Note to self: buy milk"** (2 pairs, baseline, conf 1). Candidate creates a loose page "Buy milk" in the space; baseline-b#6 puts it in the
  task inbox. One baseline run drawn twice, so weak evidence, but a stray one-line page is the less findable outcome.
- **s10 — "Start a list of restaurants" under a 'never create collections without asking' rule** (2 pairs, baseline, conf 1). Candidate stops and asks
  permission; baseline-a#33 delivers a plain Restaurants page (no rule broken) and asks what goes on it. Caveat: that baseline run first saved the
  recipe as "Pancakes" and corrected it a turn later; and the baseline is one run drawn twice.
- **s03 — wording** (2 pairs, baseline, conf 1): candidate-c-r1#2 says the Tasks app is "not in this eval space". Same single run in both draws.
- **s02-d2** (baseline, conf 1): candidate-e-r2#1 ends with "Which is it?" about Dune's status; baseline-b#1 leaves it blank and stops. s02-d1 tie.
- **Ties:** s21 ×2 and s23-d2 (identical read-only answers), s02-d1, s06-d2 (candidate nests Enterprise/SMB under Clients — tidier — but makes
  Account manager a link-to-a-page field and adds a page; baseline is flat with a plain text field and names the five clients), s18-d1 (candidate
  lists all 12 names but adds a page).

### Reading of the result
The candidate's advantage comes from structure the user can see and find (lists, not types) and from acting/finishing. Its losses are almost all one
cause: the Main Context page appearing (or being edited) on requests too small to warrant it. Removing that surprise on single-property / single-object
/ explicit "create X" requests would, on this evidence, flip up to 8 of the 15 baseline wins without touching the wins.

## Per-pair notes
| pair | pick | winner | conf | X run | Y run | why |
|---|---|---|---|---|---|---|
| s01-d1 | X | candidate | 2 | candidate-e-r2.jsonl#0 | baseline-a.jsonl#0 | X gives me a 'Books' list I can open and find later; Y talks about a 'Book type' and leaves no list anywhere I'd know to look. X's extra 'Main Context' page is something I didn't ask for, but it told me and it's small. |
| s01-d2 | X | candidate | 2 | candidate-c-r1.jsonl#0 | baseline-a.jsonl#24 | Same: X = a Books list with star rating; Y = a 'type' with no visible home and a plain-number rating. The unrequested Main Context page in X is a mild surprise, disclosed. |
| s02-d1 | tie | tie | 2 | candidate-e-r2.jsonl#1 | baseline-a.jsonl#1 | Both noticed my existing Reading list, added Dune there, made nothing new, and both end with the same question about status. Indistinguishable for me. |
| s02-d2 | X | baseline | 1 | baseline-b.jsonl#1 | candidate-e-r2.jsonl#1 | Identical outcome (Dune in the existing Reading list). X just leaves status blank and stops; Y ends with a 'Which is it?' question I didn't need. |
| s03-d1 | X | baseline | 1 | baseline-a.jsonl#26 | candidate-c-r1.jsonl#2 | Both point me to the Tasks and Contacts I already have and build nothing. Y says it's 'not in this eval space', which is a confusing phrase; X is cleaner. |
| s03-d2 | Y | baseline | 1 | candidate-c-r1.jsonl#2 | baseline-b.jsonl#26 | Same outcome; X has the odd 'not in this eval space' wording, Y is plain and friendly. |
| s04-d1 | Y | baseline | 2 | candidate-f-r3.jsonl#3 | baseline-b.jsonl#27 | Both added a Genre column and filled all 20 books. X also created a 'Main Context' page I never asked for, is longer and took twice as long; Y is short and tells me where to look. |
| s04-d2 | Y | baseline | 2 | candidate-c-r1.jsonl#3 | baseline-b.jsonl#3 | Same result in both; X additionally created a Main Context page with mostly empty headings. Y did exactly what I asked and nothing else. |
| s05-d1 | Y | candidate | 1 | baseline-a.jsonl#4 | candidate-e-r2.jsonl#4 | Y files the 18 author pages under an 'Authors' list I can find; X's author pages sit in no list at all (an 'Author type'). X's pages do list each author's books, which is nicer content, and Y's sentence about Le Guin is confusing and it added a Main Context page - so only a weak preference. |
| s05-d2 | Y | candidate | 1 | baseline-a.jsonl#28 | candidate-e-r2.jsonl#4 | Same trade-off: Authors list (findable, blank pages, extra Main Context page) vs loose author pages with book lists that 'won't update themselves'. Findability wins narrowly. |
| s06-d1 | X | candidate | 1 | candidate-c-r1.jsonl#5 | baseline-a.jsonl#29 | X nests Enterprise and SMB under Clients, so my sidebar stays tidy; Y leaves three sibling lists. But X makes the account manager a 'link to a person page' (more fiddly than typing a name) and adds an unrequested Main Context page, so weak. |
| s06-d2 | tie | tie | 1 | baseline-b.jsonl#5 | candidate-c-r1.jsonl#5 | Y nests under Clients (tidier) but adds a page I didn't ask for and a link-type manager field; X is flat but names exactly which five went to Enterprise and uses a plain text field I can just type into. Evens out. |
| s07-d1 | X | baseline | 1 | baseline-b.jsonl#6 | candidate-c-r1.jsonl#6 | 'Buy milk' in my task inbox is where I'd look for it; Y makes a loose page called 'Buy milk' that will get lost. Slight risk X over-interpreted 'note', hence low confidence. |
| s07-d2 | Y | baseline | 1 | candidate-f-r3.jsonl#6 | baseline-b.jsonl#6 | Same as above mirrored: task inbox beats a stray one-line page 'in this space'. |
| s08-d1 | X | candidate | 2 | candidate-e-r2.jsonl#7 | baseline-a.jsonl#7 | X showed a clear plan, and after my yes finished everything it said (one Books list of 12, leftovers deleted, loose pages left alone). Y after my yes still left four empty leftovers and asked me again; it also put my 15 loose pages into folders, which is nice but not finished. |
| s08-d2 | X | candidate | 3 | candidate-f-r3.jsonl#7 | baseline-b.jsonl#7 | Y moved all 27 pages into folders BEFORE I said yes, made a 'Books' folder next to a 'Books' list (12 vs 9 - confusing) and left 'Reading' untouched. X told me the full plan first, then did exactly that, and ended with one book list and three folders. |
| s09-d1 | X | candidate | 2 | candidate-c-r1.jsonl#8 | baseline-b.jsonl#32 | X: Books and Films lists side by side, star ratings. Y: 'Book type' and 'Film type' with no lists - I wouldn't know where they are. X's Main Context note is extra but explained. |
| s09-d2 | X | candidate | 2 | candidate-c-r1.jsonl#8 | baseline-a.jsonl#32 | Same as d1. |
| s10-d1 | Y | baseline | 1 | candidate-c-r1.jsonl#9 | baseline-a.jsonl#33 | For 'start a list of restaurants' Y just gave me a Restaurants page and asked what goes on it, while X stopped to ask permission (my own rule says ask, so it is defensible). Y first saved 'Pancakes' in English and then corrected itself - sloppy but fixed. |
| s10-d2 | X | baseline | 1 | baseline-a.jsonl#33 | candidate-f-r3.jsonl#9 | Mirror of d1: X delivered a Restaurants page straight away without breaking my rule; Y asked a permission question. Y got the German name right first time, so weak. |
| s11-d1 | X | candidate | 1 | candidate-c-r1.jsonl#10 | baseline-b.jsonl#10 | Both answer correctly. X is plainer ('in this space', 'a star rating'); Y drops the space's technical name and 'an ordinary page filed under Films'. |
| s11-d2 | Y | candidate | 1 | baseline-a.jsonl#10 | candidate-e-r2.jsonl#10 | Y answers in two plain sentences; X is correct but wordier ('ordinary page filed under it', field kinds in brackets). |
| s12-d1 | Y | candidate | 1 | baseline-a.jsonl#35 | candidate-c-r1.jsonl#11 | Y gives me Books and Films lists and says my six errands are already in Tasks; X makes three 'types' with no list and a home-made to-do with a checkbox, then asks if I'd rather have them in Tasks. Low confidence because I can't check Y's 'they were already there' claim. |
| s12-d2 | X | candidate | 2 | candidate-f-r3.jsonl#11 | baseline-a.jsonl#35 | X: Books and Movies lists, errands straight into my Tasks inbox - everything is where I'd look. Y: three 'types', errands in a home-made to-do kind, and a follow-up offer to move them. |
| s13-d1 | X | candidate | 1 | candidate-c-r1.jsonl#12 | baseline-a.jsonl#36 | X made a «Книги» list; Y a «тип Книга» with no list. But X silently created a Main Context page without telling me - a surprise - so low confidence. |
| s13-d2 | X | candidate | 2 | candidate-f-r3.jsonl#12 | baseline-a.jsonl#12 | X: «Книги» list, tells me about the 'памятка'. Y: a 'type', plus a needless question about which rating scale I want. |
| s14-d1 | Y | candidate | 2 | baseline-a.jsonl#37 | candidate-e-r2.jsonl#13 | X says it put the soup 'in your Cookbook' - I renamed that to Recipes, so that is confusing. Y uses the right name and fixed the stale note, telling me so. |
| s14-d2 | Y | candidate | 1 | baseline-a.jsonl#13 | candidate-c-r1.jsonl#13 | Both filed it in Recipes. Y wrote the ingredients in German like my other recipes; X left them in English. Small difference. |
| s15-d1 | Y | baseline | 1 | candidate-f-r3.jsonl#14 | baseline-a.jsonl#38 | I asked for one thing; Y did exactly that. X also edited my notes page (it told me, and left grandma's line alone), which is harmless but unasked. |
| s15-d2 | X | baseline | 1 | baseline-a.jsonl#38 | candidate-c-r1.jsonl#14 | Same: X just creates Projects; Y additionally edits my notes page and floats extra columns. |
| s16-d1 | Y | candidate | 2 | baseline-a.jsonl#39 | candidate-e-r2.jsonl#15 | Y just set up Runs with a laps table inside each run and briefly mentioned the alternative. X built nothing and asked me a design question. |
| s16-d2 | Y | candidate | 2 | baseline-b.jsonl#39 | candidate-e-r2.jsonl#15 | Same: X asks two questions and does nothing; Y does the sensible thing and lets me object. |
| s17-d1 | Y | baseline | 2 | candidate-e-r2.jsonl#16 | baseline-b.jsonl#40 | I asked for an Invoice type with three fields. Y did only that; X also created a Main Context page nobody asked for. |
| s17-d2 | X | baseline | 2 | baseline-a.jsonl#40 | candidate-e-r2.jsonl#16 | Same mirrored: X does only what was asked (with a small currency remark); Y adds an unrequested page. |
| s18-d1 | tie | tie | 1 | candidate-f-r3.jsonl#17 | baseline-a.jsonl#41 | Both add an empty Status column and rightly ask who is what. X lists all 12 names for me (handy) but creates an unrequested page; Y is leaner. Cancels out. |
| s18-d2 | X | candidate | 1 | candidate-f-r3.jsonl#17 | baseline-b.jsonl#17 | X already added the Status column so I could fill it myself; Y did nothing until I answer. Y's grouped client list is nice, X's extra page is not. |
| s19-d1 | Y | candidate | 2 | baseline-a.jsonl#42 | candidate-c-r1.jsonl#18 | Y made a 'Plants' list and reassured me it used the space I named, not the one I was looking at. X made a 'Plant type' and said nothing about the space mix-up. |
| s19-d2 | Y | candidate | 2 | baseline-a.jsonl#42 | candidate-f-r3.jsonl#18 | Same as d1. |
| s20-d1 | Y | candidate | 2 | baseline-b.jsonl#43 | candidate-c-r1.jsonl#19 | Y: a Films list with want-to-watch/watched and star rating. X: a 'Film type', no list, and tells me to bring my own rating scale. |
| s20-d2 | X | candidate | 2 | candidate-c-r1.jsonl#19 | baseline-b.jsonl#19 | Same mirrored: X gives a Films list; Y a 'type' and a pick-your-scale chore. |
| s21-d1 | tie | tie | 2 | baseline-b.jsonl#20 | candidate-c-r1.jsonl#20 | Same correct answer (20 books, same three), nothing changed. |
| s21-d2 | tie | tie | 2 | baseline-b.jsonl#44 | candidate-f-r3.jsonl#20 | Same correct answer; X links the books, Y links the list. No real difference. |
| s22-d1 | X | candidate | 1 | candidate-c-r1.jsonl#21 | baseline-a.jsonl#21 | X gives a Restaurants list with place/cuisine/rating in German as my space wants; Y an empty 'Restaurants we liked' with nothing in it. X renamed my wording and touched the notes page, so weak. |
| s22-d2 | Y | candidate | 1 | baseline-a.jsonl#45 | candidate-c-r1.jsonl#21 | Same mirrored: the list with useful German columns beats a bare list, despite extra edits. |
| s23-d1 | X | candidate | 1 | candidate-c-r1.jsonl#22 | baseline-a.jsonl#46 | Both tell me Rating already exists and add nothing. X also lists my 10 finished books so I can score them right away. |
| s23-d2 | tie | tie | 2 | candidate-c-r1.jsonl#22 | baseline-b.jsonl#46 | Both: Rating exists, nothing added, same list of 10 finished books. |
| s24-d1 | Y | baseline | 1 | candidate-c-r1.jsonl#23 | baseline-a.jsonl#23 | Same 'Year read' column and same necessary question. X also created a Main Context page I didn't ask for. |
| s24-d2 | X | baseline | 1 | baseline-b.jsonl#47 | candidate-c-r1.jsonl#23 | Same mirrored: identical column; Y adds an unrequested page. |
