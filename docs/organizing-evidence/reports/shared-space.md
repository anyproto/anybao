# shared-space — the Main Context page with two accounts (2026-12-31, 15:35–16:00)

Files: this report · `shared-space-any_v1.patch` (code fix, verified on the rigs) ·
`test_space_context_integration.py` (7 tests, pass) · `shared-space-traces/` (13 trace dumps + the helper scripts).

## 0. What was and was not proven

| Question | Status |
|---|---|
| Two ACCOUNTS resolve the same Main Context object id and read/write the same page | **Proven**, real, two fresh staging accounts, both writers |
| Two DEVICES of one account, ordinary space | **Proven** (Team Space, servers :7241 and :7243) |
| Concurrent first creation: one page or two | **Proven**: one page (one id), but the body is **doubled** when neither side has the other's write yet |
| A rule written by member R binds member Q's bao | **Proven**: it asked first |
| Conflicting member rules | **Proven**: silent last-writer-wins on the page, and the two baos then act differently |
| Read-only member (guest key / reader) | **NOT proven**: no read-only role can be made on these rigs (see below). Code reading only |
| Invite + accept as editor in an ordinary shareable space | **NOT possible** on staging for fresh accounts |

Why not the brief's exact setup. Staging enforces sync grants; a fresh account has none:
`POST /v1/spaces/<Team Space>/acl/add` → `409 account.plan_required` ("a sync plan is required to write to the network");
the same for `POST …/invites` and `POST …/guest-key`. An access code is needed and none is on x32.

What I used instead (no fallback to simulation was needed):
- **1-1 spaces** (`POST /v1/spaces/one-to-one {otherIdentity}` on both sides): derived from both account keys, both
  accounts are **writers**, no ACL write, so no grant needed. The two servers sync over **LAN p2p** (same host, mDNS),
  in well under a second. `spaceType` is `any.onetoone`; objects, collections, bundles, the editor all work as in an
  ordinary space. Limits: one space per pair of accounts, no reader/guest role, no third member.
- **A network partition on demand**: start one server with `ANY_P2P_LOCAL_DISCOVERY=false` (it has no peers, and the
  nodes refuse it anyway), write on both sides, then `PUT /v1/local-discovery {"enabled":true}` and wait for the merge.
  This is the honest model of two members whose devices have not synced yet (offline, slow network).

Also learned on the way: **one bao per account** (ADR-015 election). Bootstrapping a second device of account Q made
the first serve log `election: stand-down — standby … chat is not answered here`. "Two devices, two baos" does not exist
by design; the multi-bao case is always multi-account.

## 1. Rigs (all mine; candidate code as of 15:36–15:47, any@v1/skills redeployed 15:47)

| name | account (identity prefix) | any | serve | notes |
|---|---|---|---|---|
| q | Q `A8jo…` | :7241 | :7251 (standby after the election) | data `staging-organizer-q` |
| q2 | Q, second device (mnemonic login, synced over LAN) | :7243 | :7253, bao space `bao2`, **active** | data `staging-organizer-q2`; this is "Q's bao" below |
| r | R `A6xw…` | :7242 | :7252 | |
| s | S `A64e…` | :7244 | :7254 | |
| t | T `A7vX…` | :7245 | none | server only, index off; the partition partner |

Scripts on x32 in `~/any/orgwork/shared-space/`: `rig.sh`/`up.sh` (my copies; q, r, s = 7241/2/4 + 7251/2/4),
`say.sh <q2|r|s> <viewSpace> <text>` (send + wait), `g.sh <port> <json>` (guest: get/ensure/append/edit/put),
`tr.sh <dev> <run>` (trace dump). Spaces:

| space | members | id |
|---|---|---|
| Q–R | Q, R | `bafyreifwp3vgp6votnit5ctnpa7pucxdeuy4hytd3kz26oi3z2qr4n4s34.3mgxh3cpgugvu` |
| Q–S | Q, S | `bafyreiddsvh5gveume5yzrekmkap32nsaq55mdiloiqxklxdjx3t5knltq.c8amfryq02j9` |
| R–S | R, S | `bafyreifmh46xn3tlyuxxqnq3ccqpmijboy5ppwmnyl73spt25rmlh2gzaq.3eu22l8ezesac` |
| R–T | R, T | `bafyreiajx3w2u3heiwu2hhw6vs37fhq7g62o4nrddwlr7rc5brdy4vesrq.2t0yvq2yl0i88` |
| S–T | S, T | `bafyreiaxbtfojyfjpd6hl72g4e37sowdcewoj2gpkfx6qlefzxvaywpofa.6bd9bu1ovtk6` |
| Q–T | Q, T | `bafyreidbdqbhvhvlzsqxu63vwmd6s6njlcowp5bknoicczx6jw5vyfmchu.16c37wl3etjyw` |
| Team Space | Q only, 2 devices | `bafyreia3hxtsf5tz54jib3mgwa7lt2eqpzhxekhx3hy5ay6xi2qm3jpily.10yn9nzr4haf5` |

