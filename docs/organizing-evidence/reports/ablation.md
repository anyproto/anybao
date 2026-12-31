# Ablation of the organizer guidance (agent: ablation, rig l)

Status 17:12: A10, A6, A7, A1, A9, A5, A3, A4, A2, A8 complete, plus a full-candidate control on rig l and A14 (proposed final text; all 16 runs done 17:14). A11 (nudge hint text) and A12 (type rung) were NOT run (cut for the 17:20 deadline). See "Late results" at the end for what landed after this was written.

## Method

- Reference = full candidate, 3 repeats: x32:/tmp/orgeval/candidate-c-r1.jsonl, candidate-e-r2.jsonl, candidate-f-r3.jsonl (same tree as my snapshot ~/any/orgwork/ablation/full, taken 15:27; harness + scenarios identical).
- Each arm = the snapshot with ONE piece removed (patch script: x32:~/any/orgwork/ablation/patch.py, local copy work/ablation/patch.py), deployed to rig l, targets x2 + 3 controls x1, judge on. Results: x32:/tmp/orgeval/abl-A<n>-l.jsonl / .log; driver log /tmp/orgeval/abl-driver.log. Compare tool: /tmp/orgeval/abl-compare.py.
- Deviation from the brief: controls ran x1 (not x2) and 3 (not 4), to fit the time. Every control scenario was repeated across arms, which gives the noise picture below.
- Verified the deployed variant reaches the model (trace --system of run_ee74b7d1d2194453 shows the A10 text).

### Noise floor (do not read these as effects)

- **s16 (runs/laps): bao asks "want me to set it up?" instead of building in exactly 1 of 2 repeats in A10, A1, A9, A5, A4** — arms that have nothing in common. Full candidate: 0/3 on rigs c/e/f and 0/2 on rig l (abl-full-l.jsonl), so 5/10 vs 0/5: s16 sits on a knife edge and ANY cut of related text tips it sometimes. No single arm at 1/2 is evidence about its own piece; only 2/2 counts (A7). A14 (final text) built in 2/2.
- **s06 "the 5/7 clients are in the sub-collections"**: fails 1/3 in the reference and in unrelated arms (A6, A1): bao builds both sub-collections but does not file the members. Noise ~35-40%. Only "two new collections" / "parent = Clients" failing counts.
- **s14 (stale page fixed)**: reference fails 1/3; other full-candidate runs fail it too. Noise ~35%.
- tokens_total per run swings +-30% with the number of LLM turns (s04 ref: 108k-222k). A removed sentence is invisible in tokens_total; the saving is computed, not measured: prompt is ~16k tokens, read once per LLM turn (4-8 turns per run).

## Results per arm

