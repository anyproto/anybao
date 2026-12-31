# ui-context — where the Main Context page shows in any-ui

Worktree: `x32:~/any/any-ui-wt-organizer` (branch `organizer-main-context`, from origin/main `6be686ffd`). Nothing committed or pushed.
Diff: `shared/reports/ui-context.diff` (474 added lines: 220 spec, 254 code/tests/story). Screenshot: `shared/reports/ui-context.png`.

## What the running client showed first (rig c, space "Smoke Books")

- The page is NOT invisible today. With no client change it appears under **Recent** in the space's Base column and as one more page behind **Everything › Page**. Both drift: Recent moves on, and the Page list does not tell it from any other page.
- Under the default navigation, **Space settings** is the Members / Notifications page (`MembersView`). The page with Mini apps and Collections sections (`SpaceSettingsView`) only shows when the space Library is off. So option B alone would reach a minority of users.

## Spec summary (`docs/specs/2026-12-31-main-context-page.md`)

Recommendation: **A2 + B** — one fixed entry per navigation, no new surface.

| Option | Verdict |
|---|---|
| A1 pinned row under the space in the left sidebar | Rejected. Those rows are per-device pins; a forced row adds a key to the mini-app resolver / order / lit / last-app state and differs per sidebar. A user can already pin the page there by hand. |
| **A2 row at the foot of the space's Base column**, above Customize Base | **Chosen.** Seen on every visit, sits under the types and collections it describes. Precedent: `LibraryDashboardRow`. |
| **B section in Space settings** ("How this space is organized", one tile) | **Kept** for navigations with no Base column. |
| C card on the space home | Rejected. Overview is experimental and its widgets are the editors' choice. |
| D nothing | Rejected. Link, Recent and Page list all drift; a member who joins later never finds it. |

- **Name:** "Main Context" on the row and tile (same as the page title and Bao's link, so one name everywhere). The settings heading explains it: "How this space is organized". "About this space" rejected (promises a welcome page).
- **Empty state:** nothing. No hint row, no Create. The first body is Bao's to write, and a client-side derived ensure on unverified absence is the write `bundles.ts` warns against.
- **Edge cases:** emptied page → entry still opens it, Bao reseeds the skeleton; binned → entry still opens it (marking it is a follow-up); read-only members → see and open, page permissions apply; home space → same entry; AI-free mode → still shown (shared content); direct chats → no bundle, nothing shown.

## Implemented

| File | What |
|---|---|
| `packages/api-core/src/resources/bundles.ts` | `BAO_CONTEXT_BUNDLE_ID = 'bao.context/v1'` |
| `src/lib/api/main-context.ts` | `useMainContextId(spaceId)` — reads the registry row's `rootId`; no request of its own |
| `src/components/formats-browser/LibraryMainContextRow.tsx` (+ test) | the Base column foot row; mounted in `LibraryColumn.tsx` `ColumnFooter` |
| `src/components/spaces/SpaceMainContextSection.tsx` (+ test, story) | the settings section; mounted in `SpaceSettingsView.tsx` (both branches) |
| `docs/specs/2026-12-31-main-context-page.md` | the spec |

No i18n in this repo (strings are inline), so none added.

## Checks (all through `nix develop ~/any/any-ui -c`)

- `pnpm typecheck`: no type errors.
- `pnpm lint:push`: exit 0 (11 of 45 gates ran, the rest skipped as untouched by the diff).
- `pnpm test:run ./src/components/spaces/ ./src/components/formats-browser/`: 715 pass, 0 fail. `__barrel-manifest.test.ts` passed in the earlier run.
- Live: dev server on :5190 against rig c, headless Chrome. The row shows at the foot of Base in "Smoke Books", opens the page, and is lit while it shows (screenshot). Dev server stopped; port 5190 is free.
- **Not verified live:** the Space settings section (needs the space Library switched off). Component test only.

## How to try

```
cd ~/any/any-ui-wt-organizer
VITE_API_TARGET=http://127.0.0.1:7173 VITE_ANYRT_TARGET=http://127.0.0.1:7183 nix develop ~/any/any-ui -c pnpm dev --port 5190 --strictPort
# https://127.0.0.1:5190/ → Spaces → Smoke Books → foot of the Base column
```

## Left as is

- New files are marked intent-to-add (`git add -N`) so `git diff` and the lint gate see them. No content is staged.
- `LibraryMainContextRow` has no Storybook story (the repo asks for one per new component). It is a `NavItem` with a fixed label, like `LibraryDashboardRow`, which has none either.
- The repo rule says not to design around unshipped server work. The bundle comes from the unmerged anybao branch; the spec's frontmatter says so.

## Open questions for the any-ui owners

1. Is the foot of Base the right place, or should the row sit at the top? I chose the foot: the page is reference material and a top row pushes content down in every space.
2. Should the space `…` menu also carry it (reaches the compact rail and Spaces page; costs an item in a menu with several drawn orders)?
3. In Bao's own space Base is already named "Context", so "Main Context" sits under "Context". Acceptable, or rename the row there?
4. Should the page be filtered out of Recent now that it has a fixed row?
5. Binned page: mark the entry? This also needs a Bao-side decision on what it does when the page is in the bin.
6. No Figma node for either the row or the section (`TODO(design)` in both).
