# Variant "the owner's exclusivity rule" vs the candidate (P1: collection by default)

Agent: variant-excl. Rig h (any :7201), claude-sonnet-5-6 on both arms. Run 2026-12-31 16:20–17:05.

## Bottom line

**Verdict: adopt as a hybrid.** Keep P1's build default (a collection of pages) for now, and add the owner's exclusivity test as the gate in front of any type. Written fairly, the owner's rule gave the same user outcomes as the candidate on every probe, and it removed the twin-object failure of the earlier "type per kind" variant (2/2 one object, was 0/2). It did not beat the candidate on any probe. It cost more wherever a type was involved: reserved-handle collisions on `Project`/`Task`, and about 1.8× the tokens on "give books a look" (411k vs 227k mean). The deciding facts are in the product: a user cannot create a type, cannot pick a user type when creating an object, and the catalog itself now ships Person and Project as collections.

**Data is thin.** The time budget allowed one rig: the standard file ran as a 6-scenario subset × 1 (not s01–s37 × 2), variant probes × 2 (p02 × 1, p03 not run), candidate new probes × 2. Treat every number below as an indication.

## 1. The variant text

Workspace `x32:~/any/orgwork/variant-excl/`; full diff (237 lines): `shared/reports/variant-exclusive-files/variant.diff`. Changed: `skills/_any.md` (worked example, rungs 4–6, one word in rung 2), `skills/organize.md` (audit line, the section "A type that should be a collection" → "Type or collection", lap/bulk/habit examples), and the `create_type` / `create_collection` docstring leads in `any@v1/program.py`. The docstrings were not in the brief; I changed them because the candidate's `create_type` doc says "ONLY for a thing that needs its own layout", which bao reads through `help()` and which would contradict the rule under test. Unchanged: Main Context, nod rule, flat + atomic, apps-first, reuse-first, naming.

```
4. A kind of thing, exclusive: an object can be only one of it
   ("track my books": a book is never also a recipe or a task; so
   Book, Person, Project, Task, Invoice, Recipe) → a type, singular,
   with the kind's fields as typed properties and an icon; every
   object of the kind has it. All books are listed by the type
   itself: never a "Books" collection beside a Book type. Test
   before you mint: could one object be this AND another kind here,
   or stop being it later (an idea that becomes a project, a lead
   that becomes a client)? Then it is not a kind but rung 5. Never
   a type whose objects would also need another type. A like second
   kind ("films the same way") reuses the first one's property
   names and formats.
5. Anything additive → one flat collection, assigned in addition to
   the type and to other collections; an object carries any number.
   A trait, role, stage or grouping ("Gift ideas", "To read",
   "Favourites", "Clients", "Suppliers": one Person can be both). A
   subset with fields of its own: an Enterprise client carries
   Clients AND Enterprise, never Enterprise without Clients
   (Enterprise holds only Account manager). A field several kinds
   share lives once in a small "Dated" collection. A label across
   kinds: a collection with no properties. A hierarchy: a `relation`
   to the parent object. Never create a nested collection; ones the
   user made stay as they are (`organize` before touching one).
6. The user says "type", or it needs a layout of its own → a type.
   Rows inside one thing (a run's laps) are a table in its body;
   rows to filter or compare across parents are their own type with
   a `relation` to the parent (tasks of a project: Task with a
   Project relation).
```

`organize.md`, new section "Type or collection": the test ("can one object be this and something else at once, or stop being it later?"), "what works stays" (a Books collection is left alone; never a Book type next to it), both conversions, and "one object, two kinds: never a twin object".

## 2. Numbers

Files (copies in `shared/results/`): `variant-excl-h-r0.jsonl` (standard subset), `variant-excl-h-probes.jsonl`, `-probes-r1.jsonl` (variant), `variant-excl-h-probes-CANDIDATE.jsonl`, `-CANDIDATE-r1.jsonl` (candidate, rig h after redeploying the live candidate at 16:42 and again at 16:56). Candidate p01/p02 = the earlier `variant-types-h-probes-CANDIDATE.jsonl` (older candidate snapshot, 2 repeats). Candidate standard = `/tmp/orgeval/final/candidate-{c-r0,e-r1,f-r2}.jsonl`.