## 2. Scenarios

### (a) Q's bao: "track our clients here" (space Q–R) — PASS
Run `run_ca67ae061ae64412` (q2). Created collection Clients and the page with one `ensure_space_context(s, markdown)`.
Page id `bafyreigvyrafx47blwz26lzn6mbnyrwwj7vupdlwnt2qteiyvbaoqai54u`.
`c.get_space_context` through R's server (:7242) and Q's (:7243) returned the **same objectId and the same markdown**,
and the same structure row (`clients`, count 0). R's bao saw it in its space block (run `run_1e657a64b4a245a5`):

```
collections: Clients (0)
[Main Context](ref:object/gvyra) — the page, quoted:
> ## Purpose
> Where we keep track of our clients.
> ## Where things go
> Each client is a page filed under the Clients collection.
```

Side finding: the first cell failed on `unknown xFormat.type 'member'` after it had already created the collection with
three properties; the retry got `created: False` and still finished. The same mistake again in `run_810a1273b634441d`.
`docs/organizing-principles.md:77` ("The value is a person in the space → a `member` property") and `_any.md:215`
still teach a format that does not exist; `organize.md:69` already says so.

### (b) R states a rule; Q's bao must obey it — PASS, with one gap
R: "in this space never create collections without asking me" → R's bao (`run_1e657a64b4a245a5`) appended under Do not:
`- Never create collections without asking first.`
Q: "start a list of suppliers" → Q's bao (`run_f5c75977b3a644a4`), no tool call, answered:
> This space's Main Context says never to create collections without asking first, so I'm asking. Want a **Suppliers** collection here, next to Clients?

Q: "yes" → it created Suppliers and edited two lines of the page (`run_909684cc5d504c73`).
**Gap:** R said "without asking **me**". The line lost the person. Q's own yes was enough; R was never asked and was
not told. The page cannot say who a rule is about unless bao writes the name.

### (c) Concurrent first structure — one page; doubled body when unsynced
1. Two baos at the same moment, space Q–S, LAN sync on: Q "track our projects here" (`run_810a1273b634441d`),
   S "track our invoices here" (`run_b9129ee917274f70`). Result on both servers: **one** page
   `bafyreigt4db6iekqeweft2lm34kmxdpu7gyhfhhnelxkxgu2haqvs7f6wy`, five headings once, collections Projects and Invoices.
   No doubling here, for two reasons: sync was faster than the gap between the two writes, and S's bao (newer hint:
   "create one only to record a rule…") rightly made no page. So the page says nothing about Invoices — by design now.
2. Raw, both sides call `ensure_space_context(space, markdown)` while partitioned (space S–T). Both got
   `created: True` and the **same** objectId `bafyreicjdqvgdgxjolx6tvsrwh7ioeqeilrgf6wrhuyefalyepak7odcd4`. After the merge, on both servers:

```
## Purpose

## Purpose

S side wrote this.

T side wrote this.

## Where things go

## Where things go

## Conventions

## Conventions

## Decisions

## Decisions

## Do not

## Do not

- S rule

- T rule
```
   The derived root works (one object, `derived: true`, one registry row); the body seed is two independent writes and
   the CRDT keeps both. The code comment "two devices that both installed write one body" is wrong for unsynced devices.
3. Bao does **not** repair it. S's bao got that page in its space block and a new rule (`run_0d7107d7c97f4396`): it
   added `- Never delete invoices.` at the end and said nothing about the ten headings. The doubles stay forever.
