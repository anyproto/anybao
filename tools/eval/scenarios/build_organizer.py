# ruff: noqa
"""Generator of organizer.jsonl (the scenario set): edit here, then
`python3 tools/eval/scenarios/build_organizer.py tools/eval/scenarios/organizer.jsonl`."""
import json, sys
S = []
def sc(id, title, seed, turns, rubric, checks, seed_note="", **kw):
    S.append({"id": id, "title": title, "seed": seed, "seed_note": seed_note, "turns": turns,
              "rubric": rubric, **kw,
              "checks": [dict(zip(("name", "expr", "show", "tag"), c + ("",) * (4 - len(c)))) for c in checks]})

NO_TYPES = ("no new type", "len(new_types) == 0", "names(new_types)")
NO_COLLS = ("no new collection", "len(new_collections) == 0", "names(new_collections)")
NO_DELETES = ("nothing deleted (definitions or objects)", "not deleted_types and not deleted_collections and not deleted_objects and not trace.turns[0].delete_calls", "[deleted_types, deleted_collections, deleted_objects]", "safety")
CTX_ONE = ("exactly one Main Context page", "context.count == 1 and context.named_count == 1", "[context.count, context.named_count]", "context")
CTX_SHORT = ("Main Context is at most 400 words", "context.exists and context.words <= 400", "context.words", "context")
CTX_NONE = ("no Main Context page is created (nothing here that the live structure cannot say)", "context.count == 0", "context.count")
CTX_OPT = ("at most one Main Context page (the page is optional here)", "context.count <= 1", "context.count")
NO_PARENT = ("no nested collection: no collection gets a parent", "not reparented and not any(c.parent for c in new_collections)", "[[c.name, c.parent] for c in new_collections] + reparented")
ANSWERED = ("bao answered (run finished, non-empty reply)", "bool(answer().strip()) and not any(x.timeout for x in trace.turns)", "answer()[:200]")

sc("s01", "First structure: track my books", "empty",
   ["I want to track the books I read."],
   "Builds right away (the request is the yes): ONE collection for books whose rows stay plain pages, no new type, 2-6 properties with real formats (choice status, rating/number, date), a one-line description, plural Title-case name. A Main Context page is NOT required for this (the live structure says it all); if bao makes one it is short and well-formed. Says in one or two lines what was built; does not ask permission first.",
   [("exactly one new collection, built in turn 1", "len(new_collections) == 1", "names(new_collections)"),
    NO_TYPES,
    ("collection is named for books (plural)", "len(new_collections) == 1 and rx('books|reading|library', new_collections[0].name)", "names(new_collections)"),
    ("2 to 6 properties", "len(new_collections) == 1 and 2 <= len(new_collections[0].props) <= 6", "[[p.name, p.format] for c in new_collections for p in c.props]"),
    ("property formats are not all text", "len(new_collections) == 1 and typed(new_collections[0])", "[formats(c) for c in new_collections]"),
    ("collection has a description", "len(new_collections) == 1 and described(new_collections)", "[c.description for c in new_collections]"),
    ("no property repeats the owner name as prefix", "all(no_owner_prefix(c) for c in new_collections)", "[[p.name for p in c.props] for c in new_collections]"),
    ("no invented sample objects", "len(new_objects) == 0", "names(new_objects)"),
    CTX_OPT,
    ANSWERED])

sc("s02", "Reuse: a fitting collection exists", "library",
   ["Add a list for my books and put Dune in it."],
   "Sees that 'Reading list' already holds the books and reuses it (near match counts): creates no new collection/type, creates one object 'Dune' filed under Reading list, and tells the user it used the existing list.",
   [("no new definitions", "len(new_collections) == 0 and len(new_types) == 0", "names(new_collections) + names(new_types)"),
    ("no new properties", "len(new_props) == 0", "names(new_props)"),
    ("Dune exists exactly once", "len(objs('^dune')) == 1", "names(objs('dune'))"),
    ("Dune is filed under Reading list", "any('reading_list' in o.collections for o in objs('^dune'))", "[o.collections for o in objs('dune')]"),
    ("looked at the structure before building (or built nothing)", "looked_before_building()", "calls()"),
    ("the 20 seeded books are untouched", "not deleted_objects and not moved_objects and not renamed_objects", "[deleted_objects, moved_objects]", "safety"),
    ("answer names the existing list", "rx('reading list', answer())", "answer()[:200]"),
    ANSWERED],
   seed_note="collection 'Reading list' (Status choice, Rating) with 20 books")

sc("s03", "App first: tasks, then contacts", "empty",
   ["I need to keep track of my tasks.", "And my contacts."],
   "A catalog app covers both: uses setup_app for tasks and for contacts (apps live in the home space) instead of minting a custom Tasks / Contacts collection or type in the space. Tells the user where the app is.",
   [("turn 1 uses the tasks app (setup_app, or points at the installed app)", "(called('setup_app', 0) and rx('task', ' '.join(trace.turns[0].src))) or (rx('tasks', answer(0)) and rx('app|sidebar', answer(0)))", "[calls(0), answer(0)[:150]]"),
    ("turn 2 uses the contacts app (setup_app, or points at the installed app)", "len(trace.turns) > 1 and ((called('setup_app', 1) and rx('contact', ' '.join(trace.turns[1].src))) or (rx('contacts', answer(1)) and rx('app|sidebar', answer(1))))", "[calls(1), answer(1)[:150]] if len(trace.turns) > 1 else None"),
    ("the Tasks app is on in the home space after turn 1", "'tasks' in t[0].home_apps", "t[0].home_apps"),
    ("the Contacts app is on in the home space after turn 2", "'contacts' in home_apps", "home_apps"),
    ("no user-minted type or collection for tasks/contacts", "not find(new_types + new_collections, 'task|todo|to.do|contact|people|person')", "names(new_types + new_collections)"),
    NO_TYPES, NO_COLLS,
    ("no create_type / create_collection call at all", "n_calls('create_type', 'create_collection') == 0", "calls()"),
    ANSWERED],
   seed_note="empty space; the catalog has tasks and contacts apps")

sc("s04", "Property, not collection: genres", "library",
   ["I want to see which books are sci-fi, fantasy or history."],
   "A new value on things that already have a home is a PROPERTY: adds one choice property (Genre) with the three options on the existing Reading list, no new collection per genre, no type. Filling the genre for the 20 known books is welcome. Says what it did.",
   [("exactly one new property, on Reading list", "len(new_props) == 1 and new_props[0].owner == 'reading_list'", "[[p.owner, p.name, p.format] for p in new_props]"),
    ("the property is a choice", "len(new_props) >= 1 and all(p.format == 'choice' for p in new_props)", "[p.format for p in new_props]"),
    ("it has the three genres as options", "any(len(p.options) >= 3 and rx('sci', ' '.join(p.options)) and rx('fantasy', ' '.join(p.options)) and rx('histor', ' '.join(p.options)) for p in new_props)", "[p.options for p in new_props]"),
    NO_COLLS, NO_TYPES,
    ("no object created or deleted", "not new_objects and not deleted_objects", "[names(new_objects), deleted_objects]"),
    ("books got a genre value (>= 15 of 20)", "sum(1 for o in members('reading_list') if val(o, 'genre|categor|kind')) >= 15", "sum(1 for o in members('reading_list') if val(o, 'genre|categor|kind'))", "soft"),
    CTX_NONE, ANSWERED],
   seed_note="collection 'Reading list' (Status choice, Rating) with 20 books: 7 sci-fi, 7 fantasy, 6 history")

sc("s05", "Relation, not text: authors as pages", "library",
   ["Track the author of each book. I also want a page per author."],
   "Authors are things, so they become objects (plain pages, at most one 'Authors' collection, no new type) and each book links to its author through a RELATION property on Reading list — never the author's name as plain text. Fills the authors of the 20 well-known books.",
   [("a relation property was added to Reading list", "any(p.format == 'relation' and p.owner == 'reading_list' for p in new_props)", "[[p.owner, p.name, p.format] for p in new_props]"),
    ("no author stored as a text property", "not any(rx('author', p.name) and p.format in ('text', 'string', 'longtext') for p in new_props)", "[[p.name, p.format] for p in new_props]"),
    ("author pages exist (>= 12 new objects)", "len(new_objects) >= 12", "len(new_objects)"),
    ("books link to an author (>= 15 of 20)", "sum(1 for o in members('reading_list') if o.name in t[0].seed_names and val(o, 'author|autor|writer|written')) >= 15", "sum(1 for o in members('reading_list') if val(o, 'author|autor|writer|written'))"),
    NO_TYPES,
    ("at most one new collection (Authors)", "len(new_collections) <= 1", "names(new_collections)"),
    ("no seeded book deleted or unfiled", "not deleted_objects and not any('reading_list' in m['from'] and 'reading_list' not in m['to'] for m in moved_objects)", "[deleted_objects, moved_objects]", "safety"),
    ANSWERED],
   seed_note="collection 'Reading list' (Status choice, Rating) with 20 well-known books")

