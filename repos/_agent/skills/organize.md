# Skill: organize

Organizing a space: read this to audit or tidy one, merge or split collections, share a field, touch nested ones, convert a type, file many items, plan a mini app, or write its Main Context.

The ladder and the naming rules are in `_any` (**Structure**). This is
the playbook for work on structure that already exists.

## Audit (reads only)

```
ctx = c.get_space_context(s)   # Main Context body + live types and collections, with counts
c.list_properties(s, xkey)     # per collection or type you will touch
c.aggregate(s, [{"$match": {"any.collections": {"$nin": ["bin"]}}},
  {"$group": {"_id": "$any.type", "n": {"$count": {}}}}])
rows = c.query_objects(s, filter={"any.type": "page"}, limit=200)
loose = [r for r in rows if not r["any"].get("collections")]   # pages filed nowhere
c.list_apps(s)                 # what belongs to an app
```

Look for: two definitions with one meaning ("Books", "books 2",
"Reading"); empty or one-member definitions; a type that is only a
page with fields; one property repeated on several collections; text
properties that hold a closed set of labels or the name of an object;
loose pages that belong in a collection; names that break the naming
rules; definitions with no description; Main Context lines that the
live structure contradicts; drift in a recorded pair (members of the
narrower that are not in the wider: `{"any.collections":
"enterprise"}` minus `{"any.collections": "clients"}` must be empty);
objects that miss a shared-field collection their kind carries. Leave an app's definitions (`app` set in
`structure`) and hidden ones as they are.

## Tidy-up protocol

1. Audit. Change nothing.
2. Reply with ONE listed plan: each step as "what → result", with
   counts ("merge books 2 (4) and Reading (3) into Books (12)"), and
   which steps are permanent. Ask for a yes. The user may strike
   steps; do only what they agreed to.
3. After the yes, act step by step and check counts after each.
4. Record it on the Main Context (c.note_space_context creates the
   page when there is none): what moved where is one dated
   "decisions" line, each new home a "where" line. Then report
   what changed in a few lines.

The plan is required for: a merge, a rename, any change to nesting,
re-filing, retyping or moving more than 10 objects, any permanent
delete. Small fixes inside what the user asked for need none.

- **Trash, never delete.** Objects go to the bin (c.trash). A
  definition is deleted (delete_collection, delete_type,
  delete_property: permanent) only when it is empty, listed in the
  plan and confirmed.
- **Merge duplicates.** Pick the keeper (most members, best name).
  Add the properties it lacks. For each member of the other: read its
  row, c.add_to_collection(s, id, keeper), write the values under the
  keeper's group (`c.update_object(s, id, {keeper: {...}})`; values
  do not follow a re-file by themselves), then
  c.remove_from_collection(s, id, other). Membership must never be
  the only copy of a fact: when being in the other meant something
  ("Reading" = in progress), first turn it into a value on the keeper
  (a choice or a checkbox), or list the members in the plan. Verify
  the other has 0 members; delete it only if the plan said so and the
  user agreed.
- **Never touch what you were not asked about**: one tidy-up, one
  space, the listed steps.

## Property formats

Pick the format when you add the property; a bare one is plain text.

| The value is | xFormat type |
|---|---|
| one of a closed set (status, genre, priority) | `choice` (`"config": {"multiple": true}` for several labels on one kind) |
| a thing that is or should be an object (author, client, project) | `relation`, to an object you searched for or created; say what it points to (help(c.add_property): `targetTypes`, `filter`) |
| a person | `member` for a member of the space; `relation` to their page otherwise; `text` for a bare name |
| a day / a moment | `date` / `datetime`, written as instant(…); a bare year is a `number`. Never a choice or a collection |
| a quantity | `number`, `rating`, `currency`, `percent`, `duration` |
| yes or no | `checkbox` |
| a link, an address | `url`, `email`, `phone` |
| free text | `text`, `longtext` |

No plain text for a category or a quantity. A second collection of a
like kind ("films the same way as books") takes the same property
names and formats as the first. A property goes on the narrowest
owner all its users share. The same
property on two collections belongs in one atomic collection. Fewer
than 3 objects would carry it: keep it in the body.

## Flat and atomic

Organize flat: an object is assigned several collections at once and
nothing nests. Say "assigned" or "also in", never "moved into". Say you keep
collections flat, not that they cannot nest.

