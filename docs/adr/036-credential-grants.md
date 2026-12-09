# ADR-036: Credential grants and `admit` rules — a managed credential declares what its tokens may do

Status: **Accepted** (2026-12-09)
Date: 2026-12-08
Builds on: ADR-002 (effect boundary), ADR-011 (OAuth custody),
ADR-021 §7/§8.1 (host binding, declared refs)
Amends: ADR-011 §5, §6, §8; ADR-021 §7
Leads to: [`docs/signed-capabilities-plan.md`](../signed-capabilities-plan.md)
First user: the Google `drafts` grant, specified in ADR-011 (a
separate change)

## Context

A managed OAuth credential has one binding today: `hosts` (ADR-021
§7). Inside those hosts its token may ride any request. Three facts
make that too wide.

1. **A provider scope is often wider than the product wants.** The
   forcing case is Gmail drafts. Google has no scope for drafts
   without send: `users.drafts.create` and `users.drafts.send` accept
   the same scopes, and the description of `gmail.compose` is "Manage
   drafts and send emails."
   ([scopes](https://developers.google.com/workspace/gmail/api/auth/scopes),
   read 2026-12-08). A token that can create a draft can send mail.
2. **Any code can name the credential.** A cell or an agent-authored
   program can call `http.post(url, credential={"ref": ...})`. The
   method list of a connector is not a limit. The agent reads text
   that other people write (mail, web pages), so an injected
   instruction can reach that call. The limit must be in the host.
3. **A secret row reaches every device of the account** (ADR-021 §4).
   A device on an older `anyrt` gets the same refresh token and has
   none of the checks this ADR adds.

Also, the guest chooses the scopes of a consent today (`oauth.connect`
`scopes`). A guest that can ask for any scope can ask for a wider
token than the product intends.

## Decision

### 1. A managed credential declares grants

The program that owns a managed ref declares its **grants**. A grant
is one set of scopes, one token, and the list of requests that token
may ride. `grants` is a sibling of `about` in `__any_credentials__`
(ADR-021 §8.1):

```json
{"ref": "connector.oauth.<provider>",
 "about": {"label": "...", "hosts": ["..."]},
 "grants": [
   {"name": "read",
    "scopes": ["..."],
    "admit": [{"methods": ["GET", "HEAD"]}]},
   {"name": "drafts",
    "label": "Create drafts",
    "scopes": ["..."],
    "admit": [{"methods": ["POST"], "host": "api.example.com",
               "path": "/v1/users/me/drafts"}]}
 ]}
```

- The first grant is the base grant. Its name is `read` by convention.
- `about.hosts` stays the outer bound and the text of the card. A
  request must pass `hosts` and then one `admit` rule.
- A ref that declares no `grants` behaves as before this ADR: one
  grant, any method, `hosts` only.

The declaration lives with the owning program, in the repo space. The
space ACL signs it today (only the owner writes the space). This is
the place where a signed capability will live later; see §6.

### 2. The host selects the token by the request

For each credentialed request on a ref with grants, the broker:

1. builds the **request view**: method, the url as the `url` crate
   parses it (the form that goes on the wire), headers without the
   credential, the body, and the credential's `ref` (and its
   `account`, when the credential names one);
2. checks `hosts`, as today;
3. takes the **first grant with an `admit` rule that accepts the
   view**;
4. with no such grant, fails typed `credential_request_refused`
   before it reads any token;
5. injects the token of that grant. A missing token fails
   `not_connected` for the base grant and `grant_required` for any
   other. The `grant_required` message names the grant.

Step 3 is a selection and a gate in one. It fails closed: a request
that no rule accepts gets no token, and a request that the wrong rule
accepts gets the weaker token, which the provider refuses.

The check runs after the effect is recorded and before the request is
sent (ADR-021 §4). The refusal is in the trace and replays without the
declaration. The http record carries `meta.credential: {ref, grant}`;
a refused request carries `{ref}`.

A ref with no declared grants keeps the order it had: the token first,
then `hosts`.

### 3. `admit` rules

A rule is data. v1 has four fields:

| Field | Meaning |
|---|---|
| `methods` | Required. HTTP methods, upper case. |
| `host` | Optional. Compared as `hosts` entries are (ADR-021 §7). Absent admits any host that `hosts` admits. |
| `path` | Optional. Path pattern, below. Absent admits any path. |
| `json_forbid` | Optional. The body must be a JSON object that has none of these top-level keys, compared without case. A body that is not a JSON object is refused. So is a request whose `Content-Type` is not `application/json`: the server must read the body as the check did. |

Path patterns match whole segments of the parsed path:

- a literal segment matches itself;
- `*` matches one segment;
- a segment that ends in `*` matches a segment with that prefix.

A literal segment is compared with the segment on the wire, byte for
byte. A percent-escape or another case does not match.

A rule that admits a method other than GET and HEAD is a write rule.
It is stricter in two ways:

- A `*` matches only `[A-Za-z0-9._@-]+`. So a percent-escape cannot
  carry a `/` or a `..` past the pattern.
- The request has no query. No v1 rule reads the query, and a
  parameter can change what a write does.

No rule admits a request with a method-override header
(`X-HTTP-Method-Override`, `X-HTTP-Method`, `X-Method-Override`). A
rule gates the method on the request line; such a header asks the
server to run another one.

The list stays short on purpose. A fifth field is a reason to do the
work in §6, not to grow this table.

