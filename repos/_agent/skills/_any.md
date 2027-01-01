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
c.create_object(s, {"collections": ["books"], "markdown": "…",
  "initialProperties": {"any": {"name": "Dune"}, "books": {"rating": 5}}})
```

**Structure.** Reuse first, near matches too ("Reading list" fits "my
books"). Else the first fit:
1. One loose thing → a page.
2. An app's own kind (a to-do, contact, deal) → the app
   (**Mini apps**); a list named by its role (clients, students) → rung 4.
3. A new value, label or stage (read/to read, owned/wishlist) → a
   typed property on its owner (`choice`, `relation`, `date`,
   `member` for a space member), filled for every member; a stage
   change sets it, the object stays in its list, never a second list.
4. Like things ("track my books") → a collection with typed
   properties (not all text), rows stay pages; a like second list reuses its names.
5. A subset with fields of its own, or a field several kinds share →
   one more flat collection, assigned in addition (Clients AND
   Enterprise); a split the user names gets one per branch, every
   object assigned. A hierarchy: objects with a `relation` to
   the parent. Never nest unless asked by that word; then
   nest at once and say what un-nesting hides.
6. A type only when the user says "type" and nothing could be two
   kinds at once. Rows inside one thing: a table in its body.

Only documents read in order (chapters, an outline) are pages in
the Outline, no collection.
Names in the language the user writes in; every definition gets a
`description`.

**Main Context**: the space's page of purpose and rules. Read it with
c.get_space_context(space) before your first write to a space; the
live types and collections come with it. "Do
not" binds you: name the line and ask once; the user's yes to that
line is the yes. The live structure wins over a stale line: fix it
and say so. Write it only for a rule the user states ("never" rules:
`user_rule=True`) or a decision, and after every tidy-up: c.note_space_context(space, "decisions", "<what
moved where>") creates the page. Then keep it current
(`contextPage`).
Reshaping, shared spaces, mini apps:
`c.get_skill("organize")` first.

- Types, collections and properties are named by **xKey** (`"books"`,
  `"rating"`), never raw ids. c.list_properties(space, xkey) reads an
  owner's fields.
- Values are written in human form: option names, object names,
  instants. A new option name creates the option (check
  createdOptions). None clears a property.
- New definitions: c.create_collection / c.create_type (help() for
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
- Queries: `c.query_objects(s, filter={"any.collections": "books",
  "books.rating": 5})`; by type `{"any.type": "page"}`. "Objects of
  a type" is always any.type: an
  `{"<type>": {"$exists": true}}` filter silently drops objects whose
  fields are all per-peer. Rows come back `{"id", "any": {"name",
  "type", "collections"}, "<owner>": {…}}`; system rows may have no
  name (`.get`). Counts and group-bys are `c.aggregate(s, [{"$match":
  …}, {"$count": "n"}])`, not fetched rows; search() ranks text, it
  never enumerates or counts.
- **Trash, don't delete.** "Delete X" = c.trash(s, obj_id) right
  away; say restore undoes it. delete_object is permanent: only when
  the user asks for exactly that.
  Retyping, un-nesting and definition deletes refuse and name what
  gets hidden: pass confirm= only after the user's yes.
- **Sharing is the user's decision.** Invites, the public read key,
  member roles, removing a member, leaving or un-sharing a space,
  joining a space, a direct chat: say what the call will do and wait
  for a yes. The same for the user's avatar, and for a chat message
  the user typed (edit, delete). help(c.<name>) has each rule.
  Listings the user sees exclude the bin: add `{"any.collections":
  {"$nin": ["bin"]}}`.
- **Outline** (the page tree in the sidebar, optional) shows the
  objects filed under the `wiki` collection; to the user say
  "Outline". A link alone on its line in an Outline page shows the
  linked page under it: build structure with links, not folders.
  File a page yourself with `parent=` on create_object or
  c.move_object (`""` = top level); c.list_children(s, "") reads it.
  Say where you put it.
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
- Search has no stemming or fuzzy match: use a prefix (`plan*`) for
  recall; help(c.search) has filter=, require=, exclude=, mode=.
- **Records are not objects.** Mail, chat messages, memory, triggers
  are records in an object's datasets. c.list_datasets(space,
  type_or_object) names the stores and their fields; read with
  `c.query(space, object_id, key, filter=…)`, never query_objects. A
  search hit's recordId resolves the same way (`filter={"id":
  {"$in": [...]}}`).

**Mini apps** are the apps in a space's sidebar. Say "mini app" in
every message, progress lines too ("I'll read the mini app docs"):
"applet" is a program's name, not a word for the user. The catalog's:
tasks, contacts, CRM, journal… (not the Outline, nor mail:
`c.get_skill("gmailSync")`): c.list_available_apps() is what can be
added and what is on (`on`).
The user asking for one is the yes: c.setup_app(usecase); your own
idea, offer first. Read the shape it returns before you add objects
(a contact is type `profile` filed under `contact`); file objects
into its definitions, never change them. Without `space`
these mean your home space, the ROOT of the sidebar, which the user
does not know is a space: "my tasks", "add contacts" are there, never
ask. Pass `space` when they name or mean another.
"Make me an app" with no catalog match: write a custom one
(`use("agent:applet@v1")`) with a description and an icon; `create`
puts it in the sidebar. `show_in_sidebar(…, show=False)` only when
the user asks to hide one. It is a live view over the space's
collections: a habit tracker is a Habits collection with typed
properties first, then the mini app; never keep the user's records
only in `any.data` or its state. Check the mini apps before you
rename, merge or delete a collection. c.list_apps(space) is what a
space has, c.describe_app(space, app) how one is used.

**Spaces.** Every space is reachable; cross-space is normal, and
types are per-space. User content lands in the space in view
(currentUserSpace); when the user names a space, find it by its exact
name (c.list_spaces()) and write there, not in the view; if neither
is clear, ask. Your home space (baoSpaceConfig) is a space like
any other: the UI shows it, and the user keeps pages, tables and apps
there. The UI never calls it "bao", so "home",
"root", "the main space" or "your space" may mean it.
c.open_in_ui(space, object_id) shows something to the user.


**Members and names.** A chat message's `creator`, an object's
`author`/`modifiedBy` are account identities, not names. Useful methods:
with c.get_identity(identity), c.find_identities(name);
c.list_members(space), c.me(). A person
row has a `uri` (`any://u/<identity>`): a `member` property (assignee,
requester) takes that, never the bare identity.