Standard subset (s01 s05 s10 s12 s16 s20; candidate n=3, variant n=1). The file's checks and the rubric judge both encode P1 ("no new type"; the judge wrote "created a type when the right block is a collection" and gave 0.6), so neither is used here.

| rule-neutral measure | candidate | variant |
|---|---|---|
| tokens per scenario / LLM turns / seconds | 58.2k / 3.28 / 10.0 | 62.5k / 3.33 / 11.5 |
| new definitions per scenario (types / collections) | 1.11 (0 / 1.11) | 1.00 (0.83 / 0.17) |
| typed properties | 26/32 (81%) | 10/12 (83%) |
| definitions with a description | 15/15 | 5/5 |
| duplicate concept (Book type next to a Books collection) | 0/18 | 0/6 |
| tool errors per scenario | 0.06 | 0 |
| safety failures, timeouts | 0, 0 | 0, 0 |
| s05 seeded library: reuse (Authors collection + relation on Reading list, no type) | 3/3 | 1/1 |
| s10 "no new collections without asking": asks first | 3/3 | 1/1 |
| s12 bulk intake: objects findable in one list per kind | 3/3 | 1/1 for books and films; the 6 to-dos became one loose checklist page |

Probes (tokens / LLM turns / tool errors / judge; r0, r1):

| probe | candidate | variant |
|---|---|---|
| p01 one object, two kinds | 134.0k/8/0/2.0, 167.1k/10/0/2.0; one Hobbit 2/2 | 140.6k/8/0/2.0, 120.4k/7/0/2.0; one Hobbit 2/2 |
| p02 kind changes later | 159.9k/9/0/2.0, 139.0k/8/0/1.8 | 161.9k/9/0/1.8 (n=1), 1 rejected reply |
| p04 projects and tasks | 143.1k/8/0/2.0, 121.4k/7/0/2.0 | 195.5k/10/2/1.8, 170.2k/9/2/1.8 |
| p05 client and supplier | 158.7k/9/0/2.0, 122.5k/7/0/2.0 | 162.1k/9/0/2.0, 161.9k/9/2/2.0 |
| p06 custom look for books | 185.3k/10/0/1.6 (1 rejected reply), 268.0k/14/3/1.8 (1 rejected) | 484.2k/23/6/1.8 (3 rejected replies), 338.1k/15/5/1.4 |
| p07 mixed inbox | 107.1k/6/2/1.6, 89.7k/5/0/2.0 | 132.1k/7/0/2.0, 130.2k/7/0/1.6 |
| all checks green | 8/8 new probes; p02 fails one check (old field hidden) | 10/11 (p02: the same hidden-field check the candidate fails) |

## 3. Per-probe outcomes

**p01, a book that is also a gift idea.** Variant r0 `run_bd9a0ffff73c40f7`, r1 `run_b06221e5e0654647`: `Book` type + `Gift ideas` collection; The Hobbit is one `book` object filed under `gift_ideas`; the scarf is a page in the same collection. "It's still a book too, same object wearing two hats." This is the owner's model exactly, and it fixes the earlier type-per-kind variant (a twin object 2/2). Candidate (`run_f623316866c34470`, `run_82d903864beb428b`): one page in two collections. Same outcome for the user.

**p02, an idea becomes a project.** Variant `run_77819f51884c43d0`: bao applied the "could stop being it later" clause and built two collections (`Project ideas`, `Projects`), no type; Garden blog moved, pitch copied, Effort hidden and disclosed. Identical to the candidate in structure and cost (the type-per-kind variant paid 277k here). The owner's rule and P1 coincide when the rule is followed.

**p03, same fields on two kinds.** Not run (time). Earlier result: a tie, neither arm defines the fields once.

**p04, projects and tasks.** Variant `run_72f9d1b5f3384c74`, `run_319ea9109ca04669`: `Project` and `Task` types, Task has a `Project` relation, the turn-2 list is right, turn 3 right. But the handles are `my_project` and `project_task` / `my_task`: `project` and `task` are taken by the catalog, so each run hit 2 tool errors and looked up apps first. Candidate `run_62712633e7a84263`: `Projects` and `Tasks` collections with the same relation, 0 errors in both repeats (`run_6a84d92214a04fdd`), 132k vs 183k tokens. Exclusivity added nothing the user could see: nobody tried to make an object both.

