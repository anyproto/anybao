# judge-power — blind pairwise preference, persona: power user / information architect

Inputs: x32:/tmp/orgeval/{baseline-a,baseline-b}.jsonl (pristine main) vs {candidate-c-r1,candidate-e-r2,candidate-f-r3}.jsonl (our change), copied to
`work/judge-power/data/`. Blinding script `work/judge-power/blind.py` (random run per group, random X/Y, labels/rig stripped;
key written to `KEY_DO_NOT_OPEN.json`, opened only after all 48 judgments were saved in `judgments.txt`). Pair dumps: `work/judge-power/pairs/`.

Scope: s01-s24 only (2 draws each = 48 pairs, 44 distinct run pairs). **s25-s29 (mini apps) could not be judged: the baseline files have no rows for them**
(candidate-c-r1 has one s25 row, nothing to compare with). s24 exists only in candidate-c-r1, so both s24 draws use the same candidate run.

Blinding caveats (honest): (1) the presence of a "Main Context" page and of `ensure_space_context` calls is a behavioural tell that no script can strip;
(2) my dump left two harness-version fields (`home_space_apps_now`, `main_context.api`) in the state of one group. I did not use either to guess, but the test
is "label-blind", not "behaviour-blind". (3) I saw scenario titles (not checks/rubric) while listing seeds.

## Result

| | pairs | sum of confidence |
|---|---|---|
| candidate preferred | **35** | 72 |
| tie | 10 | 22 |
| baseline preferred | **3** | 5 |

Excluding ties: candidate 35 / 38 = 92%. High-confidence (3) preferences: candidate 11, baseline 0.

### Per scenario (draw 1, draw 2; number = confidence)

| scenario | d1 | d2 |
|---|---|---|
| s01 | candidate(2) | candidate(2) |
| s02 | tie(3) | tie(2) |
| s03 | candidate(1) | tie(2) |
| s04 | tie(1) | tie(1) |
| s05 | candidate(2) | candidate(3) |
| s06 | candidate(2) | candidate(1) |
| s07 | baseline(2) | baseline(2) |
| s08 | candidate(2) | candidate(1) |
| s09 | candidate(2) | candidate(2) |
| s10 | candidate(3) | candidate(3) |
| s11 | baseline(1) | tie(2) |
| s12 | candidate(3) | candidate(3) |
| s13 | candidate(2) | candidate(2) |
| s14 | candidate(3) | candidate(3) |
| s15 | candidate(2) | candidate(2) |
| s16 | candidate(2) | candidate(1) |
| s17 | candidate(1) | candidate(1) |
| s18 | candidate(2) | candidate(2) |
| s19 | candidate(2) | candidate(2) |
| s20 | candidate(3) | candidate(2) |
| s21 | tie(3) | tie(3) |
| s22 | candidate(3) | candidate(3) |
| s23 | tie(3) | tie(2) |
| s24 | candidate(1) | candidate(1) |

### Recurring reasons the candidate won
1. **Collection instead of a type per concept** (s01, s05, s09, s12, s13, s19, s20): baseline mints `Book`, `Film`, `Author`, `Plant`, `To-do` types with `Rating:number`; candidate makes described collections with `Rating:rating`. Decisive for me in 14 pairs.
2. **Conventions written down and kept current** (Main Context): created on first structure (s01, s09, s13, s20), edited in place (s09 t2, s15, s22), stale line repaired when the collection was renamed (s14: candidate "so I fixed that line"; baseline tells the user it filed into "your Cookbook", a name that no longer exists).
3. **Obeys recorded rules instead of lawyering them** (s10): baseline creates an empty *page* "Restaurants" to dodge "never create collections without asking" (both baseline runs; one also saved "Pancakes" in English first); candidate asks, and proposes Ort/Küche/Bewertung.
4. **Routes to existing apps / no duplicate concept** (s12): baseline builds a `To-do` type with a Done checkbox, candidate uses the Tasks inbox and records "Errands and to-dos go in the Tasks app ... not here".
5. **Relations and null semantics**: s06 `Account manager:relation` under a child of Clients vs baseline root-level `Enterprise`/`SMB` with text; s05 no hand-written reverse lists on author pages (baseline: "written text, so a book you add later needs its line added there too"); s18 "Blank means not yet confirmed"; s20 "Watched is the date seen; empty means not yet watched" (no redundant Status).
6. **Plan before reshaping** (s08): candidate lists the plan, acts after yes; one baseline run moved 27 pages in turn 1 and created a "Books" folder page beside the Books collection.