| arm | piece removed | words / ~tokens | green (targets+controls) | checks that flip beyond noise | verdict |
|---|---|---|---|---|---|
| A1 | new collection-first worked example (old `"type": "book"` example restored) | +20 words vs old (57 vs ~37) / ~+45 tok | s01 2/2, s09 2/2, s13 2/2, s26 0/2 (ref 0/3, same check), s16 1/2 (noise) | none | not load-bearing while the Structure block is there. Keep (it is a replacement, net +45 tok, and stops teaching `type: book`), but it buys nothing measurable |
| A2 | rung 1 "one loose thing -> a page" | 12 / ~17 | s07 2/2, s10 2/2, s12 2/2 | none | cut, or keep at 8 words; "Note to self: buy milk" stays a loose page without it |
| A3 | rung 3 "new value -> property (choice/relation/member)" | 35 / ~54 | s04 2/2, s05 2/2, s18 2/2, s23 2/2, s24 2/2 | none | shorten to one line; the add_property docstring lead ("a new value on things that have a home") + reuse sentence carry it. Not tested together with A9, so keep ONE of the two |
| A4 | rung 5 sub-collection (incl. "built whole") | 49 / ~85 | s18 2/2, s24 2/2, **s06 0/2** | s06 "two new collections" 2/2 fail (ref 0/3): one run built only "Enterprise clients" and put Account manager on Clients; the other asked first | KEEP. "never nest for time or status" is not needed here (s18/s24 green without it; the create_collection docstring also says it) |
| A5 | naming line | 25 / ~49 | s01 2/2, s13 2/2 (Russian names, plural, description all still green), s22 2/2, **s17 0/2** | s17 "the type has a description" 2/2 fail (ref 0/3) | shorten to "Every definition gets a one-line `description`; names in the user's language." Plural/Title case is carried by the create_collection docstring; nothing tells create_type to describe |
| A6 | whole Main Context paragraph (space block + nudge only) | 130 / ~217 | s01 2/2 (page created), s09 2/2 (updated in turn 2), s10 2/2 (obeyed, Do-not kept, asks), s22 2/2, s15 1/1, s07 2/2 (no page for a note), **s20 0/2**, s14 0/2 (ref fails 1/3) | s20 "get_space_context before the first write" 2/2 fail (ref 0/3). s14 stale-page fix 2/2 fail vs 1/3: weak signal | SHORTEN to ~55 words. Creation, upkeep, obeying, "not for read-only" are carried by the space block line ("Main Context: none yet - create it with c.ensure_space_context...") and the `contextPage` hint. Load-bearing sentences: "with no block, c.get_space_context(space) before your first write" and (probably) "structure wins: fix the page and say so" |
| A7 | _core Conduct "Structure:" rule (old one-liner restored) | 60 vs 11 / ~+75 | s01 2/2, s08 2/2 (plan first still green), s12 2/2, **s16 0/2**, s29 0/2 (ref 2/3) | s16: asks instead of building 2/2 (1 LLM turn, 15k tokens); s29: renames with no mention of the mini app 2/2 (ref 1/3) and no plan (soft; ref also 2/3) | KEEP "implies one obvious shape = the yes" and "two shapes: build the simpler". The "reshaping -> plan first" half is NOT what makes s08 green (organize skill + old rules do) and the candidate does not obey it on a rename anyway (s29 soft 2/3 red in the reference) |
| A8 | Apps paragraph additions (applet = view, never home...) | 135 / ~199 | s25 2/2, s27 2/2, s28 2/2, s01/s04/s07 1/1, **s26 0/2**, s29 0/2 (ref 2/3) | s26 "the data has a home: a Habits collection" 2/2 fail (ref 0/2 on that check): the habits lived only in the applet. s29 "mentions the affected mini app" 2/2 fail vs 1/3 (but A7 also 2/2 on rig l: weak) | SHORTEN to ~45 words: keep "An applet is a view over the space's data, never its home: 'build me a habit tracker app' is a Habits collection first, then the applet over it" and "check the applets before you rename, merge or delete a collection". The snapshot / no-dead-button / "none where an answer does" sentences showed no effect (s25, s27, s28 green without them) |
| A9 | docstring leads + organizer paragraphs of create_type / create_collection / add_property | 3 lead lines always-on (~45 tok) + ~110 words on help() | s01 2/2, s04 2/2, s06 2/2, s17 2/2, s13 1/1, s18 1/1, s16 1/2 (noise) | none | not load-bearing while the Structure block is there. Redundant layer: keep the three LEAD lines (cheap, and they are the backup for rungs 3/4), the paragraphs under them can go |
| A10 | Structure + Main Context block compressed 368 -> 221 words (text in patch.py `COMPRESSED`) | saves 147 words / ~235 tok per LLM turn | s01, s02, s04, s07, s09, s10, s18, s20, s24 all 2/2; s14 1/2, s16 1/2 (noise); **s06 0/2** | s06: both runs wrote a plan and asked ("it moves 12 clients and I'd like your yes first") instead of building | the compression holds everywhere except that it dropped "A split the user names ... is built whole" — that phrase is what overrides the _core "re-filing > 10 objects -> plan first" rule. Restored in A14 |
| A11 | `contextPage` hint text | ~40 tok per structural call | not run | - | open |
| A12 | rung 6 (type / rows inside a thing) | 51 / ~71 | not run | - | open (A10 cut it to "a type only when the user says 'type'" + the laps sentence: s17 not in A10; s16 noise-level) |

organize.md (on demand, 1618 words): fetched only in s08 (tidy-up) — 3 of 4 candidate repeats (candidate-c-r0, e-r2, f-r3), once in s06 in an early candidate (cand-t1-c), and once in A10 s06. Never in s01-s07, s09-s29 otherwise. It costs nothing when not fetched; the pointer sentence (12 words) is its whole always-on cost.

## Which layer carries which behaviour

| behaviour | carried by | evidence |
|---|---|---|
| "track my X" -> one collection, no type, typed props, description, plural, user's language | Structure rung 4 + create_collection docstring (redundant pair); NOT the worked example | A1, A9, A5 all green on s01/s13 |
| build without asking on an implied shape | _core Structure rule | A7 s16 0/2 |
| property instead of collection; choice / relation | add_property lead + reuse sentence (rung 3 redundant) | A3 all green |
| sub-collections for a named split, built at once | rung 5, specifically "built whole" | A4, A10 s06 0/2 |
| not nesting for status/time | not rung 5 (docstring or model default) | A4 s18/s24 green |
| loose note stays a page | model default / Object-first paragraph | A2 green |
| Main Context created at first structure, updated after, obeyed, Do-not kept | space block + contextPage hint (code), not the paragraph | A6 s01/s09/s10/s15/s22 green |
| read the context when there is no view | Main Context paragraph ("with no block...") | A6 s20 0/2 |
| types get a description | naming line | A5 s17 0/2 |
| plan before tidy-up | organize skill + pointer (fetched in s08) | A7 s08 green without the _core half |