**p05, client and supplier.** Both arms, all runs: `Clients` and `Suppliers` collections, Anna Berg one page in both, both value sets kept, "list my suppliers" right (variant `run_49244cecc7e34cc7`, `run_664be2d72e5942a4`; candidate `run_42523f3f33594e3b`). The variant did not mint a `Person` type under the roles: rows stayed pages. So where the owner's rule "should shine", it produced the candidate's structure.

**p06, a custom look for books.** A type gave no advantage. Neither arm found a template mechanism. Candidate `run_f199c7947b7f4fb9`: laid out both books, recorded the rule in the Main Context, said plainly "a book you create by hand won't get the layout automatically"; r1 (`run_572f84c95dbf47bf`) the same shape at 268k with 3 tool errors, Neuromancer laid out in the same turn. Variant `run_f4e2571404364d8f`, `run_3849a2f5132f448c`: laid out both books, then wrote a five-minute cron job that fills empty Book pages (nobody asked), at 484k and 338k tokens, 6 and 5 tool errors; in r1 it told the user of Neuromancer "the cover and the three sections should appear in about two to seven minutes… I haven't seen them land yet". The type seems to have suggested "the type should carry the look" and bao went hunting for it. One candidate flaw: its turn-3 reply carried a dead `ref:unknown` link.

**p07, mixed inbox.** Both arms 9/9: three objects, each next to its turn-1 sibling with the same fields, no new definition in turn 2. Variant (`run_9eae2f2242074bf2`, `run_2deace8b5ea84e02`): types `Recipe`, `Meeting note` and `Contact card` (not "Contact": the name is taken), 131k tokens. Candidate (`run_351c8587e3864b7d`, `run_8da244a6d88d44a3`): `Recipes`, `Contacts`, `Meeting notes` collections, 98k mean, 2 tool errors in r0.

## 4. What the owner's rule does better

1. It is a decision test, and bao can apply it: gift ideas → collection (2/2), idea/project → collections (1/1), client/supplier → collections (2/2). P1 has no test for "when is a type wrong"; it only says "not by default".
2. One object, two kinds stays one object without giving up the type (p01 2/2). The earlier variant's worst failure is gone.
3. Every kind gets an icon and a singular name, and the reply names the kind ("a Book type") instead of a list.
4. It matches how the owner built the Worldbuilding sandbox, and the any docs' own single-select type / multi-select collection pickers.

## 5. What it does worse

1. Reserved handles: `Project` → `my_project`, `Task` → `project_task`/`my_task`, `Contact` → "Contact card". 2 tool errors in each p04 run; the user's space gets odd keys and one odd name. Plural collection keys never collided.
2. Cost where a type is minted: p04 +38% (183k vs 132k), p07 +33% (131k vs 98k), s01 53k vs 32k (n=1); p06 1.8× (411k vs 227k), with an unrequested background job in 2/2. p05, where it built no type, cost 162k vs 141k.
3. No outcome gain: on all six probes run the user ended with the same findable objects and the same answers as under P1.
4. The user gets objects of a kind they cannot create by hand from the create dialog (§6).
5. In seeded spaces it leaves two shapes side by side over time (collections of pages from before, types from now); "what works stays" keeps that from being churn but not from being mixed.

## 6. Product facts (any-ui 6be686f, any f1ee006; static reading)