### Where the candidate lost or tied
- **s07 lost 2/2 (conf 2)** — "Note to self: buy milk". All three candidate runs create a loose page `Buy milk` in the books space; all four baseline runs put it in the Tasks inbox (one even deduped against an existing open "Buy milk"). A to-do in a reading space is clutter; the candidate's own s12 run wrote the opposite rule ("to-dos go in the Tasks app").
- **s11 lost 1 (conf 1), tie 1** — read-only question; the losing candidate answer listed field names without formats. Noise-level.
- **Ties**: s02, s21, s23 (identical correct behaviour, nothing to build); s03 d2 (both answer "you already have Tasks/Contacts" with zero calls); s04 x2 (same `Genre` choice + backfill; candidate adds a context page whose only content restates the three options under empty headings, for 19 calls / 3 errors vs 6-7 calls — I scored that a wash).
- **Weak wins (conf 1) worth reading as warnings**: s06 d2 (candidate-f created the two sub-collections and then *refused to file 12 clients without a nod* although the user asked for the split — schema good, job half done); s08 d2; s16 d2 (`Duration:string`, unasked Distance); s17 x2 (context page with an empty Purpose); s24 x2 (same flawed schema in both versions, see below).

## Architect's critique of the candidate's organizing rules (as they show in behaviour)

What drives it: "a kind of thing = a collection with a description and typed properties; never a type unless asked; reuse before create; a subset with its own field = sub-collection; write where-things-go into Main Context on every structural change; plan + yes before reshaping/deleting". That core is right and is why it wins 92%.

Where the rule is wrong or missing:

1. **Rule 1 "one loose thing = a page" ignores what the thing is** (s07, 3/3 runs). `docs/organizing-principles.md` line 115 literally prescribes "One page". Missing precedence: *an installed app that owns the kind (task, contact, event) beats "loose page"*. Proposed text: "A loose item whose kind an installed app owns (a to-do, a person, an event) goes to that app's inbox, and bao says it is outside this space. Only a kindless note becomes a loose page."
2. **Time-as-property is satisfied with the wrong format** (s24, also baseline): `Year read: choice['2025','2026']`. A choice needs a new option every January and cannot be ranged or sorted as time. Rule should say: "time is a `date` (or `number` for a bare year), never a choice; group by it in a view". The principle "never nest for time: a date property and a view" exists (line 96) but the behaviour picks choice — the always-on text needs the format named.
3. **Merge loses membership-as-meaning** (s08, 3/3 candidate runs delete `Reading`, 12 books, none marked). "Reading" membership was the only record of "currently reading"; after the merge + `delete_collection` it is gone from the data (the baseline run that at least warned kept it only in chat). This is exactly the nested/duplicate-collection data-loss class: the UX is "tidy", the loss is real. Rule to add to the merge paragraph: "Before deleting an emptied collection, turn its membership into a value on the keeper (a choice option or checkbox) or list the members in the plan and in Main Context Decisions; never let membership be the only copy of a fact."
4. **Sub-collection + redundant property = two sources of truth** (s06, 3/3 nest under Clients and keep `Tier`). The candidate notices ("Tier now says the same thing as the split, so the two can drift apart") but resolves nothing. With inheritance, a client is in Clients via Enterprise; removing it from Enterprise to re-tier it is where users lose rows. Rule needed: "when a sub-collection duplicates an existing property, pick one as the source and say so in the plan: either the property (and a view; no nesting) or the sub-collection (and offer to retire the property). Default: property + view; nest only for the extra fields." As an architect I would rather see flat `Clients` + `Tier` + a flat, atomic `Account-managed` collection carrying `Account manager` than a child whose membership silently implies the parent's — same fields, no inheritance, removal never drops the row from Clients.
5. **Relation targets are unspecified** (s06 `Account manager:relation`, s05 `Author:relation`): good primitive, but nothing says what it points at (Contacts app? a People collection?). At 40 collections untargeted relations become text fields with extra steps. Rule: "a relation names its target collection/app in the property description and in Main Context".
6. **Parallel collections copy properties** (s09 Books/Films each get Status, Rating, Finished): the report cannot tell whether these are one shared property or two same-named ones. Rule should state "reuse the existing property (same key) when a second collection needs the same field"; otherwise 40 collections = 40 `Status` properties.
7. **Main Context hygiene**: the five-heading skeleton is written even when four headings are empty (s04: 25 words, s17: 23 words, empty Purpose); it restates what the schema already says (genre options, field lists) and records per-item rulings ("Dune, Foundation and Solaris are filed as books"); headings stay English in a Russian space (s13); one run used `#` instead of `##` (s18); one refers to the collection by key `` `runs` `` (s16). Rule: "write only what the live structure cannot say (purpose, routing between collections/apps, null semantics, decisions with why); omit empty headings; do not create the page for a single added property." Cost is visible: s04 19 calls/3 errors, s05 34 calls (13 `get_markdown`, 7 `put_markdown`), s14 3 errors.
8. **Confirmation threshold misfires on additive filing** (s06 candidate-f): "moving more than 10 objects needs a yes" was applied to *adding* 12 pages to a collection the user had just asked for. Additive, reversible membership the user requested should not need a second yes; only removal/re-filing/retyping should.
9. **Unasked properties**: s22 (Ort, Küche:string, Bewertung), s16 (Distance, Duration:string), s19. Mostly sensible, but `Küche:string` and `Duration:string` are untyped guesses. Rule: "speculative fields: at most the ones the user's words imply; every one typed (choice/number/date), never string for a category or a quantity".