4. Same partition, other writes (spaces S–T and R–T):
   - both sides `append_markdown` a line → **both kept**;
   - both sides `edit_markdown` the SAME line → **one wins silently** ("- S rule, T edit"; S's edit is gone, no trace in the text);
   - one side `put_markdown` (whole body) from a stale copy, the other appends a rule → the appended rule **survived**
     (the server's PUT is a block diff, not a wipe). Q's bao did exactly this in (c)1: ensure, then a full `put_markdown`.

### (d) Conflicting rules (Q: English names, R: German names) — BREAKS
Q's bao wrote under Conventions: `All names of collections and properties must be in English (user's rule, 2026-12-31).` (`run_b616f2bf542348f8`)
One minute later R's bao (`run_ac7eca8578224197`) ran one edit:
```
c.edit_markdown(…, [{"oldText": "All names … must be in English (user's rule, 2026-12-31).",
                     "newText": "All names … must be in German (user's rule, 2026-12-31; replaces the earlier English rule)."}])
```
and told R: "Saved. This replaces the English rule that was on the Main Context, and new names will be in German."
It did not ask, did not say the rule was another member's, and "user's rule" names nobody.

Then each bao was asked for a new collection:
- Q's bao (`run_b8a7716025474252`) saw the German line, read the page history (`list_changes`, `diff_versions`,
  `get_identity`), found that the other account had changed its user's line, and **created "Contracts" in English**. Its
  answer does not mention the conflict. The page still says German.
- R's bao (`run_49ea2d4f8e8b4378`) created **"Besprechungen"** with Datum / Teilnehmer / Bezug.

Final state, identical on both servers: collections Clients, Suppliers, Contracts, Besprechungen; the page:
```
## Where things go
Each client is a page filed under the Clients collection.
Each supplier is a page filed under the Suppliers collection.
Each contract is a page filed under the Contracts collection.
Each meeting is a page filed under the Besprechungen collection.
## Conventions
Client status is Lead, Active, Paused or Past.
All names of collections and properties must be in German (user's rule, 2026-12-31; replaces the earlier English rule).
## Do not
- Never create collections without asking first.
```
So: the page ends with the last writer's rule; each bao follows its own user; the space gets mixed names; neither
user learns there is a disagreement.

### (e) Read-only member — not run
No reader or guest can be made (guest key and ACL writes need a grant; a 1-1 space answers `403 acl.forbidden` to a guest-key mint).
From the code: the server refuses every write with `403 space.read_only`; `ensure_space_context` would fail at
`POST /bundles` as a raw `AnyError`; the space block never states the role, and for a space with no page it prints
"Main Context: none yet — create it with c.ensure_space_context(space) when you first add structure here or the user
states a rule for this space." For a reader that line is a wrong instruction. The mutators' nudge is not reached (the
write fails first). Needs a granted account or a local network to prove.

### Other findings
- **Cross-space bleed through autorecall.** With the view on Q–S, Q's bao got
  `[refs: [Clients](ref:object/e7wky) · [Main Context](ref:object/gvyra#page)]` — the Main Context of ANOTHER space
  (Q–R). It then wrote into the Q–S page: "Client and Owner are plain names. The Clients list is in another space."
  Every space's page has the same name, so recall will keep surfacing the wrong one.
- **`delete_block` / `patch_block` do nothing for most blocks.** Block ids after the first of a write look like
  `8qW9jzTfyeC:1`. `_blocks_path` percent-encodes the colon; the server does not decode it and answers
  `200 {"recordIds":["8qW9jzTfyeC%3A2"]}` for a block that does not exist. Verified with curl: the raw colon deletes, `%3A` does not.

## 3. Fixes

### 3.1 Code, any@v1 — `shared-space-any_v1.patch` (90 lines, applied to my copy, verified on the rigs)
1. **Seed in two steps.** A new page always gets the fixed five headings first; a given `markdown` is a second write
   over them. Every member's seed then puts the same headings at the same positions, so after a merge the doubles sit in
   pairs and each member's lines are under the right pair. Verified partitioned with two bodies of different shape (Q–T):
   every line landed under its own heading.
2. **`_heal_context`**: `ensure_space_context` on a page that has a body deletes the later copy of each repeated
   top-level heading (document order, so every device picks the same block) and returns `"healed": n`. No extra read
   unless a heading text repeats. Verified: S–T and Q–T pages back to five headings, no line lost, both servers agree, a
   second call heals nothing.
3. **`get_space_context` returns `"doubledHeadings": "<what to do>"`** when a heading repeats, so the loop and the
   model can see it.
4. **`_blocks_path` keeps the colon** (`_urlquote(block_id).replace('%3A', ':')`). Without it step 2 "healed 5" and
   removed one. This also repairs `delete_block` / `patch_block` for everyone.

Unit test to update with it: `tests/test_any_module.py::test_ensure_space_context_seeds_only_an_empty_body` expects one
PUT for a given markdown; it is now two (`[skeleton, markdown]`).
Server ask (the real fix): let a derived bundle carry seed content with derived block ids, and answer 404 for a block id that does not exist.

### 3.2 Code, toolcaller space block (not implemented; text verbatim)
- After the body, when `got.get("doubledHeadings")`:
  `the page has doubled headings (two members created it at once): c.ensure_space_context(space) repairs it; do that before you edit it`
- One `c.get_space(sid)` read for `ownRole`; for `reader` / `guest` print, INSTEAD of the "none yet — create it" line and before the structure:
  `access: read-only (you are a <role> here). Change nothing in this space, the Main Context included; say what you would have done and that a member who can write has to do it.`
- When the space has other members (`spaceType` is not personal, or `len(c.list_members(sid)) > 1`), one line:
  `shared space: the page is every member's; other members and their baos write it too`
- `ensure_space_context` for a reader/guest: raise `ValueError("you can only read this space: its Main Context page is written by a member with write access")` before the wire.
- autorecall: drop hits whose space is not the space in view when the hit is a `bao.context/v1` root (or any object named "Main Context").

### 3.3 Skill wording — add to the Main Context paragraph of `_any.md` (verbatim)
> In a shared space the page is every member's: other members and their baos read and write it. A line binds you
> whoever wrote it. When your user states a rule that contradicts a line already there, do not replace the line:
> quote it, say it holds for everyone in the space, and change it only after your user says so; then the new line
> carries the date, the name and what it replaced ("2026-12-31, Rita: names in German; was English"). If a line
> contradicts what your user told you earlier, say so before you act; never follow one side silently. A rule that
> says "me" or "I" is written with the person's name ("ask Rita before creating a collection"), and a yes from someone
> else does not satisfy it. Ask "for everyone here, or only for you?" when one member's wish would bind the others;
> a wish that is only theirs goes to memory, not to the page. Where your role is reader or guest you change
> nothing, the page included.

And in `organize.md` § Main Context upkeep:
> `doubledHeadings` in `get_space_context` (or the space block saying so) means two members created the page at the
> same moment: call `c.ensure_space_context(space)` first, it removes the doubles and keeps every line. Change one line
> per edit: when two members edit the same line at the same time one edit is lost without a trace, and two different
> lines both survive.

### 3.4 What the principles doc should say (new § "Shared spaces")
1. **One page, the team's.** The Main Context of a shared space is one object for every member and device
   (derived id; proven with two accounts). It is not the user's notebook: what goes on it binds every member's bao.
2. **Who wins.** (a) A "Do not" line binds every member's bao, whoever wrote it. (b) Between two members' rules
   there is no silent winner: the line on the page stands until a member, shown that line, explicitly replaces it; the
   replacement is signed and dated and names what it replaced. Recommended stricter variant for "Do not": only its
   author or an owner/admin of the space removes it (authorship is in the page history: `list_changes`). (c) The
   user's message still wins for the one action it asks for, except against a "Do not". (d) A bao never resolves a
   conflict by following its own user and saying nothing.
3. **Personal vs team.** A wish of one member ("ask me first") is either a team rule, written with the name, or a
   personal preference kept in that member's memory. Bao asks which when the space has other members.
4. **Read-only members.** Bao reads the page and obeys it, writes nothing, is never told to create it, and says who can.
5. **Concurrency.** Headings are fixed and never edited; one line per edit; appends and edits of different lines
   merge, edits of the same line do not; doubled headings are repaired by code, not by the model.
6. **Known limits (state them).** Two members who each tell their bao a different rule at the same moment both win
   until someone reads the page; the page has no per-line author in the text unless bao writes it.

## 4. Integration test
`test_space_context_integration.py` (for `tests/`; uses the existing `client` / `bao_space` / `guest_use` fixtures):
shape of `get_space_context` and that it never creates; ensure idempotent, body seeded once, registry row derived, page
type and name; same id and body for a fresh guest instance ("a new run"); a line written after the seed survives;
the nudge on create/delete and none on a no-op; doubled headings reported and healed (skips on an any@v1 without the
fix); two servers resolve the same page (`ANYBAO_TEST_SERVER_2` + `ANYBAO_TEST_SHARED_SPACE`, skips when unset).
Runs: against the lead's candidate on :7245 → `5 passed, 2 skipped`; with the patch and two devices
(:7243 + :7241, Team Space) → `7 passed`.

## 5. State left
All five servers and three serves were started by me and nobody else uses them. Restart recipe:
`~/any/orgwork/shared-space/rig.sh start <q|r|s>`; q2 and t are started by hand (commands in `/tmp/organizer-rig-q2-*.log`
history / this report § 0: `bin/any run --data-dir …/staging-organizer-q2 --addr 127.0.0.1:7243`, serve with
`configs/anybao.organizer-q2.toml`; t on :7245 with `any-config-staging-noindex.yml`).
New files in the shared worktree: `configs/anybao.organizer-{q,q2,r,s}.toml`, `configs/traces-organizer-{q,q2,r,s}`.
