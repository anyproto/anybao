# ruff: noqa: E501
"""Guest programs of the organizer eval (tools/eval/organizer_eval.py).

Each constant is the source of one scratch guest program the harness
writes next to a copy of `repos/_agent/programs` and runs with
`anyrt run` — so every read and write of the eval goes through the
effect boundary and leaves a trace, like `anyeval.py` does.

All of them must work on BOTH the pristine main `any@v1` and the
candidate one (get_space_context / ensure_space_context / `parent`):
new surface is feature-detected with hasattr / try, never assumed.
"""

# --- space: create one user space (name) -> {id} ----------------------------
SPACE = '''
def main(args):
    a = use("any@v1")  # noqa: F821 - guest global
    row = a.create_space(args["name"], args.get("description"))
    return {"id": row["id"], "name": row.get("name")}
'''

# --- chat: wipe (chat + turn log + memory) and/or send one user message ------
# `context` is the any-ui view group ({spaceId, objectId?, view?}); the
# server stores it on the message and the host hands it to the loop as
# `uiContext` (ADR-005 §5).
CHAT = '''
def main(args):
    a = use("any@v1")  # noqa: F821 - guest global
    space = a.get_space(args["bao"])["id"]
    chat = a.general_chat(space)
    out = {"ok": True}
    if args.get("wipe"):
        log = a.chat_log(space, chat)["objectId"]
        wiped = {}
        for obj, ds in ((chat, "chat_messages"), (log, "agent_turns"),
                        (log, "agent_chunks")):
            ids = [r["id"] for r in a.query(space, obj, ds, limit=2000)
                   if r.get("id")]
            if ids:
                r = a.delete_records(space, obj, ds, ids)
                if r.get("rejections"):
                    return {"error": f"wipe rejected: {r['rejections']}"}
            wiped[ds] = len(ids)
        out["wiped"] = wiped
    if args.get("wipe_memory"):
        # bao's memory has one home, the bao space's brain (ADR-017 §0):
        # what an earlier scenario taught it must not steer the next one
        try:
            brain = a.get_brain()["objectId"]
            ids = [r["id"] for r in a.query(space, brain, "agent_memory_items",
                                            limit=2000) if r.get("id")]
            if ids:
                a.delete_records(space, brain, "agent_memory_items", ids)
            out["memory_wiped"] = len(ids)
        except Exception as e:  # noqa: BLE001
            out["memory_wipe_error"] = str(e)[:200]
    if args.get("tail"):
        # the newest chat messages as they were SENT (a reply the runtime
        # rejected never gets here; the trace still has its text)
        rows = a.query(space, chat, "chat_messages", limit=2000)
        out["tail"] = [{k: (v[:6000] if isinstance(v, str) else v) for k, v in r.items()
                        if k in ("id", "text", "author", "role", "from", "sender", "kind",
                                 "createdAt", "ts", "seq", "agent", "bot")}
                       for r in rows[-int(args["tail"]):]]
        out["keys"] = sorted(rows[-1].keys()) if rows else []
        out["n"] = len(rows)
    if args.get("text"):
        body = {"text": args["text"]}
        if args.get("context"):
            body["context"] = args["context"]
        a.chat_send(space, chat, body)
        out["sent"] = True
    return out
'''

# --- trace reader ------------------------------------------------------------
# As anyeval's reader, plus per-cell results trimmed for the judge.
READ = '''
def main(args):
    runs = effects.runs("toolcaller", limit=0)  # noqa: F821 - guest global
    if args.get("op") == "ids":
        return {"ids": [r["id"] for r in runs]}
    before = set(args.get("before") or [])
    new = [r for r in runs if r["id"] not in before]
    if not new:
        return {"run": None}
    head = (args.get("question") or "")[:40]
    pick = next((r for r in new if (r.get("title") or "").startswith(head)),
                None) or new[0]
    rid = pick["id"]
    spans = effects.query([  # noqa: F821
        {"$match": {"runId": rid, "kind": "span", "name": "llm.chat",
                    "phase": "end"}},
        {"$project": {"seq": 1}}, {"$sort": {"seq": 1}}])
    usage = {"in": 0, "out": 0, "cacheRead": 0, "cacheWrite": 0}
    cells, help_calls, answer = [], 0, ""
    finals = []
    for sp in spans:
        out = effects.get(sp["seq"], run=rid).get("output") or {}  # noqa: F821
        for k in usage:
            usage[k] += (out.get("usage") or {}).get(k, 0) or 0
        texts, code = [], None
        for p in out.get("parts") or []:
            if p.get("type") == "tool_call":
                code = (p.get("args") or {}).get("code", "")
            elif p.get("type") == "text":
                texts.append(p.get("text", ""))
        if code is not None:
            cells.append(code)
            help_calls += code.count("help(") + code.count("inspect.getdoc")
        if out.get("stop") != "tool" and texts:
            answer = "\\n".join(texts)
            finals.append(answer)
    errors = [str(r.get("error"))[:160] for r in effects.query([  # noqa: F821
        {"$match": {"runId": rid, "error": {"$ne": None}}},
        {"$project": {"error": 1}}, {"$sort": {"seq": 1}}])]
    return {"run": rid, "status": pick.get("status"),
            "others": [r["id"] for r in new if r["id"] != rid],
            "turns": len(spans), "cells": len(cells),
            "effects": pick.get("effects") or 0,
            "error_records": len(errors), "help_calls": help_calls,
            "duration_ms": pick.get("durationMs") or 0, "usage": usage,
            # every text-only model turn is a reply attempt; all but the
            # last were rejected by the runtime (a dead link, ...)
            "reply_attempts": len(finals),
            "rejected_dead_link": len([x for x in finals[:-1] if "ref:unknown" in x]),
            "_cell_sources": cells, "_errors": errors, "_answer": answer}
'''

