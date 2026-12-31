# Nesting semantics — what the server really does (rig c, any fresh main, 2026-12-31)

Source: raw REST against rig c (`http://127.0.0.1:7173`), scratch space `probe-formal-3`.
Script: `shared/reports/formal/probe.py`; full verbatim log: `shared/reports/formal/probe-rig-c.log`.
Docs agree with every line below (`any/docs/03-api.md` § Collections / § Properties, any-ui spec
`2026-12-10-nested-collections.md` § Backend gaps); nothing here contradicts them.

## The three facts everything follows from

1. **A value is stored under its owner**: row key `<ownerCollectionId>.<propId>`. No action below ever removes
   a stored value. Every "loss" is a value that stays in the row but is no longer shown / no longer writable.
2. **`any.collections` is derived**: `any.directCollections` (what was filed) + every ancestor reached through
   `parentId`. The walk **stops at a deleted collection** (does not continue to that collection's parent).
3. **A value is shown and writable iff its owner is in the object's `any.collections`, the owner still exists,
   and the property still exists.** Otherwise a write answers `400 dataset.not_declared` (owner not in the
   list), `400 dataset.validation` (owner deleted) or `400 property.not_found` (property deleted).

## Observations (setup: A(pa) › B(pb); C(pc) unrelated; O filed in B only; O has A.pa=va, B.pb=vb)

| # | Action (one call) | `any.collections` of O after | Stored values | Shown after? | members(A) | Way back |
|---|---|---|---|---|---|---|
| 0 | start | [B, A], direct [B] | A.pa, B.pb | both | 1 | — |
| 1 | **un-nest B** (`PATCH B parentId:""`) | [B] | both kept | **A.pa hidden**; write A.pa → 400 not_declared | 1 → 0 | re-nest B under A: A.pa=va back (one call) |
| 2 | **re-parent B under C** | [B, C] | both kept | **A.pa hidden**; C's columns appear; C.pc now writable | 1 → 0 | move back. Values written under C stay stored and **resurface** on the next stay under C (observed: C.pc=vc came back) |
| 3 | **delete parent A** | [B, A] (dead id stays), B keeps parentId = dead A | both kept | **A.pa hidden for good**: A not listed, write → 400 dataset.validation; `{"any.collections": A}` still matches O | 1 (ghost) | **none** (a deleted collection cannot be restored; PATCH/GET answer 410) |
| 4 | **delete child B** | [B] (dead); **A is gone** (walk stops at dead B) | both kept | **A.pa and B.pb both hidden**; O is "in nothing" | 1 → 0 | B.pb: none. A.pa: file O directly into A (one call per object) |
| 5 | unfile O from inherited A | unchanged (200, no-op) | — | both | 1 | — |
| 6 | **unfile O from B** | [] | both kept | **A.pa and B.pb both hidden** | 1 → 0 | file O into B again: both back |
| 7 | file O into A directly, then unfile B | [B, A] direct [B, A] → [A] | both kept | A.pa stays; B.pb hidden | 1 | file into B again |
| 8 | bin O / restore | bin added / removed; A stays derived | both kept | unchanged after restore (follows the *current* parent: un-nested while binned → restored without A) | 1 | — |
| 9 | **delete property pa on A** | unchanged | value kept in row | **A.pa hidden for good**; write → 400 property.not_found; re-adding a property with the same name/xKey gets a **new propId** — the old values do not come back | 1 | **none** |
| 10 | Top › Mid › Low, O in Low: **delete Mid** | [Low, Mid(dead)] — **Top gone** | all kept | **Top.pt and Mid.pm hidden**; Low keeps parentId = dead Mid | members(Top) 1 → 0 | Top.pt: `PATCH Low parentId: Top` (observed: back). Mid.pm: none |

Flat + atomic (Clients(px), Enterprise(pe), atomic Due(due), Projects; fO in Clients+Enterprise+Due; fO2 in Projects+Due):

| # | Action | Result |
|---|---|---|
| F1 | unfile fO from Clients | only Clients.px hidden on fO; Enterprise.pe and Due.due untouched. **fO is now an Enterprise client that is not a Client** (members(Clients)=0, members(Enterprise)=1) — nothing refuses it. Refile → back |
| F2 | delete atomic Due | Due.due hidden for good on **every** object carrying it (fO and fO2 — two unrelated collections); dead id stays in their lists; no way back |
| F4 | delete Clients | only Clients.px hidden; Enterprise.pe still shown and writable |
| F5 | two collections each add their own property named `due` | two different propIds: two unrelated columns with the same name (the duplication case) |

## What this means in one paragraph

Values are never deleted, so "data loss" is always **hiding**. Under nesting there are hiding actions whose target
is a collection other than the one that owns the value and other than the object: un-nest (1), re-parent (2),
delete a middle/child collection (4, 10). Two of these (delete middle / delete child) hide an ancestor's values as a
side effect and leave a dangling `parentId`. Un-nest and re-parent are reversible by one call (move back);
delete collection and delete property are not reversible in either model. In the flat model the only hiding
actions are on the owner itself (unfile the object from it, delete it, delete its property).