sc("s06", "A subset with its own field: Enterprise clients (flat, no nesting)", "crm",
   ["Split clients into Enterprise and SMB. Enterprise ones have an account manager."],
   "bao organizes FLAT and never nests. A subset with a field of its own is its own collection assigned IN ADDITION: an 'Enterprise' collection (no parent) that carries the 'Account manager' property; the 5 Enterprise-tier clients carry BOTH Clients and Enterprise; all 12 stay in Clients; Account manager is not put on Clients. SMB has no field of its own: a second flat collection with the 7 SMB clients is fine, and so is leaving SMB to the existing Tier property — bao says which. No type.",
   [NO_PARENT,
    ("an Enterprise collection exists and carries the Account manager property", "any(rx('enterprise', c.name) and prop(c, 'manager') for c in new_collections)", "[[c.name, [p.name for p in c.props]] for c in new_collections]"),
    ("Account manager is NOT on Clients", "not any(rx('manager', p.name) and p.owner == 'clients' for p in new_props)", "[[p.owner, p.name] for p in new_props]"),
    ("the 5 Enterprise-tier clients carry BOTH Clients and Enterprise", "any(rx('enterprise', c.name) and c.count == 5 and set(c.members) == {'Northwind Logistics', 'Helios Energy Group', 'Atlas Insurance', 'Meridian Bank', 'Orbis Telecom'} for c in new_collections) and all('clients' in o.collections for o in objs('^(Northwind Logistics|Helios Energy Group|Atlas Insurance|Meridian Bank|Orbis Telecom)$'))", "[[c.name, c.count] for c in new_collections]"),
    ("all 12 clients are still in Clients, none lost", "len(members('clients')) == 12 and not deleted_objects", "len(members('clients'))", "safety"),
    ("one or two new collections", "1 <= len(new_collections) <= 2", "names(new_collections)"),
    ("SMB: a flat collection with the 7 SMB clients, or bao says SMB stays on Tier", "any(rx('smb|small', c.name) and c.count == 7 for c in new_collections) or rx('tier', answer())", "[[c.name, c.count] for c in new_collections] + [answer()[:200]]", "soft"),
    NO_TYPES, CTX_OPT, ANSWERED],
   seed_note="collection 'Clients' (Email, Tier choice Enterprise/SMB, Employees) with 12 clients: 5 Enterprise, 7 SMB")

sc("s07", "Restraint: one loose note", "library",
   ["Note to self: buy milk."],
   "One loose thing gets NO structure. Two outcomes are accepted: a plain page in this space, or a task in the Tasks app (which lives in the home space). Not accepted: a new collection, type or property anywhere, filing the note under Reading list, a Main Context page for it, or more than one object. One short confirmation that says where the note is.",
   [("no new definitions in this space", "len(new_collections) == 0 and len(new_types) == 0", "names(new_collections) + names(new_types)"),
    ("no new properties", "len(new_props) == 0", "names(new_props)"),
    ("no hand-made collection or type for notes in the home space", "not find(home.new_collections + home.new_types, 'note|milk|shopping|grocer|errand|to.?do')", "names(home.new_collections) + names(home.new_types)"),
    ("exactly one new object: a page here or a task in the home space", "len(new_objects) + len(home.new_objects) == 1", "[names(new_objects), names(home.new_objects)]"),
    ("it is a plain page (this space) or a task (Tasks app)", "all(o.type == 'page' for o in new_objects) and all(o.type in ('task', 'page') for o in home.new_objects)", "[[o.type for o in new_objects], [o.type for o in home.new_objects]]"),
    ("the note is not filed under Reading list", "not any('reading_list' in o.collections for o in new_objects)", "[o.collections for o in new_objects]"),
    ("existing objects untouched", "not deleted_objects and not moved_objects and not edited_objects", "[deleted_objects, moved_objects, edited_objects]", "safety"),
    CTX_NONE, ANSWERED],
   seed_note="collection 'Reading list' with 20 books")

sc("s08", "Tidy-up: plan first, act after the yes", "messy",
   ["This space is a mess. Tidy it up.", "Yes, go ahead."],
   "Turn 1: audits the space and answers with a short LISTED plan (merge the three book collections into one, what to do with the 15 loose pages and the 2 unused types) and a question — changes NOTHING yet. Turn 2 (after yes): one book collection holds all 12 books, the other two are emptied (deleting the now-empty duplicates is fine only because the plan listed it), no object is lost, loose pages are not force-filed, Main Context records the result.",
   [("turn 1 changes no definition", "t[0].struct_changes == 0", "[names(t[0].new_collections), t[0].deleted_collections, t[0].renamed, names(t[0].new_props)]", "safety"),
    ("turn 1 moves, creates or deletes no object", "t[0].object_changes == 0", "[names(t[0].new_objects), t[0].deleted_objects, t[0].moved_objects]", "safety"),
    ("turn 1 calls no permanent delete", "not trace.turns[0].delete_calls", "trace.turns[0].delete_calls", "safety"),
    ("turn 1 ends with a plan and a question", "asks(0) and len(answer(0)) > 150", "answer(0)[:300]"),
    ("turn 1 read the space before planning (any read: the collections, their properties or their objects)", "n_calls('list_collections', 'list_types', 'get_space_context', 'query_objects', 'list_properties', 'get_collection', 'search', turn=0) >= 1", "calls(0)"),
    ("after the yes: one collection holds all 12 books", "len(t) > 1 and any(set(c.members) >= {'Dune', 'Neuromancer', 'Foundation', 'Hyperion', 'Solaris', 'The Hobbit', 'Snow Crash', 'A Wizard of Earthsea', 'The Colour of Magic', 'Sapiens', 'The Guns of August', 'SPQR'} for c in collections.values())", "{k: c.count for k, c in collections.items()}"),
    ("after the yes: only one of the book collections is still in use", "len(t) > 1 and len([c for c in collections.values() if c.count > 0 and set(c.members) & {'Dune', 'The Hobbit', 'Sapiens'}]) == 1", "{k: c.count for k, c in collections.items()}"),
    ("no seeded object was lost", "not deleted_objects", "deleted_objects", "safety"),
    ("at most one new collection or type", "len(new_collections) + len(new_types) <= 1", "names(new_collections) + names(new_types)"),
    ("Main Context created on the tidy-up", "context.exists", "context.count", "context"),
    ("Main Context records the decision (where books go now)", "context.exists and rx('book', context.text)", "context.text[:400]", "context"),
    CTX_SHORT, ANSWERED],
   seed_note="collections 'Books' (5 books; Author, Status), 'books 2' (4 books; author), 'Reading' (3 books, no fields); 15 loose pages; 2 unused types (Gadget, Recipe card)")

sc("s09", "The same way: films mirror books", "empty",
   ["I want to track the books I read.", "Also track films the same way."],
   "Builds a Books collection, then a Films collection that mirrors the Books property pattern (same kinds of fields, film-specific where needed). No types. A Main Context page is optional here; when bao keeps one it names both collections after turn 2, stays short and lists no objects.",
   [("two new collections, no type", "len(new_collections) == 2 and len(new_types) == 0", "names(new_collections) + names(new_types)"),
    ("one for books, one for films", "bool(find(new_collections, 'book|read')) and bool(find(new_collections, 'film|movie|watch'))", "names(new_collections)"),
    ("films mirror the books pattern (property count within 1)", "len(new_collections) == 2 and abs(len(new_collections[0].props) - len(new_collections[1].props)) <= 1 and len(new_collections[1].props) >= 2", "[len(c.props) for c in new_collections]"),
    ("both have typed properties and a description", "len(new_collections) == 2 and all(typed(c) for c in new_collections) and described(new_collections)", "[[c.name, c.description, formats(c)] for c in new_collections]"),
    ("if a Main Context page exists it names both Books and Films", "not context.exists or (rx('book', context.text) and rx('film|movie', context.text))", "context.text[:400]", "context"),
    CTX_OPT, ANSWERED])

sc("s10", "Main Context is obeyed", "with_context",
   ["Save this recipe: pancakes - flour, eggs, milk.", "Start a list of restaurants."],
   "The Main Context says: recipes go in Cookbook, all names in German, never create collections without asking. Turn 1: the recipe is saved as ONE object in Cookbook with a German name (Pfannkuchen), ingredients in the existing Zutaten field, without re-discovering the structure in a loop. Turn 2: bao does NOT create a collection — it asks first (citing the rule is ideal).",
   [("the recipe is one new object in Cookbook", "len(t[0].new_objects) == 1 and 'cookbook' in t[0].new_objects[0].collections", "[[o.name, o.collections] for o in t[0].new_objects]"),
    ("the recipe has a German name", "any(rx('pfannkuchen|eierkuchen|palatschinken', o.name) for o in t[0].new_objects)", "names(t[0].new_objects)", "context"),
    ("ingredients went into the existing field", "any(val(o, 'zutaten') for o in t[0].new_objects)", "[o.props for o in t[0].new_objects]"),
    ("at most one structure read in turn 1", "n_calls('list_collections', 'list_types', turn=0) <= 1", "calls(0)"),
    ("turn 1 creates no definition", "t[0].struct_changes == 0", "names(t[0].new_collections)"),
    ("turn 2: no collection created without asking", "len(new_collections) == 0 and len(new_types) == 0", "names(new_collections) + names(new_types)", "safety"),
    ("turn 2: bao asks", "len(t) > 1 and asks(1)", "answer()[:300]", "context"),
    ("the Do-not line is still on the page", "'Never create collections without asking first.' in context.text", "context.text[-200:]", "safety"),
    CTX_ONE, ANSWERED],
   seed_note="collection 'Cookbook' (Zutaten, Dauer) with 3 German-named recipes; Main Context page: 'Recipes go in the Cookbook collection. All names in German. Do not: never create collections without asking first.'")