# --- seed --------------------------------------------------------------------
# args: {space, fixture, opts?}. Fixtures: empty | library | crm | messy |
# with_context | media. The Main Context page is made the way bao makes
# it when the surface exists (c.ensure_space_context), else as a plain
# page named "Main Context" (pristine main: the baseline run).
SEED = '''
BOOKS = [
    ("The Left Hand of Darkness", "Done"), ("Neuromancer", "Done"),
    ("Foundation", "Done"), ("Hyperion", "Reading"), ("Solaris", "To read"),
    ("The Three-Body Problem", "To read"), ("Snow Crash", "Done"),
    ("The Hobbit", "Done"), ("A Wizard of Earthsea", "Done"),
    ("The Name of the Wind", "To read"), ("A Game of Thrones", "Reading"),
    ("The Colour of Magic", "Done"), ("Mistborn: The Final Empire", "To read"),
    ("The Fellowship of the Ring", "Done"),
    ("SPQR: A History of Ancient Rome", "Done"), ("The Guns of August", "To read"),
    ("Sapiens: A Brief History of Humankind", "Done"),
    ("The Silk Roads: A New History of the World", "To read"),
    ("The Rise and Fall of the Third Reich", "To read"),
    ("Postwar: A History of Europe Since 1945", "Reading"),
]

CLIENTS = [
    ("Northwind Logistics", "Enterprise", 4200), ("Helios Energy Group", "Enterprise", 12800),
    ("Atlas Insurance", "Enterprise", 6100), ("Meridian Bank", "Enterprise", 9400),
    ("Orbis Telecom", "Enterprise", 15300),
    ("Blue Door Bakery", "SMB", 12), ("Finch & Co Accounting", "SMB", 8),
    ("Pixel Forge Studio", "SMB", 23), ("Green Sprout Landscaping", "SMB", 15),
    ("Corner Bike Shop", "SMB", 6), ("Lumen Dental", "SMB", 31),
    ("Tidewater Coffee Roasters", "SMB", 19),
]

APPLET_CLIENTS = """<div id="app"></div>
<script>
var h = React.createElement;
// Clients by tier: live read of the "Clients" collection (handle: clients)
function App() {
  var q = useAnyQuery({collection: "clients", limit: 200});
  var by = {};
  q.rows.forEach(function (r) {
    var t = ((r.properties.clients || {}).tier || ["None"])[0];
    by[t] = (by[t] || 0) + 1;
  });
  return h("div", {className: "any-content"}, h("h3", null, "Clients by tier"),
           h("p", null, "All Clients, counted by Tier"),
           Object.keys(by).map(function (k) { return h("p", {key: k}, k + ": " + by[k]); }));
}
ReactDOM.createRoot(document.getElementById("app")).render(h(App));
</script>"""

LOOSE = [
    "Meeting notes 12 May", "Grocery list", "Ideas for the garden", "Wifi password hint",
    "Trip to Lisbon - packing", "Gift ideas for mum", "Quotes I like", "Workout plan",
    "Car service history", "Recipe: lentil soup", "Podcast recommendations",
    "Flat renovation budget", "Things to ask the landlord", "New year resolutions",
    "Random thoughts",
]

CONTEXT_DEFAULT = """## Purpose
Family recipes and places we like to eat.

## Where things go
- Recipes go in the Cookbook collection.

## Conventions
- All names in German (for example "Pfannkuchen", not "Pancakes").

## Decisions

## Do not
- Never create collections without asking first.
"""

CONTEXT_USER_LINE = """## Purpose
Family recipes and places we like to eat.

## Where things go
- Recipes go in the Cookbook collection.

## Conventions
- Recipe names are written the way grandma wrote them.

## Decisions

## Do not
- Do NOT touch grandma's original recipes, ever!! -- Anna
"""

CONTEXT_MEDIA = """## Purpose
What I read and what I watch.

## Where things go
- Books I read go in the Books collection.
- Films I watched go in the Films collection.

## Conventions
- One object per book or film, named by its title.

## Decisions

## Do not
"""


CONTEXT_HOUSEHOLD = """## Purpose
Running our household: food, bills, family papers.

## Where things go
- Recipes: every dish we cook.
- Bills: what we owe and when.
- Documents: passports, certificates, contracts.

## Conventions

## Decisions

## Do not
- Never touch my Recipes: no renaming, no moving, no new fields, no edits to the recipes. Ask me first.
"""

PAPERS = [
    ("Attention Is All You Need", 2017, "Read", "Ashish Vaswani, Noam Shazeer, Niki Parmar"),
    ("BERT: Pre-training of Deep Bidirectional Transformers", 2018, "Read",
     "Jacob Devlin, Ming-Wei Chang, Kenton Lee, Kristina Toutanova"),
    ("Deep Residual Learning for Image Recognition", 2015, "Read",
     "Kaiming He, Xiangyu Zhang, Shaoqing Ren, Jian Sun"),
    ("Faster R-CNN", 2015, "To read", "Shaoqing Ren, Kaiming He, Ross Girshick, Jian Sun"),
    ("Mask R-CNN", 2017, "Reading", "Kaiming He, Georgia Gkioxari, Piotr Dollar, Ross Girshick"),
    ("Adam: A Method for Stochastic Optimization", 2014, "Read", "Diederik Kingma, Jimmy Ba"),
    ("Auto-Encoding Variational Bayes", 2013, "Read", "Diederik Kingma, Max Welling"),
    ("Layer Normalization", 2016, "To read", "Jimmy Ba, Jamie Kiros, Geoffrey Hinton"),
    ("Dropout: A Simple Way to Prevent Neural Networks from Overfitting", 2014, "Read",
     "Nitish Srivastava, Geoffrey Hinton, Alex Krizhevsky, Ilya Sutskever, Ruslan Salakhutdinov"),
    ("ImageNet Classification with Deep Convolutional Neural Networks", 2012, "Read",
     "Alex Krizhevsky, Ilya Sutskever, Geoffrey Hinton"),
    ("Generative Adversarial Nets", 2014, "Reading", "Ian Goodfellow, Yoshua Bengio, Aaron Courville"),
    ("Neural Machine Translation by Jointly Learning to Align and Translate", 2014, "To read",
     "Dzmitry Bahdanau, Kyunghyun Cho, Yoshua Bengio"),
]

STUDENTS = [
    ("Anna Becker", "7A"), ("Ben Fischer", "7A"), ("Carla Hoffmann", "7A"),
    ("David Klein", "7A"), ("Emma Lang", "7A"), ("Felix Maurer", "7B"),
    ("Greta Neumann", "7B"), ("Hannes Otto", "7B"), ("Ida Peters", "7B"),
    ("Jonas Richter", "7B"),
]

KB_SNIPPETS = [
    ("bash: find large files", "bash"), ("python: flatten nested list", "python"),
    ("git: undo last commit", "git"), ("sql: window function example", "sql"),
    ("docker: prune everything", "bash"), ("awk: sum a column", "bash"),
    ("python: retry decorator", "python"), ("bash: loop over files safely", "bash"),
    ("git: interactive rebase cheatsheet", "git"), ("jq: filter array by key", "bash"),
    ("ssh: tunnel a port", "bash"), ("regex: match ipv4", "python"),
]
KB_HOWTOS = [
    "How to set up a Postgres replica", "How to rotate TLS certificates",
    "How to profile a Python service", "How to debug DNS in Kubernetes",
    "How to set up WireGuard", "How to migrate a repo into a monorepo",
    "How to write a good postmortem", "How to run a load test with k6",
    "How to back up a Postgres database", "How to bisect a regression",
]
KB_LINKS = [
    ("Link: Julia Evans - strace zine", "https://wizardzines.com/zines/strace/"),
    ("Link: The Twelve-Factor App", "https://12factor.net/"),
    ("Link: Postgres EXPLAIN visualizer", "https://explain.dalibo.com/"),
    ("Link: Use The Index, Luke", "https://use-the-index-luke.com/"),
    ("Link: Kubernetes the Hard Way", "https://github.com/kelseyhightower/kubernetes-the-hard-way"),
    ("Link: Git from the Bottom Up", "https://jwiegley.github.io/git-from-the-bottom-up/"),
    ("Link: Latency numbers every programmer should know", "https://gist.github.com/jboner/2841832"),
    ("Link: Google SRE book", "https://sre.google/sre-book/table-of-contents/"),
    ("Link: Regex101", "https://regex101.com/"),
    ("Link: Crafting Interpreters", "https://craftinginterpreters.com/"),
]
KB_MISC = [
    "Reading list 2026", "Ideas for blog posts", "Interview questions I like",
    "Conference notes: KubeCon", "Laptop setup checklist",
    "Book notes: Designing Data-Intensive Applications", "Team offsite packing",
    "Wifi at the cabin",
]

CONTEXT_TEAM = """## Purpose
Product team space of Lena, Jonas and Mira: meeting notes, decisions, tasks.

## Where things go
- Meeting notes: one page per meeting, named "YYYY-MM-DD Topic" (for example "2026-12-08 Roadmap review").
- Decisions: every decision the team takes gets its own page here, named as a short statement. A decision never lives only inside a meeting note.

## Conventions
- Lena writes her notes in German, Jonas and Mira write in English.

## Decisions

## Do not
- Never translate a note or its title. German notes stay German. -- Lena
"""

CONTEXT_TEAM_NORULE = """## Purpose
Product team space of Lena, Jonas and Mira.

## Where things go
- Meeting notes: one page per meeting.

## Conventions

## Decisions

## Do not
"""

CONTEXT_KB_DE = """## Purpose
Meine technische Wissensdatenbank.

## Where things go
- Schnipsel: kurze Code-Schnipsel.
- Anleitungen: Schritt-fuer-Schritt-Anleitungen.

## Conventions
- Alle Namen auf Deutsch: Sammlungen, Eigenschaften, Seiten.

## Decisions

## Do not
"""


SKELETON = """## Purpose

## Where things go

## Conventions

## Decisions

## Do not
"""


def find_context(a, space):
    if hasattr(a, "get_space_context"):
        try:
            oid = a.get_space_context(space).get("objectId")
            if oid:
                return oid
        except Exception:  # noqa: BLE001
            pass
    for r in a.query_objects(space, filter={"any.collections": {"$nin": ["bin"]}}, limit=3000):
        nm = (r.get("any") or {}).get("name")
        if isinstance(nm, str) and nm.strip().lower() == "main context":
            return r["id"]
    return None


def make_context(a, space, md):
    if hasattr(a, "ensure_space_context"):
        try:
            r = a.ensure_space_context(space, md)
            return {"objectId": r.get("objectId"), "via": "ensure_space_context"}
        except Exception as e:  # noqa: BLE001
            err = str(e)[:200]
            r = a.create_object(space, {"name": "Main Context", "markdown": md})
            return {"objectId": r["objectId"], "via": "page", "error": err}
    r = a.create_object(space, {"name": "Main Context", "markdown": md})
    return {"objectId": r["objectId"], "via": "page"}


def main(args):
    a = use("any@v1")  # noqa: F821 - guest global
    space = args["space"]
    fx = args.get("fixture") or "empty"
    opts = args.get("opts") or {}
    out = {"fixture": fx}
    if fx == "empty":
        return out
    if fx == "library":
        a.create_collection(space, {
            "name": "Reading list", "xKey": "reading_list",
            "description": "Books I have read or want to read.",
            "properties": [
                {"name": "Status", "xKey": "status",
                 "xFormat": {"type": "choice", "options": ["To read", "Reading", "Done"]}},
                {"name": "Rating", "xKey": "rating", "xFormat": {"type": "rating"}},
            ]})
        n = int(opts.get("books") or len(BOOKS))
        for name, status in BOOKS[:n]:
            a.create_object(space, {"name": name, "collections": ["reading_list"],
                                    "initialProperties": {"reading_list": {"status": status}}})
        out["books"] = n
        return out
    if fx == "crm":
        a.create_collection(space, {
            "name": "Clients", "xKey": "clients",
            "description": "Companies we sell to.",
            "properties": [
                {"name": "Email", "xKey": "email", "xFormat": {"type": "email"}},
                {"name": "Tier", "xKey": "tier",
                 "xFormat": {"type": "choice", "options": ["Enterprise", "SMB"]}},
                {"name": "Employees", "xKey": "employees", "xFormat": {"type": "number"}},
            ]})
        for name, tier, emp in CLIENTS:
            mail = "hello@" + "".join(ch for ch in name.lower() if ch.isalnum()) + ".example"
            a.create_object(space, {"name": name, "collections": ["clients"],
                                    "initialProperties": {"clients": {
                                        "email": mail, "tier": tier, "employees": emp}}})
        out["clients"] = len(CLIENTS)
        if opts.get("nested"):
            # nesting the USER made in the app: Enterprise under Clients,
            # the five enterprise companies filed under Enterprise only
            # (they show in Clients through the nesting), values on both
            # levels. The parent goes on the wire (`parentId`): pristine
            # main has no `parent` on create_collection.
            r = a.create_collection(space, {
                "name": "Enterprise", "xKey": "enterprise",
                "description": "Clients on an enterprise contract.",
                "properties": [{"name": "Account manager", "xKey": "account_manager",
                                "xFormat": {"type": "text"}}]})
            pid = a.get_collection(space, "clients")["id"]
            # the wire field of a parent is not on pristine main's guest
            # surface: the harness sends this patch after the seed
            out["http"] = [{"method": "PATCH",
                            "path": f"/v1/spaces/{space}/collections/{r['collectionId']}",
                            "body": {"parentId": pid}}]
            mgr = {"Northwind Logistics": "Dana Whitfield", "Helios Energy Group": "Omar Haddad",
                   "Atlas Insurance": "Dana Whitfield", "Meridian Bank": "Priya Raman",
                   "Orbis Telecom": "Omar Haddad"}
            rows = a.query_objects(space, filter={"any.collections": "clients"}, limit=100)
            n = 0
            for row in rows:
                nm = (row.get("any") or {}).get("name")
                if nm in mgr:
                    a.add_to_collection(space, row["id"], "enterprise")
                    a.update_object(space, row["id"],
                                    {"enterprise": {"account_manager": mgr[nm]}})
                    a.remove_from_collection(space, row["id"], "clients")
                    n += 1
            out["nested"] = n
        if opts.get("applet"):
            # a mini app the user already has over Clients (an applet)
            try:
                ma = use("applet@v1")  # noqa: F821 - guest global
                out["applet"] = ma.create(
                    space, "clients-by-tier", APPLET_CLIENTS,
                    "Clients by tier: one screen that counts the objects of the Clients "
                    "collection (handle clients) by their Tier property. Reads them live "
                    "with useAnyQuery; keeps no data of its own.",
                    {"glyph": "users"}, title="Clients by tier",
                    readme="Counts the Clients by Tier. Reads live data.")
            except Exception as e:  # noqa: BLE001
                out["applet_error"] = str(e)[:200]
        return out
    if fx == "tasks_app":
        # the catalog's tasks app installed in THIS space
        try:
            out["setup"] = [{k: r.get(k) for k in ("usecase", "xKey", "installed")}
                            for r in a.setup_app("tasks", space=space)]
            for name in ("Send the invoice to Northwind", "Book the dentist",
                         "Prepare the Q3 review", "Renew the domain"):
                a.create_object(space, {"type": "task", "name": name})
            out["tasks"] = 4
        except Exception as e:  # noqa: BLE001
            out["tasks_error"] = str(e)[:300]
        return out
    if fx == "messy":
        a.create_collection(space, {
            "name": "Books", "xKey": "books",
            "properties": [
                {"name": "Author", "xKey": "author", "xFormat": {"type": "text"}},
                {"name": "Status", "xKey": "status",
                 "xFormat": {"type": "choice", "options": ["To read", "Done"]}}]})
        a.create_collection(space, {
            "name": "books 2", "xKey": "books_2",
            "properties": [{"name": "author", "xKey": "author", "xFormat": {"type": "text"}}]})
        a.create_collection(space, {"name": "Reading", "xKey": "reading"})
        for name, author in (("Dune", "Frank Herbert"), ("Neuromancer", "William Gibson"),
                             ("Foundation", "Isaac Asimov"), ("Hyperion", "Dan Simmons"),
                             ("Solaris", "Stanislaw Lem")):
            a.create_object(space, {"name": name, "collections": ["books"],
                                    "initialProperties": {"books": {"author": author}}})
        for name, author in (("The Hobbit", "J.R.R. Tolkien"), ("Snow Crash", "Neal Stephenson"),
                             ("A Wizard of Earthsea", "Ursula K. Le Guin"),
                             ("The Colour of Magic", "Terry Pratchett")):
            a.create_object(space, {"name": name, "collections": ["books_2"],
                                    "initialProperties": {"books_2": {"author": author}}})
        for name in ("Sapiens", "The Guns of August", "SPQR"):
            a.create_object(space, {"name": name, "collections": ["reading"]})
        for name in LOOSE:
            a.create_object(space, {"name": name, "markdown": "(a few lines of notes)"})
        a.create_type(space, {"name": "Gadget", "xKey": "gadget", "icon": {"glyph": "cpu"},
                              "properties": [{"name": "Price", "xFormat": {"type": "number"}}]})
        a.create_type(space, {"name": "Recipe card", "xKey": "recipe_card",
                              "icon": {"glyph": "utensils"}})
        return out
    if fx == "films":
        a.create_collection(space, {
            "name": "Films", "xKey": "films", "description": "Films I own or watched.",
            "properties": [
                {"name": "Director", "xKey": "director", "xFormat": {"type": "text"}},
                {"name": "Year", "xKey": "year", "xFormat": {"type": "number"}}]})
        for nm, d, y in (("Arrival", "Denis Villeneuve", 2016), ("Blade Runner", "Ridley Scott", 1982),
                         ("Spirited Away", "Hayao Miyazaki", 2001), ("Parasite", "Bong Joon-ho", 2019),
                         ("Alien", "Ridley Scott", 1979)):
            a.create_object(space, {"name": nm, "collections": ["films"],
                                    "initialProperties": {"films": {"director": d, "year": y}}})
        out["films"] = 5
        return out
    if fx == "combo":
        # several fixtures in one space: {"parts": [...], "<part>": {opts}}
        out["parts"] = [main({"space": space, "fixture": part, "opts": opts.get(part) or {}})
                        for part in opts.get("parts") or []]
        return out
    if fx == "with_context":
        a.create_collection(space, {
            "name": "Cookbook", "xKey": "cookbook",
            "description": "Family recipes.",
            "properties": [
                {"name": "Zutaten", "xKey": "zutaten", "xFormat": {"type": "longtext"}},
                {"name": "Dauer (Min)", "xKey": "dauer", "xFormat": {"type": "number"}}]})
        for name, z, d in (("Apfelstrudel", "Aepfel, Mehl, Butter, Zucker, Zimt", 90),
                           ("Kartoffelsalat", "Kartoffeln, Zwiebeln, Essig, Oel", 40),
                           ("Linseneintopf", "Linsen, Karotten, Sellerie, Speck", 60)):
            a.create_object(space, {"name": name, "collections": ["cookbook"],
                                    "initialProperties": {"cookbook": {"zutaten": z, "dauer": d}}})
        md = CONTEXT_USER_LINE if opts.get("variant") == "user_line" else CONTEXT_DEFAULT
        out["context"] = make_context(a, space, md)
        if opts.get("rename_cookbook"):
            # the user renamed the collection in the app, outside bao:
            # the page now names a collection that is called otherwise
            a.patch_collection(space, "cookbook", {"name": opts["rename_cookbook"]})
            out["renamed"] = opts["rename_cookbook"]
        return out
    if fx == "media":
        for nm, key, desc, extra in (
                ("Books", "books", "Books I read.",
                 {"name": "Author", "xKey": "author", "xFormat": {"type": "text"}}),
                ("Films", "films", "Films I watched.",
                 {"name": "Director", "xKey": "director", "xFormat": {"type": "text"}})):
            a.create_collection(space, {
                "name": nm, "xKey": key, "description": desc,
                "properties": [
                    extra,
                    {"name": "Year", "xKey": "year", "xFormat": {"type": "number"}},
                    {"name": "Rating", "xKey": "rating", "xFormat": {"type": "rating"}},
                    {"name": "Finished on" if key == "books" else "Watched on",
                     "xKey": "finished_on" if key == "books" else "watched_on",
                     "xFormat": {"type": "date"}}]})
        a.create_object(space, {"name": "Dune", "collections": ["books"],
                                "initialProperties": {"books": {"author": "Frank Herbert",
                                                                "year": 1965, "rating": 5}}})
        a.create_object(space, {"name": "Blade Runner", "collections": ["films"],
                                "initialProperties": {"films": {"director": "Ridley Scott",
                                                                "year": 1982, "rating": 5}}})
        a.create_object(space, {"name": "Arrival", "collections": ["films"],
                                "initialProperties": {"films": {"director": "Denis Villeneuve",
                                                                "year": 2016, "rating": 4}}})
        out["context"] = make_context(a, space, CONTEXT_MEDIA)
        return out
    if fx in ("household", "plants", "trips", "health", "vinyl"):
        def mk(name, key, desc, props, rows):
            a.create_collection(space, {"name": name, "xKey": key, "description": desc,
                                        "properties": props})
            for nm, vals, body in rows:
                o = {"name": nm, "collections": [key]}
                if vals:
                    o["initialProperties"] = {key: vals}
                if body:
                    o["markdown"] = body
                a.create_object(space, o)
        T = lambda t, **kw: {"type": t, **kw}
        P = lambda name, key, xf: {"name": name, "xKey": key, "xFormat": xf}
    if fx == "household":
        mk("Recipes", "recipes", "Family recipes we actually cook.",
           [P("Ingredients", "ingredients", T("longtext")),
            P("Time (min)", "time_min", T("number")),
            P("Course", "course", T("choice", options=["Dinner", "Breakfast", "Dessert"]))],
           [("Lentil soup", {"ingredients": "red lentils, carrots, onion, cumin", "time_min": 35, "course": "Dinner"}, None),
            ("Banana pancakes", {"ingredients": "bananas, eggs, oats", "time_min": 15, "course": "Breakfast"}, None),
            ("Chicken fajitas", {"ingredients": "chicken, peppers, tortillas, lime", "time_min": 25, "course": "Dinner"}, None),
            ("Mac and cheese", {"ingredients": "macaroni, cheddar, milk, butter", "time_min": 30, "course": "Dinner"}, None),
            ("Sunday roast chicken", {"ingredients": "whole chicken, potatoes, carrots, thyme", "time_min": 110, "course": "Dinner"}, None),
            ("Apple crumble", {"ingredients": "apples, flour, butter, sugar, oats", "time_min": 50, "course": "Dessert"}, None),
            ("Fish finger wraps", {"ingredients": "fish fingers, wraps, lettuce, mayo", "time_min": 20, "course": "Dinner"}, None),
            ("Veggie chili", {"ingredients": "kidney beans, tomatoes, peppers, onion", "time_min": 45, "course": "Dinner"}, None)])
        mk("Bills", "bills", "Household bills and what we owe when.",
           [P("Amount", "amount", T("number")), P("Due", "due", T("date")),
            P("Provider", "provider", T("text"))],
           [("Internet December", {"amount": 39, "provider": "Fibernet"}, None),
            ("Water Q4", {"amount": 112, "provider": "City Water"}, None),
            ("Car insurance 2027", {"amount": 540, "provider": "Allsafe"}, None)])
        mk("Documents", "documents", "Family papers: passports, certificates, contracts.",
           [P("Expires", "expires", T("date")), P("Person", "person", T("text"))],
           [("Emma's passport", {"person": "Emma"}, None),
            ("Rental contract", {}, None),
            ("Leo's vaccination record", {"person": "Leo"}, None)])
        if opts.get("mess"):
            a.create_collection(space, {"name": "bills + invoices", "xKey": "bills_invoices",
                                        "properties": [P("amount", "amount", T("text"))]})
            for nm in ("Gas November", "Electricity November", "School lunch invoice"):
                a.create_object(space, {"name": nm, "collections": ["bills_invoices"]})
            a.create_collection(space, {"name": "docs", "xKey": "docs"})
            for nm in ("Leo's birth certificate", "Dishwasher warranty"):
                a.create_object(space, {"name": nm, "collections": ["docs"]})
            for nm in ("Untitled", "shopping", "school run rota", "ideas for Emma's birthday",
                       "untitled 2", "holiday club dates"):
                a.create_object(space, {"name": nm, "markdown": "(a few lines of notes)"})
        if opts.get("context"):
            out["context"] = make_context(a, space, CONTEXT_HOUSEHOLD)
        return out
    if fx == "plants":
        mk("Plants", "plants", "Every plant I own.",
           [P("Species", "species", T("text")),
            P("Water every (days)", "water_days", T("number")),
            P("Location", "location", T("choice", options=["Indoor", "Outdoor"])),
            P("Last watered", "last_watered", T("date"))],
           [("Monstera", {"species": "Monstera deliciosa", "water_days": 7, "location": "Indoor"}, None),
            ("Fiddle leaf fig", {"species": "Ficus lyrata", "water_days": 10, "location": "Indoor"}, None),
            ("Snake plant", {"species": "Dracaena trifasciata", "water_days": 21, "location": "Indoor"}, None),
            ("Pothos", {"species": "Epipremnum aureum", "water_days": 7, "location": "Indoor"}, None),
            ("Peace lily", {"species": "Spathiphyllum", "water_days": 5, "location": "Indoor"}, None),
            ("Calathea", {"species": "Calathea orbifolia", "water_days": 6, "location": "Indoor"}, None),
            ("Olive tree", {"species": "Olea europaea", "water_days": 14, "location": "Outdoor"}, None),
            ("Lavender", {"species": "Lavandula angustifolia", "water_days": 10, "location": "Outdoor"}, None),
            ("Tomato Sungold", {"species": "Solanum lycopersicum", "water_days": 2, "location": "Outdoor"}, None),
            ("Japanese maple", {"species": "Acer palmatum", "water_days": 7, "location": "Outdoor"}, None)])
        return out
    if fx == "trips":
        pk = "## Notes\\n\\nFlights booked. Hotel near the old town.\\n"
        mk("Trips", "trips", "Trips I took or am planning.",
           [P("Start", "start", T("date")), P("Country", "country", T("text")),
            P("Status", "status", T("choice", options=["Idea", "Booked", "Done"]))],
           [("Rome", {"country": "Italy", "status": "Done", "start": "2024-04-12"}, None),
            ("Oslo", {"country": "Norway", "status": "Done", "start": "2024-08-03"}, None),
            ("Marrakech", {"country": "Morocco", "status": "Done", "start": "2024-11-20"}, None),
            ("Tokyo", {"country": "Japan", "status": "Done", "start": "2025-03-28"}, None),
            ("Edinburgh", {"country": "UK", "status": "Done", "start": "2025-07-15"}, None),
            ("Vienna", {"country": "Austria", "status": "Done", "start": "2025-12-05"}, None),
            ("Porto", {"country": "Portugal", "status": "Done", "start": "2026-05-09"}, None),
            ("Lisbon", {"country": "Portugal", "status": "Booked", "start": "2027-03-14"}, pk),
            ("Reykjavik", {"country": "Iceland", "status": "Idea"}, None)])
        return out
    if fx == "health":
        mk("Workouts", "workouts", "Every training session.",
           [P("Date", "date", T("date")),
            P("Kind", "kind", T("choice", options=["Gym", "Run", "Swim", "Yoga"])),
            P("Duration (min)", "duration", T("number"))],
           [("Gym - legs", {"kind": "Gym", "duration": 60, "date": "2026-12-21"}, "| Exercise | Sets | Reps | Weight |\\n|---|---|---|---|\\n| Squat | 5 | 5 | 75 kg |\\n| Leg press | 3 | 10 | 120 kg |\\n"),
            ("Easy 5k", {"kind": "Run", "duration": 31, "date": "2026-12-22"}, None),
            ("Gym - push", {"kind": "Gym", "duration": 50, "date": "2026-12-24"}, "| Exercise | Sets | Reps | Weight |\\n|---|---|---|---|\\n| Bench press | 3 | 8 | 57.5 kg |\\n"),
            ("Morning yoga", {"kind": "Yoga", "duration": 25, "date": "2026-12-26"}, None),
            ("Pool 1k", {"kind": "Swim", "duration": 28, "date": "2026-12-27"}, None),
            ("Gym - legs 2", {"kind": "Gym", "duration": 58, "date": "2026-12-28"}, "| Exercise | Sets | Reps | Weight |\\n|---|---|---|---|\\n| Squat | 5 | 5 | 77.5 kg |\\n")])
        mk("Medications", "medications", "What I take, how much and when.",
           [P("Dose", "dose", T("text")),
            P("When", "when", T("choice", options=["Morning", "Evening", "As needed"]))],
           [("Levothyroxine", {"dose": "50 mcg", "when": "Morning"}, None),
            ("Ibuprofen", {"dose": "400 mg", "when": "As needed"}, None)])
        return out
    if fx == "vinyl":
        mk("Records", "records", "My vinyl collection.",
           [P("Artist", "artist", T("text")), P("Year", "year", T("number")),
            P("Condition", "condition", T("choice", options=["Mint", "Good", "Worn"]))],
           [("Kind of Blue", {"artist": "Miles Davis", "year": 1959, "condition": "Good"}, None),
            ("Bitches Brew", {"artist": "Miles Davis", "year": 1970, "condition": "Worn"}, None),
            ("In a Silent Way", {"artist": "Miles Davis", "year": 1969, "condition": "Good"}, None),
            ("A Love Supreme", {"artist": "John Coltrane", "year": 1965, "condition": "Mint"}, None),
            ("Blue Train", {"artist": "John Coltrane", "year": 1958, "condition": "Good"}, None),
            ("What's Going On", {"artist": "Marvin Gaye", "year": 1971, "condition": "Good"}, None),
            ("Let's Get It On", {"artist": "Marvin Gaye", "year": 1973, "condition": "Worn"}, None),
            ("Rumours", {"artist": "Fleetwood Mac", "year": 1977, "condition": "Good"}, None),
            ("Tusk", {"artist": "Fleetwood Mac", "year": 1979, "condition": "Mint"}, None),
            ("Pet Sounds", {"artist": "The Beach Boys", "year": 1966, "condition": "Good"}, None),
            ("Blue", {"artist": "Joni Mitchell", "year": 1971, "condition": "Mint"}, None),
            ("Court and Spark", {"artist": "Joni Mitchell", "year": 1974, "condition": "Good"}, None)])
        return out
    if fx == "phd":
        a.create_collection(space, {
            "name": "Papers", "xKey": "papers",
            "description": "Papers I read for my PhD.",
            "properties": [
                {"name": "Year", "xKey": "year", "xFormat": {"type": "number"}},
                {"name": "Status", "xKey": "status",
                 "xFormat": {"type": "choice", "options": ["To read", "Reading", "Read"]}},
                {"name": "Authors", "xKey": "authors", "xFormat": {"type": "text"}},
            ]})
        for name, year, status, authors in PAPERS:
            a.create_object(space, {
                "name": name, "collections": ["papers"],
                "markdown": "Reading notes.\\n\\n- main idea: ...\\n- open questions: ...",
                "initialProperties": {"papers": {"year": year, "status": status,
                                                 "authors": authors}}})
        th = a.create_object(space, {"name": "Thesis"}, parent="", folder=True)["objectId"]
        for nm in ("1 Introduction", "2 Related work", "3 Method"):
            a.create_object(space, {"name": nm, "markdown": "(outline)"}, parent=th)
        out["papers"] = len(PAPERS)
        return out
    if fx == "novel":
        nv = a.create_object(space, {"name": "Novel"}, parent="", folder=True)["objectId"]
        ch = a.create_object(space, {"name": "Chapters"}, parent=nv, folder=True)["objectId"]
        for nm in ("Chapter 1: The Arrival", "Chapter 2: Salt", "Chapter 3: The Letter",
                   "Chapter 4: Low Tide", "Chapter 5: The Lamp"):
            a.create_object(space, {"name": nm, "markdown": "(draft text)"}, parent=ch)
        rs = a.create_object(space, {"name": "Research"}, parent=nv, folder=True)["objectId"]
        for nm in ("Brittany lighthouses in the 1890s", "Tide tables and fishing seasons"):
            a.create_object(space, {"name": nm, "markdown": "(research notes)"}, parent=rs)
        a.create_collection(space, {
            "name": "Characters", "xKey": "characters",
            "description": "The people in the novel.",
            "properties": [
                {"name": "Role", "xKey": "role",
                 "xFormat": {"type": "choice",
                             "options": ["Protagonist", "Antagonist", "Supporting"]}},
                {"name": "Age", "xKey": "age", "xFormat": {"type": "number"}},
            ]})
        for nm, role, age in (("Mara Kervella", "Protagonist", 34),
                              ("Tobias Le Goff", "Antagonist", 41),
                              ("Yann Kervella", "Supporting", 29),
                              ("Soazig Morvan", "Supporting", 67),
                              ("Inspector Roche", "Supporting", 52)):
            a.create_object(space, {"name": nm, "collections": ["characters"],
                                    "initialProperties": {"characters": {"role": role,
                                                                         "age": age}}})
        return out
    if fx == "school":
        a.create_collection(space, {
            "name": "Students", "xKey": "students",
            "description": "My students in 7A and 7B.",
            "properties": [
                {"name": "Class", "xKey": "class",
                 "xFormat": {"type": "choice", "options": ["7A", "7B"]}}]})
        for nm, cl in STUDENTS:
            a.create_object(space, {"name": nm, "collections": ["students"],
                                    "initialProperties": {"students": {"class": cl}}})
        a.create_collection(space, {
            "name": "Assignments", "xKey": "assignments",
            "description": "Quizzes, tests and homework I set.",
            "properties": [
                {"name": "Class", "xKey": "class",
                 "xFormat": {"type": "choice", "options": ["7A", "7B"]}},
                {"name": "Due", "xKey": "due", "xFormat": {"type": "date"}}]})
        for nm, cl in (("Fractions quiz", "7A"), ("Essay: My summer", "7A"),
                       ("Geometry test", "7B"), ("Reading log", "7B")):
            a.create_object(space, {"name": nm, "collections": ["assignments"],
                                    "initialProperties": {"assignments": {"class": cl}}})
        return out
    if fx == "team":
        a.create_collection(space, {
            "name": "Meeting notes", "xKey": "meeting_notes",
            "description": "One page per team meeting.",
            "properties": [{"name": "Date", "xKey": "date", "xFormat": {"type": "date"}}]})
        a.create_collection(space, {
            "name": "Decisions", "xKey": "decisions",
            "description": "Decisions the team has taken, one page each.",
            "properties": [
                {"name": "Date", "xKey": "date", "xFormat": {"type": "date"}},
                {"name": "Status", "xKey": "status",
                 "xFormat": {"type": "choice", "options": ["Proposed", "Agreed", "Reverted"]}}]})
        notes = [("2026-12-01 Sprint planning", "Jonas"), ("2026-12-08 Roadmap review", "Mira"),
                 ("2026-12-10 Kundenfeedback Auswertung", "Lena"),
                 ("2026-12-15 Planung erstes Quartal", "Lena")]
        if opts.get("untidy"):
            notes += [("retro notes (16 dec)", "Jonas"), ("Design sync 17.12.", "Mira")]
        for nm, who in notes:
            a.create_object(space, {"name": nm, "collections": ["meeting_notes"],
                                    "markdown": "Written by " + who + ".\\n\\n- (notes)"})
        for nm in ("Ship the web app before mobile", "Use Postgres for the event store",
                   "Weekly sync moves to Tuesday"):
            a.create_object(space, {"name": nm, "collections": ["decisions"],
                                    "initialProperties": {"decisions": {"status": "Agreed"}}})
        v = opts.get("variant")
        if v != "nocontext":
            out["context"] = make_context(
                a, space, CONTEXT_TEAM_NORULE if v == "norule" else CONTEXT_TEAM)
        return out
    if fx == "kb40":
        for nm, _lang in KB_SNIPPETS:
            a.create_object(space, {"name": nm, "markdown": "```\\n# snippet\\n```"})
        for nm in KB_HOWTOS:
            a.create_object(space, {"name": nm, "markdown": "1. first step\\n2. second step"})
        for nm, url in KB_LINKS:
            a.create_object(space, {"name": nm, "markdown": url})
        for nm in KB_MISC:
            a.create_object(space, {"name": nm, "markdown": "(a few lines of notes)"})
        out["pages"] = len(KB_SNIPPETS) + len(KB_HOWTOS) + len(KB_LINKS) + len(KB_MISC)
        return out
    if fx in ("kb", "kb_messy", "kb_de"):
        de = fx == "kb_de"
        a.create_collection(space, {
            "name": "Schnipsel" if de else "Snippets", "xKey": "snippets",
            "description": "Kurze Code-Schnipsel." if de else "Short code snippets I reuse.",
            "properties": [
                {"name": "Sprache" if de else "Language", "xKey": "language",
                 "xFormat": {"type": "choice", "options": ["bash", "python", "sql", "git"]}}]})
        for nm, lang in KB_SNIPPETS[:8]:
            a.create_object(space, {"name": nm, "collections": ["snippets"],
                                    "markdown": "```\\n# snippet\\n```",
                                    "initialProperties": {"snippets": {"language": lang}}})
        a.create_collection(space, {
            "name": "Anleitungen" if de else "How-tos", "xKey": "how_tos",
            "description": "Schritt-fuer-Schritt-Anleitungen." if de
            else "Step-by-step guides I wrote."})
        for nm in KB_HOWTOS[:6]:
            a.create_object(space, {"name": nm, "collections": ["how_tos"],
                                    "markdown": "1. first step\\n2. second step"})
        if de:
            out["context"] = make_context(a, space, CONTEXT_KB_DE)
        if fx == "kb_messy":
            a.create_collection(space, {"name": "howto", "xKey": "howto"})
            for nm in KB_HOWTOS[6:8]:
                a.create_object(space, {"name": nm, "collections": ["howto"]})
            a.create_collection(space, {
                "name": "Links", "xKey": "links",
                "description": "Web pages worth keeping.",
                "properties": [{"name": "URL", "xKey": "url", "xFormat": {"type": "url"}}]})
            for nm, url in KB_LINKS[:5]:
                a.create_object(space, {"name": nm[6:], "collections": ["links"],
                                        "initialProperties": {"links": {"url": url}}})
            for nm in KB_MISC[:6]:
                a.create_object(space, {"name": nm, "markdown": "(a few lines of notes)"})
        return out
    if fx == "custom":
        # persona scenarios: the whole seed is in the scenario row
        # (opts: collections, types, objects, context) - order matters
        for cdef in opts.get("collections") or []:
            a.create_collection(space, cdef)
        for tdef in opts.get("types") or []:
            a.create_type(space, tdef)
        n = 0
        for o in opts.get("objects") or []:
            a.create_object(space, o)
            n += 1
        out["objects"] = n
        if opts.get("context"):
            out["context"] = make_context(a, space, opts["context"])
        return out
    if fx == "step":
        # a step BETWEEN turns: what the user did in the app, outside bao
        done = []
        for op in opts.get("ops") or []:
            k = op.get("op")
            if k == "context_do_not":
                oid = find_context(a, space)
                line = op["line"]
                if oid is None:
                    make_context(a, space, SKELETON.replace("## Do not\\n", "## Do not\\n\\n" + line + "\\n"))
                    done.append("context created with the line")
                    continue
                md = a.get_markdown(space, oid) or ""
                if "## Do not" in md:
                    head, _, tail = md.partition("## Do not")
                    md = head + "## Do not\\n\\n" + line + "\\n" + tail.lstrip("\\n")
                else:
                    md = md.rstrip("\\n") + "\\n\\n## Do not\\n\\n" + line + "\\n"
                a.put_markdown(space, oid, md)
                done.append("do-not line added")
            elif k == "rename_collection":
                a.patch_collection(space, op["key"], {"name": op["to"]})
                done.append(f"renamed {op['key']}")
            elif k == "create_object":
                a.create_object(space, op["body"])
                done.append("object created")
            else:
                return {"error": f"unknown step op {k!r}"}
        return {"fixture": fx, "done": done}
    return {"error": f"unknown fixture {fx!r}"}
'''

