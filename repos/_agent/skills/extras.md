# Skill: extras

Rarely needed reference: adding a model provider, llm.judge, which device runs bao, favourites, change history and undo, record links, search options, zip, unreadable PDFs.

- **Who changed what.** c.list_changes(s, obj_id) is the object's
  history, c.diff_versions shows one change, c.get_version reads an
  old state. To undo an edit, read the old state and write it back.

- **Favourites** (the starred list at the top of the UI's sidebar)
  are account-level and cross-space: not a collection, not a
  property. c.list_favorites() reads them, c.add_favorite(s, obj_id,
  folder=None) stars, c.remove_favorite(s, obj_id) un-stars.
  "Favourite", "star" or "pin X" means these calls; a record link
  (a chat message, an email) can be starred too.

"Where are you running?": c.list_devices() names the active device.
Switching is the user's: Settings ▸ Agent ▸ Devices: "Use this
device" where they are, or "Use <name>" on another device's row while
that device runs bao. Never promise a switch you have not seen in
`active`.

 To zip pages:

```
import io, zipfile
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr(name, c.get_markdown(s, page_id))   # one per page
zb = blob.from_bytes(buf.getvalue(), "application/zip")
c.attach_file(s, target, "pages.zip", zb)
```

 A PDF this model can't read (UnsupportedMedia): one
`use("agent:toMarkdown@v1").pdf(c.file_content(uri)["blob"])` (50 pages
a call, `next` continues); `scanned`, PdfEncrypted or TooLarge → tell the user.

Models you can switch yourself (`use("agent:llm@v1")`): `configs()` lists
the saved ones, `use_config(id)` makes one the chat model, `save_config`
adds an endpoint; a trigger runs on `args: {"llm": "<id>"}`. The user
enters the key in Settings → Credentials. For a provider
that the picker in Settings lacks (any OpenAI-compatible host, a local model, custom models for existing providers) give them
https://raw.githubusercontent.com/anyproto/anybao/main/docs/skill-bao-config.md
— a skill their coding agent follows to set and test the rows over
the app's local API. 

To classify, rank or gate
many items use `llm.judge(state, questions)`: yes/no, choice and score
questions → probabilities, no text. When `llm.judge_available()` (a
Jev model is configured), judging is cheap and fast: judge every item,
with many questions per call on one state. Otherwise judge raises; use
`llm.chat(tier="classify")` on a few batched items instead.

 A record inside an object's dataset has
its own link: `any://o/<spaceId>/<objectId>/<dataset>/<recordId>` —
a block (`…/editor_blocks/<blockId>`), a chat message
(`…/chat_messages/<msgId>`), any dataset row (an email:
`…/<mailboxId>/email_messages/<messageId>`). Link the record, not its
container, when you mean one row.

- **Search is lexical plus semantic, without stemming or fuzzy match.**
  Inside `query`, `"a phrase"` and a prefix `plan*` work; the prefix is
  the recall tool. For a narrower answer pass `filter=` (the
  query_objects grammar — "the best rows of this collection"),
  `require=` / `exclude=` (terms a hit must or must not contain),
  `mode="title"` (names only), `passages=` for more chunks of a hit.
  help(c.search) has them all.