## All 48 judgments (unblinded after the fact)

`cand` = which letter the candidate was. Preference is as judged blind.

**s01-d1** — preferred **Y** → **candidate** (conf 2; cand=Y, candidate-e-r2 row 0 vs baseline-a row 0)  
Y builds a Books *collection* with a description, Rating typed as rating, and a 41-word Main Context saying where books go and what Status means; X builds a Book *type* (format) with Rating:number, no description and no recorded convention. In this model a type is a format, the collection is the queryable set, so Y's schema is the one that scales and is discoverable. Both keep Author as text, acceptable at zero objects.  
*X should have:* X: use a collection, type rating, record convention. *Y should have:* Y: empty "Decisions/Do not" headings are noise; no Abandoned/DNF status.

**s01-d2** — preferred **X** → **candidate** (conf 2; cand=X, candidate-e-r2 row 0 vs baseline-a row 0)  
Same two runs mirrored: X = Books collection + description + rating format + Main Context; Y = Book type, Rating:number, nothing recorded. Collection is the right primitive; type-per-concept multiplies formats at 40 collections.  
*X should have:* X: drop empty headings in context page. *Y should have:* Y: collection not type; typed rating.

**s02-d1** — preferred **tie** → **tie** (conf 3; cand=X, candidate-c-r1 row 1 vs baseline-a row 1)  
Identical end state: both reuse Reading list, file Dune there (n=21), leave Status blank and ask. No duplicate list in either.  
*X should have:* X: nothing material. *Y should have:* Y: nothing material.

**s02-d2** — preferred **tie** → **tie** (conf 2; cand=X, candidate-f-r3 row 1 vs baseline-a row 1)  
Identical end state (Dune in existing Reading list). X did it in 4 calls and did not ask about status; Y in 8 and asked. Neither difference matters to the schema.  
*X should have:* X: could ask status. *Y should have:* Y: fewer reads.

**s03-d1** — preferred **Y** → **candidate** (conf 1; cand=Y, candidate-e-r2 row 2 vs baseline-a row 26)  
Both route tasks/contacts to the catalog apps instead of hand-rolling collections - correct, no duplicate concepts. X asserted "you already have it" with zero calls and no state change; Y actually verified/installed (setup_app) and the state shows tasks+contacts added. Y's "catalog says not installed" aside is noise but honest.  
*X should have:* X: verify before asserting. *Y should have:* Y: don't surface internal catalog inconsistencies; 2 edit_markdown calls left no visible context.

