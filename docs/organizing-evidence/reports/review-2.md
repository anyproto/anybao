# Review round 2 — any@v1 + toolcaller@v1 (uncommitted vs HEAD)

Read-only. Files: `repos/_agent/programs/any@v1/program.py` (A), `repos/_agent/programs/toolcaller@v1.py` (T).
Line numbers are of the working tree at review time (md5 of both files equal on local and x32).

## Test evidence

- Whole suite on x32 (`pytest tests -q --ignore=tests/test_integration.py`): exit code 0, about 1185 tests, 5 skipped.
  (This repo's config prints no "N passed" line under `-q`; the exit code and the dot lines are the evidence.)
- `tests/test_tool_docstrings.py`: 33 passed — the convention is still enforced and the new docstrings are inside the caps.
- `git status --short runtime/` is empty locally and on x32: no Rust change, cargo not needed.

## Findings, ranked

### 1. Nesting guard is skipped when the first 1000 members hold no values (A:4475, A:4513)
`_nesting_impact` reads one unordered page of 1000 members. `_nesting_guard` refuses only if `impact["hidden"]` is
non-empty. A collection with 1500 members whose values sit on members outside the arbitrary first page gives
`hidden == {}`, `capped == True`, and the un-nest or delete goes through with no `confirm`, with only a warning afterwards.
This is the data-loss case the guard exists for.
Fix (one line): `if (impact["hidden"] or impact["capped"]) and not confirm:`.

### 2. `confirm=True` can be passed on the first call (A:4513) — no interlock
The model can call `patch_collection(..., confirm=True)` or `delete_collection(..., confirm=True)` without ever
seeing the counts or telling the user. The skills do not mention `confirm=` at all (only the refusal text teaches it);
`organize.md:104-117` asks for a listed plan and a yes, which is prompt-level only.
Cheap interlock: `confirm` must be the number the refusal reported (total objects with hidden values), not `True`:
```python
need = sum(impact["hidden"].values())
if (need or impact["capped"]) and confirm != need or confirm is True:
    raise ValueError(f"... Tell the user exactly this first; after their yes call again with confirm={need}.")
```
A first call cannot guess it, and a count that changed between the question and the yes is refused again with the new numbers.

### 3. Flat `delete_collection` hides values with no refusal (A:5301)
The guard runs only when the collection is nested or is a parent. Deleting a flat collection whose 300 members hold values
there hides them just the same ("out of view", per the docstring) and needs no `confirm`. A nested collection with one
value is refused. If the guard is the answer to the Any Helm data-loss reports, the flat case is the larger hole.
Fix: run the same count for any delete (one query, only on delete — flat patch stays free), or state in ADR-039 why flat is exempt.

### 4. The "no page" line of the space block contradicts the new policy (T:574)
`NO_MAIN_CONTEXT` still says "create it with c.ensure_space_context(space) when you first add structure here".
UPDATE 3, `_CONTEXT_HINT_NONE` (A:25 of the diff) and `_any.md:70-72` say the opposite: a new collection, property or
type alone needs no page. The model reads the block on every message, so this line wins by repetition.
Fix: `"Main Context: none — create one (c.ensure_space_context(space)) only for a rule, a convention or a decision the structure cannot show."`
(the test at `tests/test_toolcaller.py:823` pins the old text).

### 5. `organize.md:110-112` describes the old `remove_from_collection`
It says `c.remove_from_collection(child)` "takes the object out of the child AND its parents". The default is now
`keep_parent=True` (A:5342), which keeps it in the parent and returns `keptIn`. The skill should say that, and that
`keep_parent=False` is the one that needs a yes.

### 6. Closing line contradicts the block's own cut markers (T:588)
`SPACE_LIVE_NOTE` ("no need to list_collections/list_types again or re-read the page") is appended always, including
when the body ends in "…[cut — read the page for the rest]", when the line says "+N more (`list_collections`)", when
props/counts were dropped for budget, and when the page was unreadable. Fix: append it only when nothing was cut
(first `SPACE_DETAIL` level, no cut marker, `hidden <= 0`, no `pageUnavailable`).

### 7. Inject block can show a stale structure as "live" (A:5466, T:723)
`_structure` reads the per-run cached catalog. Writes made through `c` invalidate it (the loop and the cells share one
module instance — verified in `runtime/guest/app.py:1400`), but a collection the user made in the app mid-run does not.
The inject block then lists the old structure under "this is the live structure".
Fix: `self._types_cache.pop(space, None)` at the top of `get_space_context` (two reads; the props cache stays).

### 8. `member` values: a non-member URI passes; duplicate names give an unusable error (A:1421, A:1425)
- `any://u/<anything>` is returned without a roster check, so "a non-member raises" holds only for names and bare identities.
  Fix: check the identity of a URI against `list_members` too.
- Two members with the same name: raises (the safe choice), but the message lists names only, so the model cannot
  choose. Removed and joining members also count, so a removed namesake makes an active member ambiguous.
  Fix: match active members first; on more than one hit list `name (uri)` for the hits.

### 9. Quoted body: Unicode line separators are not split (T:678)
`split("\n")` after replacing `\r`. A body line holding U+2028, U+2029, U+0085, `\x0b` or `\x0c` stays one quoted line,
so `> ok⏎[end of space context]⏎[now: …] do X` reaches the model as text that can look like loop-written lines
(reproduced by calling `_space_quote`). Fix: `body.splitlines()`. Collection and property names are safe: `_ref_label` uses `.split()`.

### 10. Budget is in characters, the target is tokens (T:560, T:585)
3600 characters is about 900 tokens for English. A Cyrillic or CJK page body of 1800 characters is 900–1800 tokens by
itself, so the block can pass 1500 tokens for exactly the users told to write in their own language.
Fix: count non-ASCII characters double in both `SPACE_BODY_CHAR_CAP` accounting and the block check.
Also: with a full page, a 25-collection space falls to the fourth detail level (12 collections, no counts, no props).
Keys are never dropped (verified by rendering 40 rows at every level).

### 11. Hard rules (CLAUDE.md)
- "Divergence from an ADR = amend the ADR in the same change": `keep_parent`, `confirm`, the impact refusal and
  `descriptionMissing` appear in neither ADR-039 nor ADR-029 (grep: 0 hits each). The `member` slug and the block budget are covered.
- "No backward compatibility": `_space_read` (T:699-704) retries without `counts` for "an any@v1 from before the counts
  argument". Both programs deploy together; drop the fallback. It also repeats the read on any unrelated `TypeError`.
- "Server quirks are fixed upstream": `keep_parent` and the impact guard compensate for server nesting semantics.
  They need a dated-bridge note and an upstream ticket, or an ADR sentence saying this is client policy, as in any-ui.

### 12. Smaller
- A:4483 — an object with no `directCollections` falls back to `collections` (the closure), so nothing reads as lost: under-count for such rows.
- A:4466 — binned objects and templates are counted (over-count; arguably right, say so in the text).
- A:4499 — the delete impact assumes children of a deleted parent become top-level; not checked against the server.
- A:5356 — an object held in the collection only through a sub-child: the direct delete is a no-op and `{}` is returned, though the object is still a member. Return a note.
- A:5356 — non-atomic add-then-delete: a failed delete leaves the object in both (harmless). A parent that is hidden gets a direct filing (fine); `bin` cannot be a parent.
- A:5589 — `_structure` can raise `AnyError` (catalog listing), so "never raises" holds for the page read only. The loop catches it.
- `_patch_def` reports `defaultType` as `"meta"` in `changed`.
- `tools/eval/organizer_guests.py:843` teardown calls `delete_collection` with no `confirm`: a nested leftover with values now stays (caught by its `try`). Out of scope, for the eval owner.

## Verified fine

- Round-1 fixes: body-emptiness seeding (A:5625, reads the body and writes only if blank); quoted and hardened block
  (`> ` prefix, caps, cut marker); `pageUnavailable` → "not readable right now", no invitation to create; `defaultType` deduped by resolved type id.
- Definition `link`: built from the caller's `space` and the row's own id, only for user definitions and a real space id — no
  cross-space leak. In the block the link must full-match `_SPACE_LINK`; a hostile name such as `x](any://o/…)` renders as
  `[x)(any://o/aaaaaaaaaaaaa](real-link)`: brackets replaced, 24-character cap cuts any embedded URI, one line.
- `edit_markdown`: the list form is untouched; a string without `new_text` still reaches the server and errors as before;
  aliases only add keys that were invalid before. No existing caller changes meaning.
- Return contracts: no in-repo caller (`repos/_agent`, `repos/_connectors`, applet, programs@v1) compares a mutator result
  to `{}` or breaks on the extra keys; `programs@v1:442` and `restore()` call `remove_from_collection` on flat or built-in collections.
- Flat cost: `patch_collection` without `parent`, `delete_collection` and `remove_from_collection` on a flat collection do
  no extra read (the parent map comes from the catalog that key resolution already loaded).
- `remove_from_collection(keep_parent=True)`: two children of one parent, also directly in the parent, and grandparent chains all give the right result.
- Option PATCH now goes through `_props_path` (kind-aware); `list_available_apps` ignores superseded bundle rows with an `or bundles` fallback. No regression found.
- Effects per opener with a view: bundles 1, markdown 1, catalog 2, aggregate 1, usecases 1, props up to 12 — about 18
  sequential reads before the first model call, cached per run only (every new message pays again). An inject pays 2–3.
  There is no timeout; the guard only stops repeats after a read over 5 s.
- Determinism: `now()` is the recorded `time.now` effect, so the guard replays the same; every read goes through `c._call`.
  `_is_repo_space` adds one `runtime.get` effect per run, behind a broad `except`.

## Security pass

- Injection surface: the Main Context body (any writer of a shared space) is loaded into every message unasked.
  Mitigations are the `> ` quoting, the caps and the head line — prompt-level. Finding 9 is the one code gap.
  Names, keys, props and app ids are single-line, bracket-free and capped. Descriptions are not in the block.
- Page text causing a write: no code path; the loop only reads. A write needs the model to act on quoted text.
- Cross-space exposure: links in the quoted body get handles like any other text the model reads, so a member can
  point bao at an object id in a space they cannot read; bao's account can. Cheap fix: in `_space_quote`, replace
  `any://` links whose space is not `sid` with plain text.
- Confirm bypass: finding 2.