### 4. One token per grant, and the host owns the scopes

- **Storage.** The base grant keeps the keys of ADR-011 §3
  (`<handle>.refresh`, `<handle>.granted_scopes`). Another grant adds
  its name: `<handle>.<grant>.refresh` and
  `<handle>.<grant>.granted_scopes`. The token cache and the
  single-flight gate (ADR-011 §6) are keyed by handle and grant. A
  design that keeps several accounts per provider puts its account
  part after the handle and before the grant.
- **An older runtime reads only the base keys.** It never holds a
  token of another grant. This is the answer to fact 3: the wider
  token does not exist on a device that cannot fence it.
- **`oauth.connect` takes a grant name, not scopes.** The payload
  gains `grant`, which defaults to the base grant. The host reads the
  scopes from the declaration and adds the identity scopes the
  provider needs to name the account. For a ref with grants, a
  `scopes` field fails typed `scopes_not_allowed`. The descriptor's
  `default_scopes` stays for a ref with no declared grants (`anyrt
  run`, a provider with no declaration).
- **Each consent asks for exactly the scopes of its grant.** The host
  never asks a provider to merge earlier grants into a new token. So a
  later consent for one grant does not widen the token of another.
  The identity scopes come from the provider descriptor
  (`identity_scopes`).
- **A name the ref does not declare** fails typed `unknown_grant`. The
  message lists the declared names.
- **Another grant goes to a connected account.** With no base grant
  on the account the call means, `oauth.connect` for another grant
  fails `not_connected` and opens no consent. The consent sends that
  account's address in the descriptor's `login_hint_param`. The
  address in the token response decides where the grant is stored
  (ADR-011 §11.2). If that address is not a connected account, the
  host revokes the token, stores nothing and fails typed
  `account_mismatch`: alone, the grant would be a token with no
  account.
- **One consent is pending per provider** (ADR-011 §11.4). A `connect`
  for the same account and grant joins it; any other fails
  `consent_busy`.
- **`oauth.refresh`** payload and `meta.credential` gain `grant`.
  `invalid_grant` drops that one grant.
- **`oauth.status`** lists the grants that hold a token:
  `grants: [{name, scopes}]`.
- **`oauth.disconnect`** gains an optional `grant`. With no `grant`, or
  with the base grant, it revokes at the provider and deletes every
  grant. With a `grant` that is not the base grant it deletes that one
  token. It calls the provider's revoke endpoint only when the
  descriptor says that a revoke is limited to one token
  (`revoke_is_per_token`, default false); else the result has
  `revoked: false`.
- **A declaration this runtime cannot read admits nothing.** A rule
  field from a newer deploy makes the grant list empty: `oauth.connect`
  fails `credential_request_refused`, and no request gets a token.

### 5. Phasing

One topic, one commit.

1. Deploy and the declared table read `grants`. Validation at deploy:
   names, scopes, rule fields, no unknown rule field.
2. Host: storage per grant, `oauth.connect` by grant name, refresh,
   status, disconnect.
3. Broker: the request view, `admit`, selection, the typed refusals,
   `meta.credential.grant`.

After these three commits no behavior changes for a deployed
connector: none declares `grants` yet. The first declaration ships
with its connector.

### 6. Relation to signed capabilities

This ADR is the first, narrow form of a resource policy: the owner of
a credential declares a predicate over requests, and the host runs it.
The later design replaces the rule list with a signed predicate
program. Four things here are chosen so that the change is local:

| Stays | Changes later |
|---|---|
| One request view, built once, read by every check | The secrets read-guard (ADR-021 §7.1) moves onto it |
| "First grant that admits" at one call site in the broker | The body of `admit`: a rule list becomes a predicate |
| The declaration lives with the owning program | It moves into the signed manifest |
| The record names the grant that decided | It also names the predicate by hash |

Plan and open questions: [`docs/signed-capabilities-plan.md`](../signed-capabilities-plan.md).

### 7. Amendments to other ADRs

- ADR-011 §5: the guest does not choose scopes for a ref with grants.
  `oauth.connect` takes `grant`.
- ADR-011 §6: one cached access token and one refresh gate per grant.
- ADR-011 §8: disconnect per grant, as in §4.
- ADR-021 §7 says the http binding of a row is `hosts`. For a ref with
  grants the binding is `hosts` and then `admit`.

## Consequences

- A limit such as "the agent cannot send mail" becomes a fact of the
  host, not of a connector's method list. It holds for cells,
  agent-authored programs and injected instructions, and it holds on a
  fleet with older runtimes.
- For a ref with grants, a request that no rule admits fails, also for
  code that worked by accident before.
- One token per grant: more refresh lifecycles, more rows to show in
  the UI.
- A new write endpoint needs a new rule in the connector's
  declaration, and a runtime change only when the rule needs a new
  field.
- The rule format is small and will not stay small if it grows case by
  case. §6 is the exit.

## Open questions

1. **Static refs.** `connector.key.*` refs have no scopes, but an
   `admit` list would also be useful for them (a read-only use of a
   full-access API key). Not in v1. The request view and the rule
   matcher do not depend on OAuth, so this is a later, small step.
2. **The query.** No v1 rule reads the query, so a write rule admits
   none (§3). A write that needs a parameter, or a provider that
   selects an action by one, needs a rule field or the predicate of
   §6.