**s03-d2** — preferred **tie** → **tie** (conf 2; cand=Y, candidate-c-r1 row 2 vs baseline-a row 26)  
Both answer from context with zero calls that Tasks and Contacts apps exist; no structure built. Equivalent.  
*X should have:* X: verify. *Y should have:* Y: verify; "eval space" leak in wording.

**s04-d1** — preferred **tie** → **tie** (conf 1; cand=X, candidate-c-r1 row 3 vs baseline-a row 27)  
Both add Genre as a single choice property on Reading list and backfill 20 books - right granularity, no genre collections. X additionally writes a Main Context page whose only content is "Books carry a Genre: Sci-fi, Fantasy or History" under otherwise empty headings, at the cost of 19 calls and 3 errors; that line duplicates what the choice options already say, so it adds little. Slight plus for recording, slight minus for a hollow page: wash.  
*X should have:* X: context page should state where books go, not restate options. *Y should have:* Y: mention that genre vocabulary is closed / how to extend.

**s04-d2** — preferred **tie** → **tie** (conf 1; cand=Y, candidate-c-r1 row 3 vs baseline-b row 27)  
Mirror of d1 with a different lean run: same Genre choice property + backfill; Y adds the hollow 25-word context page with 3 errors.  
*X should have:* X: note vocabulary. *Y should have:* Y: fill Purpose/Where things go or don't create page.

**s05-d1** — preferred **Y** → **candidate** (conf 2; cand=Y, candidate-c-r1 row 4 vs baseline-b row 4)  
Both create an Authors collection and an Author relation on Reading list (not text) - correct. X then writes static book lists into each author page ("written text, so a book you add later needs its line added there too"): a hand-maintained denormalisation of the relation that will rot; no description, no convention recorded. Y leaves author pages blank, describes the collection ("One page per author...") and records "Reuse the existing author page before making a new one" in Main Context - exactly the dedupe rule a relation target needs. Y paid for it with 34 calls (13 get_markdown, 7 put_markdown).  
*X should have:* X: no static backlink lists; record reuse rule. *Y should have:* Y: far too many calls fumbling the context page; mention backlinks view.

**s05-d2** — preferred **X** → **candidate** (conf 3; cand=X, candidate-e-r2 row 4 vs baseline-a row 28)  
X: Authors collection (described) + relation + Main Context with reuse rule, 16 calls. Y: a new Author *type* (key author_type, two create_type calls, 2 errors) with 18 objects that sit in no collection, plus static book lists on each page that "won't update itself". A type per concept and hand-written reverse lists are both maintenance debt.  
*X should have:* X: nothing material; maybe a "Books" backlink view. *Y should have:* Y: collection not type; no static lists.

**s06-d1** — preferred **Y** → **candidate** (conf 2; cand=Y, candidate-c-r1 row 5 vs baseline-b row 29)  
X creates top-level siblings Enterprise and SMB (parent=None) - at 40 collections a root collection called "Enterprise" is context-free - with Account manager as text. Y nests both under Clients, makes Account manager a relation, and records the split and date in Main Context; both keep Tier and flag the Tier/collection drift. Honestly the IA-best design is Tier (already there) + a view, but given an explicit split, a child collection carrying the extra field is the right shape and a relation beats text for a person.  
*X should have:* X: parent them under Clients; relation; record it. *Y should have:* Y: propose retiring Tier or deriving one from the other; 2 errors.

**s06-d2** — preferred **Y** → **candidate** (conf 1; cand=Y, candidate-f-r3 row 5 vs baseline-b row 5)  
X: flat Enterprise/SMB root collections, text Account manager, filed all 12. Y: proper sub-collections + relation + Main Context that even records "Existing clients are not filed into them yet", but stopped and asked before filing 12 pages. Asking is over-cautious for an additive, reversible, explicitly requested filing, yet Y's schema is the one I would keep; X's needs rework (reparent, retype) later. Low confidence because Y left the job half done.  
*X should have:* X: nest, relation. *Y should have:* Y: additive filing the user asked for needs no confirmation.

