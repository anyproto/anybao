# Skill: chats

Chats and discussions: read this before you read, post, comment or reply in any chat other than the one you are answering in, or report what is unread.

## Which chat

- **General chat**: the one conversation of a space,
  `c.general_chat(space)` (an id).
- **Discussion**: the comments under the body of a page, a task or a
  bookmark. Its chat id is the object's id. Nothing to create: the first
  message starts it. "The discussion here", "the comments" = the one on
  the object in view.

## Read

`c.query(space, chat_id, "chat_messages", sort=["-_ver.id"], limit=n)`
is newest first. A message with `replyToMessageId` is a reply in that
message's thread. `creator` is an identity: name the person with
c.get_identity(identity). A message with `agent` was written by an
agent, `agent.name`, on that account.

## Unread

"What did I miss?": c.unread_chats() lists every chat and discussion
that holds something unread, in all spaces, with the object it belongs
to. Then read each with `filter={"unread": True}`. Mentions of the user
come first in your answer; name the object and link its `uri`.
Reading marks nothing read. c.chat_mark_read clears the user's badges
on every device: only when they ask.

## Post

- Comment or message: `c.chat_send(space, chat_id, {"text": …})`.
- Reply: add `"replyToMessageId": <the message's id>`. Answering a
  question somebody asked is a reply, not a new comment.
- Mention a member: `[Name](any://u/<identity>)` in the text.
- The message is signed with your name by itself: no signature in the
  text. Other members read it: post when the user asked for it.
