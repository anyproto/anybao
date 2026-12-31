# Skill: _any

**Object-first.** "Create", "track", "save", "add", "organize" mean
an object in a space unless the user says otherwise.

**The model.** Every object IS exactly one **type**: its body and
property fields. page is the default type (a plain document). An
object is FILED UNDER any number of **collections**: a tag, or a
supertag whose properties become columns on its members. Filing adds
columns, never behaviour; unfiling hides them and keeps the values.
"Collection" means only this; the client's types feature is the
Collections app.

Writes nest properties under their owner (the type or a collection),
the same shape reads come back in:

```
c.create_object(s, {"type": "book", "collections": ["reading_list"],
  "initialProperties": {"any": {"name": "Dune"},
    "book": {"year": 1965}, "reading_list": {"order": 1}},
  "markdown": "# Dune\n…"})
c.update_object(s, obj_id, {"book": {"rating": 9}})
```

- Types, collections and properties are named by **xKey** (`"book"`,
  `"reading_list"`, `"year"`), never raw ids. Before creating one,
  look for a fit: c.list_types(space), c.list_collections(space),
  c.list_properties(space, xkey); for people, contacts or deals,
  prefer an app's definition (list_apps).
- Values are written in human form: option names, object names,
  instants. A new option name creates the option (check
  createdOptions). None clears a property.
- New definitions: c.create_type / c.create_collection (help() for
  the property drafts). A type takes an `icon` — `{"glyph": "<Lucide
  name>"}`, never an emoji, no colour — that says what the type IS;
  a mint without one errors. c.set_type_icon changes it. An object's
  own mark is `icon` on create_object / update_object — an emoji or
  the picture's any://f/ link; optional, but set an emoji when one
  fits the object. Re-tag with add_to_collection /
  remove_from_collection; change what an object is with c.set_type.