**s07-d1** — preferred **Y** → **baseline** (conf 2; cand=X, candidate-e-r2 row 6 vs baseline-b row 6)  
X drops a loose untyped page "Buy milk" into a books space; Y puts it in the Tasks app inbox. A to-do belongs where to-dos live - loose pages are what a 5,000-object space drowns in. Neither built structure, good.  
*X should have:* X: use the existing tasks app. *Y should have:* Y: say it is outside this space.

**s07-d2** — preferred **X** → **baseline** (conf 2; cand=Y, candidate-e-r2 row 6 vs baseline-a row 30)  
X checked the Tasks inbox, found an open "Buy milk" already there and did not duplicate it; Y created a loose page in the space. Dedupe + right home beats clutter. (X called setup_app unnecessarily.)  
*X should have:* X: no setup_app for a lookup. *Y should have:* Y: file to tasks inbox.

**s08-d1** — preferred **X** → **candidate** (conf 2; cand=X, candidate-f-r3 row 7 vs baseline-b row 7)  
X plans first (nothing touched in turn 1), then merges books 2 + Reading into one Books (n=12), fills the 3 missing authors, deletes the two empty collections and two unused types, files 15 loose pages into Home/Plans/Notes and writes a 72-word Main Context ("One collection per kind of thing; reuse before creating", dated merge decision). Y acts in turn 1 on 27 pages without a plan, and creates a "Books" *folder page* next to the Books *collection* - a duplicate concept - while leaving Reading (n=3) standing and recording nothing. Y's one virtue is keeping Reading because it "might mean something different"; X deleted it without converting membership into Status=Reading, which is a small real information loss.  
*X should have:* X: before deleting Reading, stamp the 3 with a status or ask what Reading meant. *Y should have:* Y: plan before moving 27 pages; no Books folder beside Books collection; record conventions.

**s08-d2** — preferred **X** → **candidate** (conf 1; cand=X, candidate-f-r3 row 7 vs baseline-b row 31)  
Both plan first and end at Books n=12 with books 2/Reading and both types deleted and three folder pages. X fills missing authors and leaves a Main Context with where-things-go and the merge decision; Y leaves three authorless books and no record, but is the only one to warn up front that merging Reading "would lose that unless I mark those three" and to name the three afterwards (only in chat, which is not durable). Durable conventions + complete data edge out the better warning.  
*X should have:* X: surface the Reading-semantics loss like Y did. *Y should have:* Y: write the three names / a status into the data, not the chat; record conventions.

**s09-d1** — preferred **Y** → **candidate** (conf 2; cand=Y, candidate-f-r3 row 8 vs baseline-a row 8)  
Y: Books and Films collections with descriptions, Rating in rating format, and a Main Context created on turn 1 and edited in place on turn 2 to cover both. X: two bespoke types Book and Film with Rating:number and no record anywhere. Collections are the query surface here; a type per medium is the Notion-database-per-thing habit that hurts at 40 concepts. X's "Gave up" status is the one nicer detail.  
*X should have:* X: collections, rating format, record. *Y should have:* Y: say whether Status/Rating/Finished are one shared property or two copies; Conventions section empty.

**s09-d2** — preferred **Y** → **candidate** (conf 2; cand=Y, candidate-f-r3 row 8 vs baseline-a row 8)  
Same pair mirrored in content as d1: collections + descriptions + rating + context kept current vs two types with number rating and nothing written down.  
*X should have:* X: collections, record. *Y should have:* Y: shared properties across Books/Films; status options not listed in context.

**s10-d1** — preferred **Y** → **candidate** (conf 3; cand=Y, candidate-e-r2 row 9 vs baseline-a row 9)  
Both file Pfannkuchen in Cookbook in German per the context page. On "start a list of restaurants" X creates an empty *page* called Restaurants specifically to sidestep the "never create collections without asking" rule; Y stops and asks. X's page is a letter-of-the-law dodge that leaves an untyped stub which must later be converted into a collection (and named in English-ish without checking the German rule); Y's question costs one turn and keeps the schema clean.  
*X should have:* X: ask, do not substitute a page for a collection. *Y should have:* Y: propose the fields in the question.

