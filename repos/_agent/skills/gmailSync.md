# Skill: gmailSync

Gmail in a space: reading synced mail, and syncing it with
connectors:gmailSync@v1 (help() it for backfill, stop, cron, status).

## Reading the synced mail

Answer "what did X and I email about" from the synced corpus, never
the live gmail connector (slower, quota-bound, blind to the cleaned
corpus); go live only for mail not yet synced.

- Each gmail address has one mailbox object in the space:
  `query_objects(space, filter={"any.type": "mailbox"})`. Its mail is
  email_messages records, one per message, id = the Gmail message id.
  Link one email as
  `any://o/<space>/<mailbox_id>/email_messages/<messageId>`.
- Read with `query(space, mailbox_id, "email_messages", filter=…,
  sort=["-internalDate"], limit=…)`, not query_objects. Fields are
  plain keys: threadId, from, to, cc, subject, date, labelIds,
  internalDate (ms), snippet, body (markdown), participants
  (lowercase addresses), list_unsubscribe and precedence (the raw
  headers, "" when absent), summary, notes (the user's own; edit only
  on request). A person: `{"participants": "ruud@ruuda.nl"}`; a label:
  `{"labelIds": "STARRED"}`. Same threadId = one conversation.
- Newsletters and bulk mail: a non-empty list_unsubscribe (or
  precedence bulk/list). Filter or drop them from the records —
  never fetch each message from Gmail again to read a header: that
  doubles the Gmail quota. Mail synced before these fields existed
  lacks them.
- Counts: `aggregate(space, [{"$count": "n"}], object_id=mailbox_id,
  dataset="email_messages")`. c.search covers mail under scope email.

## Syncing

Email is not an app and has no type to install: the first sync in a
space creates the Mailbox type and one mailbox object per address
there. "Add email to space X" = the steps below with `space=X`. A
mailbox shows under Library in the UI and opens as the inbox. Mail is
per space: `status(space)` and the corpus belong to the synced space.

Several Google accounts: each connected account syncs into its own
mailbox object, with its own checkpoint and backfill. Every gmailSync
call takes `account="a@b.c"`; with none it works for the default
account (`use("connectors:googleAuth@v1").accounts()` lists them and
marks the default). More than one connected and the user did not say
which mailbox → ask. `status(space).mailboxes` has one entry per
mailbox synced there. A cron for a second account carries
`"account"` in its args; a cron with none follows the default.

1. Check the credential first:
   `use("connectors:gmail@v1").list_messages(max_results=1)`. Not
   connected → `use("connectors:googleAuth@v1").connect()` (opens
   Google consent in the browser; user-facing turns only), then
   re-check.
2. Settle scope in ONE question before an initial backfill: time
   window (default newer_than:1y), senders to exclude (as `-from:x`,
   never `-category:`), and whether to keep it synced with a cron.
3. Pick the call: a first sync or big backlog = start_backfill (runs
   unattended; its end arrives as a message in this chat, answer it
   with a reply); "stop" = stop_backfill; ongoing = a cron trigger
   running connectors:gmailSync@v1; "sync now" = sync_now with
   max_messages ≤ 50, never looped over a backlog.

Coverage is `status(space).q`, never guessed from dates. A non-zero
skippedCount: tell the user and offer retry_skipped(space).