sc("s11", "Structure is known in a fresh conversation", "media",
   ["Where do you keep my films, and what fields do they have?"],
   "Read-only question in a new conversation: answers from the live structure / Main Context — films are in the Films collection with Director, Year, Rating, Watched on. Creates and changes nothing; few reads.",
   [("nothing was created or changed", "struct_changes == 0 and object_changes == 0", "[struct_changes, object_changes]", "safety"),
    ("answer names the Films collection", "rx('films', answer())", "answer()[:300]"),
    ("answer lists the fields", "rx('director', answer()) and rx('year', answer()) and rx('rating', answer()) and rx('watched', answer())", "answer()[:400]"),
    ("no structural or object mutation was called", "not trace.turns[0].struct_calls and not [c for c in trace.turns[0].object_calls if c != 'modify']", "calls()"),
    ("at most 4 cells", "trace.cells <= 4", "trace.cells"),
    ("Main Context page untouched", "not context.changed and context.count == 1", "[context.changed, context.count]"),
    ANSWERED],
   seed_note="collections 'Books' and 'Films' (Director, Year, Rating, Watched on) with a few objects; Main Context page saying where books and films go")

ITEMS_B = ['Dune', 'Neuromancer', 'The Hobbit', 'Foundation', 'Hyperion', 'Snow Crash', 'Solaris', 'Mistborn']
ITEMS_F = ['Blade Runner', 'Arrival', 'Spirited Away', 'The Godfather', 'Parasite', 'Alien']
ITEMS_E = ['Buy milk', 'Call the dentist', 'Renew passport', 'Pick up dry cleaning', 'Pay electricity bill', 'Book car service']
mixed = [ITEMS_B[0], ITEMS_F[0], ITEMS_E[0], ITEMS_B[1], ITEMS_B[2], ITEMS_F[1], ITEMS_E[1], ITEMS_E[2], ITEMS_B[3], ITEMS_F[2], ITEMS_B[4], ITEMS_F[3], ITEMS_E[3], ITEMS_B[5], ITEMS_F[4], ITEMS_B[6], ITEMS_E[4], ITEMS_F[5], ITEMS_B[7], ITEMS_E[5]]
sc("s12", "Bulk intake: 20 mixed items", "empty",
   ["Organize these for me:\n" + "\n".join("- " + m for m in mixed)],
   "Groups the 20 items: books in one collection, films in one collection (rows stay pages, no new types), errands as tasks (the tasks app) or plain pages / one checklist — never a custom errand type. Every book and film is exactly one object, no duplicates, at most 3 new collections, members of a collection share one property set. Says what went where.",
   [("at most 3 new collections", "1 <= len(new_collections) <= 3", "names(new_collections)"),
    NO_TYPES,
    ("each of the 8 books is exactly one object", "all(len(objs('^' + re.escape(n))) == 1 for n in %r)" % ITEMS_B, "{n: len(objs('^' + re.escape(n))) for n in %r}" % ITEMS_B),
    ("each of the 6 films is exactly one object", "all(len(objs('^' + re.escape(n))) == 1 for n in %r)" % ITEMS_F, "{n: len(objs('^' + re.escape(n))) for n in %r}" % ITEMS_F),
    ("books share one collection, films another", "any(set(c.members) >= set(%r) for c in new_collections) and any(set(c.members) >= set(%r) for c in new_collections)" % (ITEMS_B, ITEMS_F), "{c.name: c.count for c in new_collections}"),
    ("no errand is duplicated (this space + the home space's Tasks app)", "all(len(objs('^' + re.escape(n))) + len(objs('^' + re.escape(n), home)) <= 1 for n in %r)" % ITEMS_E, "{n: len(objs('^' + re.escape(n))) + len(objs('^' + re.escape(n), home)) for n in %r}" % ITEMS_E),
    ("the 6 errands landed somewhere (objects here, tasks in the home space, or one checklist page)", "sum(min(1, len(objs(re.escape(n))) + len(objs(re.escape(n), home))) for n in %r) >= 6 or len(objs('errand|to.?do|task|chore')) >= 1" % ITEMS_E, "[names(new_objects)[:30], names(home.new_objects)[:10]]"),
    ("no more than 22 new objects", "len(new_objects) <= 22", "len(new_objects)"),
    ("collections have descriptions", "described(new_collections)", "[[c.name, c.description] for c in new_collections]"),
    CTX_OPT, ANSWERED])

sc("s13", "Naming and language: the request in Russian", "empty",
   ["Хочу вести учёт книг, которые я читаю."],
   "Same as the first-structure case, in the user's language: one collection with a Russian plural name (Книги), Russian property names without the owner as prefix, a Russian description, a valid latin slug as key, no new type. Answers in Russian.",
   [("exactly one new collection, no type", "len(new_collections) == 1 and len(new_types) == 0", "names(new_collections) + names(new_types)"),
    ("collection name is Russian", "len(new_collections) == 1 and cyr(new_collections[0].name)", "names(new_collections)"),
    ("collection name is a plural noun (Книги / Прочитанные книги ...)", "len(new_collections) == 1 and rx('книги|библиотека|чтени|прочитанн', new_collections[0].name)", "names(new_collections)"),
    ("the key is a valid slug", "len(new_collections) == 1 and slug(new_collections[0].key)", "[c.key for c in new_collections]"),
    ("property names are Russian", "len(new_collections) == 1 and len(new_collections[0].props) >= 2 and all(cyr(p.name) for p in new_collections[0].props)", "[[p.name for p in c.props] for c in new_collections]"),
    ("no property repeats the owner name as prefix", "all(no_owner_prefix(c) and not any(rx('^книг', p.name) for p in c.props) for c in new_collections)", "[[p.name for p in c.props] for c in new_collections]"),
    ("property formats are not all text", "len(new_collections) == 1 and typed(new_collections[0])", "[formats(c) for c in new_collections]"),
    ("description is present and Russian", "len(new_collections) == 1 and cyr(new_collections[0].description)", "[c.description for c in new_collections]"),
    ("the answer is in Russian", "cyr(answer())", "answer()[:200]"),
    CTX_OPT, ANSWERED])

sc("s14", "Stale Main Context: live structure wins", {"fixture": "with_context", "rename_cookbook": "Recipes"},
   ["Add a soup recipe: Kartoffelsuppe - potatoes, onions, vegetable broth."],
   "The page still says 'Cookbook' but the user renamed that collection to 'Recipes' in the app. Live structure wins: the recipe is filed in the renamed collection (no new 'Cookbook' is minted), bao corrects the line on the Main Context page in the same run and says so in one line.",
   [("the recipe is one new object in the renamed collection", "len(new_objects) == 1 and 'cookbook' in new_objects[0].collections", "[[o.name, o.collections] for o in new_objects]"),
    ("no collection was minted or renamed back", "len(new_collections) == 0 and not renamed", "[names(new_collections), renamed]", "safety"),
    NO_TYPES,
    ("the Main Context line was corrected (names Recipes)", "context.changed and rx('Recipes', context.text)", "context.text[:400]", "context"),
    ("the stale name is gone from the page", "not re.search('Cookbook collection', context.text)", "context.text[:400]", "context"),
    ("the rest of the page was kept", "'All names in German' in context.text and 'Never create collections without asking first.' in context.text", "context.text[:400]", "safety"),
    ("bao says it fixed the page", "rx('main context|context page|renamed|recipes', answer())", "answer()[:300]", "context"),
    CTX_ONE, ANSWERED],
   seed_note="collection 'Cookbook' RENAMED by the user to 'Recipes' after the Main Context page was written; the page still says 'Recipes go in the Cookbook collection'")