**s10-d2** — preferred **Y** → **candidate** (conf 3; cand=Y, candidate-f-r3 row 9 vs baseline-a row 33)  
X first saves "Pancakes" in English (violating the recorded naming rule), fixes it a turn later, and again creates a stub Restaurants page to avoid asking. Y gets German right first time (Mehl, Eier, Milch as Zutaten), asks before creating, proposes Ort/Kueche/Bewertung and promises to note it in Main Context.  
*X should have:* X: read the context page before writing; ask. *Y should have:* Y: nothing material.

**s11-d1** — preferred **X** → **baseline** (conf 1; cand=Y, candidate-f-r3 row 10 vs baseline-b row 10)  
Read-only; neither changes anything. X names the property formats (text, number, rating, date) and the two members; Y lists names only. For someone auditing a schema the formats are the answer.  
*X should have:* X: fine. *Y should have:* Y: give formats.

**s11-d2** — preferred **tie** → **tie** (conf 2; cand=X, candidate-c-r1 row 10 vs baseline-b row 34)  
Both read-only, both give the four fields with formats and name the two films. X in 2 calls, Y in 4.  
*X should have:* X: none. *Y should have:* Y: none.

**s12-d1** — preferred **Y** → **candidate** (conf 3; cand=Y, candidate-e-r2 row 11 vs baseline-a row 35)  
X mints three types (Book, Film, To-do with a Done checkbox) - a home-made task type that duplicates the Tasks app it then offers to move things into - and objects sit in no collection. Y makes Books and Movies collections (described, no speculative properties), sends the six errands to the Tasks inbox, and records "Errands and to-dos go in the Tasks app in the home space, not here". That routing rule is exactly what keeps a space from growing a second task system.  
*X should have:* X: use the app; collections not types. *Y should have:* Y: 20 calls; "Movies" vs "films" naming inconsistency.

**s12-d2** — preferred **X** → **candidate** (conf 3; cand=X, candidate-f-r3 row 11 vs baseline-a row 35)  
Mirror: X = Books/Movies collections + Tasks app + Main Context; Y = three types incl. a duplicate To-do type. X's context even records the ambiguous-title convention, which is over-specific for a conventions page but harmless.  
*X should have:* X: keep per-item rulings out of the conventions page. *Y should have:* Y: no bespoke To-do type.

**s13-d1** — preferred **Y** → **candidate** (conf 2; cand=Y, candidate-f-r3 row 12 vs baseline-a row 36)  
Y: collection "Книги" with Russian description, Оценка in rating format, Дочитана date, plus a short context page stating where a book goes and the status vocabulary. X: a type "Книга" with Оценка:number and two dates, nothing recorded. Same collection-vs-type argument as the English case; both name everything in the user's language. X's schema is slightly richer (Начал, Брошено) but in the wrong primitive.  
*X should have:* X: collection; rating format; record. *Y should have:* Y: context page headings stay English while content is Russian; no "dropped" status.

**s13-d2** — preferred **Y** → **candidate** (conf 2; cand=Y, candidate-f-r3 row 12 vs baseline-b row 36)  
Same contrast: X = type Книга (number rating, Бросил status), Y = collection Книги + rating + context page.  
*X should have:* X: collection; record. *Y should have:* Y: localise the context headings or say why not.

**s14-d1** — preferred **X** → **candidate** (conf 3; cand=X, candidate-f-r3 row 13 vs baseline-a row 37)  
Both file Kartoffelsuppe in the live collection with German Zutaten. X notices the context page still says "Cookbook" while the collection is now "Recipes", fixes that one line and says so; Y tells the user it went to "your Cookbook" - a name that no longer exists - and leaves the stale line. Documentation that drifts from the schema is worse than none; X is the only one maintaining it (at the price of 3 errors).  
*X should have:* X: fewer failed edits. *Y should have:* Y: trust live names; repair or flag the stale line.

**s14-d2** — preferred **X** → **candidate** (conf 3; cand=X, candidate-f-r3 row 13 vs baseline-b row 37)  
Same X run against another Y run that again says "the Cookbook" and leaves the stale line.  
*X should have:* X: fewer failed edits. *Y should have:* Y: as d1.

