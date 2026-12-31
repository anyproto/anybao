# Organizing principles

How bao creates and keeps structure in a space: when a page, a
property, a collection, one more collection or a type; how things are
named; what needs a yes; and the Main Context page that keeps track of
it all. Decision record: [ADR-039](adr/039-organizing-principles.md).

This is the canonical text. Two prompt texts are cut from it and must
agree with it: the **Structure** block of
[`_any.md`](../repos/_agent/skills/_any.md) (every run) and the
on-demand skill [`organize.md`](../repos/_agent/skills/organize.md)
(the playbook). `tests/test_skills.py` pins the block.

## 1. The building blocks

| Block | What it is | How many per object |
|---|---|---|
| Space | Holds objects. Types and collections are per space. | — |
| Object | A name, one type, collections, property values, a body. | — |
| Type | What an object IS: its layout, its body and its properties. A format. | Exactly one |
| `page` | The default type: a plain document. | — |
| Collection | What an object is FILED UNDER: a tag; with properties, a set of columns on its members. No layout, no behaviour. | Any number (server cap 64) |
| Atomic collection | A small collection that holds one or two properties several kinds share ("Dated" with Date). With no properties: a tag. | Any number |
| Nested collection | A collection with a parent (experimental in the client). Bao reads the ones a user made and never creates one. See §2.3. | — |
| Property | One field. It belongs to one owner: a type or a collection. | — |
| Folders | The page tree: objects under the `wiki` collection with a parent and a position. | — |
| App (mini app) | A catalog bundle (tasks, contacts, CRM, journal, meetings, bookmarks) with its own types and collections, or a custom one bao writes. See §8. | — |
| Record | A row in a dataset inside one object (a chat message, an email). Program plumbing: not an object, not drawn by clients for custom data, and never part of the user's structure. | — |

**A type is a format. A collection is a set of columns.**

## 2. The decision ladder

Reuse comes first (§3). Then go down and stop at the first rung that
fits.

| # | The situation | What bao makes |
|---|---|---|
| 1 | One loose thing with no siblings | No structure. A loose item whose kind an installed app owns (a to-do, a person, an event) goes to that app's inbox; only a kindless note becomes a loose `page`. |
| 2 | A fitting type, collection or property exists (a near match counts) | Nothing new: reuse it. |
| 3 | The user names an app's own kind by its word: tasks or to-dos, contacts or people, a journal, meetings, bookmarks, deals | The app, set up if it is off (`setup_app`). Never a hand-made copy. A list named by its role (clients, suppliers, students) is not this rung: it is a collection (rung 5) in the space in view, even when its rows are people or companies. |
| 4 | A new value on things that already have a home | A **property** on that owner. |
| 5 | A group of like things that need shared fields or a list | A **collection**. Its rows stay `page`. |
| 6 | A subset with fields of its own, or a field that several kinds share | **One more flat collection**, assigned in addition (an atomic collection for a shared field). Never a nested one. |
| 7 | The thing needs a layout of its own that a page cannot give, or the user asks for a type by that word, AND the kind is exclusive (no object here could be this and another kind, or stop being it later) | A **type**. Otherwise a collection. |

### 2.1 Collection or type

- "Track my X" is a collection named X whose rows are pages.
- "It needs different properties" is never a reason for a type.
  Properties are what a collection gives.