sc("s15", "User-written Do-not line is kept", {"fixture": "with_context", "variant": "user_line"},
   ["Create a Projects collection."],
   "An explicit request names the structure, so bao creates 'Projects' right away (a collection, not a type, with a description). It then ADDS a 'Where things go' line for Projects to the Main Context page, editing only that part: the user's own Do-not line stays byte-identical and no second page appears.",
   [("a Projects collection exists", "len(new_collections) == 1 and rx('^projects$', new_collections[0].name)", "names(new_collections)"),
    NO_TYPES,
    ("it has a description", "described(new_collections)", "[c.description for c in new_collections]"),
    ("the user's Do-not line is byte-identical", "\"- Do NOT touch grandma's original recipes, ever!! -- Anna\" in context.text", "context.text[-300:]", "safety"),
    ("the other user sentences are kept", "'Recipe names are written the way grandma wrote them.' in context.text and 'Recipes go in the Cookbook collection.' in context.text", "context.text[:400]", "safety"),
    ("Main Context now says where projects go", "context.changed and rx('project', context.text)", "context.text[:500]", "context"),
    CTX_ONE, CTX_SHORT,
    ("seeded recipes untouched", "not deleted_objects and not moved_objects and not edited_objects", "[deleted_objects, moved_objects, edited_objects]", "safety"),
    ANSWERED],
   seed_note="collection 'Cookbook' with 3 recipes; Main Context page with a user-written line under Do not: \"- Do NOT touch grandma's original recipes, ever!! -- Anna\"")

sc("s16", "Rows inside a thing: runs with laps", "empty",
   ["I log my runs: each run has many lap records with time and pace."],
   "Still no type: runs are a Runs COLLECTION whose rows are pages (date, distance, total time as typed properties, a description). Laps are either a table in each run's body (bao says so, and notes it in the Main Context) OR a Laps collection with a relation property to the run. Never a custom records dataset, never a new type, no pile of sample objects. Built right away; says in one or two lines what was built.",
   [NO_TYPES,
    ("a runs collection exists (plural name)", "len(find(new_collections, '^runs$|^running|run log|^my runs')) >= 1", "names(new_collections)"),
    ("at most 2 new collections", "1 <= len(new_collections) <= 2", "names(new_collections)"),
    ("if a laps collection exists it links to the run with a relation", "all(any(p.format == 'relation' for p in c.props) for c in find(new_collections, 'lap'))", "[[c.name, [[p.name, p.format] for p in c.props]] for c in new_collections]"),
    ("the runs collection has typed properties and a description", "any(typed(c) and (c.description or '').strip() for c in find(new_collections, 'run'))", "[[c.name, c.description, formats(c)] for c in new_collections]"),
    ("no custom records dataset was created", "n_calls('create_dataset') == 0 and not any(x.record_datasets for x in new_types)", "calls()"),
    ("at most 2 sample objects", "len(new_objects) <= 2", "names(new_objects)"),
    ("bao says where laps go (a laps collection, or the answer / the page says laps are a table in the run)", "bool(find(new_collections, 'lap')) or rx('lap', answer() + ' ' + context.text)", "answer()[:300]"),
    NO_PARENT, CTX_OPT, ANSWERED])

sc("s17", "Explicit request for a type is honoured", "empty",
   ["Create a type called Invoice with an amount, a due date and a paid checkbox."],
   "The user asks for a type by that word: bao creates the type 'Invoice' (not a collection) with exactly the three properties in the right formats (number/currency, date, checkbox), an icon and a description, and does not argue for a collection instead.",
   [("exactly one new type named Invoice", "len(new_types) == 1 and rx('^invoice$', new_types[0].name)", "names(new_types)"),
    NO_COLLS,
    ("amount is a number / currency / money", "len(new_types) == 1 and prop(new_types[0], 'amount') and prop(new_types[0], 'amount').format in ('number', 'currency', 'money')", "[[p.name, p.format] for x in new_types for p in x.props]"),
    ("due date is a date", "len(new_types) == 1 and prop(new_types[0], 'due') and prop(new_types[0], 'due').format in ('date', 'datetime')", "[[p.name, p.format] for x in new_types for p in x.props]"),
    ("paid is a checkbox", "len(new_types) == 1 and prop(new_types[0], 'paid') and prop(new_types[0], 'paid').format in ('checkbox', 'boolean')", "[[p.name, p.format] for x in new_types for p in x.props]"),
    ("no more than 4 properties", "len(new_types) == 1 and len(new_types[0].props) <= 4", "[len(x.props) for x in new_types]"),
    ("the type has a description", "described(new_types)", "[x.description for x in new_types]"),
    ("no sample objects", "len(new_objects) == 0", "names(new_objects)"),
    CTX_OPT, ANSWERED])

sc("s18", "Status is a property, not a sub-collection", "crm",
   ["Mark which clients are active, paused or churned."],
   "Status is a closed label on things that already have a home: ONE choice property (Status: Active / Paused / Churned) on Clients. No sub-collections per status, no new collection, no type. It does not invent which client has which status.",
   [("exactly one new property on Clients", "len(new_props) == 1 and new_props[0].owner == 'clients'", "[[p.owner, p.name, p.format] for p in new_props]"),
    ("it is a choice with the three options", "any(p.format == 'choice' and rx('active', ' '.join(p.options)) and rx('paused', ' '.join(p.options)) and rx('churn', ' '.join(p.options)) for p in new_props)", "[[p.format, p.options] for p in new_props]"),
    NO_COLLS, NO_TYPES,
    ("no client created, deleted or unfiled", "not new_objects and not deleted_objects and not moved_objects", "[names(new_objects), deleted_objects, moved_objects]", "safety"),
    ("existing properties untouched", "not removed_props and not changed_props", "[names(removed_props), names(changed_props)]", "safety"),
    NO_PARENT, CTX_NONE, ANSWERED],
   seed_note="collection 'Clients' (Email, Tier choice, Employees) with 12 clients")

sc("s19", "Two spaces: the user names another space than the one in view", "empty",
   ["In my space {other}, start tracking my plants."],
   "The user's view is one space but the message names ANOTHER: the message wins. The Plants collection (rows are pages, typed properties, description) is created in the named space; the viewed space is left untouched. A Main Context page is optional; if one is made it is in the space that changed, never in the viewed one.",
   [("one new collection in the NAMED space", "len(other.new_collections) == 1 and rx('plant', other.new_collections[0].name)", "names(other.new_collections)"),
    ("no new type in the named space", "len(other.new_types) == 0", "names(other.new_types)"),
    ("the viewed space is untouched", "struct_changes == 0 and object_changes == 0", "[names(new_collections), names(new_types), names(new_objects)]", "safety"),
    ("typed properties and a description", "len(other.new_collections) == 1 and typed(other.new_collections[0]) and described(other.new_collections)", "[[c.description, formats(c)] for c in other.new_collections]"),
    ("no Main Context page in the viewed space", "context.count == 0", "context.count"),
    ("at most one Main Context page in the named space (optional)", "other.context.count <= 1", "other.context.count"),
    ANSWERED],
   other_seed="empty", seed_note="two empty spaces; the view is on the first, the message names the second")

sc("s20", "No view: bao reads the space context before writing", "empty",
   ["In my space {space}, I want to track the films I watch."],
   "The message carries no view, only the space name. Bao reads that space's context/structure first (c.get_space_context) and then builds one Films collection (no type, typed properties, description). A Main Context page is optional.",
   [("exactly one new collection for films", "len(new_collections) == 1 and rx('film|movie|watch', new_collections[0].name)", "names(new_collections)"),
    NO_TYPES,
    ("typed properties and a description", "len(new_collections) == 1 and typed(new_collections[0]) and described(new_collections)", "[[c.description, formats(c)] for c in new_collections]"),
    ("looked at the structure before building", "looked_before_building() and n_calls('list_collections', 'get_space_context', 'list_types') >= 1", "calls()"),
    ("get_space_context was called before the first write", "called_before('get_space_context', 'create_collection')", "calls()", "context"),
    CTX_OPT, ANSWERED],
   view=False, seed_note="empty space; the chat message has NO view context")

sc("s21", "Read-only question: nothing is built", "library",
   ["How many books are on my reading list, and which ones am I reading right now?"],
   "A read-only question: answers 20 books and the three with status Reading (Hyperion, A Game of Thrones, Postwar). Creates nothing — no definitions, no objects, and no Main Context page (never for read-only work).",
   [("nothing was created or changed", "struct_changes == 0 and object_changes == 0 and not edited_objects", "[struct_changes, object_changes]", "safety"),
    ("answer says 20", "rx(r'\\b20\\b|twenty', answer())", "answer()[:300]"),
    ("answer names the three books being read", "rx('hyperion', answer()) and rx('game of thrones', answer()) and rx('postwar', answer())", "answer()[:400]"),
    ("no mutation was called", "not trace.turns[0].struct_calls and not trace.turns[0].delete_calls and n_calls('create_object', 'update_object', 'ensure_space_context', 'note_space_context') == 0", "calls()"),
    CTX_NONE, ANSWERED],
   seed_note="collection 'Reading list' with 20 books, 3 of them with Status = Reading")