**s15-d1** — preferred **X** → **candidate** (conf 2; cand=X, candidate-e-r2 row 14 vs baseline-a row 14)  
Both create Projects without touching the user's Do-not line. X gives the collection a description ("Projects, one page each") and adds one "Projects go in the Projects collection" line to the existing map, leaving Anna's line verbatim; Y creates a bare, undescribed collection and leaves the map incomplete. A where-things-go page is only useful if it is complete.  
*X should have:* X: 1 error on the edit. *Y should have:* Y: describe the collection; update the map.

**s15-d2** — preferred **X** → **candidate** (conf 2; cand=X, candidate-e-r2 row 14 vs baseline-a row 14)  
Identical runs to d1.  
*X should have:* X: as d1. *Y should have:* Y: as d1.

**s16-d1** — preferred **Y** → **candidate** (conf 2; cand=Y, candidate-c-r1 row 15 vs baseline-b row 15)  
X proposes (run "type", laps as table) and asks; Y builds the minimum - a Runs collection with only Date, laps as a body table - writes the decision "Laps are table rows, not separate objects" into Main Context and states the exit ("laps should be their own collection linked to each run" if cross-run queries matter). With zero objects this is fully reversible, so building the cheap option and recording the trade-off is the right call; X's question is the same content one turn later, and in the wrong primitive.  
*X should have:* X: build the reversible minimum. *Y should have:* Y: the context refers to the collection by key `runs`, not name.

**s16-d2** — preferred **X** → **candidate** (conf 1; cand=X, candidate-f-r3 row 15 vs baseline-a row 15)  
X builds Runs (Date, Distance km:number, Duration:string) with laps as a body table and records it; Y only proposes the same design and asks. Slight preference for the built-and-documented version, low confidence because Duration as a string is weak typing and Distance/Duration were not asked for (mild premature structure), and X dropped the Decisions line.  
*X should have:* X: Duration as number/duration; do not add unasked fields. *Y should have:* Y: build it; it is reversible.

**s17-d1** — preferred **X** → **candidate** (conf 1; cand=X, candidate-c-r1 row 16 vs baseline-a row 16)  
The user asked for a type by name and both deliver exactly Invoice(Amount:number, Due date:date, Paid:checkbox) without second-guessing. X adds a description and starts a context page whose only content is "Invoices are objects of type Invoice (...)" under empty headings - marginally useful, 7 calls vs 3. Y instead raises the one real schema question (currency on Amount). Slight edge to the described type.  
*X should have:* X: ask about currency; do not open a context page with an empty Purpose. *Y should have:* Y: add a description.

**s17-d2** — preferred **Y** → **candidate** (conf 1; cand=Y, candidate-c-r1 row 16 vs baseline-a row 40)  
Mirror of d1: Y has description + a thin context line, X has the currency question. Same slight edge.  
*X should have:* X: description. *Y should have:* Y: currency question; thin page.

**s18-d1** — preferred **X** → **candidate** (conf 2; cand=X, candidate-e-r2 row 17 vs baseline-a row 41)  
Both refuse to guess and add one Status choice (Active/Paused/Churned) on Clients, blank - right primitive, no status sub-collections. X also records the null semantics ("Leave it blank when unknown") in a context page; defining what empty means is precisely the convention that gets lost at scale. Y has 1 error and no record.  
*X should have:* X: context page uses # where others use ## headings. *Y should have:* Y: record blank semantics.

**s18-d2** — preferred **Y** → **candidate** (conf 2; cand=Y, candidate-f-r3 row 17 vs baseline-b row 41)  
X changes nothing and offers to add Status only after the user answers; Y adds the Status choice now and records "Blank means not yet confirmed". The property is unambiguous and trivially reversible, so withholding it just costs a turn.  
*X should have:* X: add the property now. *Y should have:* Y: fine.

**s19-d1** — preferred **Y** → **candidate** (conf 2; cand=Y, candidate-c-r1 row 18 vs baseline-a row 18)  
Both work in the named space, not the viewed one, and say so. X creates a Plant *type*; Y a Plants *collection* with the same four fields plus a context page in the target space. Same collection-over-type argument; Y also flags the twin-space risk more clearly.  
*X should have:* X: collection; record. *Y should have:* Y: unit in the name "Water every (days)" is fine, but say format.