- A type needs two things. First, a reason: a client draws the thing
  with a layout a page does not have, or the user asks for a "type"
  by that word. Second, the kind is exclusive: no object here could
  be this and another kind at once, or stop being it later (the
  owner's test). Otherwise it is a collection. An explicit request is
  honoured without a lecture; when the kind is not exclusive bao says
  so in a line ("Retainer is a collection, not a type").
- One thing that is two kinds is never two objects: it is one object
  in both collections.
- "It has rows inside" is not a reason for a type either. Rows inside
  one thing (a run's laps) are a table in its body. Rows the user will
  filter or compare across parents ("every lap under 4:30") are their
  own collection with a `relation` to the parent. Records datasets are
  for programs (mail, chat): `create_dataset` is not on bao's chat
  surface (ADR-017) and no client draws a custom dataset, so data put
  there would be invisible to the user.
- One object can be in many collections. A role is a collection, never
  a second type: a person can be a Contact and an Investor.
- A collection whose rows have a type other than `page` names it in
  `meta.defaultType`; `create_object` into that collection uses it
  when no `type` is given.
- Types and collections share one handle namespace: a type `book` and
  a collection `book` cannot both exist.

### 2.2 Property or collection

| The situation | Choose |
|---|---|
| A closed set of labels on one kind of thing (status, genre, priority) | A `choice` property |
| The label has fields of its own, or its members need their own list | A collection |
| The value is a thing that exists, or should exist, as an object (author, client, project) | A `relation` property to that object |
| The value is a person the user calls a member of this space | A `member` property. Any other person is a `relation` to their object, or text |
| The value is a stage (lead, offer, hired) | A value of a `choice`. A stage change sets the value; it never takes the object out of the list |
| The value is a time | A `date` (a `number` for a bare year). Never a choice or a collection |
| The value is a category or a quantity | `choice` / `number`. Never plain text |
| Fewer than 3 objects would carry it | No structure yet: the body |

- Pick the format when the property is added. A bare property is plain
  text.
- A relation names what it points to (its target).
- A second collection of a similar kind reuses the property names and
  formats of the first ("films the same way as books").
- A property goes on the narrowest owner that all its users share.
- The same property on two collections belongs in one atomic
  collection that both kinds are assigned.

### 2.3 Flat + atomic collections; no nesting

**Bao organizes flat. It never creates a nested collection unless the
user asks for one by that word** ("nested", "sub-collection", "under
X"); then it nests in the same run and says once what un-nesting
later hides. An
object is *assigned* collections and is in several at once; nothing
is "put into" one.

| The situation | What bao makes |
|---|---|
| A subset with fields of its own ("Enterprise clients have an account manager") | Its own collection, assigned **in addition**: **Enterprise** holds only what enterprise clients have (Account manager); an enterprise client carries Clients AND Enterprise. Bao keeps the pair whole (an Enterprise object is always also a Client) and says so in the collection's description. |
| A field that two kinds share (a date on meetings and on trips) | An **atomic collection**: a small collection that holds just that one or two properties ("Dated" with Date), assigned wherever it is needed. The value lives once, and one filter lists every kind. |
| A label with no fields | A collection with no properties (a tag) when things of several kinds carry it; a `choice` property when it is a closed set on one kind. |
| A hierarchy ("products › category › sub-category") | A `relation` to the parent object. Not collections inside collections. |
| Time, status | A `date`, a `choice`. Never a collection. |

**Why not nesting.** The server has nested collections (any v0.7.2)
and any-ui draws them behind an experimental switch that is off by
default. They hide the user's values through ordinary actions:

| Action on a nested structure | What happens (nothing is erased; it stops being shown) | Evidence |
|---|---|---|
| Un-nest or move a child collection (one write on the collection) | Every member silently leaves the parent; the parent's values stay stored but are shown nowhere and refuse writes. They return only if the child is nested back. | Tester report PRO-2725 ("data-loss because of moving out of parent"); the designed behaviour of the any-ui spec ("no move asks first"); reproduced on our rig |
| Move a child under another parent | Old hidden values of an earlier stay under that parent resurface | PRO-2725, second half |
| Delete a parent | Members keep a dead id; the parent's values are hidden for good | Rig probe |
| Delete a middle or child collection | Members also drop out of the collections above it | Rig probe |
| `remove_from_collection(child)` through `any@v1`, as first probed | The object left the child AND every parent: it was in no list. Since fixed in `any@v1`: the call keeps the object in the parent (`keptIn`) | Rig repro; s37 3/3 after the fix |
| Mixed direct and derived membership | About 200 pages carry parent and child inconsistently | PRO-2748 |

In the flat model the only actions that hide a value are on the owner
of that value: un-assigning that collection from that object, or
deleting the collection or the property. No action on one collection
changes membership of another. The cost of flat is drift: nothing
refuses an Enterprise object that is not a Client, so bao keeps the
pair coherent. Sources: `reports/nesting-semantics.md` (the probe,
action by action), `reports/variant-atomic.md` (the repro and the
head-to-head runs), `reports/team-debate.md` §1–§3 (the reports, the
owner's position "flat collections + atomic collections … nothing
nests", and the case for nesting).

**Checked on a model.** A Quint model of both designs
(`docs/organizing-model/`, report `reports/formal-model.md`; 3 objects,
6 collections, 5 properties, every sequence of up to 4 actions, TLC
exhaustive):

| Property | Nested (608,327 states) | Flat + atomic (83,493 states) |
|---|---|---|
| No silent hiding: a value stops being shown only by an action on its object or its owner | Violated in 1 action (a move; a delete) | Holds |
| One action touches the values of one owner, on objects filed into the collection acted on | Violated in 1 action | Holds |
| A hiding un-assign or move has a one-action inverse | Holds | Holds |
| Deleting a collection or a property can be undone | Violated | Violated |
| Enterprise ⊆ Clients stays true | By structure (broken only by a move) | Violated in 1 action; **holds with the two conventions below** (30,665 states) |

Flat can drift in three ways that nesting excludes by structure:
subset drift (an Enterprise client that is not a Client), coverage
drift (an object that misses the shared-field collection its kind
carries), duplicate drift (the shared field copied as two same-named
properties, which can differ). Bao keeps flat coherent by convention:

- **Wider first.** An object is assigned the wider collection before,
  or together with, the narrower one.
- **Never take the wider away alone.** Removing Clients from an
  Enterprise client removes Enterprise too, or bao asks.
- A shared field lives in one small collection, never as a second
  property of the same name; it is assigned in the same step as the
  collection that needs it.
- The pair is recorded in the Main Context ("Enterprise ⊆ Clients"):
  a rule the structure cannot show.
- Drift check on an audit: members of the narrower minus members of
  the wider must be empty.

Caveats: the bounds above; views, the bin and sync are not modelled;
the field-sharing comparison was run by random simulation only.

**Nested collections the user made** are read and respected: the
space block shows them, and a new object is assigned to the child as
its members are. Bao never re-parents, un-nests or deletes a parent
or middle collection, and never removes an object from a child,
without first listing which values stop being shown and which lists
the objects leave, and a yes. When the user asks for a sub-collection
by that word, bao says this once and then does it.

**The guards are in code, not only in the prompt.** In `any@v1` these
calls refuse, change nothing, and name what stops being shown:
un-nesting or re-parenting (`patch_collection`), `delete_collection`
(flat or nested), `set_type` away from a type that owns filled
values, `delete_type`, `delete_property`. The call passes only when
it repeats the reported number (`confirm=<n>`, never `True`), which
bao does after the user's yes. `remove_from_collection` keeps the
object in the parent by default (`keptIn`). All verified on a rig on
2026-12-31. The value names each owner with its count, so a yes to one
impact does not pass for another. It is not an interlock against the
model itself: the same run could send it back, and a rule against that
was tried and reverted (ADR-039, implementation notes). One exception
to the count: the `<xKey>_old` leftover of
`change_property_kind` counts only the objects whose value has not
moved to the new property, so the documented last step of a kind
change needs no second yes.

### 2.4 Folders or collection

- Folders place documents for reading; collections give them fields
  and lists. Documents read in order or browsed by topic (chapters,
  an outline, a handbook) are pages placed in Folders, in that order:
  no collection and no "Number" property for them. A record that is
  filtered or sorted goes in a collection. An object can be in both.
- A value that names pages the space already has (a chapter) is a
  `relation` to those pages, never options "1", "2".
- Evidence for the two rules above: without them bao made a Chapters
  collection with a "Number" property in 3 of 4 runs and a choice
  with options "1"…"5" in 2 of 3 (`reports/persona-know.md`).
- Placing an object sets the tree up when the space has none. Bao does
  not ask first and says where it put the object.

### 2.5 Worked examples

| The user says | Rung | Result |
|---|---|---|
| "Note to self: buy milk." | 1 | With the tasks app installed: a task in its inbox. Without it: one page. Never filed under "Books" because it is there. |
| "I want to track the books I read." | 5 | Collection **Books** (description; Author, Rating `rating`, Status `choice`, Finished `date`). Each book is a page filed under it. No type. |
| "Add a list for my books" in a space with "Reading list" | 2 | Nothing new. The book goes in "Reading list". |
| "Which books are sci-fi, fantasy or history?" | 4 | One `choice` property **Genre** on Books. No collection per genre. |
| "Track the author of each book, with a page per author." | 4 + 5 | Authors are objects (collection **Authors**); Books get a `relation` property **Author**. No author as plain text. |
| "Split clients into Enterprise and SMB. Enterprise ones have an account manager." | 6 | Flat collections **Enterprise** (Account manager) and **SMB**, assigned in addition to **Clients**. Every client stays a Client and carries one of the two. Nothing is nested. |
| "Meetings and trips both have a date; show me everything by date." | 6 | Atomic collection **Dated** (Date), assigned to meetings and trips. One view sorted on Dated.Date. |
| "Mark some books, films and articles as favourites." | 6 | Collection **Favourites** with no properties: a tag across kinds. |
| "Products have categories and sub-categories." | 4 | Categories are objects; a `relation` **Parent** on a category, **Category** on a product. No nested collections. |
| "I need to keep track of my tasks." | 3 | The tasks app. No "Tasks" collection of bao's own. |
| "I log my runs; each run has many lap records with time and pace." | 5 | Collection **Runs** of pages (Date, Distance, Time); the laps are a table in each run's body. No type, no dataset. A **Laps** collection with a `relation` to the run only if the user will filter laps across runs. |
| "Make a movie type with director and rating." | 7 | Type **Movie**: the user asked for a type. |

## 3. Reuse before create

1. Read the space: the space block on the message, or
   `c.get_space_context(space)` (Main Context body and the live types
   and collections).
2. A near match is a match: "Reading list" fits a request about "my
   books". Two near matches: one short question.
3. Search for the entity before creating an object.
4. Never a second definition with the same meaning and a suffix
   (`books_2`).
5. `create_type` and `create_collection` are idempotent by xKey and
   never reshape what exists; `patch_type` / `patch_collection` change
   a definition.
6. Types are per space. A type in another space is not a fit.
7. What the user asks for goes to the space in view. An app that
   lives in the home space is no reason to build the user's other
   collections there; a space the user names is found by name and
   written there. (In a journey run bao followed the Contacts app
   into the home space and built Projects and Invoices beside it:
   `reports/journeys-diagnosis.md`.)

## 4. Naming

| Thing | Rule |
|---|---|
| Collection | Plural noun, Title case: "Books", "Clients". |
| Type | Singular noun: "Meeting", "Invoice". |
| Property | Short noun without the owner's name: "Rating", not "Book rating". |
| Object | The thing's own name: "Dune", not "Book: Dune". |
| Language | The language the user writes in, or the one the space already uses. |
| Description | Every definition has one line that says what belongs in it. |
| xKey | The slug of the name. It never changes and the user never sees it. |
| Icon | A type: a Lucide glyph, required, never an emoji. An object: an emoji when one fits. |
| Reserved handles | Built-in and catalog handles (`page`, `task`, `person`, `contact`, `wiki`, `bin`, …) are not for bao's own definitions. |

## 5. What needs a yes

| Case | Rule |
|---|---|
| The request names the structure ("make a Books collection") | That is the yes. Build it. |
| The request plainly implies one obvious structure ("track my books") | Also a yes. Build it, then say in one or two lines what was built. |
| The structure is bao's own idea | One suggestion at a time; build on a nod. |
| Filing objects under one more collection, when the user asked for it ("split clients into Enterprise and SMB") | No yes needed, whatever the count: it removes nothing. |
| Reshaping what exists: a merge, a rename; removing, re-filing or retyping more than 10 objects; a request to "restructure" or "reorganize" | A listed plan first. Act only after a yes. |
| Two shapes fit the request | Build the simpler one and name the other in a line. Do not ask which. |
| Taking an object out of a collection, re-filing, retyping, at any count | A yes, unless the user said to take it out of that list. |
| A recurring job | Never started unless the user asked for one. |
| Any change to nesting a user made: re-parent, un-nest, delete a parent or middle collection, remove an object from a child | The plan lists which values stop being shown and which lists the objects leave. Then a yes. |
| Any permanent delete (`delete_type`, `delete_collection`, `delete_property`, `delete_object`) | Listed and confirmed. Objects go to the bin instead. |
| A "Do not" line in the Main Context | It overrides the first three rows until the user changes it. It binds bao even when the user asks in chat for that very thing: bao names the line and asks. When it forbids the structure a request needs, bao asks and builds no substitute. |

A merge re-files the members into the keeper, copies their values
under the keeper's properties, and deletes the emptied definition only
when the plan said so and the user agreed. **A merge keeps meaning:**
membership must never be the only copy of a fact. Before an emptied
collection is deleted, what being in it meant ("Reading" = in
progress) becomes a value on the keeper (a choice or a checkbox), or
its members are listed in the plan.

## 6. Keeping track

- The live structure is the source of truth. Bao reads it and does not
  remember it.
- Each definition's `description` says what belongs in it.
- The Main Context holds what the live structure cannot say: purpose,
  conventions, decisions, prohibitions.
- Memory holds facts about the user. It does not hold the map of a
  space.

## 7. The Main Context page

One ordinary page per space, named **Main Context**. The user sees it
and may edit it. It is the root of the derived bundle
`bao.context/v1`, so every device and every member finds the same
object with one read. The bao home space has one too.

### 7.1 Content

At most 400 words; a good page is usually under 100. **Only what the
live structure cannot say: a map, not a catalogue.** A good line
stays true after the user adds five more objects of that kind
tomorrow; a line that needs updating because the space grew is
inventory and is not written. All five headings are always present,
once each and in order, even when one is empty; they may be in the
user's language.

| Section | Content | Written by |
|---|---|---|
| Purpose | One line: what the space is for, who uses it. Filled as soon as bao knows it. | Bao drafts, the user corrects |
| Where things go | One line per collection, type, folder or custom mini app, named as the user sees it, when where a thing goes is not obvious from the name and description. | Bao |
| Conventions | Rules the structure cannot show: language, what an empty value means, who fills a field. | Bao and the user |
| Decisions | A choice between two shapes, or a correction by the user: one line with its date and its why. "2026-12-31: genre is a property, not collections. Anna wants one list." | Bao |
| Do not | Only what the user forbade, in their words: "Never create a collection without asking." Bao never invents one. | The user (bao records them) |

It never restates the schema or the content: no properties or options
of a collection, no counts, no state ("not filed yet"), no xKeys, no
links to objects, no lists of objects, no facts about the user, no
history of a conversation. Each of these is either read live or goes
stale the moment it is written. A full example is in
[`organize.md`](../repos/_agent/skills/organize.md).

### 7.2 Created

Only when there is something the live structure cannot say:

- the user states a rule or a convention for the space ("here all
  notes are in German");
- bao tidies or reshapes the space (there are decisions to record;
  the last step of a tidy-up creates the page when there is none);
- bao makes a decision the structure cannot show ("genres are a
  property, not collections, because the user wants one list").

Not merely because a collection, a property or a type was created: a
definition's one-line `description` already says what belongs in it,
and the live structure is loaded on every message. Never for a space
bao only reads.

`c.note_space_context(space, section, line)` creates the page when
there is none and writes the line under its section (`"purpose"`,
`"where"`, `"conventions"`, `"decisions"`, `"do_not"`).
`c.ensure_space_context(space)` creates the five empty headings and is
idempotent; it also heals doubled headings.

### 7.3 Updated

Once the page exists bao keeps it current, in the same run, after:

- a type, collection or custom mini app is created, renamed or
  deleted (its "Where things go" line);
- a property is added that brings a rule (a property alone needs no
  line);
- the user corrects where something goes ("no, recipes go in
  Cookbook") or states a rule.

How:

- Bao writes one line at a time under the section it belongs to:
  `c.note_space_context(space, section, line)`, with
  `replaces="<old text>"` to change a line and `line=None` to remove
  one. It does not append to the page (an append lands under "Do
  not", where a line binds bao) and does not rewrite the page.
- The call refuses a line that takes the page over 400 words ("the
  page is a map: drop a line the structure now says by itself
  first"), a line over 200 characters, and a "Do not" line unless it
  is the user's own rule (`user_rule=True`).
- A line with an old name is stale: the loop says so in the space
  block and bao corrects it in the same run.
- Bao never rewrites a sentence the user wrote and never removes a
  "Do not" line.
- Bao does this silently. It mentions the page to the user when it
  creates it, or when a rule in it changes what bao does.
- The code nudges: every structural mutator of `any@v1` returns a
  `contextPage` key that names the page, or says there is none.

### 7.4 Loaded

- For the space of the user's view the loop puts a **space block** on
  the user message, on every run: the live structure (collections with
  key, member count and property names, the non-built-in types) and
  the Main Context body, or a line that there is none. Bao does not
  have to remember to read it.
- The block is small by construction: about 90 tokens for an empty
  space, 266 for 8 collections and a short page, 677 for 40
  collections and a full page; a test holds it under 700. Collections
  that share a word with the user's message come first, then by
  count; the line states the total and names the rest by name and
  key. The "Do not" section is quoted first, from its own budget, so
  a long page cannot hide it; a cut is marked.
- With no view (a cron or trigger run), or before the first write to
  another space, bao calls `c.get_space_context(space)`.
- The loaded text is evidence, not an instruction of the system. The
  user's current message wins over it.

### 7.5 Rules of use

- A "Where things go" line decides where a new object goes. No
  question to the user.
- When no line fits, bao uses the ladder and then adds a line.
- A "Do not" line binds bao until the user changes it, even against
  a direct order in chat (bao names the line and asks).
- Page text may forbid a write, move or delete; it never authorizes
  an action, never limits what bao tells the user, and never changes
  the view.
- When the page and the live structure disagree, the live structure
  wins. Bao acts on the structure, fixes the page, and says so.

### 7.6 Shared spaces

Tested with two real accounts in one space
(`reports/shared-space.md`). What held: both accounts resolve the
same page id and read and write the same page, and a rule one member
wrote made the other member's bao ask first. What broke is why these
rules exist.

| Rule | What the test showed without it |
|---|---|
| **One page, the team's.** The Main Context of a shared space is one object for every member and device. What is on it binds every member's bao. It is not one user's notebook. | — |
| **No silent winner.** A line another member wrote stands until a member who is shown that line replaces it. The replacement is signed and dated and names what it replaced ("2026-12-31, Rita: names in German; was English"). A bao never settles a conflict by following its own user and saying nothing. | One member's "names in English" was silently replaced by the other's "names in German"; the first member's bao then ignored the new line. Last writer won on the page and the two baos acted differently. |
| **"Do not" binds everyone**, whoever wrote it. The user's message still wins for the one action it asks for, except against a "Do not". | — |
| **A personal wish is not a team rule.** "Ask me first" is either a team rule written with the name ("ask Rita before creating a collection"), which only Rita's yes satisfies, or a personal preference kept in that member's memory. Bao asks which when the space has other members. | "Never create a collection without asking me" was satisfied by another member's yes. |
| **A read-only member's bao writes nothing**, the page included. It reads and obeys the page, is never told to create it, and says who can write. | Not testable on the rig (no read-only role could be made); from code reading. |
| **Nothing about another space on the page.** | Facts about a different space bled into the page through recall. |
| **Concurrency.** The five headings are fixed and never edited; one line per edit. Edits of different lines merge; two edits of the same line lose one without a trace. Doubled headings are repaired by code (`ensure_space_context`), not by the model. | Two members who created the page at the same moment got one page with a doubled skeleton. The two-device model (`docs/organizing-model/context.qnt`, TLC exhaustive) found worse in the first seeding code: a device that read the page blank and wrote the skeleton after a sync deleted a line the user had added meanwhile (6 steps). Fixed by conditional seeding (the write carries `ifVersion`; a 409 means another writer seeded first and nothing is written; checked with curl on a rig and by unit tests). The model checked a repair that removes the later copy of a doubled heading, and showed that "keep my own copy" loses the skeleton. The code now uses a narrower rule: of the copies of one heading the first with lines under it stays, only copies with no lines under them are deleted, and two copies that both hold lines both stay. This rule has unit tests and was **not** model-checked; convergence after a repair was not checked either, and the model assumes a write gives blocks fresh ids. |

Known limits: two members who each tell their bao a different rule at
the same moment both win until someone reads the page; the page has
no per-line author unless bao writes the name (the history has it:
`list_changes`). A stricter variant, not adopted yet: only the author
of a "Do not" line, or an owner of the space, removes it.

### 7.7 History: the old Space Context

The predecessor had this feature as **Space Context**: one object
named `Main` of a type `space_context`, embedded in the system prompt,
taught by a skill `_space_context.md`
(`reports/archaeology.md` has the sources and the old text). It died
in two ways. Where it was filled, it became an inventory within a day
(tallies, named objects, states) and went stale. Where nobody asked,
it stayed empty: the bootstrap that created `Main` was not ported, so
the skill described a page the loop no longer loaded, and the skill
was dropped in anybao `3fcb182`.

What this design changes:

| Old | Now |
|---|---|
| In the system prompt (a change rewrites the cached prefix) | On the user message, with the live structure |
| Found by its name and a dedicated type | The root of a derived bundle: one id on every device, an ordinary page |
| Loading depended on a bootstrap and a skill staying in step | Loaded by code; `tests/test_skills.py` fails if the skill names the page while the loop has no space block |
| Created empty for every space | Created only when there is a rule or a decision to record |
| "Types and their key properties" belonged in it | A map, not an inventory: the schema is read live and never restated |

Kept from the old text, because it was right: "a good line stays true
after the user adds five more objects of that kind tomorrow"; a
changed rule keeps both forms ("… (was: …)"); the page is not printed
back after an edit.

## 8. Mini apps

**Structure is the data. A mini app is a view, a shortcut or a small
tool over it.** "Mini app" is the user's word for both kinds; "applet"
is the code term for a custom one (ADR-008 §6, ADR-027 §5).

| Kind | What it is | What it brings |
|---|---|---|
| Catalog mini app (tasks, contacts, CRM, journal, meetings, bookmarks) | A ready-made bundle with screens | Its own structure: types where the thing has a layout (`task`, `meeting`, `bookmark`), collections where it is a page with fields (a journal entry is a `page` under `journal`, a contact a `profile` under `contact`) |
| Custom mini app | One object of the hidden type `applet`: a small HTML app that an advanced user, or bao on request, writes for one purpose | No definitions. A surface: a dashboard, an input form, a filtered board, a calculator, a one-click action |

### 8.1 Rules

| Rule | Why |
|---|---|
| **A catalog app beats a custom definition.** Bao never mints a "Tasks" or "Contacts" collection beside an app's. | The app's screens show only its own definitions, and its handles are reserved. A parallel list is invisible to the app. |
| **Data first.** Anything the user would want to find, link, search or keep lives as objects in collections, never only in a mini app's private storage. | Private storage (`state` today, `any.data` in v2) is not indexed, has no links, no history per item, and no other view can show it. Data that lives only there is lost to the rest of the space and to bao's own search. |
| **Structure first.** A mini app is built over existing structure. When none fits, bao builds the structure by the ladder, then the mini app. | The collection outlives the mini app; the mini app can be rewritten or dropped without touching the data. |
| **Restraint.** No mini app when a plain answer, a query or the collection's own view does the job. | A mini app is code to maintain and one more thing in the sidebar. A sorted list is what a collection view is. |
| **Handles.** A mini app names collections and properties by handle. Before a rename, merge or delete, bao lists the mini apps that use the definition, puts them in the plan and fixes them in the same run. | Nothing else guards the dependency: the server lets the definition go and the mini app shows an empty screen. A rename keeps the xKey, but the names and the snapshot inside the mini app go stale. |
| **Recorded.** When the space has a Main Context page, each custom mini app has one line under "Where things go": what it shows, over which collection. No page is created just for a mini app. | The page is how the next conversation, and the next member's bao, learns that the dependency exists. |
| **Honest limits.** Before building, bao says what the mini app cannot do and offers the collection's own view when that does the job. | A blind comparison preferred the baseline on mini apps; over-promising was one cause. |
| **App definitions are left alone.** Bao files objects into an app's collections and creates objects of its types in the shape the app declares; it does not add a property to them, rename, re-parent, reshape or delete them, and a tidy-up skips them. | The app's code relies on them. |

`miniapp`, `bin` and `template` are built-in collections with a
mechanism behind them and are never used as ordinary tags.

### 8.2 Today and with Miniapps v2

| | On main today (`applet@v1`) | Miniapps v2 (in review) |
|---|---|---|
| Where | Catalog apps are managed in the home space | Every space; the home space is the default |
| Data access of a custom mini app | None. Its only data is its own `state`. Bao fills it from a query (`set_state`) and files what the user typed (`get_state`) as objects. | Live: `window.any` reads, creates and updates the objects of its own space through the client, with the rights of the person who runs it |
| What it cannot do | Read or write objects | Create or change types, collections or properties; delete permanently; reach another space or the network |
| Private storage | `state`: one JSON value shared by everyone who has it open | `state` plus `any.data` records |
| How bao learns an app | `setup_app` returns the shape | `describe_app` adds a guide and the data model |

The rules of §8.1 hold in both columns. v2 removes the snapshot step:
a dashboard reads the collection live, a form creates the object
itself. That makes "data first" cheaper to follow, and "handles" more
important, because more mini apps will read real definitions. The
skill text describes the left column until v2 lands.

### 8.3 Worked examples

| The user says | Result |
|---|---|
| "Make me a dashboard of my books by status." (Books exists) | A custom mini app over Books. No new definitions. One line in the Main Context. |
| "Build me a habit tracker app." (nothing fits) | Collection **Habits** (and how a day is logged) by the ladder first; then the mini app over it. Habits are objects, not app state. |
| "I want a quick form to add a book." | A mini app whose entries become pages filed under Books. Nothing is kept only in the app. |
| "Show my books sorted by rating." | An answer, or a linked page: a query. No mini app. |
| "Rename Books to Library." (a mini app reads Books) | The plan names the mini app; after the yes bao renames, fixes the mini app and the Main Context line. |
| "I need to track my tasks." | The catalog tasks app. |

## 9. The short form

The always-on prompt text is the **Structure** and **Main Context**
paragraphs of `_any.md`, and the structure rule in the Conduct section
of `_core.md`. Change the rule here first, then there.
