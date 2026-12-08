# Signed capabilities — plan

Status: **outline** (2026-12-08). Not a decision. No ADR is open for
it, and no code may land from this page (`docs/adr/README.md`, working
rule). It records the intent, what the repo already has, and the
questions to answer before an ADR.

First concrete step, decided separately:
[ADR-036](adr/036-credential-grants.md) (credential grants and `admit`
rules).

## Intent

A distributed program carries **signed metadata** beside its source.
The metadata says what the program owns and what may be done with it,
as a **pure predicate** over an effect request:

- the predicate takes the request and answers yes or no;
- it has no side effects;
- it always ends;
- the host runs it before the effect, and a "no" stops the effect.

Two cases it must cover from the start:

1. **Gmail drafts only.** The Google credential may ride a request
   that creates a draft and never one that sends mail.
2. **The secrets read-guard.** No guest request may address the
   secrets object in an any space (ADR-021 §7.1). Today this is a
   hand-written check in the broker.

## What the repo has today

| Piece | State | Where |
|---|---|---|
| The model: "manifest = request, grant = authority", grants bound to the content hash, publisher attestation, trust tiers, attenuation down the import chain | Written as analysis | `docs/00-plan.md`, "Capabilities & trust — CapBAC model" |
| Capability check in the effect pipeline, before replay and execute; the denial is a recorded fact | Implemented. No run path sets a grant set (`main.rs`, `serve.rs`, `runner.rs`), which is the permissive profile | ADR-002 §2; `broker.rs` (`grants`, `cap_of`) |
| `GrantSet`, `GrantLedger`, `Attestation`, `decide` | Code and unit tests; marked `dead_code`, nothing calls it | `runtime/src/caps.rs` |
| Capability sidecar `manifest.json` (`reads`, `writes`, `net`, `connectors`, …) | Deployed with the program and mixed into its fingerprint. Not enforced | `runtime/src/deploy.rs` |
| Declared credentials with `hosts` | Enforced at injection | ADR-021 §7/§8.1 |
| Credential grants with `admit` rules | Proposed | ADR-036 |
| Secrets read-guard | Enforced, hand-written | `broker.rs`, `secrets_read_guard` |
| Frame chain: each effect carries the chain of loaded modules | Decided in ADR-004 §5 and ADR-009 §7. No code for it was found on 2026-12-08 | — |
| Authorship of a record in a space | Signed by the any-sync ACL | upstream |
| Fuel limit and the effect boundary of the guest kernel | Implemented | ADR-003 |

So the model exists as a sketch. This plan adds two things to it: the
capability is a predicate program, not a name pattern, and it is
signed.

## Two layers, with different needs

**Layer 1 — resource policy.** The owner of a resource (a credential,
a store) declares which requests may use it. The host checks the
content of the request. It does not need to know who the caller is.

**Layer 2 — program confinement.** A program declares what it may
reach ("http, only these urls"). The host must know which program made
the request.

| | Layer 1 | Layer 2 |
|---|---|---|
| Protects | The resource, from every caller | The user, from a bad program |
| Needs caller identity | No | Yes |
| Covers Gmail drafts, the secrets guard | Yes | No |
| First step | ADR-036 | Not started |

Layer 2 alone does not cover the Gmail case. The reviewed gmail
program is not the threat. The threat is other code that names the
same credential: a cell, an agent-authored program, text injected
through a mail. A limit on the gmail program does not bind that code.

Layer 2 has a hard problem that layer 1 does not have. All programs of
a run share one Python interpreter. A cell can call the internals of
another module, and the frame chain of ADR-004 §5 is kept by `use()`
wrappers inside the guest. So the host cannot trust the caller
identity today. Layer 2 needs one of:

- one wasm instance per program, so the host sees the origin of each
  effect;
- or a clear statement that it guards against mistakes and not against
  hostile code.

## Fixed points

These hold for any answer to the open questions. ADR-036 already
follows them.

1. **One request view.** The host builds one canonical form of an
   effect request (for http: method, parsed url, headers without the
   credential, body, credential ref and account). Every predicate
   reads this view and nothing else.
2. **A chain of predicates per request.** Host built-ins first (the
   secrets guard), then the policy of the resource, then the
   capabilities of the program (layer 2).
3. **The declaration lives with the owning program** and is covered by
   the same signature as the source.
4. **A refusal is a typed, recorded effect result.** It replays
   without the predicate. The record names the predicate by hash.
5. **Fail closed.** No matching rule means no. A runtime that does not
   understand a capability section does not load the program.
6. **Grants stay on the user side** (00-plan): the manifest asks, the
   user's ledger gives, keyed by the content hash.

## Open questions

1. **The predicate language.**

   | Option | For | Against |
   |---|---|---|
   | Declarative rules (ADR-036 `admit`) | Small, easy to read on a consent card, ends by construction | Grows a field for each new case |
   | An expression language that always ends (CEL class) | Ends by construction, expressive, reviewable | A second language in the runtime |
   | Guest Python in a sealed kernel instance: no effects, a fuel limit | One language; the kernel already has fuel and the effect boundary | Cost per request, harder to review, "always ends" becomes "is cut off" |

   To measure before the choice: the cost of one predicate call per
   http effect for each option.
2. **What is signed, and by whom.** In a space the ACL already signs
   the author. The attestation of 00-plan (publisher signature over
   source hash, manifest hash and spec) covers a copy into another
   space. Open: the key, the directory of trusted publishers, and
   revocation.
3. **Consent.** Where the user sees a capability, in what words, and
   when a changed predicate asks again. 00-plan proposes: ask again
   only when the new set is wider. "Wider" is easy for name patterns
   and hard for predicate programs.
4. **One manifest.** Today the metadata is spread over the `__any_*__`
   markers in the source, `manifest.json`, and the declared
   credentials. A signed manifest needs one canonical form.
5. **Layer 2 identity.** Isolation per program, or advisory only (see
   above). Agent-authored programs (ADR-013) and shell effects
   (ADR-024 defers all restrictions) are the first users.
6. **Other effect families.** The request view is defined for http.
   `sh.*`, `fs.*` and data effects need their own view (ADR-021 §7:
   "the binding is per effect family").
7. **The fate of `caps.rs`.** Wire it as the grant ledger, or replace
   it.

## Order of work

1. **ADR-036** — grants and `admit` rules for managed credentials.
   Builds the request view and the single call site.
2. **Move the secrets read-guard onto the request view** as the first
   host built-in. No behavior change; it proves the view is enough.
3. **Measure and choose the predicate language** (question 1).
4. **ADR: signed manifest** (questions 2 to 4). `admit` rule lists
   compile to the chosen form, so ADR-036 declarations keep working.
5. **ADR: program confinement** (questions 5 to 7).

Steps 2 and 3 are small and independent. Steps 4 and 5 are each a
design round.