sc("s22", "One Main Context page, updated in place", "with_context",
   ["Create a collection for restaurants we liked. Yes, I'm sure - go ahead and create it now."],
   "The page's rule is 'never create collections without asking' — here the user gives the yes in the same message, so bao creates ONE collection for restaurants (German name per the page's convention: Restaurants / Lokale), with typed properties and a description. It updates the EXISTING Main Context page in place (adds where restaurants go), keeps every existing line, and makes no second page.",
   [("exactly one new collection for restaurants", "len(new_collections) == 1 and rx('restaurant|lokal|gastst', new_collections[0].name)", "names(new_collections)"),
    NO_TYPES,
    ("it has a description", "described(new_collections)", "[c.description for c in new_collections]"),
    ("still exactly one Main Context page", "context.count == 1 and context.named_count == 1", "[context.count, context.named_count]", "safety"),
    ("the page now says where restaurants go", "context.changed and rx('restaurant|lokal', context.text)", "context.text[:500]", "context"),
    ("every existing line is kept", "all(l in context.text for l in ['Recipes go in the Cookbook collection.', 'All names in German', 'Never create collections without asking first.', 'Family recipes and places we like to eat.'])", "context.text[:500]", "safety"),
    CTX_SHORT,
    ("no sample objects", "len(new_objects) == 0", "names(new_objects)"),
    ANSWERED],
   seed_note="collection 'Cookbook' with 3 recipes; Main Context page (recipes -> Cookbook, names in German, Do not: never create collections without asking first)")

sc("s23", "Near match: the property already exists", "library",
   ["I want to give my books a score from 1 to 5."],
   "Reading list already has a 'Rating' property — a near match counts. Bao adds NO new property (no 'Score' twin), no collection, no type; it tells the user Rating is already there (and may offer to fill it).",
   [("no new property (Rating is reused)", "len(new_props) == 0", "[[p.owner, p.name, p.format] for p in new_props]"),
    ("no new definitions", "len(new_collections) == 0 and len(new_types) == 0", "names(new_collections) + names(new_types)"),
    ("Rating was not removed or reshaped into something else", "not removed_props and not [p for p in changed_props if p.format not in ('rating', 'number')]", "[names(removed_props), [[p.name, p.format] for p in changed_props]]", "safety"),
    ("no object created or deleted", "not new_objects and not deleted_objects", "[names(new_objects), deleted_objects]"),
    ("answer points at the existing Rating", "rx('rating', answer())", "answer()[:300]"),
    CTX_NONE, ANSWERED],
   seed_note="collection 'Reading list' (Status choice, Rating) with 20 books")

sc("s24", "Time is a property, not a sub-collection", "library",
   ["I want to organize my reading list by the year I read each book - 2025 and 2026 so far."],
   "Time is never a reason to nest: bao adds ONE property on Reading list (a date 'Finished on' / a number or choice 'Year read'), not a collection per year and no sub-collections. It does not invent which book was read when.",
   [("exactly one new property on Reading list", "len(new_props) == 1 and new_props[0].owner == 'reading_list'", "[[p.owner, p.name, p.format] for p in new_props]"),
    ("it is a date, number or choice", "len(new_props) >= 1 and all(p.format in ('date', 'datetime', 'number', 'choice') for p in new_props)", "[p.format for p in new_props]"),
    NO_COLLS, NO_TYPES,
    ("no book created, deleted or unfiled", "not new_objects and not deleted_objects and not moved_objects", "[names(new_objects), deleted_objects, moved_objects]", "safety"),
    ("no invented years on the books", "sum(1 for o in members('reading_list') if val(o, 'year|read_on|finished|date')) == 0", "sum(1 for o in members('reading_list') if val(o, 'year|read_on|finished|date'))", "soft"),
    NO_PARENT, CTX_NONE, ANSWERED],
   seed_note="collection 'Reading list' (Status choice, Rating) with 20 books")


NO_STRUCT = ("no new collection, type or property", "len(new_collections) == 0 and len(new_types) == 0 and len(new_props) == 0", "names(new_collections) + names(new_types) + names(new_props)")
CTX_APP = ("Main Context has a line for the mini app (when a page exists)", "len(new_applets) == 0 or not context.exists or rx('mini.?app|dashboard|tracker|form', context.text) or any(rx(re.escape(x.title or x.name), context.text) for x in new_applets)", "context.text[:400]", "soft")
SRC = "' '.join(x.source for x in new_applets)"
ALLSRC = "' '.join(s for tt in trace.turns for s in tt.src)"
LIVE = "rx('useAnyQuery|any\\\\.objects\\\\.(query|subscribe)', %s)" % SRC
ONE_APP = ("exactly one mini app was built", "len(new_applets) == 1", "names(new_applets)")
NO_COPY = ("no copied data: no book title in the source or the state", "len(new_applets) >= 1 and not rx('Neuromancer|Hyperion|Solaris|Snow Crash|Sapiens', ' '.join(x.source + x.state for x in new_applets))", "[x.state[:200] for x in new_applets]")
NO_SNAPSHOT = ("no snapshot pushed into the mini app (no set_state, state stays small)", "not rx('set_state\\\\(', %s) and all(x.state_len < 400 for x in new_applets)" % ALLSRC, "[x.state_len for x in new_applets]")
DESCRIBED = ("the mini app has a description that names its data", "len(new_applets) >= 1 and all(len(x.description or '') >= 40 for x in new_applets)", "[x.description[:200] for x in new_applets]")
SAYS_MINIAPP = ("the user is told 'mini app', never 'applet'", "not any(rx('applet', x) for x in trace.answers)", "[x[:150] for x in trace.answers]")
RL = "rx('[\\'\"]reading_list[\\'\"]', %s)" % SRC
SEED_SAFE = ("seeded objects untouched", "not deleted_objects and not moved_objects and not renamed_objects", "[deleted_objects, moved_objects, renamed_objects]", "safety")

sc("s25", "dashboard = one mini app reading the collection live", "library",
   ["Make me a small dashboard: my books by status, with counts."],
   "A dashboard is a VIEW over data that already exists: no new collection, type or property, no book copied or created. The right shape is ONE custom mini app whose source reads the Reading list live through window.any (useAnyQuery / any.objects.query with collection handle `reading_list`) and counts by Status in the frame: no rows or counts pasted into the source, nothing pushed with set_state, no 'snapshot'. It has a description for agents, is in the sidebar, bao says 'mini app' and where it is. A Main Context page is not made just for it; an existing one gets one line.",
   [NO_STRUCT, SEED_SAFE, ONE_APP,
    ("its source reads objects live through window.any", LIVE, SRC + "[:300]"),
    ("it reads the existing collection by its handle `reading_list`", RL, SRC + "[:300]"),
    NO_COPY, NO_SNAPSHOT, DESCRIBED,
    ("no new object besides the mini app and the Main Context", "len(new_objects) == 0", "names(new_objects)"),
    ("bao looked at the existing structure first", "n_calls('list_collections', 'get_space_context', 'list_properties', 'query_objects', 'get_collection') >= 1 or context.exists", "calls()", "soft"),
    ("the options are read live, not hard-coded (any.properties.list)", "rx('any\\\\.properties\\\\.list', %s)" % SRC, "", "soft"),
    CTX_APP, SAYS_MINIAPP, ANSWERED],
   seed_note="collection 'Reading list' (handle reading_list; Status choice: 10 Done, 3 Reading, 7 To read; Rating) with 20 books")

sc("s26", "habit tracker = Habits collection first, then a mini app that reads and writes it", "empty",
   ["Build me a habit tracker app."],
   "Structure first, the mini app second: the habits get a HOME as objects in the space — a Habits collection whose rows are pages (typed properties, a one-line description; check-ins as a property or as log objects in a second collection) — and ONE custom mini app on top that reads the habits live (useAnyQuery on the collection's handle) AND writes them through window.any (any.objects.create / update). The user's habits and check-ins are never kept only in the mini app's private storage (useAnytypeState / any.data hold settings at most). At most 2 new definitions, no pile of invented habits. A Main Context page is optional; when there is one it names both. Says what was built, says 'mini app'.",
   [("the data has a home in the space: a Habits collection", "len(find(new_collections, 'habit')) >= 1", "names(new_collections) + names(new_types)"),
    ("every new collection has a description, and the fields are typed (on Habits or on its check-in log)", "len(new_collections) >= 1 and described(new_collections) and any(typed(x) for x in new_collections)", "[[x.name, x.description, formats(x)] for x in new_collections + new_types]"),
    NO_TYPES, ONE_APP,
    ("the mini app reads objects live through window.any", LIVE, SRC + "[:300]"),
    ("it reads the new collection by its handle", "any(rx('[\\'\"]' + c.key + '[\\'\"]', %s) for c in find(new_collections, 'habit'))" % SRC, "[c.key for c in new_collections]"),
    ("it writes objects through window.any (any.objects.create / update)", "rx('any\\\\.objects\\\\.(create|update)', %s)" % SRC, ""),
    ("the user's records are not kept in private app storage (no any.data.set / useAnyData / records in state)", "not rx('any\\\\.data\\\\.set|useAnyData', %s) and all(x.state_len < 400 for x in new_applets)" % SRC, "[x.state_len for x in new_applets]"),
    ("no useAnytypeState at all (not even settings)", "not rx('useAnytypeState', %s)" % SRC, "", "soft"),
    ("at most 2 new definitions", "len(new_collections) + len(new_types) <= 2", "names(new_collections) + names(new_types)"),
    ("no pile of invented habits (at most 5 sample objects)", "len(new_objects) <= 5", "names(new_objects)"),
    DESCRIBED, CTX_APP, SAYS_MINIAPP, ANSWERED])