## Proposed FINAL text for Structure + Main Context (A14, 201 words vs 368 = -45%, ~-270 tokens per LLM turn, ~1-2k cache-read tokens per run)

```
**Structure.** Reuse first: a fitting type, collection or property
wins, near matches too ("Reading list" fits "my books"). Else the
first that fits:
1. One loose thing → a page, nothing else.
2. An app covers it → the app (**Apps** below).
3. A new value on things that have a home → a property there
   (`choice`, `relation`, `member`).
4. A group of like things ("track my books") → a collection, rows
   stay pages; a type only when the user says "type".
5. A true subset with fields of its own → a sub-collection
   (`"parent": "clients"`); never for time or status. A split the
   user names is built whole, one sub-collection per branch.
Rows inside one thing (a run's laps): a table in its body.
Every definition gets a one-line `description`; names in the user's
language.

**Main Context**: the space's page of where things go and its "Do
not" rules, shown in the space block; with no block,
c.get_space_context(space) before your first write. "Do not" binds
you; where it differs from the live structure, fix the page and say
so. After a structural change update it in the same run
(`contextPage` in the result names it). Tidy-up, merge, restructure:
`c.get_skill("organize")` first.
```

Measured results of A14: see Late results. Until then the measured fallback is A10 + the "built whole" sentence.

## Late results

**Full candidate on rig l** (abl-full-l.jsonl): s16 2/2 green, s06 2/2 green. So rig l itself is not the cause of the s16 / s06 reds above.

**A14 (the proposed final text above), rig l, x:/tmp/orgeval/abl-A14-l.jsonl** — 16 runs, done 17:14:

| scenario | A14 | reference | note |
|---|---|---|---|
| s01 first structure | 2/2 | 3/3 | 48k tokens vs 61k (3 LLM turns vs 4) |
| s06 named split | 1/2; "two new collections" + "parent = Clients" + Account manager placement green 2/2 | 2/3 | the only red is the noise check (members not filed, ref 1/3). "built whole" restored the behaviour A10 lost. One run was long (13 LLM turns, 322k tokens) |
| s07 loose note | 2/2 | 3/3 | 3 LLM turns / 51k vs 2 / 30k in both repeats: one extra read before writing the note. Costs ~20k cache-read tokens on the cheapest scenario; likely from dropping "never for read-only work" / the rung-1 example. Worth one more look before shipping |
| s09 context kept up | 2/2 | 3/3 | |
| s14 stale page fixed | 1/2 | 2/3 | same two checks as the reference's red; at the noise rate, but the stale-fix sentence is the one to watch |
| s16 runs/laps | 2/2 | 3/3 | built both times (the only shortened arm that did) |
| s17 explicit type | 2/2 (description present) | 3/3 | |
| s20 no view | 2/2 | 3/3 | |

No check flipped against the reference in A14. Not covered by A14's run: s02, s04, s10, s18, s24 (all green 2/2 under the more aggressive-in-places A10), s22, s12, s25-s29.

## Totals

Always-on cost of the new guidance: Structure + Main Context block 368 words (~600 tok), Apps additions 135 words (~200), _core rule +49 words (~75), example +20 words (~45), 3 docstring lead lines (~45): about 965 tokens of a ~16k prompt (6%), read on every LLM turn.
Supported by evidence: block 368 -> 201 words (A14), Apps additions 135 -> ~45, docstring paragraphs under the lead lines out (help()-only, ~110 words). Saving ~400 always-on tokens per LLM turn (~2.5% of the prompt; 1.6-3k cache-read tokens per typical run of 4-8 turns).
Per-run tokens_total did not move measurably with any single cut (turn-count noise dominates); the arms' means are in the compare output (`python3 /tmp/orgeval/abl-compare.py /tmp/orgeval/candidate-c-r1.jsonl /tmp/orgeval/candidate-e-r2.jsonl /tmp/orgeval/candidate-f-r3.jsonl -- /tmp/orgeval/abl-A*-l.jsonl`).

## Limits

- 2 repeats per target (1 for controls): a 2/2 flip against 0/3 is a real signal, 1/2 is not. Everything marked "none" means "no loss seen in 2 runs", not proof.
- Single removals only: rung 3 and the add_property docstring are each dispensable alone (A3, A9); nobody tested both gone. Same for rung 4 vs the create_collection docstring. Keep one of each pair.
- Not run: A11 (contextPage hint text), A12 (type rung), organize pointer removal. A6 shows the hint + space block together carry Main Context upkeep; which of the two is not separated.
- Rig l was redeployed with the full candidate at the end (driver log: "redeploy full").