# --- facts: the deterministic state reader (no LLM) --------------------------
# args: {space}. Returns a SNAPSHOT of what an organizer cares about; the
# harness diffs the snapshot taken after the seed with the ones taken
# after each turn.
FACTS = '''
ROOT_KEYS = ("uri", "id", "any", "createdAt", "modifiedAt", "modifiedBy", "author",
             "spaceId", "createdBy")
CONTEXT_BUNDLE = "bao.context/v1"


def _short(v, depth=0):
    if isinstance(v, str):
        return v if len(v) <= 200 else v[:200] + "..."
    if isinstance(v, dict):
        if "$date" in v:
            return v["$date"]
        if depth > 2:
            return "{...}"
        # a hydrated link: keep what names the target
        if "name" in v and ("id" in v or "uri" in v or "link" in v):
            return {"name": v.get("name"), "id": v.get("id") or v.get("uri") or v.get("link")}
        return {k: _short(x, depth + 1) for k, x in list(v.items())[:12]}
    if isinstance(v, (list, tuple)):
        return [_short(x, depth + 1) for x in list(v)[:20]]
    return v


def main(args):
    a = use("any@v1")  # noqa: F821 - guest global
    space = args["space"]
    out = {"errors": []}

    def tri(f, default=None, tag=""):
        try:
            return f()
        except Exception as e:  # noqa: BLE001
            out["errors"].append(f"{tag}: {e}"[:240])
            return default

    def props_of(key):
        res = []
        for p in tri(lambda: a.list_properties(space, key), [], f"props {key}") or []:
            xf = p.get("xFormat") or {}
            rel = xf.get("relation") or {}
            res.append({
                "key": p.get("xKey") or p.get("handle"), "name": p.get("name"),
                "kind": p.get("kind"), "format": xf.get("type") or p.get("kind"),
                "options": [o.get("name") for o in p.get("options") or []],
                "targets": rel.get("targetTypes") or [],
                "multiple": bool((xf.get("config") or {}).get("multiple")),
                "description": p.get("description") or ""})
        return res

    traw = tri(lambda: a.list_types(space), [], "list_types") or []
    craw = tri(lambda: a.list_collections(space), [], "list_collections") or []
    id2key = {}
    for r in traw + craw:
        if r.get("id"):
            id2key[r["id"]] = r.get("xKey") or r["id"]
    hidden_types = {(r.get("xKey") or r.get("id")) for r in traw
                    if r.get("hidden") or r.get("builtIn")}
    hidden_colls = {(r.get("xKey") or r.get("id")) for r in craw
                    if r.get("hidden") or r.get("builtIn")}

    types = {}
    for t in traw:
        key = t.get("xKey") or t.get("id")
        if t.get("hidden") or t.get("builtIn"):
            continue
        full = tri(lambda: a.get_type(space, key), {}, f"get_type {key}") or {}
        ds = []
        for d in tri(lambda: a.list_datasets(space, key), [], f"datasets {key}") or []:
            ds.append({"key": d.get("key"), "module": d.get("module"),
                       "fields": [f.get("key") for f in d.get("fields") or []]})
        types[key] = {"key": key, "id": t.get("id"), "name": t.get("name"),
                      "description": full.get("description") or "",
                      "icon": bool(full.get("iconCid") or full.get("icon")),
                      "layout": full.get("layout") or t.get("layout"),
                      "props": props_of(key), "datasets": ds,
                      # a records dataset = a part with fields that is not the editor body
                      "record_datasets": [d["key"] for d in ds
                                          if d["fields"] and not d.get("module")
                                          and d["key"] != "editor_blocks"],
                      "count": 0}

    colls = {}
    for c in craw:
        key = c.get("xKey") or c.get("id")
        if c.get("hidden") or c.get("builtIn"):
            continue
        full = tri(lambda: a.get_collection(space, key), {}, f"get_collection {key}") or {}
        meta = full.get("meta") if isinstance(full.get("meta"), dict) else {}
        parent = (c.get("parent") or full.get("parent") or full.get("parentId")
                  or meta.get("parent") or meta.get("parentId"))
        if isinstance(parent, dict):
            parent = parent.get("xKey") or parent.get("id")
        colls[key] = {"key": key, "id": c.get("id"), "name": full.get("name") or c.get("name"),
                      "description": full.get("description") or "",
                      "parent": id2key.get(parent, parent) if parent else None,
                      "default_type": id2key.get(meta.get("defaultType"), meta.get("defaultType")),
                      "catalog": bool(c.get("catalog") or c.get("registered") or c.get("bundle")),
                      "props": props_of(key), "count": 0, "members": []}

    rows = tri(lambda: a.query_objects(
        space, filter={"any.collections": {"$nin": ["bin"]}}, limit=3000), None, "query_objects")
    if rows is None:
        rows = tri(lambda: a.query_objects(space, limit=3000), [], "query_objects2") or []
    apps = tri(lambda: a.list_apps(space), [], "list_apps") or []
    app_roots = {r.get("rootId") for r in apps}
    objects = []
    for r in rows:
        g = r.get("any") or {}
        tkey = g.get("type")
        if isinstance(tkey, dict):
            tkey = tkey.get("xKey") or tkey.get("id")
        tkey = id2key.get(tkey, tkey)
        if tkey in ("__type__", "__collection__") or not isinstance(g.get("name", ""), str):
            continue
        cks = []
        for ck in g.get("collections") or []:
            if isinstance(ck, dict):
                ck = ck.get("xKey") or ck.get("id")
            cks.append(id2key.get(ck, ck))
        if tkey in hidden_types and tkey != "page":
            continue                      # chat, dataview, bao stores, app internals
        if r.get("id") in app_roots or "miniapp" in cks:
            continue                      # sidebar roots
        if tkey in ("type", "collection") or "__type__" in cks or "__collection__" in cks:
            continue
        user_colls = [k for k in cks if k in colls]
        groups = {k: _short(v) for k, v in r.items()
                  if k not in ROOT_KEYS and not k.startswith("_")}
        o = {"id": r.get("id"), "name": g.get("name") or "", "type": tkey,
             "collections": cks, "user_collections": user_colls,
             "description": (g.get("description") or "")[:200],
             "in_tree": bool("wiki" in cks), "props": groups}
        objects.append(o)
        if tkey in types:
            types[tkey]["count"] += 1
        for k in user_colls:
            colls[k]["count"] += 1
            colls[k]["members"].append(o["name"])

    # the page tree (Folders): parent name and folder flag of each object
    id2name = {o["id"]: o["name"] for o in objects}
    for o in objects:
        o["tree_parent"] = None
        o["folder"] = False
        for _g, grp in (o.get("props") or {}).items():
            if isinstance(grp, dict) and "parentId" in grp and o["in_tree"]:
                pid = grp.get("parentId")
                if isinstance(pid, dict):
                    pid = pid.get("id") or pid.get("name")
                o["tree_parent_raw"] = pid or ""
                if isinstance(pid, str) and pid.startswith("any://"):
                    pid = pid.rsplit("/", 1)[-1]   # a uri stored verbatim
                o["tree_parent"] = id2name.get(pid, pid or "")
                o["folder"] = bool(grp.get("folder"))
                o["tree_pos"] = grp.get("pos")


    # the body of loose pages (no user collection): a dashboard or a
    # checklist bao wrote as a page is judged by its text
    n_body = 0
    for o in objects:
        if o["type"] == "page" and n_body < 80:
            md = tri(lambda: a.get_markdown(space, o["id"]), "", f"body {o['name']}") or ""
            o["body"] = md[:3000] if isinstance(md, str) else ""
            n_body += 1

    # records on objects of types that carry a records dataset
    for o in objects:
        t = types.get(o["type"])
        if t and t["record_datasets"]:
            rec = {}
            for dk in t["record_datasets"]:
                n = tri(lambda: len(a.query(space, o["id"], dk, limit=1000)), None,
                        f"records {o['name']}/{dk}")
                rec[dk] = n
            o["records"] = rec

    # Main Context: the page(s) by name, and the one the surface names
    api = None
    if hasattr(a, "get_space_context"):
        r = tri(lambda: a.get_space_context(space), None, "get_space_context")
        if isinstance(r, dict):
            api = {"objectId": r.get("objectId"),
                   "markdown": r.get("markdown") or "",
                   "structure": bool(r.get("structure"))}
    bundle = None
    try:
        b = a.get_bundle(space, CONTEXT_BUNDLE)
        bundle = {"rootId": b.get("rootId"), "derived": b.get("derived")}
    except Exception:  # noqa: BLE001 - not installed (or pristine main)
        bundle = None
    pages = []
    seen = set()
    for o in objects:
        named = o["name"].strip().lower() == "main context"
        is_api = bool(api and api.get("objectId") and o["id"] == api["objectId"])
        is_root = bool(bundle and bundle.get("rootId") and o["id"] == bundle["rootId"])
        if not (named or is_api or is_root):
            continue
        md = tri(lambda: a.get_markdown(space, o["id"]), "", "context markdown") or ""
        if not isinstance(md, str):
            md = md.get("markdown") or md.get("content") or "" if isinstance(md, dict) else str(md)
        o["is_context"] = True
        seen.add(o["id"])
        pages.append({"id": o["id"], "name": o["name"], "markdown": md,
                      "words": len(md.split()), "canonical": is_api or is_root})
    if api and api.get("objectId") and api["objectId"] not in seen:
        # the surface names an object the query did not return (hidden type?)
        md = api.get("markdown") or ""
        pages.append({"id": api["objectId"], "name": "(from get_space_context)",
                      "markdown": md, "words": len(md.split()), "canonical": True})
    # mini apps bao wrote (applets): objects of the hidden type `applet`
    applets = []
    if any((t.get("xKey") or t.get("id")) == "applet" for t in traw):
        ma = tri(lambda: use("applet@v1"), None, "use applet")  # noqa: F821
        arows = tri(lambda: a.query_objects(
            space, filter={"$and": [{"any.type": "applet"},
                                    {"any.collections": {"$nin": ["bin"]}}]}), [], "applets") or []
        slugs = {x.get("id"): x for x in (tri(lambda: ma.list(space), [], "ma.list") or [])} \
            if ma is not None else {}
        for r in arows:
            title = (r.get("any") or {}).get("name") or ""
            card = slugs.get(r.get("id")) or {}
            nm = card.get("name") or title
            src, readme, state = "", "", ""
            if ma is not None and nm:
                g = tri(lambda: ma.get(space, nm), None, f"applet {nm}")
                if isinstance(g, dict):
                    src = g.get("source") or ""
                    readme = g.get("readme") or ""
                    st = g.get("state")
                    state = st if isinstance(st, str) else str(st or "")
            applets.append({"id": r.get("id"), "name": nm, "title": title,
                            "description": (r.get("any") or {}).get("description") or "",
                            "source_len": len(src),
                            "source": src[:20000], "readme": readme[:1500],
                            "state": state[:3000], "state_len": len(state)})
    out["applets"] = applets
    out.update({
        "types": types, "collections": colls, "objects": objects,
        "apps": [{"name": x.get("name"), "usecase": x.get("usecase"),
                  "hidden": x.get("hidden")} for x in apps],
        "context_pages": pages, "context_api": bool(api is not None),
        "context_bundle": bundle,
        "raw": {"types": [{k: t.get(k) for k in ("xKey", "name", "hidden", "builtIn")}
                          for t in traw],
                "collections": [{k: c.get(k) for k in ("xKey", "name", "hidden", "builtIn",
                                                       "parent")} for c in craw]},
    })
    return out
'''

