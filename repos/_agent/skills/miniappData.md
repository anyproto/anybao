# Skill: miniappData

Data in a custom mini app: value shapes, live views, paging, limits, what it cannot do. Read this before you write one that reads or writes objects.

## Shared or per window
- Shared and live: `useAnytypeState` (ONE value per mini app: call it
  once, keep it small) and `any.data`. All who have it open see a
  change at once. The last write wins: a list several people edit goes
  in `any.data`, one record per item.
- View state (screen, filter, draft, selection): `React.useState`; a
  reload resets it. Nothing can be saved per person.

## Values
Read keys and options, never guess them:
```js
// once, in an effect → [{key, name, format, multiple?, options?, targets?, writable}]
any.properties.list("task").then(setProps, fail);
// props is loaded; row is an object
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
  `invalid_params`. Check typed input first.
- An empty value is absent. An ascending sort puts those rows first.
- icon: one emoji.

People: `author`, `modifiedBy`, a message's `creator` are person ids:
```js
any.me.get().then(setMe, fail); // {id, name, canEdit}: no canEdit, no edit controls
any.members.list().then(ms => // [{id, name, active}]
  setNames(Object.fromEntries(ms.map(m => [m.id, m.name]))), fail);
```

## Live
Until `loading` ends, `rows` can be those of the previous query.
Records of an object (chat, page blocks) have no subscribe: watch the
object, read again when `modifiedAt` moves:
```js
var chat = useAnyQuery({type: "general_chat"}).rows[0]; // hidden from types.list
React.useEffect(() => { if (chat) any.records.query(chat.id, "chat_messages",
  {sort: ["-createdAt"]}).then(r => setMessages(r.records), fail);
}, [chat && chat.id, chat && chat.modifiedAt.$date]);
```

## Limits
- 16 subscriptions (`too_many`): one query, grouped in code, not one
  per row. `include: ["contact"]` adds an owner's properties to rows.
- 200 rows a page, no offset or count: show "200+". After `last`, with
  sort `["-createdAt"]`: `{"$or": [{createdAt: {"$lt": last.createdAt}},
  {createdAt: last.createdAt, id: {"$gt": last.id}}]}`.
- 200 calls in 10 s, reads too. Bulk writes: a few at a time, and wait:
```js
async function each(items, write) {
  var queue = items.slice();
  await Promise.all([1, 2, 3, 4].map(async () => {
    while (queue.length) { var item = queue.shift();
      for (;;) try { await write(item); break; } catch (e) {
        if (e.code !== "rate_limited") throw e;
        await new Promise(r => setTimeout(r, 2000)); } } }));
}
```
- A malformed id: `invalid_params`; an unknown one: `not_found`. `get`
  still answers for an object in the bin.

It cannot, so do not promise it: file an existing object under a
collection (only `create` can), restore from the bin, open an external
link, search page bodies, write one (`any.open(id)`: edit there).