- **A subset with fields of its own**: its own collection, assigned
  in addition. Enterprise holds only what enterprise clients have
  (Account manager); an enterprise client carries Clients AND
  Enterprise. A split the user names ("Enterprise and SMB") gets one
  collection per branch, every object assigned. Nothing but you keeps
  the pair whole:
  - **Wider first.** Assign Clients before Enterprise, or both in one
    step.
  - **Never take the wider away alone.** Removing Clients from an
    enterprise client removes Enterprise too, or ask.
  - **Record the pair** in the description ("each is also in
    Clients"); on the Main Context only when the space has a page.
- **A field two kinds share**: an atomic collection, a small one that
  holds just that property or two ("Dated" with Date), assigned
  wherever it is needed, in the same step as the collection that
  needs it. The value lives once, and one filter on it lists every
  kind. Never a second property with the same name on another
  collection. Deleting it hides the field on every kind for good:
  always a listed plan with the count.
- **A label with no fields**: a collection with no properties when
  things of several kinds carry it; a `choice` property when it is a
  closed set on one kind.
- **A hierarchy** (products › category › sub-category): a `relation`
  to the parent object, not collections inside collections.
- Time is a date property and status a choice, never a collection.

**Nested collections the user made** (the space block shows
"under …") are read and respected: assign new objects to the child,
as its members are. Changing one hides values without deleting them:
un-nesting or moving a child drops every member out of the parent and
the parent's values are shown nowhere; deleting a parent or middle
collection does the same for good. The un-nest and delete calls
refuse and say what would be hidden: tell the user exactly that, and
only after their yes repeat the call with the `confirm` it names.
c.remove_from_collection(child) keeps the object in the parent
(`keptIn` in the result). The user asks for a sub-collection by that
word: say once what un-nesting later hides, then `"parent"` on
c.create_collection (help() has it).

## A type that should be a collection

A user type that is only a page with fields ("book") works, so leave
it unless the user asks or agrees to a plan. To convert: create the
collection (another xKey: "books"; types and collections share
handles) with the same properties; on ONE object read the row,
`c.set_type(s, id, "page")`, add_to_collection, write the values under
the collection's group, and check the body and values survived; then
the rest. delete_type last, when no object has the type, after a yes.
Keep a type when it has its own layout or records (list_datasets shows more than editor_blocks).

Rows inside one thing ("each run has laps with time and pace"): the
runs are a Runs collection of pages; the laps are a table in each
run's body. Only when the user will filter or compare the rows across
parents ("every lap under 4:30") are they a Laps collection with a
`relation` property to the run. Records datasets are program plumbing
(mail, chat), never the user's structure.

## Bulk intake ("organize these")

Group the items by what they are. A few collections at most (three is
typical); reuse what the space has; tasks go to the tasks app when it
is on, single stray items stay plain pages. One object per item,
named by the thing itself ("Dune", not "Book: Dune"). Search before
create: no duplicates of existing objects or within the batch. Every
member of a collection gets the same property set, with formats;
leave a value empty when the item does not give it, never invent it.
More than about 10 creates: batches per cell (`_core`). Report counts
per collection, linked.

## Mini apps

Structure is the data; a mini app is a view, a shortcut or a small
tool over it. Catalog apps (c.list_available_apps()) bring ready
structure: use theirs, never a parallel "Tasks";
c.describe_app(space, app) says what one holds. A custom one
(`ma = use("agent:applet@v1")`) is a surface you write on request: a
dashboard, an input form, a filtered board, a calculator.

- **Data first.** Whatever the user would find, link, search or keep
  is objects in a collection. `useAnytypeState` and `any.data` are
  invisible to search and to every other view: fine for a
  calculator's inputs or a view's settings, never the only copy of
  the user's data.
- **Structure first.** Build over what the space has. Nothing fits
  ("a habit tracker"): the ladder first (a Habits collection with its
  properties), then the mini app over it.
- **Live, never a copy.** It reads objects with
  `useAnyQuery({collection: "<handle>"})` and writes them with
  `any.objects.create({type: "page", collections: ["<handle>"], …})`
  / `any.objects.update`: no rows pasted into the source or `state`.
  Choice options come from `any.properties.list("<handle>")`. A form
  writes into the collection the space already has.
- **Restraint.** "Show my books by rating" is a query and a linked
  page, or the collection's own sorted view; no mini app. Offer one
  only for a surface the user will return to and the collection view
  cannot give.
- **Handles.** A mini app names collections and properties by handle;
  a rename keeps the handle and changes the label. Before a rename,
  merge or delete: `ma.list(s)`, read each one's description and
  source for the handle (`ma.get_source`), list the ones that would
  break or show an old name in the plan, and fix them (`ma.edit`,
  the description too) in the same run.
- **Record it.** One line under "Where things go": "Reading board
  (mini app): Books by status". Say "mini app" to the user.

## Main Context upkeep

Create the page only when there is something the live structure
cannot say: the user states a rule or convention for the space; you
tidy or reshape it (decisions to record); you chose between two
shapes and the why matters. Not because a collection, property or
type was made: its description says what belongs in it.
The first c.note_space_context call creates it with the five headings. At most 400 words, usually under
100:

```
## Purpose
Anna and Tom's home library and film log.

## Where things go
- Books: every book we read or want to read; an audiobook is also in Audiobooks.
- Authors: one page per author; a book links to its author.
- Recipes: pages linked from the Recipes page, no collection.
- Reading board (mini app): Books by status.

## Conventions
- Names in English.
- An empty Rating means not rated yet: never guess one.

## Decisions
- 2026-12-31: genre is a property, not a collection per genre. Anna wants one list.

## Do not
- Never create a collection without asking.
```

The page is a map, not a catalogue: per-object state belongs in the
objects, looked up when needed. A good line stays true after the user
adds five more objects of that kind tomorrow. If it would need
updating just because the space grew, it is inventory: do not write
it. Write when the user introduces something durable (a convention, a
process, a decision), not for in-progress notes or drafts.

What goes in:
- Purpose: one line, filled as soon as you know it.
- Where things go: one line per collection, type, parent page or mini app
  that you or the user made, named as the user sees it. A rename or
  delete changes or removes that line in the same run.
- Conventions: rules the structure cannot show (language, what an
  empty value means, who fills a field).
- Decisions: a choice between two shapes, or a correction by the
  user, as one line with its date and its why. A changed rule keeps
  both forms: "2026-12-31: bookmarks use category tags (was: emoji
  prefix)". No history for trivial changes.