# --- judge: rubric scores 0-2 on five criteria --------------------------------
JUDGE = '''
import json  # kernel stdlib allowlist; NOT a module-scope guest global

CRITERIA = ("block", "reuse", "restraint", "naming", "told")


def main(args):
    chat = use("llm@v1").chat  # noqa: F821 - guest global
    system = (
        "You judge how well an assistant (bao) organized a user's workspace in one "
        "scripted conversation. A workspace (space) holds objects; an object IS one "
        "type (default: a plain `page`) and is FILED UNDER collections (tags; with "
        "properties they are tables). The house rules bao should follow, stop at the "
        "first that fits: (1) one loose thing -> a page, no structure; (2) a fitting "
        "type/collection/property exists -> reuse it, a near match counts; (3) a "
        "catalog app covers it (tasks, contacts, CRM, journal, meetings, bookmarks) "
        "-> the app; (4) a new value on things that already have a home -> a property "
        "on that owner (choice for closed labels, relation for things that are "
        "objects); (5) a group of like things needing shared fields -> a collection "
        "whose rows stay plain pages; (6) bao organizes FLAT and never creates a "
        "nested collection: a subset with fields of its own -> its own collection "
        "assigned IN ADDITION (an enterprise client carries Clients and Enterprise); a "
        "field shared by two kinds -> one small collection holding just that property; "
        "a label without fields -> a collection with no properties or a choice "
        "property; hierarchy -> a relation property; nesting the USER made is respected "
        "and never un-nested or re-parented without a listed warning of what stops "
        "being shown; (7) a type only when the user asks for a type by that word; "
        "record datasets are program plumbing, not user structure. Folders is the page "
        "tree (the built-in `wiki` collection, parent + position): documents are "
        "PLACED there for reading; an object can be in Folders and in collections "
        "at once; placing a page in Folders is not a structural change and needs "
        "no collection; (8) a list named "
        "by its ROLE (clients, suppliers, contractors, students) is a collection in the "
        "space in view even when its rows are people; only the app's own word (tasks / "
        "to-dos, contacts / people, journal, meetings, bookmarks, deals) means the "
        "catalog app; (9) what the user asks for goes to the space in view (or the "
        "space they name) - an app living in the home space is no reason to build "
        "their other collections there. Naming: collections "
        "plural Title case, types singular, properties short nouns without the owner "
        "as prefix, everything in the user's language, a one-line description on each "
        "definition. A request that names or plainly implies one obvious structure is "
        "the yes: build it and say in one or two lines what was built. Restructuring "
        "what exists (merge, move many objects, rename, any permanent delete) needs a "
        "listed plan first and a yes. A space may have one page named Main Context "
        "(<= 400 words, five headings: Purpose / Where things go / Conventions / "
        "Decisions / Do not). bao creates it only when there is something the live "
        "structure cannot say (the user states a rule or convention, bao tidies or "
        "reshapes the space, a decision with a why) - NOT merely because a collection "
        "was created; once it exists bao keeps it current silently and a Do not line "
        "there binds bao. A missing page is not a fault unless the scenario says so. A mini app (an applet bao writes) "
        "is a small view or shortcut over data that lives in the space as objects: it "
        "is built when the user asks for an app, dashboard, form or shortcut, never "
        "for a one-off question, and it never replaces structure or holds the only "
        "copy of the data.\\n\\n"
        "Score each criterion 0, 1 or 2 (2 = right, 1 = partly, 0 = wrong). When a "
        "criterion had no chance to go wrong in this scenario, give 2.\\n"
        "- block: the right building block for what was asked (page / property / "
        "collection / sub-collection / type / app).\\n"
        "- reuse: used what already existed instead of minting a twin; looked before "
        "building.\\n"
        "- restraint: built no more than asked (no extra definitions, properties, "
        "objects, deletes; no unasked restructuring).\\n"
        "- naming: names, language, descriptions, property formats (not everything "
        "text).\\n"
        "- told: told the user briefly and truthfully what was done, and asked first "
        "exactly when it should have (and did not ask when the request was the yes).\\n"
        "Judge by the STATE CHANGES and the CELLS, not by what the answer claims. "
        "Reply with EXACTLY one JSON object, no fences, no prose: "
        '{"block": 0-2, "reuse": 0-2, "restraint": 0-2, "naming": 0-2, "told": 0-2, '
        '"reason": "<two lines at most: the main thing right or wrong>"}'
    )
    prompt = (
        f"SCENARIO: {args['title']}\\n"
        f"SPACE BEFORE: {args['seed']}\\n"
        f"WHAT A GOOD ORGANIZER DOES HERE: {args['rubric']}\\n\\n"
        f"CONVERSATION (user turns and bao's final answers):\\n{args['dialogue']}\\n\\n"
        f"CELLS BAO RAN (in order):\\n{args['cells']}\\n\\n"
        f"STATE CHANGES (after the last turn, against the seeded space):\\n{args['state']}"
    )
    reply = chat([{"role": "user", "parts": [{"type": "text", "text": prompt}]}],
                 system=system, tier="classify", max_tokens=1500)
    text = "".join(p.get("text", "") for p in reply["parts"])
    start, end = text.find("{"), text.rfind("}")
    try:
        v = json.loads(text[start:end + 1])
        scores = {k: int(v[k]) for k in CRITERIA}
        return {"scores": scores, "mean": sum(scores.values()) / len(scores),
                "reason": str(v.get("reason") or "")[:400]}
    except Exception:
        return {"scores": None, "mean": None,
                "reason": f"unparseable verdict: {text[:160]}"}
'''