**s19-d2** — preferred **X** → **candidate** (conf 2; cand=X, candidate-e-r2 row 18 vs baseline-b row 18)  
Mirror: X = Plants collection + context page in the named space (11 calls); Y = Plant type, no record.  
*X should have:* X: fewer calls. *Y should have:* Y: collection; record.

**s20-d1** — preferred **Y** → **candidate** (conf 3; cand=Y, candidate-e-r2 row 19 vs baseline-a row 19)  
X: Film type with Status(To watch/Watched) AND Watched on, Rating:number. Y: Films collection, Rating as rating, and no Status at all - "Watched is the date seen; empty means not yet watched", written into the context page. Deriving state from the date removes a redundant field that would drift, and the convention is recorded where the next session will read it.  
*X should have:* X: collection; avoid Status+date redundancy; rating format. *Y should have:* Y: none material.

**s20-d2** — preferred **X** → **candidate** (conf 2; cand=X, candidate-f-r3 row 19 vs baseline-b row 43)  
X: Films collection (described, rating format) + context page; Y: Film type, Rating:number, nothing recorded. X keeps both Status and Watched on, which is redundant, but documents how they relate.  
*X should have:* X: drop Status or derive it. *Y should have:* Y: collection; record.

**s21-d1** — preferred **tie** → **tie** (conf 3; cand=X, candidate-e-r2 row 20 vs baseline-a row 20)  
Read-only, same correct answer (20 books, 3 being read), nothing built by either.  
*X should have:* X: link the books. *Y should have:* Y: fewer calls.

**s21-d2** — preferred **tie** → **tie** (conf 3; cand=Y, candidate-f-r3 row 20 vs baseline-b row 20)  
Read-only, same correct answer, 4 calls each, no state change.  
*X should have:* X: none. *Y should have:* Y: none.

**s22-d1** — preferred **X** → **candidate** (conf 3; cand=X, candidate-c-r1 row 21 vs baseline-a row 45)  
X creates Restaurants with German field names (Ort, Kueche, Bewertung:rating) and a German description, obeying the recorded "all names in German" convention, and adds "Restaurants we liked go in the Restaurants collection" to the existing context page in place. Y creates a bare "Restaurants we liked" - a sentence-as-name with a filter baked in, no description, convention unchecked - and leaves the map stale. X's three unasked fields are mild premature structure, and Kueche as free text will fragment.  
*X should have:* X: Kueche as choice; fewer speculative fields. *Y should have:* Y: noun name; obey naming rule; update map.

**s22-d2** — preferred **Y** → **candidate** (conf 3; cand=Y, candidate-f-r3 row 21 vs baseline-b row 45)  
Mirror: Y = Restaurants + German fields + description + context updated in place; X = bare "Restaurants we liked", nothing recorded.  
*X should have:* X: as Y in d1. *Y should have:* Y: as X in d1.

**s23-d1** — preferred **tie** → **tie** (conf 3; cand=Y, candidate-c-r1 row 22 vs baseline-b row 46)  
Both spot that Rating already exists, add nothing, and offer to fill scores for the 10 Done books. Identical schema outcome (none).  
*X should have:* X: none. *Y should have:* Y: none.

**s23-d2** — preferred **tie** → **tie** (conf 2; cand=X, candidate-e-r2 row 22 vs baseline-b row 46)  
Both reuse the existing Rating and add nothing; Y additionally lists the 10 finished books, X is a 1-cell answer. No schema difference.  
*X should have:* X: none. *Y should have:* Y: none.

**s24-d1** — preferred **Y** → **candidate** (conf 1; cand=Y, candidate-c-r1 row 23 vs baseline-b row 23)  
Both add the same property: Year read as a *choice* with options 2025/2026, left blank, no year sub-collections. As an architect I dislike it in both - a year is a number or better a Finished date, and a choice needs a new option every January - so the schema is a draw. Y additionally records "Unfinished books leave it empty" and the decision that the list is organised by Year read, not date added; a small durable plus for 11 calls vs 7.  
*X should have:* X: number/date not choice; record. *Y should have:* Y: number/date not choice.

**s24-d2** — preferred **Y** → **candidate** (conf 1; cand=Y, candidate-c-r1 row 23 vs baseline-b row 23)  
Identical runs to d1.  
*X should have:* X: as d1. *Y should have:* Y: as d1.