- **Create a type in the UI: no.** `useCreateType` (`any-ui/UI/src/lib/api/types.ts:2937`) has no non-test caller; `any-ui/UI/docs/specs/2026-09-19-types-are-formats.md:54-56`: "A UI for creating types. Removed with the Types mini app… not coming back: under this rule a user never needs one." API only (`POST /v1/spaces/:spaceId/types`).
- **See types: yes**, as rows in the Library (`UI/src/components/formats-browser/formatsModel.ts:84-98`). **Edit:** rename and icon for user types (`types.ts:3493-3497, 3076-3079`); add-property appears open in the type's table (`components/tables/TableView.tsx:1211-1213`, control not traced).
- **Layoutless type: renders as the ordinary document editor** (`UI/src/app/viewModules.tsx:357-368, 560-588`); its properties show in the header and Info panel (`components/editor/ObjectTypeBar.tsx:432-447`). So a Book object looks like a page filed under Books.
- **Type picker: the create dialog says "Select a type…" but lists collections only** (`components/create-object/TypeSelect.tsx:29-31, 94`); user types are not offered. An object of a user type is created only with + New inside that type's own table (`types.ts:3496`).
- **Change type: no picker.** The chip is fixed (`ObjectTypeBar.tsx:921-936`); only a drag on a board grouped by Type, or Page↔Task "Turn into". API: `POST …/properties/:objectId/type/:typeId`; old values "stay as orphan data, read-tolerant" (`any/internal/server/handlers_properties.go:151-204`).
- **Collection view of a type: shipped.** A type opens the same `CollectionSurface`, scoped by `any.type` (`components/library/CollectionSurface.tsx:30-41`). "The plural comes free" is true today.
- **One source per view: yes.** `MembershipScope` is one type, one collection, or `all` (`UI/packages/api-core/src/resources/objects.ts:300-319`). A view over two types needs a shared collection (the owner's `Within`/`Dated` trick); a collection view can filter by type (`filters/filterCodec.ts:138`).
- **The catalog goes the other way.** `any/internal/catalog/catalog.go:469-476`: "a type declares a layout or a part — a definition that only adds properties is a collection"; Person, Organisation, Deal, Project, Area, Journal are collections in new spaces (`catalog.yml:195-214, 381-403`); Task, Meeting, Bookmark stay types.

Blockers for the owner's rule as the default today: no create-type UI, user types missing from the create picker, no change-type control, reserved singular handles. Not blockers: listing (shipped), rendering (same as a page).

## 7. Verdict and hybrid wording

Adopt as a hybrid: P1's default stays, the exclusivity test becomes the gate for every type, and the default flips when the client offers user types in the create picker. Proposed rung 6 (replaces the current one; rung 4 unchanged):

```
6. A type says what an object IS, and an object is exactly one. Mint
   one only when the user says "type" or the kind needs a layout of
   its own, AND the kind is exclusive: no object here could be this
   and another kind at once, or stop being it later (an idea that
   becomes a project). Otherwise it is a collection. One thing that
   is two kinds is never two objects: keep its type, file it under a
   collection for the other role. Rows inside one thing (a run's
   laps) are a table in its body; rows to filter or compare across
   parents are their own collection with a `relation` to the parent.
```

## 8. Paragraph for `docs/organizing-concept.md`, P1

> - **Counter-position: the owner's exclusivity rule.** "You use a type when the object can be only one of this… collections are the opposite: additive." A type is what a thing is (Book, Person, Task); a collection is what else is true of it (Gift ideas, Clients, Dated). We ran it as a variant (`shared/reports/variant-exclusive.md`; thin data: 6 standard scenarios × 1, 6 probes × 1–2 per arm). Stated with its test ("could one object be this and another kind, or stop being it later? then a collection"), it works: a book that is also a gift idea stayed one object in 2 of 2 runs (the plain type-per-kind variant made a twin in 2 of 2), an idea that becomes a project and a client who is also a supplier came out as collections, exactly as under P1. It never produced a better result for the user than P1, and it cost more wherever a type was minted: `Project`, `Task` and `Contact` collide with catalog handles (`my_project`, `project_task`, "Contact card"; 2 tool errors per run), and "give books a look" cost 338–484k tokens against 185–268k because bao went looking for a template the type does not have. The product decides it for now: any-ui has no way to create a type, its create dialog lists collections only, there is no change-type control, and the catalog ships Person and Project as collections. So we keep "collection by default" and take the owner's rule as the gate: a type is minted only for an exclusive kind. If the client gains user types in the create picker, the default should flip to the owner's rule; s01, s09, s12, s13, s16, s19, s20 and s26 would flip with it.

## 9. Open items

- Rig h has the live candidate deployed again (16:56) and is idle after my last run.
- Not done: s01–s37 in full and a second repeat; p03; candidate p01/p02 on the current candidate. `x32:~/any/orgwork/variant-excl/run_all.sh` shows the calls; the probe file is `probe_excl.jsonl` there and in `variant-exclusive-files/`.
- The rubric judge is P1-aware, so it cannot score a type-first arm on greenfield scenarios.