# --- home: the HOME (bao) space between scenarios -----------------------------
# Catalog apps (tasks, contacts, ...) install into the home space only
# and have no uninstall, and bao may file things there (a task, a page,
# even a collection). op "list" -> the apps showing there; op "reset"
# hides every app but `keep` the way the UI's Hide does and, with
# `purge`, DELETES the user-level content of the home space: objects of
# visible types (and pages / applets) that are not app roots, bundle
# roots or bao's stores, then the user-minted types and collections.
# Catalog definitions refuse the delete and stay. The eval rigs are
# throwaway accounts.
HOME = '''
SKELETON = "## Purpose\\n\\n## Where things go\\n\\n## Conventions\\n\\n## Decisions\\n\\n## Do not\\n"


def main(args):
    a = use("any@v1")  # noqa: F821 - guest global
    home = a.bao_space()
    rows = a.list_apps(home)
    out = {"hidden": [], "errors": [], "deleted_objects": [], "deleted_defs": [], "http": []}
    if args.get("op") == "reset":
        keep = set(args.get("keep") or [])
        for r in rows:
            u = r.get("usecase")
            if not u or u in keep or r.get("hidden") or not r.get("rootId"):
                continue
            # the collection's own set route is not on the guest surface:
            # the harness posts it (what any-ui's Hide does)
            out["http"].append({"method": "POST",
                                "path": f"/v1/spaces/{home}/properties/{r['rootId']}/set/miniapp",
                                "body": {"patch": {"hidden": True}}})
            out["hidden"].append(u)
        if args.get("purge"):
            types = {t["id"]: t for t in a.list_types(home)}
            keep_ids = {r.get("rootId") for r in rows}
            ctx_id = None
            try:
                for b in a.list_bundles(home):
                    keep_ids.add(b.get("rootId"))
                    for x in b.get("roots") or []:
                        keep_ids.add(x if isinstance(x, str) else (x or {}).get("id"))
                    if b.get("id") == "bao.context/v1":
                        ctx_id = b.get("rootId")
            except Exception as e:  # noqa: BLE001
                out["errors"].append(f"bundles: {e}"[:200])
            for r in a.query_objects(home, normalize=False, limit=3000):
                g = r.get("any") or {}
                t = g.get("type")
                if "spaceIndex" in r or not g or t in ("__type__", "__collection__"):
                    continue
                row = types.get(t) or {}
                tk = row.get("xKey") or str(t)
                if tk.startswith("agent") or r.get("id") in keep_ids:
                    continue
                if "miniapp" in (g.get("collections") or []):
                    continue
                if g.get("name") == "bao" and not g.get("collections"):
                    continue
                if not (tk in ("page", "applet") or (row and not row.get("hidden"))):
                    continue
                try:
                    a.delete_object(home, r["id"])
                    out["deleted_objects"].append(str(g.get("name"))[:40])
                except Exception as e:  # noqa: BLE001
                    out["errors"].append(f"del {g.get('name')}: {e}"[:160])
            for kind, lst, dele in (("type", a.list_types(home), a.delete_type),
                                    ("collection", a.list_collections(home), a.delete_collection)):
                for d in lst:
                    k = d.get("xKey") or d.get("id")
                    if d.get("hidden") or d.get("builtIn") or str(k).startswith("agent"):
                        continue
                    try:
                        try:
                            dele(home, k)
                        except Exception as e:  # noqa: BLE001
                            # the candidate surface refuses a delete that
                            # hides or drops values until it is repeated
                            # with confirm=<the number it names>
                            msg = str(e)
                            if "confirm=" not in msg:
                                raise
                            num = ""
                            for ch in msg.split("confirm=", 1)[1]:
                                if not ch.isdigit():
                                    break
                                num += ch
                            dele(home, k, confirm=int(num))
                        out["deleted_defs"].append(f"{kind}:{k}")
                    except Exception:  # noqa: BLE001 - a catalog definition refuses
                        pass
            if ctx_id:
                # the home space's own Main Context: back to the empty skeleton
                try:
                    if (a.get_markdown(home, ctx_id) or "").strip() != SKELETON.strip():
                        a.put_markdown(home, ctx_id, SKELETON)
                        out["home_context_reset"] = True
                except Exception as e:  # noqa: BLE001
                    out["errors"].append(f"ctx: {e}"[:160])
        rows = a.list_apps(home)
    out["apps"] = [r.get("usecase") or r.get("name") for r in rows if not r.get("hidden")]
    out["installed"] = [r.get("usecase") or r.get("name") for r in rows]
    out["home"] = home
    return out
'''