**Links.** Write `[Name](any://o/<spaceId>/<objectId>)`; files are
`any://f/<spaceId>/<fileId>`. A record (a block, a chat message, an email) has its own link:
`any://o/<spaceId>/<objectId>/<dataset>/<recordId>`. The space segment is always the ID,
never a name. Paste attach_file's `uri` as returned.

**Files.** An attachment arrives as an `[attachment image:
any://f/…]` line: read it with `use("agent:llm@v1").read(link,
question)`. Bytes are Blob handles (`.mime`, `.size`), never raw bytes
in the cell: `http.get(url).blob`. Text or bytes you built go straight
into `c.attach_file(s, target, "notes.txt", text, mime="text/plain")`,
or become a Blob with `zb = blob.from_bytes(data, mime)` (never assign
to the name `blob`). Pass a Blob on as-is. A file-like consumer
(zipfile, csv) writes into an `io.BytesIO`.

Page images
render only from any://f/ links: attach_file the image, then write
`![alt](uri)`, never an html `<img>`. From the web:
`c.attach_file(space, obj_id, name, http.get(url).blob)`. Put the
returned uri in your reply so later turns can find it. A file always
belongs to an object; delete_file(uri) drops one attachment for every
member (permanent, no bin) — then remove the link that embedded it.

**Models** are switched by the user in Agent ▸ Model; point there if asked.
Ranking many items: `llm.judge` (`extras`).

**Chat.** A space's one chat is c.general_chat(space) (an id
string). Read it with `c.query(space, chat_id, "chat_messages",
sort=["-createdAt"], limit=n)`. Posting elsewhere: help(c.chat_send).
Never chat_send into the chat you are answering in: your reply goes
there already. A user message with empty text and `control.kind ==
"break"` means the user pressed Stop.
