# Skill: miniappData

Data in a custom mini app: value shapes, settings, live views, limits, links. Read it before you write one, with `full_output: true`.

## Where state lives
- Shared and live: `useAnytypeState` (ONE small value: call it once)
  and `any.data`. The last write wins: a list several people edit is one
  `any.data` record per item.
- Render a shared value or a live row directly, never from a copy in
  `React.useState`: the copy goes stale when another window writes, and
  the next click writes the old value back. Only a draft being typed is
  a copy; write it on blur, Enter or a button.
- A person's settings (screen, filters): one `any.data` record, id
  `me-<person id>` (ids: 1-128 of `A-Za-z0-9._:-`; a removed one is
  burnt). Every member can read it: nothing private. Read once, at open;
  then each window keeps its own. Save every choice, even unchanged.
- Drafts, a selection: `React.useState`.
```js
function useMySettings(initial) { // → [mine, save]
  var [mine, setMine] = React.useState(null); // null: loading, render nothing
  React.useEffect(() => {
    any.me.get().then(m => any.data.query({filter: {id: "me-" + m.id}})).then(
      r => setMine({...initial, ...r.records[0]}), e => { fail(e); setMine(initial); });
  }, []);
  return [mine, fields => {
    setMine(old => ({...old, ...fields})); // `canEdit: false`: only this
    any.me.get().then(m => any.data.set("me-" + m.id, fields))
      .catch(e => e.code === "forbidden" || fail(e));
  }];
}
```
  Leave them out of lists: `{filter: {id: {"$not": {"$regex": "^me-"}}}}`.

## Values
Read keys and options, never guess (`fail` shows `error.code`):
```js
// → [{key, name, format, multiple?, options?, targets?, writable}]
any.properties.list("task").then(setProps, fail);
var p = props.find(p => p.key === "status"), v = (row.properties.task || {}).status;
h("select", {value: v?.[0] || "", onChange: e => any.objects.update(row.id,
  {properties: {task: {status: e.target.value ? [e.target.value] : null}}}).catch(fail)},
  h("option", {value: ""}, "None"),
  p.options.map(o => h("option", {key: o.key, value: o.key}, o.name)));
```
- Lists, even for one value: choice `["<option key>"]`, relation
  `["any://<object id>"]`, member `["any://u/<person id>"]`. A write
  replaces the whole list.
- date: midnight UTC; show it as `v.$date.slice(0, 10)`, not in local
  time, or some people see the day before.
- `invalid_params`: `NaN`, a bad date, an unknown option, a link to no
  object, a malformed id (an unknown one: `not_found`), a filter or sort
  on a type the query does not name.
- An empty value is absent; an ascending sort puts it first.
- icon: one emoji.

`author`, `modifiedBy`, `creator` are person ids.
`any.me.get()` → `{id, name, canEdit}`: no `canEdit`, no edit controls.
`any.members.list()` → `[{id, name, active}]`: map id to name.

## Live
A changed query gives `rows: []`, `loading: true`; if only `limit` grows
("Show more"), the current rows stay while it loads. Records of an object
(chat messages, page blocks, a dataset) have a hook too. It waits while
the id is null:
```js
// useAnyRecords(objectId, dataset, query) → {rows, hasNext, loading, error}
var chat = useAnyQuery({type: "general_chat"}).rows[0]; // types.list hides this type
var messages = useAnyRecords(chat && chat.id, "chat_messages",
  {sort: ["-createdAt"], limit: 50}).rows; // newest first
```
Keep the order of the rows: a message's `createdAt` is a label (the
author's clock), so never sort by it yourself. Outside React:
`any.records.subscribe(objectId, dataset, query, onPage, onError?)`.

## Limits
- 16 subscriptions, hooks included (`too_many`): one query for
  all rows, not one each. `include: ["contact"]` adds an owner's
  properties to rows.
- 200 rows a page, no offset or count: show "200+". The next page
  of objects sorted `["-createdAt"]`: `{"$or": [{createdAt: {"$lt": last.createdAt}},
  {createdAt: last.createdAt, id: {"$gt": last.id}}]}`.
- 200 calls in 10 s, reads too. Bulk writes: 4 at a time, and a
  refused one waits:
```js
async function each(items, write) { // each(rows, r => any.objects.update(r.id, changes))
  var queue = items.slice();
  await Promise.all([1, 2, 3, 4].map(async () => {
    while (queue.length) {
      var item = queue.shift();
      for (;;) try { await write(item); break; } catch (e) {
        if (e.code !== "rate_limited") throw e;
        await new Promise(r => setTimeout(r, 2000));
      }
    }
  }));
}
```

## Actions
- `any.objects.update(id, {file: ["contact"], unfile: […]})`: into and
  out of collections, with `properties` in the same call.
- Undo of `remove`: `any.objects.restore(id)`. `get` answers for a
  binned object too, with `bin` in `collections`.
- `any.openLink(url)`, http(s): the client asks first; plain links do
  nothing. Only on a click on a link or button the person sees, never
  on load; no space data in the address unless asked for. `cancelled`
  is a No, not an error. 10 a minute.

It cannot search page bodies, write one (`any.open(id)`: edit there) or
list the bin.
