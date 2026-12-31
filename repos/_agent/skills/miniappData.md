# Skill: miniappData

Data in a custom mini app: value shapes, settings, live views, limits. Read it before you write one with data.

## Shared, personal, per window
- Shared and live: `useAnytypeState` (ONE small value: call it once)
  and `any.data`. The last write wins: a list several people edit is one
  `any.data` record per item.
- A person's settings (start screen, filters, sort): one `any.data`
  record, id `me-<person id>`. Every member can read it: nothing
  private. Read once, at open; then each window
  keeps its own. Save every choice, also an unchanged one.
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
var p = props.find(p => p.key === "status"), v = (row.properties.task || {}).status || [];
h("select", {value: v[0] || "", onChange: e => any.objects.update(row.id,
  {properties: {task: {status: e.target.value ? [e.target.value] : null}}}).catch(fail)},
  h("option", {value: ""}, "None"),
  p.options.map(o => h("option", {key: o.key, value: o.key}, o.name)));
```
- Always lists, also for one value: choice `["<option key>"]`, relation
  `["any://<object id>"]`, member `["any://u/<person id>"]`. A write
  replaces the whole list.
- date: midnight UTC; show `v.$date.slice(0, 10)`, not local time.
- `NaN`, a bad date, an unknown option, a link to no object:
  `invalid_params`.
- An empty value is absent; ascending, those rows sort first.
- icon: one emoji.

People: `author`, `modifiedBy`, a message's `creator` are person ids.
`any.me.get()` → `{id, name, canEdit}`: no `canEdit`, no edit controls.
`any.members.list()` → `[{id, name, active}]`: map id to name.

## Live
A changed query gives `rows: []`, `loading: true` at once; if only
`limit` grows ("Show more"), the current rows stay.
Records of an object (chat, page blocks) have no subscribe: watch the
object, read again when `modifiedAt` moves:
```js
var chat = useAnyQuery({type: "general_chat"}).rows[0]; // hidden from types.list
React.useEffect(() => { if (chat) any.records.query(chat.id, "chat_messages",
  {sort: ["-createdAt"]}).then(r => setMessages(r.records), fail);
}, [chat && chat.id, chat && chat.modifiedAt.$date]);
```

## Limits
- 16 subscriptions (`too_many`): one query for all rows, not one each. `include: ["contact"]` adds an owner's properties to rows.
- 200 rows a page, no offset or count: show "200+". After `last`, with
  sort `["-createdAt"]`: `{"$or": [{createdAt: {"$lt": last.createdAt}},
  {createdAt: last.createdAt, id: {"$gt": last.id}}]}`.
- 200 calls in 10 s, reads too. Bulk writes: 4 at a time, each in
  `paced(() => …)`:
```js
async function paced(write) {
  for (;;) try { return await write(); } catch (e) {
    if (e.code !== "rate_limited") throw e;
    await new Promise(r => setTimeout(r, 2000));
  }
}
```
- Malformed id: `invalid_params`; unknown: `not_found`. `get`
  still answers for an object in the bin.

It cannot, so do not promise it: file an existing object under a
collection (only `create` can), restore from the bin, open an external
link, search page bodies, write one (`any.open(id)`: edit there).
