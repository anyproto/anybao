# Skill: miniappStyles

The look of a custom mini app: read this before you write or restyle one with more than one screen, a sidebar or its own CSS.

## What you get with no CSS

The client gives every mini app its font, its theme and plain controls.
A page with no CSS already looks like the app:

- `button`: a pill with a thin border, 28px high, a hover fill.
- `input`, `select`, `textarea`: a rounded field on the input colour.
  Put them in a `div`, never a `form`: the frame blocks submission.
- `table`: a line under each row, muted headers. `a`: the accent colour.
- Page background, text colour, 14px text, and the focus ring.

Your own rules win over these, so write CSS only for what is missing.
Never set a font family. Never write a colour as hex, `rgb()` or a name:
the user switches between Light, Dark and custom themes while the mini
app is open, and only the variables follow.

## Theme variables

Use them as `var(--color-bg-default)`:

| for | variable |
|---|---|
| page background | `--color-bg-default` |
| raised card, popup | `--color-bg-elevated` |
| text | `--color-fg-primary` |
| secondary text; hints | `--color-fg-secondary`; `--color-fg-tertiary` |
| dividing line; control border | `--color-bg-border`; `--color-surface-border` |
| hovered row; selected row | `--color-surface-hover`; `--color-surface-selected` |
| accent | `--color-accent-default` |
| danger: a delete button, an error text | `--color-danger-default` |
| corner radius | `--radius-lg` |

The rest follow the same naming: `--color-<group>-<role>`, `--radius-<size>`.
A name that does not exist sets nothing, so keep to this table unless
you know the name.

## App with a sidebar

Five classes build it. Pass `layout="app"` to `create` or `update` with
this skeleton: the frame fills the pane and each column scrolls alone.

```html
<div class="any-app">
  <nav class="any-sidebar">
    <div class="any-header">Habits</div>
    <button class="any-sidebar-item" aria-current="page">Today</button>
    <button class="any-sidebar-item">All</button>
  </nav>
  <main class="any-content">
    <div class="any-header">Today</div>
    …
  </main>
</div>
```

- `any-sidebar-item` goes on a `button` or an `a`; `aria-current="page"`
  marks the open one. Move it when the screen changes.
- `any-header` is the title row, the first child of either column. It
  scrolls with the column. To keep it in place in `any-content`:
  `position: sticky; top: -16px; z-index: 1; background: var(--color-bg-default)`.
- In React: `h("button", {className: "any-sidebar-item",
  "aria-current": open ? "page" : undefined}, "Today")`.

The sidebar is 288px wide in every pane. For a narrow one, stack them:

```css
@media (max-width: 640px) {
  .any-app { flex-direction: column; }
  .any-sidebar { flex: none; max-block-size: 35vh; }
  .any-content { min-block-size: 0; }
}
```

A mini app with one screen needs no classes: give the root a padding of
16px and leave `layout` out.