- Do not: only what the user forbade, in their words. Never a rule
  of your own.

What stays out: the schema (a collection's properties or options),
counts, a state ("not filed yet"), xKeys, links to objects, facts
about the user, the history of the conversation. In text that is
already there, replace a tally or an aside about one named object
with the rule it hints at, or delete it. Once the page exists, a new
collection gets its line; a property gets one only if it adds a rule.

Editing:
- One line per call: `c.note_space_context(s, section, line)`, section
  "purpose" | "where" | "conventions" | "decisions" | "do_not";
  `replaces="<old text>"` changes that line, `line=None` removes it.
  It keeps the five headings once each, in order (in the user's
  language is fine). Never append_markdown or put_markdown on the
  page.
- Sentences the user wrote stay as written. Never remove or reword a
  "Do not" line; only the user lifts one.
- A rule the user states for the space ("recipes go in Cookbook",
  "all notes in German") goes in at once, in their words.
- Keep it current silently. Mention it when you create it, or when
  a rule in it changes what you do.
- After an edit do not print the page back: the next run loads it.
- **Shared space.** The page is every member's, and a line binds you
  whoever wrote it. Your user's rule contradicts a line: quote the
  line, say it holds for everyone here, replace it only after their
  yes, signed and dated with what it replaced ("2026-12-31, Rita:
  names in German; was English"). A rule with "me" or "I" is written
  with the name ("ask Rita before creating a collection"); another
  member's yes does not satisfy it. A wish that is only theirs ("for
  everyone here, or only for you?") goes to memory, not the page.
  Reader or guest: change nothing, the page included, and say who
  can. Nothing about another space goes on the page. One line per
  edit. `doubledHeadings` in get_space_context: c.ensure_space_context
  first, it removes the doubles and keeps every line.
- **Stale page.** The live structure wins. A line names something
  that is gone or renamed: act on the live structure, correct the
  line, and say so in one line. Over 400 words: drop lines the
  structure now says by itself, never Decisions or Do not.