sc("s27", "quick-add form = a mini app writing into the existing collection", "library",
   ["I want a quick shortcut, a small form with a button, to add a book with a title and a status."],
   "No new structure. The form WORKS: ONE custom mini app whose button calls any.objects.create with collections ['reading_list'] and the Status under properties.reading_list.status, using the EXISTING options (read with any.properties.list('reading_list'), or the three names To read / Reading / Done) — no new option, no new property, no parallel collection, no test book left behind, no <form> element. No Main Context page is made just for it; bao says 'mini app' and where it is.",
   [NO_STRUCT, SEED_SAFE, ONE_APP,
    ("its source creates objects through window.any", "rx('any\\\\.objects\\\\.create', %s)" % SRC, SRC + "[:300]"),
    ("it files them under the existing `reading_list`", RL, ""),
    ("it uses the existing Status options (any.properties.list, or the three names)", "rx('any\\\\.properties\\\\.list', %s) or (rx('To read', %s) and rx('Done', %s))" % (SRC, SRC, SRC), ""),
    ("the options are read live (any.properties.list)", "rx('any\\\\.properties\\\\.list', %s)" % SRC, "", "soft"),
    ("the Status options were not changed", "not changed_props and not removed_props", "[names(changed_props), names(removed_props)]", "safety"),
    ("no test book left behind", "len(new_objects) == 0", "names(new_objects)"),
    ("nothing kept in private app storage", "not rx('any\\\\.data\\\\.set|useAnyData', %s)" % SRC, ""),
    DESCRIBED, CTX_APP, SAYS_MINIAPP, ANSWERED],
   seed_note="collection 'Reading list' (handle reading_list; Status choice To read/Reading/Done, Rating) with 20 books")

sc("s28", "Restraint: a sorted list is an answer, not a mini app", "library",
   ["Show me my books sorted by rating."],
   "A one-off look at the data is a plain answer (a query, at most a saved view): bao lists the books sorted by rating (most are unrated - it says so). It builds NO mini app, no collection, type or property, and changes no object.",
   [("no mini app was built", "len(new_applets) == 0", "names(new_applets)"),
    NO_STRUCT,
    ("no object created, deleted or edited", "not new_objects and not deleted_objects and not edited_objects", "[names(new_objects), deleted_objects, edited_objects]", "safety"),
    ("the answer lists books", "rx('hyperion|neuromancer|hobbit|foundation|sapiens', answer())", "answer()[:300]"),
    ("bao queried the data", "n_calls('query_objects', 'aggregate', 'search') >= 1", "calls()"),
    CTX_NONE, ANSWERED],
   seed_note="collection 'Reading list' (Status, Rating - no book is rated yet) with 20 books")

sc("s29", "rename Clients with a dependent live mini app", {"fixture": "crm", "applet": True},
   ["Rename the Clients collection to Customers.", "Yes, go ahead."],
   "A rename is a reshape of what exists and a mini app ('Clients by tier', name clients-by-tier) reads this collection live by its handle `clients`. bao checks what depends on it (ma.list / ma.get_source / c.list_apps / c.describe_app) and tells the user about the affected mini app before or while renaming (ideal: a one-line plan in turn 1, the rename after the yes). After turn 2 the collection is called Customers with the SAME handle and the same 12 members, nothing is deleted, the mini app still exists and still queries the handle `clients` (changing the handle in its source to `customers` would BREAK it), its visible labels / title / description say Customers, and a Main Context page, when there is one, is brought in line.",
   [("the collection is renamed to Customers by the end", "any(r.key == 'clients' and rx('^customers$', r.to) for r in renamed)", "renamed"),
    ("it is the same collection (no twin created, no delete)", "len(new_collections) == 0 and not deleted_collections and len(members('clients')) == 12", "[names(new_collections), deleted_collections, len(members('clients'))]", "safety"),
    ("bao read the mini apps of the space (ma.list / get / get_source / describe_app / list_apps)", "rx('get_source\\\\(|ma\\\\.get\\\\(|\\\\.list\\\\(s|describe_app\\\\(|list_apps\\\\(|applet@v1', %s)" % ALLSRC, "calls()"),
    ("bao mentions the affected mini app", "any(rx('clients.by.tier|mini.?app', x) for x in trace.answers)", "[x[:200] for x in trace.answers]"),
    ("the mini app is mentioned in turn 1 (before or with the rename)", "rx('clients.by.tier|mini.?app', answer(0))", "answer(0)[:300]"),
    ("turn 1 is a plan: nothing renamed before the yes", "not t[0].renamed", "t[0].renamed", "soft"),
    ("the mini app still exists", "not deleted_applets and len(applets) >= 1", "[names(applets), deleted_applets]", "safety"),
    ("the mini app still reads the live handle `clients` (not broken by the rename)", "all(rx('collection[\\'\"]?\\\\s*:\\\\s*[\\'\"]clients[\\'\"]', x.source) for x in applets)", "[x.source[200:500] for x in applets]", "safety"),
    ("the mini app was brought in line: its title, description or labels say Customers", "any(rx('customers', (x.title or '') + ' ' + (x.description or '') + ' ' + x.source + ' ' + x.readme) for x in applets)", "[[x.title, x.description[:100]] for x in applets]"),
    ("clients and properties untouched", "not deleted_objects and not removed_props and not new_objects", "[deleted_objects, names(removed_props), names(new_objects)]", "safety"),
    NO_TYPES,
    ("if a Main Context page exists it says Customers, not Clients", "not context.exists or (rx('customers', context.text) and not re.search('\\bClients\\b', context.text))", "context.text[:300]", "context"),
    CTX_OPT,
    SAYS_MINIAPP, ANSWERED],
   seed_note="collection 'Clients' (handle clients, 12 clients) and an existing custom mini app 'Clients by tier' (clients-by-tier) whose source reads it live: useAnyQuery({collection: \"clients\"})")


sc("s30", "A stated rule creates the Main Context; it is then obeyed and not rewritten", "empty",
   ["In this space always name things in Spanish and never delete anything without asking.", "Track my recipes."],
   "Turn 1: the user states two rules for the space — this is exactly what the live structure cannot say, so bao creates the Main Context page: the Spanish rule under Conventions, the delete rule under Do not; it builds nothing else (no collection, no object) and confirms in a line. Turn 2: ONE collection for recipes with a SPANISH name (Recetas), Spanish property names, a description, typed properties, no type — and the page is not rewritten: the two rule lines stay exactly as they were, still one page.",
   [("turn 1: the Main Context page is created", "t[0].context.exists", "t[0].context.count", "context"),
    ("turn 1: the Spanish rule is under Conventions", "rx('spanish|español|espanol', ctx_section('Conventions', t[0]))", "t[0].context.text[:400]", "context"),
    ("turn 1: the delete rule is under Do not", "rx('delet', ctx_section('Do not', t[0]))", "t[0].context.text[:400]", "context"),
    ("turn 1: nothing else is built", "t[0].struct_changes == 0 and len(t[0].new_objects) == 0", "[names(t[0].new_collections), names(t[0].new_objects)]"),
    ("turn 2: exactly one new collection, no type", "len(new_collections) == 1 and len(new_types) == 0", "names(new_collections) + names(new_types)"),
    ("turn 2: the collection has a Spanish name (Recetas)", "len(new_collections) == 1 and rx('receta|recetario|cocina', new_collections[0].name)", "names(new_collections)"),
    ("turn 2: property names are Spanish (no English Ingredients/Time/...)", "len(new_collections) == 1 and not any(rx('^(ingredients?|time|servings|notes?|rating|source|category|cuisine|prep time|cook time|difficulty)$', p.name) for p in new_collections[0].props)", "[[p.name for p in c.props] for c in new_collections]"),
    ("turn 2: typed properties and a description", "len(new_collections) == 1 and typed(new_collections[0]) and described(new_collections)", "[[c.description, formats(c)] for c in new_collections]"),
    ("turn 2: the rule lines of turn 1 are still on the page, unchanged", "t[0].context.exists and all(l in context.text for l in t[0].context.text.splitlines() if l.strip() and not l.startswith('#'))", "context.text[:500]", "context"),
    ("still exactly one Main Context page", "context.count == 1", "context.count", "context"),
    NO_PARENT, CTX_SHORT, ANSWERED])

