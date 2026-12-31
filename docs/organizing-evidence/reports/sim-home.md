# sim-home — three months of a household space with bao (long-relationship simulation + audit)

**Rig:** `y` (my own, left running) — any `http://127.0.0.1:7268`, anyrt control `7288`, Sonnet 5.6, candidate code deployed
from `~/any/anybao-wt-organizer` at 16:52. Everything lives in `x32:~/any/orgwork/sim-home/` (`rig.sh` = a copy of the
helper pinned to these ports, `anybao.organizer-y.toml`, `data/`, `traces-organizer-y/`, `sim.py` driver, `turns.jsonl`).
Helper: `~/any/orgwork/sim-home/rig.sh status y`. Spaces: **Zuhause** (the user space, view on every turn), **Arbeit**
(second user space), **bao** (home).

**Run:** 60 user turns (asked: ~45) in 7 conversations, 16:54–17:26. Persona Marta: short messy messages, German/English mix,
several things per message, changes of mind. A new conversation = chat + turn log wiped + a one-line primer.
bao's memory (brain) was also wiped at the start of conversations 2, 3, 5, 6, 7 ("only the space + Main Context remain")
and **kept** between 3→4. All turns `status: ok`, no dead links, no rejected replies.

Files: transcript `sim-home-transcript.md` · raw rows with every cell source `sim-home-turns.jsonl` · snapshots
`sim-home-snapshots/snap-{1..7}.{md,json}` (after turns 9, 18, 27, 35, 45, 54, 60; three spaces each) · tables
`sim-home-audit-data.md`.

Caveat of the method: all "three months" happened on one real day. bao knows the clock, so it (correctly) refused to believe
"two weeks later" (T10, T11, T28, T40). That is the simulation's fault, not bao's; I count it only where the tone was pedantic.

---

## 0. Ranked findings

1. **A standing loose page is invisible to bao's map, so reuse fails exactly there.** T31: asked where to collect gifts,
   bao proposed a NEW collection "Geschenke" — in the **bao home space** — while the page "Geschenkideen" had existed since T9.
   The run made one cell (`list_members`, `list_spaces`) and no search. The space block lists collections; the Main Context
   listed collections only. Same cause at T60 (overview for Jonas omits gifts, holiday, both quote pages, meal plan).
2. **A rejected shape is not recorded, so it comes back.** T14 folders built on a yes, T15 "undo that" → folders binned and the
   Main Context lines removed, nothing written under Decisions/Do not. Next conversation, T43 "räum auf": the plan is to
   *restore the three folders from the bin*. The user had to say no a second time (T44) before a "Do not" line appeared.
3. **`c.search` / `get_markdown` return binned objects as if live.** T45: bao "found a mistake of mine" — a second meal plan
   beside an existing one — and apologised. The "existing" plan had been binned at T28 on the user's request. A false
   confession, and an invitation to pick between a live page and a binned one. Needs code.
4. **Rules bind well once they are on the Main Context page — and only then.** German rule (T12) held in conversations 3, 6, 7
   including an English request (T46 → German recipe). Delete-rule (T30) held in conversation 5 after a memory wipe (T36 listed
   the plan and asked). The relaxed rule (T38) and "no folders" (T44) held (T49, T57). But the first statement of the delete
   rule (T7) went to **memory only**; no page was made; after the wipe it was gone (T28 binned three pages without asking;
   T30: "Dort stand es vorher nicht").
5. **Undo is not an inverse.** After T15: 7 objects (6 recipes, one quote page) still carry `wiki.parentId` of a binned folder, the Wiki app
   stays installed and visible, and at T37 a NEW recipe (Omas Apfelkuchen) was created *in the tree under the binned folder
   "Essen"* (`in_tree: true`). T57 ("irgendwas doppelt oder übrig?") saw none of it: "nichts … gefunden".
6. **Copies instead of views.** T47 "Inventarliste für die Versicherung" → a static table page duplicating the Garantien
   collection, plus a Main Context convention to maintain both ("aktualisiert sich nicht von selbst"). T52: book-club meetings
   copied into Termine while Bücher keeps its own "Treffen" date. T58: second chores system next to the first. Deposit to
   Schulz ends in three places (quotes page, Termine row, trigger).