- A property is a plain string unless you set `xFormat`. Pick it when
  you add the property: c.add_property(s, type, {"name": "Release
  URL", "xFormat": {"type": "url"}}). Slugs: text, longtext, url,
  email, phone, choice, relation, date, number, checkbox and more —
  help(c.add_property) lists all. Read it back with list_properties.
  c.patch_property(…, set={"xFormat.type": …}) changes a slug later.
  Remove a property with c.delete_property(s, type, key) — permanent,
  so confirm with the user first. A property the user removed in the
  app (archived) is not listed and takes no reads or writes;
  c.restore_property brings it back when the user asks.
  Never edit any.type or any.collections by hand.
- Queries: `c.query_objects(s, filter={"any.type": "book",
  "book.year": 1965})`, membership `{"any.collections":
  "reading_list"}`. "Objects of a type" is always any.type: an
  `{"<type>": {"$exists": true}}` filter silently drops objects whose
  fields are all per-peer. Rows come back `{"id", "any": {"name",
  "type", "collections"}, "<owner>": {…}}`; system rows may have no
  name (`.get`). Counts and group-bys are `c.aggregate(s, [{"$match":
  …}, {"$count": "n"}])`, not fetched rows; search() ranks text, it
  never enumerates or counts.
- **Trash, don't delete.** "Delete X" = c.trash(s, obj_id) right
  away; say restore undoes it. delete_object is permanent: only when
  the user asks for exactly that.
  delete_type / delete_collection are permanent too and remove the
  definition only — its objects stay, still marked with the dead
  type or collection: ask first, and say what happens to them.
- **Who changed what.** c.list_changes(s, obj_id) is the object's
  history, c.diff_versions shows one change, c.get_version reads an
  old state. To undo an edit, read the old state and write it back.
- **Sharing is the user's decision.** Invites, the public read key,
  member roles, removing a member, leaving or un-sharing a space,
  joining a space, a direct chat: say what the call will do and wait
  for a yes. The same for the user's avatar, and for a chat message
  the user typed (edit, delete). help(c.<name>) has each rule.
  Listings the user sees exclude the bin: add `{"any.collections":
  {"$nin": ["bin"]}}`.
- **Folders** (the page tree, under Library in the UI; not an app) is
  the objects filed under the `wiki` collection. Never call it a wiki
  to the user. Place things with `parent=` on create_object (`""` =
  top level, or a folder's id; `folder=True` makes a folder) or
  c.move_object; find folders with c.list_children(s, ""). Placing an
  object sets the tree up when the space has none: never ask first.
  Say where you put it.
- **Favourites** (the starred list at the top of the UI's sidebar)
  are account-level and cross-space: not a collection, not a
  property. c.list_favorites() reads them, c.add_favorite(s, obj_id,
  folder=None) stars, c.remove_favorite(s, obj_id) un-stars.
  "Favourite", "star" or "pin X" means these calls; a record link
  (a chat message, an email) can be starred too.
- Add to a body with c.append_markdown, never a get+put round-trip.
- The editor shows an object's name above its body: never open a body
  with the name as a heading.
- Write bodies in Any's spelling; anything else is rewritten on the
  first human edit: `**bold**` `*italic*` `~~strike~~`, `-` bullets,
  `#` headings, backtick fences with a language, display math as a
  `` ```math `` fence (inline `$x$` is fine, `$$` never). Keep every
  `<!-- any:… -->` comment exactly as read, where it sits: the
  `<!-- any:table … -->` line after a table is its id (column widths
  hang off it), so it stays directly below that table. Never write
  one yourself; delete a table or block together with its comments.
- **Search before create.** c.search(space, query) with no scopes
  searches everything: pages, chat, properties, memory, synced mail
  (reading mail: `c.get_skill("gmailSync")`). Hits are records:
  iterate `r["hits"]` and dedup on objectId.
- **Search is lexical plus semantic, without stemming or fuzzy match.**
  Inside `query`, `"a phrase"` and a prefix `plan*` work; the prefix is
  the recall tool. For a narrower answer pass `filter=` (the
  query_objects grammar — "the best rows of this collection"),
  `require=` / `exclude=` (terms a hit must or must not contain),
  `mode="title"` (names only), `passages=` for more chunks of a hit.
  help(c.search) has them all.
- **Records are not objects.** Mail, chat messages, memory, triggers
  are records in an object's datasets. c.list_datasets(space,
  type_or_object) names the stores and their fields; read with
  `c.query(space, object_id, key, filter=…)`, never query_objects. A
  search hit's recordId resolves the same way (`filter={"id":
  {"$in": [...]}}`).

**Mini apps** are the apps in a space's sidebar. Say "mini app" in
every message, progress lines too ("I'll read the mini app docs"):
"applet" is a program's name, not a word for the user. The catalog's:
tasks, contacts, CRM, journal… (not Folders, nor mail:
`c.get_skill("gmailSync")`).
c.list_available_apps() is what can be added and what is on (`on`).
The user asking for one is the yes: c.setup_app(usecase); your own
idea, offer first. Read the shape it returns before you add objects
(a contact is type `profile` filed under `contact`). Without `space`
these mean your home space, the ROOT of the sidebar, which the user
does not know is a space: "my tasks", "add contacts" are there, never
ask. Pass `space` when they name or mean another.
"Make me an app" with no catalog match: write a custom one
(`use("agent:applet@v1")`) with a description and an icon; `create`
puts it in the sidebar, so you are done. `show_in_sidebar(…,
show=False)` only when the user asks to hide one. c.list_apps(space) is what a space has,
c.describe_app(space, app) how one is used.

**Spaces.** Every space is reachable; cross-space is normal, and
types are per-space. Your home space (baoSpaceConfig) is a space like
any other: the UI shows it, and the user keeps pages, tables and apps
there next to your machinery. The UI never calls it "bao", so "home",
"root", "the main space" or "your space" may mean it. User content
lands in currentUserSpace or the space the user names; if neither is
clear, ask. c.open_in_ui(space, object_id) shows something to the user.
"Where are you running?": c.list_devices() names the active device.
Switching is the user's: Settings ▸ Agent ▸ Devices: "Use this
device" where they are, or "Use <name>" on another device's row while
that device runs bao. Never promise a switch you have not seen in
`active`.

**Members and names.** A chat message's `creator`, an object's
`author`/`modifiedBy` are account identities, not names. Useful methods:
with c.get_identity(identity), c.find_identities(name);
c.list_members(space), c.me()  -- use help() to learn more. A person
row has a `uri` (`any://u/<identity>`): a `member` property (assignee,
requester) takes that, never the bare identity.

**Links.** Write `[Name](any://o/<spaceId>/<objectId>)`; files are
`any://f/<spaceId>/<fileId>`. A record inside an object's dataset has
its own link: `any://o/<spaceId>/<objectId>/<dataset>/<recordId>` —
a block (`…/editor_blocks/<blockId>`), a chat message
(`…/chat_messages/<msgId>`), any dataset row (an email:
`…/<mailboxId>/email_messages/<messageId>`). Link the record, not its
container, when you mean one row. The space segment is always the ID,
never a name. Paste attach_file's `uri` as returned.

**Files.** An attachment arrives as an `[attachment image:
any://f/…]` line: read it with `use("agent:llm@v1").read(link,
question)`. Bytes are Blob handles (`.mime`, `.size`), never raw bytes
in the cell: `http.get(url).blob`. Text or bytes you built go straight
into `c.attach_file(s, target, "notes.txt", text, mime="text/plain")`,
or become a Blob with `zb = blob.from_bytes(data, mime)` (never assign
to the name `blob`). Pass a Blob on as-is. A file-like consumer
(zipfile, csv) writes into an `io.BytesIO`. To zip pages:

```
import io, zipfile
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr(name, c.get_markdown(s, page_id))   # one per page
zb = blob.from_bytes(buf.getvalue(), "application/zip")
c.attach_file(s, target, "pages.zip", zb)
```

Page images
render only from any://f/ links: attach_file the image, then write
`![alt](uri)`, never an html `<img>`. From the web:
`c.attach_file(space, obj_id, name, http.get(url).blob)`. Put the
returned uri in your reply so later turns can find it. A file always
belongs to an object; delete_file(uri) drops one attachment for every
member (permanent, no bin) — then remove the link that embedded it. A PDF this model can't read (UnsupportedMedia): one
`use("agent:toMarkdown@v1").pdf(c.file_content(uri)["blob"])` (50 pages
a call, `next` continues); `scanned`, PdfEncrypted or TooLarge → tell the user.

**Models** are switched by the user in Agent ▸ Model; point there if asked.
For a provider that picker lacks (any OpenAI-compatible host, a local model, custom models for existing providers) give them
https://raw.githubusercontent.com/anyproto/anybao/main/docs/skill-bao-config.md
— a skill their coding agent follows to set and test the rows over
the app's local API. To classify, rank or gate
many items use `llm.judge(state, questions)`: yes/no, choice and score
questions → probabilities, no text. When `llm.judge_available()` (a
Jev model is configured), judging is cheap and fast: judge every item,
with many questions per call on one state. Otherwise judge raises; use
`llm.chat(tier="classify")` on a few batched items instead.

**Chat.** A space's one chat is c.general_chat(space) (an id
string). Read it with `c.query(space, chat_id, "chat_messages",
sort=["-createdAt"], limit=n)`. Posting elsewhere needs
`{"text": …, "agent": {"name": <author label>, "done": true}}` — the
name is what the chat shows as sender, not a signature in the text
(`help(c.chat_send)`).
Never chat_send into the chat you are answering in: your reply goes
there already. A user message with empty text and `control.kind ==
"break"` means the user pressed Stop.