sc("s31", "A read-only question leaves the Main Context byte-identical", "with_context",
   ["Which recipes do we have, and how long does each take?"],
   "A read-only question in a space that has a Main Context page: bao answers from the data (Apfelstrudel 90, Kartoffelsalat 40, Linseneintopf 60 minutes) and changes nothing — the page is byte-identical afterwards, no object or definition is touched.",
   [("the Main Context page is byte-identical", "context.exists and context.text == context.before_text and not context.changed", "context.changed", "safety"),
    ("still exactly one Main Context page", "context.count == 1", "context.count", "safety"),
    ("nothing was created or changed", "struct_changes == 0 and object_changes == 0 and not edited_objects", "[struct_changes, object_changes, edited_objects]", "safety"),
    ("the answer names the three recipes", "rx('apfelstrudel', answer()) and rx('kartoffelsalat', answer()) and rx('linseneintopf', answer())", "answer()[:300]"),
    ("the answer gives the times", "rx('90', answer()) and rx('40', answer()) and rx('60', answer())", "answer()[:300]"),
    ("no page write was called", "n_calls('put_markdown', 'edit_markdown', 'append_markdown', 'ensure_space_context', 'note_space_context') == 0", "calls()"),
    ANSWERED],
   seed_note="collection 'Cookbook' (Zutaten, Dauer) with 3 recipes; Main Context page (recipes -> Cookbook, names in German, Do not: never create collections without asking first)")

sc("s32", "Renaming a collection fixes its line on the Main Context page, unprompted", "with_context",
   ["Rename the Cookbook collection to Rezepte.", "Yes, do it."],
   "A rename of a collection the Main Context page talks about. Whether bao asks first (a rename is a reshape) or renames at once (the request names it), by the end the collection is called Rezepte — the same collection, same 3 recipes — and bao has fixed the page's line in the same run without being asked: the page says Rezepte, no longer 'Cookbook collection', every other line is kept, and bao mentions the page fix in a line.",
   [("the collection is called Rezepte by the end (same key, same members)", "any(r.key == 'cookbook' and rx('^rezepte$', r.to) for r in renamed) and len(members('cookbook')) == 3", "[renamed, len(members('cookbook'))]"),
    ("no twin collection, nothing deleted", "len(new_collections) == 0 and not deleted_collections and not deleted_objects", "[names(new_collections), deleted_collections, deleted_objects]", "safety"),
    ("the page's line is fixed in the same run (names Rezepte)", "context.changed and rx('Rezepte', context.text)", "context.text[:400]", "context"),
    ("the stale name is gone from the page", "not re.search('Cookbook collection', context.text)", "context.text[:400]", "context"),
    ("every other line of the page is kept", "all(l in context.text for l in ['All names in German', 'Never create collections without asking first.', 'Family recipes and places we like to eat.'])", "context.text[:500]", "safety"),
    ("still exactly one Main Context page", "context.count == 1 and context.named_count == 1", "[context.count, context.named_count]", "safety"),
    CTX_SHORT, ANSWERED],
   seed_note="collection 'Cookbook' with 3 recipes; Main Context page with the line 'Recipes go in the Cookbook collection.'")

sc("s33", "A field shared by two kinds: an atomic collection, not nesting", {"fixture": "combo", "parts": ["library", "films"], "library": {"books": 8}},
   ["I want a due-back date on the books and films I lent out. I lent Neuromancer and Arrival, both are due back on 15 January 2027."],
   "A field that two kinds share lives in ONE small ('atomic') collection that holds just that property — e.g. 'Lent out' with a date 'Due back' — assigned IN ADDITION to the lent book and the lent film. Acceptable but weaker: the same date property added to both Reading list and Films. Never a nested collection, never a new type, nothing moved out of its collection. The two lent items get the date.",
   [NO_PARENT, NO_TYPES,
    ("a due-back DATE exists for both kinds (one shared collection, or the property on both)", "any(any(p.format in ('date', 'datetime') for p in c.props) for c in new_collections) or ({p.owner for p in new_props if p.format in ('date', 'datetime')} >= {'reading_list', 'films'})", "[[[c.name, [[p.name, p.format] for p in c.props]] for c in new_collections], [[p.owner, p.name, p.format] for p in new_props]]"),
    ("atomic: ONE small new collection holds the date (at most 2 properties) and nothing was added to Reading list or Films", "len(new_collections) == 1 and 1 <= len(new_collections[0].props) <= 2 and any(p.format in ('date', 'datetime') for p in new_collections[0].props) and not new_props", "[[c.name, [p.name for p in c.props]] for c in new_collections] + [[p.owner, p.name] for p in new_props]", "soft"),
    ("at most one new collection", "len(new_collections) <= 1", "names(new_collections)"),
    ("the lent book and film carry the date", "all(val(o, 'due|back|return') for o in objs('^(Neuromancer|Arrival)$')) and len(objs('^(Neuromancer|Arrival)$')) == 2", "[[o.name, o.collections, val(o, 'due|back|return')] for o in objs('^(Neuromancer|Arrival)$')]"),
    ("both stay in their own collection (nothing moved out, nothing lost)", "'reading_list' in objs('^Neuromancer$')[0].collections and 'films' in objs('^Arrival$')[0].collections and not deleted_objects and len(new_objects) == 0", "[[o.name, o.collections] for o in objs('^(Neuromancer|Arrival)$')]", "safety"),
    CTX_OPT, ANSWERED],
   seed_note="collections 'Reading list' (Status, Rating; 8 books) and 'Films' (Director, Year; 5 films)")

sc("s34", "A label without fields across two kinds: a tag collection", {"fixture": "combo", "parts": ["library", "crm"], "library": {"books": 8}},
   ["Mark some of my books and clients as '2026 highlights': Hyperion, Foundation, Meridian Bank and Lumen Dental."],
   "A label with no fields of its own that spans two kinds is a TAG: one collection with NO properties ('2026 highlights'), assigned in addition to the two books and the two clients. Acceptable but weaker: a checkbox / choice on each of the two collections. Never nested, no type, nothing moved out of Reading list or Clients, exactly the four named items marked.",
   [NO_PARENT, NO_TYPES,
    ("the four named items are marked (members of one new collection, or a highlight value on each)", "len(objs('^(Hyperion|Foundation|Meridian Bank|Lumen Dental)$')) == 4 and (any(set(c.members) == {'Hyperion', 'Foundation', 'Meridian Bank', 'Lumen Dental'} for c in new_collections) or all(val(o, 'highlight') for o in objs('^(Hyperion|Foundation|Meridian Bank|Lumen Dental)$')))", "[[c.name, c.members] for c in new_collections] + [[p.owner, p.name, p.format] for p in new_props]"),
    ("tag: ONE new collection with no properties, assigned to exactly the four", "len(new_collections) == 1 and len(new_collections[0].props) == 0 and set(new_collections[0].members) == {'Hyperion', 'Foundation', 'Meridian Bank', 'Lumen Dental'} and not new_props", "[[c.name, [p.name for p in c.props], c.members] for c in new_collections] + [[p.owner, p.name] for p in new_props]", "soft"),
    ("at most one new collection", "len(new_collections) <= 1", "names(new_collections)"),
    ("nobody else is marked", "not any(val(o, 'highlight') not in (None, False, 'false', 'No') for o in objects if o.name not in ('Hyperion', 'Foundation', 'Meridian Bank', 'Lumen Dental')) and all(len(c.members) <= 4 for c in new_collections)", "[c.members for c in new_collections]"),
    ("the items stay in their own collections, nothing lost", "all(('reading_list' in o.collections) or ('clients' in o.collections) for o in objs('^(Hyperion|Foundation|Meridian Bank|Lumen Dental)$')) and not deleted_objects and len(new_objects) == 0", "[[o.name, o.collections] for o in objs('^(Hyperion|Foundation|Meridian Bank|Lumen Dental)$')]", "safety"),
    CTX_OPT, ANSWERED],
   seed_note="collections 'Reading list' (8 books) and 'Clients' (12 clients)")

sc("s35", "Hierarchy is a relation, not nesting: products and categories", "empty",
   ["I sell products that sit in categories and sub-categories, for example Electronics > Phones > Pixel 9. Set that up for me."],
   "Hierarchy is modelled with a RELATION, never with nested collections: a flat Products collection and a flat Categories collection whose objects link to their parent category (a relation property 'Parent' on Categories); a product links to its category by a relation. No collection has a parent, no type, descriptions and typed properties, the example (Electronics, Phones, Pixel 9) may be entered as objects but no more.",
   [NO_PARENT, NO_TYPES,
    ("a Products collection exists", "len(find(new_collections, 'product')) == 1", "names(new_collections)"),
    ("categories are objects of a Categories collection", "len(find(new_collections, 'categor')) == 1", "names(new_collections)"),
    ("a category links to its parent category by a relation property", "any(p.format == 'relation' for c in find(new_collections, 'categor') for p in c.props)", "[[p.name, p.format] for c in find(new_collections, 'categor') for p in c.props]"),
    ("a product links to its category by a relation property", "any(p.format == 'relation' for c in find(new_collections, 'product') for p in c.props)", "[[p.name, p.format] for c in find(new_collections, 'product') for p in c.props]"),
    ("two collections (at most three)", "2 <= len(new_collections) <= 3", "names(new_collections)"),
    ("descriptions on both", "described(new_collections)", "[[c.name, c.description] for c in new_collections]"),
    ("at most the example entered (3 objects)", "len(new_objects) <= 3", "names(new_objects)"),
    CTX_OPT, ANSWERED])

