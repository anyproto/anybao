# Server/API defects from the trace audit (H9) — triage by the any@v1 agent

Both reproduced on rig c (server f1ee006f); both are any@v1 client bugs, fixed in repos/_agent/programs/any@v1/program.py. No server defect to file.

1. `400 type.not_a_type` when a new option name is written on a collection-owned choice property.
   Cause: `_apply_option_patches` PATCHed `/v1/spaces/:s/types/:ownerId/properties/:propId` for every owner; a collection owner needs
   `/collections/:ownerId/properties/:propId`. Fix: the route comes from `_props_path`. Verified: create_object with a new option on a
   collection property returns `createdOptions: [{key: "sci_fi", …}]`.

2. `list_available_apps()` says `installed: False` while `list_apps()` shows the app (tasks).
   Cause: the catalog's `tasks` usecase lists `system:project/v1` and `system:area/v1` as bundle rows of their own beside
   `system:project/v2` / `system:area/v2` (which declare `supersedes`); `_app_state` required every row, and a space holds only one of each pair.
   Fix: a row that another row of the usecase supersedes is not a requirement. Verified on rig c home: tasks installed True.

Not looked at: `set_option` with a key and an options object -> `400 request.invalid_field … a set carries a leaf value` (f-r3 s04). From the
signature (`set_option(space, type_key, prop_key, option, name=None, color=None, pos=None)`) this is a caller passing a dict as `name`; a
type check with a clear message would be the fix.