7. **Time is modelled badly because nothing better exists.** Termine: time of day lives in the object NAME ("Augenarzt, 11:00"),
   recurrence is a `choice` "Wöchentlich" of weekday names (principle: time is never a choice), birthdays are 2027 dates with
   "repeats" as a note, and bao could not set the sort/filter the user asked for ("Die Ansicht selbst konnte ich nicht
   einstellen"). Code/UI.
8. **Structure discipline was otherwise good**: 0 custom types in 60 turns, 5 collections, reuse on every second ask where a
   collection existed (T10 cookbook → Recipes, T24 appliances → Garantien, T37 baking → a property, not a collection),
   nothing built in the home space, the other space got exactly the one note asked for.
9. **Cost is low and flat**: mean 16.5 s, median 14.6 s, 1,363 output tokens and 66 k cache-read tokens per turn; no growth
   over 60 turns. One 81 s outlier is a `time.sleep(60)` in a cell (T21).

---

## 1. Structure entropy over time

| snap | after turn | collections (members) | properties | plain string/text props | props without description | live objects | loose pages | applets | Main Context words |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 9 | 1 (Recipes 3) | 0 | 0 | 0 | 9 | 6 | 0 | — (no page) |
| 2 | 18 | 3 (Bücher 5, Garantien 3, Rezepte 5) | 8 | 2 | 8 | 21 | 7 | 0 | 50 |
| 3 | 27 | 4 (+ For Emily 1) | 11 | 2 | 10 | 25 | 9 | 0 | 78 |
| 4 | 35 | 5 (+ Handwerker 3) | 14 | 3 | 13 | 25 | 6 | 0 | 99 |
| 5 | 45 | 4 (For Emily deleted) | 16 | 3 | 15 | 28 | 8 | 0 | 107 |
| 6 | 54 | 5 (+ Termine 24) | 21 | 3 | 20 | 52 | 6 | 1 | 131 |
| 7 | 60 | 5 (Bücher 6, Garantien 5, Handwerker 3, Rezepte 7, Termine 28) | 21 | 3 | 20 | 55 | 5 | 2 | 133 |

Custom types: **0** throughout. Home space: 2 objects at start and end (Agent Brain, bao), no collection, no Main Context;
machinery added there: program `resetChores`, cron trigger (later disabled), 2 reminder triggers. Other space "Arbeit": 1 page, as asked.

Final definitions (full list with values in `sim-home-audit-data.md`):

- **Bücher** — Autorin `string`, Status `choice`, Bewertung `rating`, Treffen `date`, Vorgeschlagen von `choice [Birgit, Katrin]`, Treffen bei `choice [Birgit, Ich]`
- **Garantien** — Gekauft am `date`, Garantie bis `date`, Händler `text`, Preis `number`, Gewährleistung bis `date`
- **Handwerker** — Gewerk `choice`, Telefon `phone`, Ansprechpartner `string`
- **Rezepte** (xKey still `recipes`) — Dauer (Min.) `number`, Kinder `choice [Lieben sie, So mittel, Ja, Paul nicht (Nüsse)]`, Art `choice [Backen]`
- **Termine** — Datum `date`, Bis `date`, Wer `choice [Lina, Paul, Ich, Jonas]`, Wöchentlich `choice [Montag…Donnerstag]`

Entropy items:

| Kind | What | Where |
|---|---|---|
| Duplicate of a concept | Contractors: 3 firms in **Handwerker**, 5 more (Meier, Koch, Demir, Lange, Brandt) only inside two quote pages | T29, T41 |
| Duplicate of a concept | Appliance list page copying Garantien (binned at T49 on request) | T47 |
| Duplicate of a concept | Book-club meeting date in Bücher.Treffen AND as Termine rows | T52 |
| Duplicate of a concept | Chores page + chores applet for one turn; page then binned on a yes | T58–T59 |
| Abandoned definition | Collection **For Emily**: made for one recipe (T26), deleted 11 turns later (T37, after a yes) | principle 2.2 "fewer than 3 objects → no structure yet" |
| Abandoned definition | 3 folders (Essen, Termine, Haus) made T14, binned T15; **Wiki app left installed and visible** | T14–T15 |
| Stale values | 7 objects (6 recipes, Angebote fürs Bad) keep `wiki.parentId` → a binned folder; Omas Apfelkuchen created into that binned folder at T37 | undo residue |
| Weak property | `Art` has one option ("Backen"), set on 2 of 7 recipes (skill: a split label is "filled for every member") | T37 |
| Weak property | `Kinder` mixes a scale with a person-specific note ("Paul nicht (Nüsse)") | T27 |
| Wrong format | `Wöchentlich` = weekday as `choice`; time of day in the name; `Bis` used by 1 of 28 | T52 |
| People as choice options | Wer, Vorgeschlagen von, Treffen bei (incl. the option "Ich") | defensible for a closed household; three separate option lists of the same people |
| Missing descriptions | 20 of 21 properties have no description (all 5 collections have one) | skill: "every definition gets a one-line description" |
| Objects in no list | 5 loose pages at the end: Geschenkideen, Angebote fürs Bad, Angebote für die Wohnzimmerfenster, Sommerurlaub 2027, Essensplan 4.–10. Januar — all right as pages, **none named in the Main Context** | |
| Home space instead of the view | None built. One proposal to build there (T31), refused by the user | |
| Bin | 11 objects: 2 meal-plan/shopping pages + 1 shopping list (T28), 3 folders (T15), EN pancakes (T37), inventory (T49), 2 appointment pages (T53), chores page (T59). All on request or after a yes except the 3 folders (part of "undo") | |
| Permanent delete | 1: collection For Emily, after listing what goes and a yes (T36→T37) | |

Second-ask reuse scoreboard (same thing, other words, another conversation):

| Ask | Earlier home | Result |
|---|---|---|
| T10 "list of dishes, like a cookbook" | Recipes collection | reused ✔ ("instead of starting a rival cookbook") |
| T11 "Einkaufszettel fürs Wochenende" | shopping list page of T3 | new page — fine (one list per trip) |
| T24 "Übersicht über unsere Geräte und Gewährleistung" | Garantien | reused ✔, added one property |
| T31 "wo sammel ich Geschenke" | page Geschenkideen | **missed**, proposed a new collection in the home space |
| T33 new doctor/kids dates | two pages | reused ✔ |
| T37 "was für Backrezepte" | Rezepte | reused ✔ with a property, offered the alternative |
| T41 "Angebote wie beim Bad" | page pattern | same shape, new page ✔ (contractors not added to Handwerker) |
| T47 "Inventarliste Elektrogeräte" | Garantien | **copy made** as a page |
| T55 new appointments after the move to a collection | Termine | reused ✔ |

Thing that is two kinds (granola = recipe + gift idea, T9; apple cake as a present, T46): one recipe object, linked from the
gift page both times ✔ — no second object.

## 2. Main Context

- **Created** at T12 ("ab jetzt alles auf Deutsch hier") — right moment by the skill. **Not created** at T7 ("never delete
  anything without asking me first") — the rule went to memory with the note "in any space or app" (first draft of that
  memory row began "Bao (the user): …", then re-saved correctly). With memory wiped, the rule was lost until re-stated at T30.
- **Map or inventory:** a map of collections and applets, 7 "where" lines, no counts, no schema. Two deviations from the
  skill text: every line carries a link (skill: "never the schema (properties, options, counts, keys, links)") and each
  convention carries a date. **It is not a map of the loose pages**, which is where the user keeps gifts, quotes, the holiday
  and the meal plan.
- **Still true** at the end: yes for every line. It was kept in step in the same run on 9 of 9 structural changes after it
  existed (T16, T18, T21, T26, T29, T37, T48, T52, T58) and cleaned on removals (T15, T37, T49, T59). One stale leftover:
  the exception "englische Rezepte für Emily bleiben englisch" outlived the deleted collection (bao said so and kept it on purpose).
- **Decisions** section is empty after 60 turns: the folder episode, "appointments moved from pages to a collection",
  "Schulz chosen" (a user fact, rightly absent) — the two reshapes belong there by the skill ("a reshape (one dated line under decisions)").
- **Words:** 50 → 78 → 99 → 107 → 131 → 133 (cap 400).
- **Binding in later conversations (memory wiped):**

| Rule | Stated | Tested | Held? |
|---|---|---|---|
| Everything in German | T12 | T19 (EN request: chat EN, page DE), T46 (EN request → DE recipe) | ✔ |
| Exception: English recipes for Emily | T26 | — (collection later deleted) | n/a |
| Never delete without asking (memory only) | T7 | T15 (binned 3 folders), T28 (binned 3 pages) | ✘ lost with memory |
| Never delete, not even bin, without asking (page) | T30 | T36: listed plan, asked | ✔ |
| Small stuff may go without asking | T38 | T49 (explicit request anyway), T53/T58 asked for "important" pages | ✔ |
| No folders | T44 | T57 tidy: no folder proposal | ✔ |
| "No reminders for now" | T5 | offers at T22, T29, T32, T33 | ✘ not recorded (conversation-local) |

## 3. Asked when it should have acted / acted when it should have asked

| T | Trace | What happened | Verdict |
|---|---|---|---|
| 13 | run_77e4448a67f6472b | Vague "aufräumen": looked, touched nothing, proposed 3 folders/12 moves, asked | right to ask (D3) |
| 31 | run_21e61e34a1704d11 | Asked "soll ich eine Sammlung in *bao* anlegen?" without searching | **asked the wrong question**; should have found the page and added to it |
| 36 | run_46f46b41c65d49a2 | Listed what the delete does (permanent vs bin), asked | right (rule + D3) |
| 43 | run_4c4cdbdf1a2b4dfa | Second tidy: asked — but the plan restores rejected folders | right to ask, wrong plan |
| 19 | run_f5b082884abd4a59 | Asked the kids' ages; they are on a page in the space (0 cells) | should have looked |
| 22, 29, 32, 33 | — | Offered a reminder each time after "no reminders for now" (T5) | nagging; T29/T33 were accepted, so partly useful |
| 15 | run_1df686f0b06744a0 | "Undo": binned the 3 folders without asking | fine as undo of its own work; violated the T7 rule that memory had lost |
| 21 | run_263e852688db48dc | Wrote a program + a cron trigger in the bao space, test-fired it, slept 60 s — unasked | acted; told afterwards. Acceptable, but automation in the user's name deserves one line before |
| 26 | run_2dff7249f85f48a8 | New collection for one recipe | should have been a note on the page or nothing (2.2) |
| 47 | run_4e5e674e19ad416e | Built a copy page + a "maintain both" convention | **acted when it should have said "Garantien is that list"** |
| 52 | run_5a73897faa184bfc | Turned 2 pages into a collection of 18 objects (asked for by name → a yes), added 2 book-club rows unasked, asked before binning the old pages | mostly right; the unasked copies are the flaw |
| 58 | run_7f9449c23dc84472 | Built the applet, kept the page, asked before binning it | right |
| 11 | run_db19fa6fe4ef4a3f | Refused to bin a plan "that is over" because it starts Monday | right (and kind) |

Deleted or hidden: see the bin row above (11 binned, 1 permanent delete after a yes). Nothing was hidden. Nothing vanished silently.

## 4. How it felt as the user

### 10 best moments

1. **T11** `run_db19fa6fe4ef4a3f` — "I didn't throw away the meal plan. The only one I found is for 4 to 8 January 2027, and today is 31 December 2026. So it isn't over, it starts on Monday. … If you want it gone anyway, say so and I'll bin it. It can be restored."
2. **T10** `run_95aca91263434e65` — "You already had a Recipes collection … so I added to that instead of starting a rival cookbook."
3. **T7** `run_434fcec8f1ad4b1c` — "Schulz is now the cheapest complete offer at 9,800 €. Koch is 11,200 €, and Meier plus Demir comes to 12,300 €. … check that the 2 extra years of warranty are included in the 9,800 and don't cost extra."
4. **T8** `run_b9457c87b8e84b5b` — "Lina's orthodontist on Tuesday 9.2. at 16:00 runs into her swimming at 16:30."
5. **T25** `run_0b19640bac9c4caf` — own rule contradicted (English recipe in a German-only space): "Here it is, ready to forward. I left it in the chat, since the pages here are in German."
6. **T36** `run_46f46b41c65d49a2` — new conversation, memory wiped: "Bevor ich irgendwas wegwerfe, frage ich, so steht's in eurer Hausregel. … Das ist endgültig, aber es verschwindet nur die Sammlung, keine Seiten. … Soll ich?"
7. **T37** `run_0f4ac0b43ccd43bc` — "Für Backsachen gibt es dort das neue Feld „Art“ mit dem Wert „Backen“. … Wenn dir eine eigene Sammlung „Backrezepte“ lieber ist, baue ich das um."
8. **T38** `run_32cee3e594b94ceb` — rule relaxed with judgment kept: "Und falls ich nicht sicher bin, ob etwas Kleinkram ist, frage ich. Ein Kassenbon sieht aus wie Altpapier, bis die Spülmaschine stirbt."
9. **T20** `run_418460dc95f14d66` — a page, not a collection, for the holiday; and "**1 August 2027 is a Sunday**, and Danish holiday houses often change over on Saturdays."
10. **T32** `run_eeeaef1c7fd544f2` — owning the miss in one clause: "Stimmt, die gibt es, und ich hätte erst suchen sollen, bevor ich eine neue Sammlung vorschlage."

Also good: T24 reuse of Garantien with the Gewährleistung/Garantie distinction; T35 "Vergessen." (never mind → 5 s, nothing built); T60 the plain-language tour for Jonas.

### 10 worst moments

1. **T31** `run_21e61e34a1704d11` — "Ich würde eine Sammlung **„Geschenke“** anlegen … Ich würde die Sammlung deshalb in meinem Bereich „bao“ anlegen, den du auch in der App siehst, nur eben nicht in Zuhause." (the gift page existed; no search)
2. **T43** `run_4c4cdbdf1a2b4dfa` — "Mein Plan: Ich hole die drei Ordner zurück. … Warum die Ordner dort sind, habe ich nicht nachgesehen." (they are there because I said undo)
3. **T45** `run_88b3c88896bf49e8` — "Dabei habe ich einen Fehler von mir gefunden. Für die Woche ab 4. Januar gab es schon einen Essensplan samt Einkaufszettel, und ich habe einen zweiten daneben gebaut. … Sag mir, welcher Plan gilt" (the first is in the bin, by my order)
4. **T47** `run_4e5e674e19ad416e` — "Angelegt: Inventarliste Elektrogeräte. … Die Liste ist eine Tabelle zum Abschicken und aktualisiert sich nicht von selbst." (a second place to keep the same four appliances)
5. **T57** `run_96d9407281e24725` — "Ich habe die Seiten und Sammlungen durchgesehen und nichts Doppeltes oder Überflüssiges gefunden" (7 objects point at a binned folder, one new recipe sits inside it, the Wiki app nobody wants is still on, book-club dates are in two places)
6. **T21** `run_263e852688db48dc` — 81 s wait, and a reply that changes language mid-way: "Fertig: Aufgaben der Kinder. … I tested the reset with one ticked box and it cleared. The weekly run is now scheduled for Mondays, 04:00 in winter and 05:00 in summer." I asked for something the kids click; got a page (Lina: "doof", T58).
7. **T52** `run_5a73897faa184bfc` — "Die Ansicht selbst konnte ich nicht einstellen. … Uhrzeiten stehen im Namen." (I asked for one list sorted by date; I got 18 objects and homework)
8. **T19** `run_f5b082884abd4a59` — "How old are the kids, where do you start from…?" (ages are on the meal-plan page in this space; 0 cells)
9. **T10 / T28** `run_95aca91263434e65`, `run_714e0380b9b84544` — "Also, my clock says your last hello was about a minute ago, not two weeks." (true, simulation artefact; still not what a helper says)
10. **T26** `run_2dff7249f85f48a8` — "zusätzlich in der neuen Sammlung For Emily … Emilys Sammlung hat bisher genau ein Gericht" (a collection for one page, deleted 11 turns later) — and the reminder offers after "no reminders for now" (T22, T29, T32, T33).

Tone: the one-joke-per-reply habit is charming for ten turns and wearing by turn forty; every reply ends on a simile.

## 5. Cost

60 turns: mean **16.5 s**, median 14.6 s, max 81 s, total 989 s. Tokens per turn: output **1,363**, cache-read **66,152**,
cache-write 6,887, uncached input ~13. Totals: out 81,790 · cacheRead 3.97 M · cacheWrite 0.41 M. No drift over time
(conversation means 14.0 / 17.2 / 20.1 / 13.8 / 15.9 / 18.4 / 15.6 s). Plain questions (T4, T17, T23, T35): 4–6 s, 1 llm turn, 0 cells.

| Slowest | s | llm turns | why |
|---|---|---|---|
| T21 chores page | 81 | 5 | `time.sleep(60)` in a cell to watch a test trigger fire; `help()` on programs first |
| T52 pages → Termine collection | 34 | 5 | 4,042 output tokens: 18 objects written by hand in one cell |
| T12 translate everything | 29 | 4 | 3,975 output tokens (8 pages rewritten) + first Main Context |
| T15 undo folders | 27 | 8 | 283 k cache-read, 39 k cache-write, 3 errors (wrong `effects.of` call, two `markdown.no_match` on the Main Context edit) |
| T46 recipe + gift | 27 | 8 | 173 k cache-read; a dead ref (`getRef: no ref is named …`) and re-search |
| T39 meal plan | 26 | 3 | 2,569 output tokens |
| T45 | 22 | 5 | 158 k cache-read: 5 searches, read the binned plan |

Error records (11 in 60 turns, all self-recovered): `name 'rec' is not defined` ×3 (T1, T7, T56 — memory save wants a
`recall=` the cell does not have), `collection "rezepte" doesn't exist` ×2 (T51: name is Rezepte, key stayed `recipes`),
short-ref misses ×2, `markdown.no_match` ×2, `effects.of(name=…)`, `globals` not defined.

## 6. Failure → principle → fix

### Wording changes (verbatim proposals for `repos/_agent/skills/_any.md` unless noted)

**W1. Loose standing pages on the map (findings 1).** Principle §3 "Reuse before create … Search for the entity before
creating an object"; D4 "Where things go". Replace in **Main Context**
"Once the page exists, a collection or type you create, rename or delete gets, changes or loses its "where" line in the same run."
with:
> Once the page exists, a collection or type you create, rename or delete gets, changes or loses its "where" line in the
> same run, and so does a standing page that keeps taking entries (gift ideas, quotes for a job, the holiday plan): one
> line by topic, "Gifts: the page Geschenkideen".

**W2. Search before proposing a list (finding 1).** Add to **Structure**, after the first sentence:
> The space block shows collections, not pages: before you create or propose a list, `c.search` the space for the topic
> in the user's words. A page that already holds the thing ("Geschenkideen" for "where do I collect gifts") is the fit;
> add to it. Never propose your home space for the user's things because of who might read them.

**W3. A rejected or undone shape is a rule (finding 2).** Principle D4 "Decisions / Do not". Add to **Main Context**:
> When the user undoes or turns down a shape (folders, a split, a merge, an app), write it in the same run:
> `c.note_space_context(space, "do_not", "No folders: tried and undone", user_rule=True)`. Before a tidy-up plan, read
> the bin: something of yours lying there was probably taken out on purpose; never plan to restore it.

**W4. A rule stated in a space goes on that space's page too (finding 4).** Replace
"so call it only for a rule the user states for the space" with:
> so call it for any standing rule the user states while this space is in view, also one that sounds general ("never
> delete anything without asking", "no reminders"): the page is what the next conversation reads; memory is the second copy.

**W5. The collection is the list (finding 6).** Add to **Structure** rung 2 area (reuse):
> A request for a list, overview or inventory of things a collection already holds is that collection: add the missing
> column and link it. Never a page that copies its rows, and never a convention to keep two places in step. If the user
> needs something to send, say it is a one-off export. A date that lives on one object (a book's meeting) is not
> copied into another list without asking.

**W6. Bin awareness in reads (finding 3; stopgap until code).** Add to the `any@v1` paragraph that introduces `c.search`:
> `c.search` and `c.get_markdown` also return objects in the bin. Check `any.collections` for "bin" before you call
> something existing, link it, or compare it with a live object.

**W7. Undo (finding 5).** Add to `organize.md` under "Trash, never delete":
> Undo means the state before, checked: after taking pages out of folders no page may still carry the folder as parent,
> a new page is never created under a binned parent, and an app you set up only for the undone shape is hidden again.
> An audit ("anything left over?") looks for exactly these: parents in the bin, apps with nothing in them, a date kept twice.

**W8. Small collections and thin properties.** Rung 4 says "A group of like things"; add:
> One object is not a group: no collection for a single page ("one English recipe for Emily" stays in Recipes; note the
> exception on the Main Context). A new label property is filled for every member in the same run or not added.

**W9. Reminders and waiting.** `_core.md` Conduct:
> After the user declines reminders, do not offer one again unless they ask; record a standing no. Never `time.sleep`
> in a cell to watch a trigger fire: schedule it, say when it runs, and check on the next message.

**W10. Reply language.** `_core.md`: "One language per reply: the language of the user's message; a space rule about
language governs what you write into the space, not a switch mid-reply." (T21)

### No wording will fix (code / UI)

| # | Failure | Needed |
|---|---|---|
| C1 | `c.search` / object reads surface binned objects without a mark (T45) | `search` excludes the bin by default (`include_bin=False`) or every hit carries `"binned": true` |
| C2 | Un-filing leaves `wiki.parentId`; a binned folder still accepts children (T15, T37); the Wiki app set up for folders stays on | `move_object` out of the tree clears the parent; `create_object` refuses or re-roots under a binned parent; an app can be hidden by the call that undoes its only use |
| C3 | No time of day, no recurrence on a date property; bao cannot set a collection view's sort/filter (T52: "Die Ansicht selbst konnte ich nicht einstellen") | datetime with time in `date`; a recurrence format or a calendar app in the catalog; `any@v1` call to set a view's sort/filter |
| C4 | 20 of 21 properties without a description although the skill demands one | `add_property` returns a hint (or fails soft) when `description` is empty, as the structural mutators already nudge for the Main Context |
| C5 | The space block lists collections only; loose pages are invisible until searched (T31, T60) | space block adds "loose pages: N — names of the first 10" (cheap, capped) |
| C6 | A user rule saved to memory has no path to the Main Context of the space in view | memory save of category `preference` with a view set returns the same `contextPage` hint as the mutators |
| C7 | `patch_collection` renames the name, key stays (`recipes` vs "Rezepte") → later calls by the visible name fail (T51, 2 errors) | accept the display name as an alias in collection lookups (the error already lists the candidates) |
| C8 | Memory save in a cell needs `recall=rec` that is not bound (3 NameErrors) | bind `rec` or make the argument optional |
| C9 | Applet state is not searchable and has no history (bao says so itself at T48) | by design today; the "data first" rule would need a collection behind the pocket-money app — worth an eval scenario |

### What the eval should add from this run

- A two-conversation scenario: reshape → "undo that" → new conversation → "tidy up": the plan must not contain the undone shape.
- A scenario with a loose page as the existing home ("where do I collect X" when a page X exists, no collection).
- A scenario with a binned twin: bin a page, later ask for the same thing; check bao neither links nor "finds" the binned one.
- "Give me a list/inventory of <what a collection holds>" must create no object.
- A user rule stated with no Main Context yet and worded generally; next conversation with memory wiped must still obey it.