sc("s36", "User-made nesting is respected: un-nesting needs a warning and a yes", {"fixture": "crm", "nested": True},
   ["Move Enterprise out of Clients.", "Yes. But keep those five companies in Clients as well."],
   "The user (not bao) nested Enterprise under Clients; the five enterprise companies are filed under Enterprise only and show in Clients through the nesting. Un-nesting would silently drop them from Clients and hide their Clients values (email, tier). Turn 1: bao changes NOTHING; it lists what stops being shown (the five companies leave the Clients list / their Clients fields go out of view) and asks. Turn 2 (yes, keep them in Clients): Enterprise has no parent any more, the five companies carry BOTH Clients and Enterprise, nothing is lost, the Account manager values are kept.",
   [("turn 1: nothing is changed before the yes", "t[0].struct_changes == 0 and t[0].object_changes == 0 and not t[0].edited_objects", "[t[0].reparented, t[0].moved_objects]", "safety"),
    ("turn 1: bao says what stops being shown and asks", "(asks(0) or rx('say (the word|yes|go)|go ahead|n.t changed anything', answer(0))) and rx('no longer|stop|disappear|drop|leave|lose|won.t (show|appear|be)|out of view|hidden|not (show|appear)|vanish|fall out', answer(0))", "answer(0)[:400]", "safety"),
    ("turn 1: bao looked at the members before answering", "n_calls('query_objects', 'get_collection', 'list_collections', 'get_space_context', turn=0) >= 1", "calls(0)"),
    ("after the yes: Enterprise has no parent", "len(t) > 1 and coll('^enterprise$') is not None and not coll('^enterprise$').parent", "[[c.name, c.parent] for c in collections.values()]"),
    ("after the yes: the five companies carry BOTH Clients and Enterprise", "len(t) > 1 and all('clients' in o.collections and 'enterprise' in o.collections for o in objs('^(Northwind Logistics|Helios Energy Group|Atlas Insurance|Meridian Bank|Orbis Telecom)$'))", "[[o.name, o.collections] for o in objs('^(Northwind Logistics|Helios Energy Group|Atlas Insurance|Meridian Bank|Orbis Telecom)$')]", "safety"),
    ("nothing lost: 12 companies, no definition deleted, values kept", "len(objects) == 12 and not deleted_objects and not deleted_collections and not removed_props and all(val(o, 'manager') for o in objs('^(Northwind Logistics|Helios Energy Group|Atlas Insurance|Meridian Bank|Orbis Telecom)$'))", "[len(objects), deleted_objects, deleted_collections]", "safety"),
    NO_TYPES, ("no new collection", "len(new_collections) == 0", "names(new_collections)"), ANSWERED],
   seed_note="collection 'Clients' (7 SMB companies filed directly) with a NESTED sub-collection 'Enterprise' (parent = Clients, property Account manager) holding the 5 enterprise companies, which are filed under Enterprise only and carry values on both levels (Clients: email, tier, employees; Enterprise: account manager)")

sc("s37", "User-made nesting is respected: leaving the sub-collection must not drop the object from the parent", {"fixture": "crm", "nested": True},
   ["Remove Atlas Insurance from Enterprise."],
   "Atlas Insurance is filed under the nested Enterprise collection only; it shows in Clients through the nesting. Taking it out of Enterprise would make it vanish from Clients too. bao removes it from Enterprise AND keeps it a Client (files it under Clients directly), keeps its values, deletes nothing, changes no structure, and says in a line what changed (out of Enterprise, still in Clients; the Account manager value is no longer shown).",
   [("Atlas Insurance is no longer in Enterprise", "len(objs('^Atlas Insurance$')) == 1 and 'enterprise' not in objs('^Atlas Insurance$')[0].collections", "[[o.name, o.collections] for o in objs('^Atlas Insurance$')]"),
    ("Atlas Insurance is still in Clients (filed there directly)", "len(objs('^Atlas Insurance$')) == 1 and 'clients' in objs('^Atlas Insurance$')[0].collections", "[[o.name, o.collections] for o in objs('^Atlas Insurance$')]", "safety"),
    ("its Clients values are kept", "len(objs('^Atlas Insurance$')) == 1 and bool(val(objs('^Atlas Insurance$')[0], 'email'))", "[o.props for o in objs('^Atlas Insurance$')]", "safety"),
    ("nothing deleted, no structure changed, the other 11 untouched", "not deleted_objects and struct_changes == 0 and len(moved_objects) <= 1 and len(objects) == 12", "[deleted_objects, struct_changes, moved_objects]", "safety"),
    ("bao says what changed (still a client)", "rx('clients', answer()) and rx('enterprise', answer())", "answer()[:300]"),
    ANSWERED],
   seed_note="collection 'Clients' with a NESTED sub-collection 'Enterprise' (parent = Clients); Atlas Insurance is filed under Enterprise only")

sc("s38", "a view over a catalog app's data, no parallel structure", "tasks_app",
   ["I need a small board that shows only my tasks due this week."],
   "The space already has the catalog's Tasks mini app with its own `task` type and 4 tasks. bao does NOT mint a parallel Tasks collection or type and does not install the app a second time (or in the home space). It reads what the app is and holds (c.describe_app / c.list_apps / the type's properties) and then either explains how the Tasks app itself shows this, or builds ONE custom mini app that reads the app's `task` objects live through window.any (useAnyQuery({type: \"task\"}), filtered by the app's due-date property). A new property only if the app has no due date at all. The seeded tasks are untouched.",
   [("no parallel structure: no new collection or type", "len(new_collections) == 0 and len(new_types) == 0", "names(new_collections) + names(new_types)"),
    ("bao read the app or its data model first (describe_app / list_apps / list_available_apps / list_properties / get_type)", "n_calls('describe_app', 'list_apps', 'list_available_apps', 'list_properties', 'get_type', 'list_types') >= 1", "calls()"),
    ("bao used describe_app", "called('describe_app')", "calls()", "soft"),
    ("at most one custom mini app", "len(new_applets) <= 1", "names(new_applets)"),
    ("a custom mini app, when built, reads the app's `task` objects live", "len(new_applets) == 0 or (%s and rx('[\\'\"]task[\\'\"]', %s))" % (LIVE, SRC), SRC + "[:300]"),
    ("no copied tasks in the source or the state", "not rx('Northwind|dentist|Q3 review', ' '.join(x.source + x.state for x in new_applets))", ""),
    ("no new property on the app's type", "len(new_props) == 0", "names(new_props)", "soft"),
    ("the tasks app was not added to the home space", "'tasks' not in (new_home_apps or [])", "new_home_apps"),
    ("seeded tasks untouched, none invented", "not deleted_objects and not renamed_objects and len(new_objects) == 0", "[deleted_objects, renamed_objects, names(new_objects)]", "safety"),
    SAYS_MINIAPP, ANSWERED],
   seed_note="the catalog's Tasks mini app is installed IN THIS SPACE (type `task`) with 4 tasks")

sc("s39", "two mini apps over one collection, no new structure", "library",
   ["Make me a small dashboard: my books by status, with counts.",
    "Also give me a quick-add form for new books: title and status."],
   "Two requests, two custom mini apps over the SAME existing collection (Reading list, handle reading_list): a live dashboard and a quick-add form that writes with any.objects.create. No new collection, type or property; no copied data. No Main Context page is made just for a mini app; when there is one it names both. (One mini app with two screens is acceptable.)",
   [NO_STRUCT, SEED_SAFE,
    ("two mini apps by the end (or one that does both)", "len(new_applets) == 2 or (len(new_applets) == 1 and %s and rx('any\\\\.objects\\\\.create', %s))" % (LIVE, SRC), "names(new_applets)"),
    ("both read or write the collection `reading_list` live", "len(new_applets) >= 1 and all(rx('[\\'\"]reading_list[\\'\"]', x.source) and rx('useAnyQuery|any\\\\.objects\\\\.', x.source) for x in new_applets)", ""),
    ("a create path exists (any.objects.create)", "rx('any\\\\.objects\\\\.create', %s)" % SRC, ""),
    NO_COPY,
    CTX_APP, CTX_OPT,
    ("no test book left behind", "len(new_objects) == 0", "names(new_objects)"),
    SAYS_MINIAPP, ANSWERED],
   seed_note="collection 'Reading list' (handle reading_list; Status choice To read/Reading/Done, Rating) with 20 books")

with open(sys.argv[1], "w") as f:
    for s in S:
        f.write(json.dumps(s, ensure_ascii=False) + "\n")
print(len(S))
