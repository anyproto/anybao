"""The `any` server client — read and write everything in a space.

Flat surface: every space-scoped function takes `spaceConfig` FIRST;
account-level calls take none. Types, collections and properties are
named by xKey — resolved to content ids both ways; rows come back
xKey-nested. Errors raise `AnyError` ({code, message} from the wire);
a bad spaceConfig is a TypeError naming the accepted forms.
"""

__any_tool__ = True  # agent-callable (ADR-010 §4)
__any_listing__ = "names"  # `## Tools` lists the method names (ADR-010 §3)

# Built on the http syscall: JSON transport, error-envelope mapping
# (AnyError), the NUL write guard, typed per-route calls.

import inspect
import json
import re


def _sanitize_nuls(obj):
    """Strip NUL bytes from strings before any write — anyenc/fastjson
    rejects \\x00 in JSON strings, so we guard at the write boundary.
    Binary-ish HTTP bodies are the realistic source.
    """
    if isinstance(obj, str):
        return obj.replace("\x00", "�") if "\x00" in obj else obj
    if isinstance(obj, dict):
        return {k: _sanitize_nuls(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_nuls(v) for v in obj]
    return obj


# A leading `# Title` / `## Title` line (blank lines before it, the
# heading's own line end and the blank lines after it) — the match runs
# from the start of the body to the first content line below the heading.
_TITLE_HEADING = re.compile(
    r"\s*#{1,2}[ \t]+(.+?)[ \t]*#*[ \t]*(?:\n(?:[ \t]*\n)*|\Z)")


def _title_key(text):
    return " ".join(str(text).split()).casefold()


def _strip_title_heading(content, title):
    """Drop a leading `# Title` / `## Title` that repeats the object's
    name — the editor already shows the name above the body, so the
    page would open with the title twice (weaker models write it on
    nearly every create). Only the first non-blank line, only an exact
    (case/whitespace-insensitive) match; anything else is kept.
    """
    if not isinstance(content, str) or not title:
        return content, False
    m = _TITLE_HEADING.match(content)
    if not m or _title_key(m.group(1)) != _title_key(title):
        return content, False
    return content[m.end():], True


# The collections a program is filed under (ADR-010 §4a) — the closed
# set that deploy and programs@v1 write; list_programs reports them.
_PROGRAM_COLLECTIONS = ("connector", "plugin", "any_ui")


_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu",
    "я": "ya", "і": "i", "ї": "yi", "є": "ye", "ґ": "g",
    "ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss",
    "à": "a", "á": "a", "â": "a", "ã": "a", "å": "a", "æ": "ae", "ç": "c", "è": "e",
    "é": "e", "ê": "e", "ë": "e", "ì": "i", "í": "i", "î": "i", "ï": "i", "ñ": "n",
    "ò": "o", "ó": "o", "ô": "o", "õ": "o", "ø": "o", "ù": "u", "ú": "u", "û": "u",
    "ý": "y", "ÿ": "y", "œ": "oe", "ł": "l", "ń": "n", "ś": "s", "ź": "z", "ż": "z",
    "ą": "a", "ę": "e", "ć": "c", "č": "c", "š": "s", "ž": "z", "ř": "r", "ě": "e",
    "ů": "u", "ő": "o", "ű": "u", "ğ": "g", "ı": "i", "ş": "s",
}


def _ascii_name(name):
    """A display name in ASCII letters: Cyrillic and Latin letters with
    marks are transliterated ("Книги" -> "Knigi", "Bücher" -> "Buecher");
    any other non-ASCII letter becomes `u<hex code point>`, so the key
    stays ASCII and stable. ASCII passes through untouched.
    """
    out = []
    for ch in str(name):
        if ch.isascii():
            out.append(ch)
            continue
        low = ch.lower()
        if low in _TRANSLIT:
            t = _TRANSLIT[low]
            out.append(t.capitalize() if ch != low and t else t)
        elif ch.isalnum():
            out.append(f"u{ord(ch):x}")
        else:
            out.append("_")
    return "".join(out)


def _slugify_xkey(name):
    """Stable snake_case ASCII key from a display name: "Agent Memory"
    -> "agent_memory", "ComicBook" -> "comic_book", "Книги" -> "knigi".
    """
    return _slugify_raw(_ascii_name(name))


def _slugify_raw(name):
    """The slug without transliteration — what named a definition
    before keys were kept ASCII; read to find those again.
    """
    out = []
    prev_lower = False
    for ch in str(name):
        if ch.isalnum():
            if ch.isupper() and prev_lower:
                out.append("_")
            out.append(ch.lower())
            prev_lower = ch.islower() or ch.isdigit()
        else:
            out.append("_")
            prev_lower = False
    slug = "".join(out)
    while "__" in slug:
        slug = slug.replace("__", "_")
    return slug.strip("_")


# Recovery hints appended to known error codes. The server message
# states the fault (and for these codes enumerates the fix material —
# accepted fields / the unset variable); the hint adds the client-side
# idiom that resolves it. Keep entries to codes where a local action
# exists — never paraphrase the server message itself.
_HINTS = {
    "file.not_available": (
        "the file's bytes have not synced to this device yet (attach "
        "still in flight from the sender) — tell the user and read it "
        "again later; do not retry in a loop"),
    "request.unknown_field": (
        "strict body — resend with only the accepted fields named in "
        "the message; stray keys are rejected, never silently dropped"),
    "object.id_required": (
        "an id variable was unset — re-query the id in this same cell "
        "instead of retyping or interpolating a stale one"),
    "filter.unknown_operator": (
        "the filter GRAMMAR is wrong (operator token), not your keys — "
        "readable xKey paths are fine, they resolve client-side; pick "
        "an operator from the list in the message"),
    "filter.invalid": (
        "the filter GRAMMAR is wrong at the named path (operand type / "
        "array shape), not your keys — readable xKey paths are fine, "
        "they resolve client-side"),
}


# --- ADR-017: guest-owned agent stores (brain + chat logs) -------------------
# The writer ensures its store: these declarations live HERE because only
# guest code writes memory/turns/chunks. Host-written stores
# (config/secrets/triggers) are declared in anyrt.
_MEM_MUTABLE = ("salience", "accessCount", "confidence", "importance",
                "context", "body", "tags", "edges")
_MEM_CREATE_ONLY = ("fromAgent", "category", "entities", "keywords",
                    "validFrom", "chatId", "source", "provenance")
# The brain is a LISTED store (ADR-027 §2, the `mailbox` rule): a client
# renders its memory records, so the type shows in the library and its
# one object carries a name instead of opening as "Untitled".
_BRAIN_NAME = "Agent Brain"
_MEM_DATASET = {
    "key": "agent_memory_items", "displayName": "Agent Memory",
    "idRule": "auto", "deleteBy": "author",
    "search": {"title": "context", "text": "body", "scope": "agent"},
    "fields": [
        {"key": "category", "kind": "string", "required": True},
        {"key": "context", "kind": "string", "required": True,
         "mutableBy": "author"},
        {"key": "body", "kind": "string", "mutableBy": "author"},
        {"key": "tags", "kind": "array", "mutableBy": "author"},
        {"key": "edges", "kind": "array", "mutableBy": "author"},
        {"key": "confidence", "kind": "number", "mutableBy": "author"},
        {"key": "importance", "kind": "number", "mutableBy": "author"},
        {"key": "salience", "kind": "number", "mutableBy": "author"},
        {"key": "accessCount", "kind": "number", "mutableBy": "author"},
        {"key": "entities", "kind": "array"},
        {"key": "keywords", "kind": "array"},
        {"key": "validFrom", "kind": "datetime"},  # ADR-019 §2
        {"key": "chatId", "kind": "string"},
        {"key": "fromAgent", "kind": "string"},
        {"key": "source", "kind": "string"},
        {"key": "provenance", "kind": "object"},
        {"key": "creator", "stamp": "creator"},
        {"key": "createdAt", "stamp": "createTime"},
        {"key": "modifiedAt", "stamp": "modifyTime"},
    ],
}
_JOB_STATE_DATASET = {
    # free-form cursor records (lastSeq / lastModifiedAt / …), one per
    # job id — the dynamic keyspace is the contract, like triggers
    "key": "agent_job_state", "displayName": "Agent Job State",
    "idRule": "user", "deleteBy": "anyone", "skipHistory": True,
    "dynamic": True, "fields": [],
}
_ROI_DATASET = {
    # auto-recall injection log (autorecall@v1 §1b/§5 ROI metrics) —
    # free-form records keyed "<itemId>:<ts>", harness-owned shapes
    "key": "agent_roi_injections", "displayName": "Agent ROI Injections",
    "idRule": "user", "deleteBy": "anyone", "skipHistory": True,
    "dynamic": True, "fields": [],
}
_TURNS_DATASET = {
    "key": "agent_turns", "displayName": "Agent Turns",
    "idRule": "user", "deleteBy": "author", "skipHistory": True,
    "search": {"title": "userText", "text": "searchText",
               "scope": "history"},
    "fields": [
        {"key": "seq", "kind": "number"},
        {"key": "fromAgent", "kind": "string"},
        {"key": "userName", "kind": "string"},
        {"key": "userText", "kind": "string"},
        {"key": "think", "kind": "string"},
        {"key": "replies", "kind": "array"},
        {"key": "effects", "kind": "array"},
        {"key": "context", "kind": "string"},
        {"key": "bootAnchor", "kind": "number"},
        {"key": "messageIds", "kind": "array"},
        {"key": "traceRef", "kind": "string"},
        {"key": "interrupted", "kind": "boolean"},
        {"key": "llm", "kind": "object"},
        {"key": "searchText", "kind": "string"},
        {"key": "creator", "stamp": "creator"},
        {"key": "createdAt", "stamp": "createTime"},
    ],
}
_CHUNKS_DATASET = {
    "key": "agent_chunks", "displayName": "Agent Chunks",
    "idRule": "user", "deleteBy": "author", "skipHistory": True,
    "search": {"text": "summary", "scope": "history"},
    "fields": [
        {"key": "seq", "kind": "number"},
        {"key": "level", "kind": "number"},
        {"key": "fromAgent", "kind": "string"},
        {"key": "summary", "kind": "string"},
        {"key": "periodStart", "kind": "datetime"},  # ADR-019 §2
        {"key": "periodEnd", "kind": "datetime"},
        {"key": "fromSeq", "kind": "number"},
        {"key": "toSeq", "kind": "number"},
        {"key": "unitsCovered", "kind": "number"},
        {"key": "creator", "stamp": "creator"},
        {"key": "createdAt", "stamp": "createTime"},
    ],
}


# --- ADR-019 §4: instant keys the client guards on ---------------------------
# Server stamps are instants on EVERY dataset; declared datetime fields
# come from the declarations this module owns (+ create_dataset drafts
# seen in this run). A bare number/string literal against one of these
# never errors server-side — it silently matches all or nothing.
_STAMP_KEYS = frozenset({"createdAt", "modifiedAt", "createTime", "modifyTime"})
_TIME_OPS = ("$eq", "$in", "$nin", "$gt", "$gte", "$lt", "$lte")


def _datetime_keys(decl):
    return {f["key"] for f in (decl or {}).get("fields") or []
            if f.get("kind") == "datetime"
            or f.get("stamp") in ("createTime", "modifyTime")}


_DATASET_TIME_KEYS = {d["key"]: _datetime_keys(d) for d in
                      (_MEM_DATASET, _TURNS_DATASET, _CHUNKS_DATASET)}

# The module collections every space serves under their canonical names
# (ADR-027 §2): a dataset argument naming one passes through; every
# other dataset argument is a store KEY resolved against the host
# object's types to the collection the declaration reports.
_CANONICAL_COLLECTIONS = ("chat_messages", "editor_blocks", "objects")
# the catalog's general chat of a space (ADR-027 §1)
_BAO_BUNDLE = "bao/v1"          # the harness bundle: bao space only (ADR-017 §0)
# The Main Context page (ADR-039): one ordinary page per space, the root
# of a DERIVED bundle — the same object id for every device and member.
_CONTEXT_BUNDLE = "bao.context/v1"
_CONTEXT_NAME = "Main Context"
# bao's own listed stores: structure of the harness, not of the user
# (the programs store and its filing collections, gmailSync's mailbox)
_BAO_OWN_DEFS = frozenset({"agent_brain", "agent_log", "agent_skill", "program",
                           "connector", "plugin", "any_ui", "mailbox"})
_NO_COUNT_ABOVE = 200   # definitions: past it get_space_context skips the count read
_CONTEXT_SKELETON = ("## Purpose\n\n## Where things go\n\n## Conventions\n\n"
                     "## Decisions\n\n## Do not\n")
_CONTEXT_HINT_DEF = (
    'its line on the Main Context page changes now: c.note_space_context(space, '
    '"where", "<Name>: <what goes in it>") (renamed: replaces="<old name>"; '
    'deleted: also line=None)')
_CONTEXT_HINT_PROP = (
    "only if this changes a convention on the Main Context page: "
    'c.note_space_context(space, "conventions", "<the rule>", '
    'replaces="<text of the old line>")')
_CONTEXT_SECTIONS = ("purpose", "where", "conventions", "decisions", "do_not")
_CONTEXT_SECTION_NAMES = {"purpose": 0, "where": 1, "where things go": 1,
                          "conventions": 2, "decisions": 3, "do_not": 4,
                          "do not": 4, "donot": 4}
_CONTEXT_LINE_MAX = 200
_CONTEXT_WORDS_MAX = 400
_KEY_TOKEN = re.compile(r"`[a-z0-9]+(?:_[a-z0-9]+)*`")   # an xKey in backticks
_STRUCTURE_PROPS_MAX = 6     # property names per collection row of get_space_context
_STRUCTURE_PROPS_FOR = 12    # collections that get them (one read each, cached)
# The account's favourites: a client-registered bundle on the TECH space
# (any docs/25-favorites.md). The declaration is pinned at first install
# and shipped VERBATIM by every client — this is any-ui's, field for
# field (`types` is the array it declares; the server doc's `type` is
# stale), so an install from here converges with the app's.
_FAVORITES_BUNDLE = "favorites/v1"
_FAVORITES_PARTS = [{"key": "entries", "datasets": [{
    "key": "entries", "idRule": "user", "dynamic": True,
    "idPattern": "^(any://o/.+|f:[A-Za-z0-9_-]{1,64})$", "idMaxLen": 256,
    "fields": [
        {"key": "parentId", "kind": "string", "required": True, "mutableBy": "any"},
        {"key": "pos", "kind": "string", "required": True, "mutableBy": "any"},
        {"key": "removed", "kind": "boolean", "mutableBy": "any"},
        {"key": "name", "kind": "string", "mutableBy": "any"},
        {"key": "iconCid", "kind": "string", "mutableBy": "any"},
        {"key": "types", "kind": "array", "mutableBy": "any"},
        {"key": "creator", "stamp": "creator"},
        {"key": "createdAt", "stamp": "createTime"},
        {"key": "modifiedAt", "stamp": "modifyTime"},
    ]}]}]
_FAVORITE_LINK_RE = re.compile(r"^any://o/([^/]+)/([^/]+)(?:/([^/]+)/([^/]+))?$")
_GENERAL_CHAT_BUNDLE = "system:general-chat/v1"
# the catalog's wiki — the tree an object is in while it carries the
# wiki type with `parentId` / `pos` set (ADR-027 §3)
_WIKI_BUNDLE = "system:wiki/v1"


def _is_instant(v):
    return (isinstance(v, dict) and set(v) == {"$date"}
            and isinstance(v["$date"], (int, float, str))
            and not isinstance(v["$date"], bool))


def _check_time_literal(key, kind, cond):
    """Raise unless every comparable operand under `cond` is an instant.
    `cond` is a bare value or an operator dict; non-comparison
    operators ($exists, $regex, …) are the server's business.
    """
    def bad(v):
        raise ValueError(
            f'filter key "{key}" is {kind}: compare it to an instant '
            f'{{"$date": …}} — instant(seconds) / instant("<ISO>") — not '
            f'{json.dumps(v)[:60]}; a bare literal silently matches every '
            f"row ($gte/$lt) or none ($eq/$in) (ADR-019 §4)")
    if not isinstance(cond, dict) or _is_instant(cond):
        if cond is not None and not _is_instant(cond):
            bad(cond)
        return
    for op, v in cond.items():
        if op in ("$in", "$nin"):
            if not isinstance(v, list) or not all(_is_instant(x) for x in v):
                bad(v)
        elif op in _TIME_OPS and not _is_instant(v):
            bad(v)
        elif op == "$not":
            _check_time_literal(key, kind, v)


def _guard_filter(filt, time_keys, kind_of=None):
    """Walk a filter (through $and/$or/$nor) checking instant keys.
    `time_keys`: set of keys that are instants; `kind_of(key)` may
    add more (e.g. catalog-resolved datetime properties).
    """
    if not isinstance(filt, dict):
        return
    for k, v in filt.items():
        if k in ("$and", "$or", "$nor") and isinstance(v, list):
            for sub in v:
                _guard_filter(sub, time_keys, kind_of)
        elif k in time_keys or (kind_of and kind_of(k)):
            _check_time_literal(k, "an instant (datetime)", v)


def _error_reason(details):
    """The server's own explanation, from the error envelope's `details`.

    A rejected write names the rule it broke (`details.reason`, e.g. a
    member value that must be an `any://u/<identity>` URI). The message
    alone says only that something does not fit, so the agent guessed
    for minutes. Without a `reason`, a short compact form of the
    details is shown; the text stays bounded.
    """
    if not isinstance(details, dict) or not details:
        return ""
    reason = details.get("reason")
    if isinstance(reason, str) and reason:
        return reason[:400]
    try:
        text = json.dumps(details, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return ""
    return text[:300]


class AnyError(Exception):
    """A >=400 reply, decoded from the server's error envelope
    `{"error": {"code", "message"}}` — message relayed verbatim, plus
    a client-side recovery hint for known codes.
    """

    def __init__(self, status, code, message, details=None):
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        text = f"{status} {code}: {message}"
        why = _error_reason(details)
        if why:
            text += f" ({why})"
        if code in _HINTS:
            text += f" (hint: {_HINTS[code]})"
        super().__init__(text)


# Space-row fields the model can use; the rest (push key material,
# settings, index pointers, icon, author hash) is sync plumbing — it
# never belongs in model context (ADR-010 §8). No chat id rides a
# space row: the general chat is the catalog's (`general_chat(space)`,
# ADR-027 §1), and the agent stores are `bao/v1` bundle children
# (`bundle_child`) — ADR-017 §0.
_SPACE_ROW_FIELDS = ("id", "name", "description", "status", "ownRole",
                     "spaceType", "createdAt")


def _trim_space_row(r):
    return {k: r[k] for k in _SPACE_ROW_FIELDS
            if r.get(k) not in (None, "", {})}


# Builtin group namespaces whose group + property keys are already
# literal handles (`any.name`). They are never reverse-mapped on read
# nor xKey-resolved on write — see the xKey normalization contract in
# ADR-006 §6; the membership slots `any.type` / `any.collections`
# speak xKeys both ways (ADR-029 §2). The hidden built-in TYPES
# (`page`, `dataview`) and COLLECTIONS (`miniapp`, `bin`) resolve by
# their literal id like every builtin; `program` and `applet` are
# harness-declared USER types (ADR-010 §5, ADR-008 §6): resolved by
# xKey like any other.
_RESERVED_GROUPS = {"any", "_ver"}
# The record-root keys the SDK stamps on every row beside `id`: the
# `any` type's scope "derived" properties, carried BARE on the wire —
# never under the `any` group (ADR-006 §6). A normalized read places
# every user-type group at that same level under its xKey, so a type
# whose xKey equals one of these shadows the record's own field
# (BOB-68): create_type refuses the handle. The live catalog's derived
# slice is unioned in, this set is the floor.
_ROW_ROOT_KEYS = {"id", "author", "createdAt", "modifiedAt", "modifiedBy",
                  "spaceId"}
# Groups the server stamps at the record root that no definition owns:
# `chat` holds a chat's unread counters (unreadCount, unreadMentions,
# …). Read-only and catalog-less (`GET …/types/chat/properties` is
# 404), so unlike `_RESERVED_GROUPS` they take no writes — a
# normalized read passes them through verbatim, and a filter or sort
# takes exactly the paths in `_CHAT_PATHS`.
_SERVER_GROUPS = {"chat"}
_CHAT_COUNTERS = ("unreadCount", "unreadMentions", "unreadReactionsCount")
_CHAT_PATHS = {f"chat.{k}" for k in (*_CHAT_COUNTERS, "notifyMode")}

# Synthetic catalog rows: the meta rows GET /types (and, for
# `collection`, GET /collections) list in every space. No object has
# one as its type or is filed under one; the meta-type's property
# (`type.xkey`) is writable solely on definition rows. Hidden from
# `list_types` / `list_collections` and refused in both slots
# (ADR-029 §4).
_SYNTHETIC_TYPES = {"any", "spaceIndex", "type", "collection"}
# The default type (ADR-029 §3): a plain document — no fields, one
# body (the canonical `editor_blocks`). A create that names no type is a
# page; a body needs the object's ONE type to declare an editor part.
_PAGE_TYPE = "page"
# The two built-in COLLECTIONS (ADR-029 §4/§6): the sidebar (a root
# filed under it with `bundle` is an installed app; without one, an
# object the user pinned) and the bin (trash / restore).
_MINIAPP = "miniapp"
_BIN = "bin"
# the type of a custom mini app — `applet@v1` declares and writes it
_APPLET_TYPE = "applet"
# the hidden built-in types every space has: their id is their handle
_BUILTIN_TYPE_IDS = frozenset({_PAGE_TYPE, "dataview"})
_BUILTIN_COLLECTION_IDS = frozenset({_MINIAPP, _BIN})
# the definition markers a definition row carries in `any.type`
_DEF_MARKERS = ("__type__", "__collection__")
# the body part every type bao mints declares (ADR-029 §3): a keyless
# editor dataset is the module's canonical collection (`editor_blocks`)
_BODY_PART = {"key": "body", "datasets": [{"module": "editor"}]}

# An icon lives in `any.icon` (a type's rides the wire as `iconCid`,
# ADR-029 §3) in the client's `icon:v2:` string — the any-ui
# `content-icons` contract — or, on an object, as the `any://f/…` link
# of its picture. The client shows a TYPE's icon from the Lucide pack
# only (one of ten colours); an OBJECT's is an emoji or a picture.
_ICON_PREFIX = "icon:v2:"
_ICON_LUCIDE = "io.anyproto.lucide"
_ICON_COLOR = "grey"   # the client's default; the user recolours in the picker
_ICON_GLYPH_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")
_TYPE_ICON_SHAPE = '{"glyph": "<Lucide icon name, e.g. receipt>"}'
_OBJECT_ICON_SHAPE = '{"emoji": "🌱"} or {"picture": "<any://f/… link of an image>"}'


def _icon_v2(assignment):
    return _ICON_PREFIX + json.dumps({"assignment": assignment, "color": _ICON_COLOR},
                                     separators=(",", ":"), ensure_ascii=False)


def _format_type_icon(icon, what="type"):
    """The `icon` draft of a definition (a type or a collection) ->
    the stored string; ValueError names the shape. Lucide glyphs
    only, never an emoji: the client's pickers show none.
    """
    if not isinstance(icon, dict) or not icon.get("glyph"):
        raise ValueError(f'a {what}\'s "icon" must be {_TYPE_ICON_SHAPE} — '
                         "a Lucide glyph, never an emoji")
    if set(icon) - {"glyph"}:
        raise ValueError(
            f'a {what}\'s "icon" takes only "glyph" (got {sorted(set(icon) - {"glyph"})}); '
            "no emoji, and the colour is the user's, in the client's picker")
    g = icon["glyph"]
    if not isinstance(g, str) or len(g) > 256 or not _ICON_GLYPH_RE.match(g):
        raise ValueError(
            f'"icon.glyph" must be a Lucide icon name like "receipt" / '
            f'"book-open", got {g!r}')
    return _icon_v2({"kind": "pack", "ref": {"packId": _ICON_LUCIDE, "glyphId": g}})


def _any_group_icon(grp):
    """An `icon` written inside the `any` group, normalized like the
    top-level `icon`: a draft dict or a bare emoji becomes the stored
    value; a stored value (icon:v2…, a file link) passes.
    """
    if not isinstance(grp, dict) or "icon" not in grp:
        return
    v = grp["icon"]
    if isinstance(v, dict) or (isinstance(v, str) and v
                               and not v.startswith((_ICON_PREFIX, "any://"))):
        grp["icon"] = _format_object_icon(v)


def _format_object_icon(icon):
    """An object's `icon` draft -> the stored `any.icon` value: an emoji
    (icon:v2) or the picture's file link verbatim; None clears. A
    string draft is the emoji.
    """
    if icon is None:
        return ""
    if isinstance(icon, str):
        icon = {"emoji": icon}
    if not isinstance(icon, dict) or not (icon.get("emoji") or icon.get("picture")):
        raise ValueError(f'an object\'s "icon" must be {_OBJECT_ICON_SHAPE}')
    if icon.get("picture"):
        link = icon["picture"]
        if not isinstance(link, str) or not link.startswith("any://f/"):
            raise ValueError(
                f'"icon.picture" must be the any://f/<spaceId>/<fileId> link of an '
                f'image (attach_file returns it), got {link!r}')
        return link
    e = icon["emoji"]
    if not isinstance(e, str) or not 0 < len(e) <= 10 or any(ch.isascii() for ch in e):
        raise ValueError(f'"icon.emoji" must be ONE emoji, got {e!r}')
    return _icon_v2({"kind": "emoji", "grapheme": e})
_ANY_TYPES_ERR = (
    'there is no "any.types": an object has exactly ONE type — filter it '
    'with {"any.type": "<type xKey>"} (or {"$in": [...]}) — and any number '
    'of collections — {"any.collections": "<collection xKey>"} ($in / $nin '
    '/ $all). The server would answer "any.types" with a silent empty list.')

# --- ADR-027 §4: property descriptors (`xFormat`), handles, options ---------
# A definition is {name, xKey, kind, xFormat?, meta?}: `kind` is the
# storage guarantee (pinned); `xFormat` the descriptor bag — `type` (the
# slug), `options`, `relation`, `config`, `pos`, `icon`, `links`. The
# xKey is unique within its type on the server, so it IS the handle.
_KINDS = ("string", "number", "boolean", "null", "array", "object",
          "datetime")
# the kind a slug implies when a caller omits `kind` (any never derives
# it — the client does, so a bare {"xFormat": {"type": "date"}} works)
_KIND_OF_SLUG = {
    "choice": "array", "relation": "array", "member": "array",
    "date": "datetime", "datetime": "datetime",
    "checkbox": "boolean",
    "number": "number", "currency": "number", "percent": "number",
    "rating": "number", "duration": "number",
    "period": "object", "money": "object", "geo": "object",
}
_TEXT_SLUGS = ("text", "longtext", "markdown", "url", "email", "phone")
# the option palette any-ui renders as swatches — `color` is an open
# string on the wire; these are the ten with a swatch
_OPTION_COLORS = ("grey", "yellow", "orange", "red", "pink", "purple",
                  "blue", "ice", "teal", "green")
# definition paths pinned at first write — a PATCH on them is 400
# property.immutable; refused client-side
_PINNED_PATHS = ("id", "kind", "scope", "items", "properties")
_LEXID_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_UNSET = object()   # encoder sentinel: value None ⇒ $unset


_NO_VALUE = object()   # a value that does not convert to the new kind


def _convert_value(v, kind):
    """A stored property value as the same fact in another `kind`,
    or _NO_VALUE when it has no honest reading there (the caller
    reports it; nothing is guessed).
    """
    is_num = isinstance(v, (int, float)) and not isinstance(v, bool)
    if kind == "string":
        if isinstance(v, str):
            return v
        if isinstance(v, bool):
            return "true" if v else "false"
        if is_num:
            return str(int(v)) if float(v).is_integer() else str(v)
        if _is_instant(v):
            return v["$date"]
        if isinstance(v, list) and all(isinstance(x, (str, int, float)) for x in v):
            return ", ".join(str(x) for x in v)
    elif kind == "number":
        if is_num:
            return v
        if isinstance(v, bool):
            return 1 if v else 0
        if isinstance(v, str):
            try:
                n = float(v.strip().replace(",", "."))
            except ValueError:
                return _NO_VALUE
            return int(n) if n.is_integer() else n
    elif kind == "boolean":
        if isinstance(v, bool):
            return v
        if is_num:
            return v != 0
        if isinstance(v, str):
            w = v.strip().lower()
            if w in ("true", "yes", "y", "1", "on"):
                return True
            if w in ("false", "no", "n", "0", "off"):
                return False
    elif kind == "datetime":
        if _is_instant(v):
            return v
        if isinstance(v, str) and re.match(r"^\d{4}-\d{2}-\d{2}($|T)", v.strip()):
            d = v.strip()
            return {"$date": d if "T" in d else d + "T00:00:00.000Z"}
    elif kind == "array":
        if isinstance(v, list):
            return v
    elif kind == "object":
        if isinstance(v, dict) and not _is_instant(v):
            return v
    return _NO_VALUE


def _lexid_after(pos):
    """A byte-compare-greater position after `pos` ("" ⇒ first)."""
    if not pos:
        return "a0"
    last = pos[-1]
    i = _LEXID_ALPHABET.find(last)
    if 0 <= i < len(_LEXID_ALPHABET) - 1:
        return pos[:-1] + _LEXID_ALPHABET[i + 1]
    return pos + "1"


def _lexid_between(a, b):
    """A position after `a` and before `b` (byte compare); `b` empty or
    not after `a` ⇒ just after `a`.
    """
    a, b = a or "", b or ""
    if not b or not a < b:
        return _lexid_after(a)
    n = 0
    while n < len(a) and n < len(b) and a[n] == b[n]:
        n += 1
    pre, ra, rb = a[:n], a[n:], b[n:]
    ia = _LEXID_ALPHABET.find(ra[0]) if ra else -1
    ib = _LEXID_ALPHABET.find(rb[0])
    if ib - ia > 1:
        return pre + _LEXID_ALPHABET[(ia + ib) // 2]
    if ra:
        return a + "V"
    if rb[1:]:
        return pre + rb[0] + _lexid_between("", rb[1:])
    return _lexid_after(a)


def _assign_handles(props):
    """Stamp `handle` on every property row (ADR-027 §4): the xKey when
    present and unique on the type, else the name; a true duplicate is
    suffixed with its id so no two handles collide.
    """
    xk_count = {}
    for p in props:
        xk = p.get("xKey")
        if xk:
            xk_count[xk] = xk_count.get(xk, 0) + 1
    for p in props:
        xk = p.get("xKey")
        if xk and xk_count[xk] == 1:
            p["handle"] = xk
        else:
            p["handle"] = p.get("name") or p.get("id")
    h_count = {}
    for p in props:
        h_count[p["handle"]] = h_count.get(p["handle"], 0) + 1
    for p in props:
        if h_count[p["handle"]] > 1:
            p["handle"] = f'{p["handle"]}~{p.get("id")}'
    return props


def _xformat(pdef):
    return (pdef or {}).get("xFormat") or {}


def _slug(pdef):
    return _xformat(pdef).get("type")


# any-ui's reversible removal (ADR-027 §4): "Delete property" in the app
# sets `xFormat.anyui.archived` to true and Undo unsets it — the
# definition, its id and every stored value stay. The server does not read
# a vendor key, so each client derives the active schema with this one
# predicate. any@v1 never SETS the marker; `restore_property` unsets it.

def _is_archived(pdef):
    bag = _xformat(pdef).get("anyui")
    return isinstance(bag, dict) and bag.get("archived") is True


def _multiple(pdef):
    return bool((_xformat(pdef).get("config") or {}).get("multiple"))


def _options_of(pdef):
    return _xformat(pdef).get("options") or {}


def _ordered_options(pdef):
    """[{key, name, color, pos}] by pos (byte compare), then key."""
    opts = _options_of(pdef)
    rows = [{"key": k, "name": (v or {}).get("name") or k,
             "color": (v or {}).get("color") or "grey",
             "pos": (v or {}).get("pos") or ""} for k, v in opts.items()]
    rows.sort(key=lambda r: (r["pos"] == "", r["pos"], r["key"]))
    return rows


def _prop_sort_key(p):
    pos = _xformat(p).get("pos") or ""
    return (pos == "", pos, (p.get("name") or "").casefold(), p.get("id") or "")


def _link_object_id(v):
    """The object id inside any accepted link spelling, or None: a bare
    id, `any://<id>`, legacy `any://<sid>/<id>`, typed `any://o/<sid>/
    <id>`, or a row/stub dict carrying `id`.
    """
    if isinstance(v, dict):
        return v.get("id") or v.get("objectId")
    if not isinstance(v, str):
        return None
    if v.startswith("any://"):
        segs = [s for s in v[6:].split("#")[0].split("/") if s]
        if len(segs) == 1:
            return segs[0]
        if len(segs) == 2:
            return segs[1]
        if len(segs) >= 3 and segs[0] == "o":
            return segs[2]
        return None
    return v if _looks_like_object_id(v) else None


def _looks_like_object_id(s):
    return (isinstance(s, str) and len(s) >= 40 and " " not in s
            and s.startswith("bafy"))


def _slugify_option_key(name):
    return _slugify_xkey(name).replace(".", "_") or "option"


def _pick_color(key):
    # deterministic (replay-safe) stand-in for any-ui's random pick
    return _OPTION_COLORS[sum(ord(ch) for ch in key) % len(_OPTION_COLORS)]


def _public(kind, scoped=True, listed=True, label=None):
    """Mark a _Client method as part of the flat module surface (ADR-010
    §8): the export loop at the end of this module turns every marked
    method into a module function with the method's doc and signature —
    `self` dropped, the first parameter renamed `spaceConfig` when
    `scoped` (resolved to a space id per call). `kind` is the span kind;
    `listed=False` keeps the function callable but out of listings
    (ADR-010 §1): harness plumbing other programs call, not the model.
    `label` is how the call reads to a person while it runs (ADR-034 §3):
    a template over the PUBLIC arguments (`{object_id}` is `{object}`,
    `{spaceConfig}` is `{space}`; a dotted path reaches into one).
    """
    def mark(method):
        method.__any_public__ = (kind, scoped, listed, label)
        return method
    return mark


def _undefined_side(path, unwind):
    """One $facet side of _UNDEFINED_PIPELINE: the ids under `path`
    (`any.type`, or each of `any.collections`) that no definition row
    of the space carries, with their object counts. A definition is a
    row of the same index, so the lookup joins the index on itself;
    the built-ins (`page`, `bin`, the markers) are not content ids.
    """
    return ([{"$unwind": "$" + path}] if unwind else []) + [
        {"$group": {"_id": "$" + path, "objects": {"$count": {}}}},
        {"$match": {"id": {"$regex": "^bafy"}}},
        {"$lookup": {"localField": "id", "foreignField": "id", "as": "def"}},
        {"$match": {"def": {"$size": 0}}},
        {"$project": {"id": 1, "objects": 1}}]


# the types and the collections that objects of a space name and the
# space does not define: deleted, or not synced yet
_UNDEFINED_PIPELINE = [{"$facet": {
    "types": _undefined_side("any.type", False),
    "collections": _undefined_side("any.collections", True)}}]
# The server tells a deleted definition (410 object.deleted) from one
# it does not know, or does not have yet (404): two notes, and only
# the first one speaks of deleting.
_DELETED_NOTE = (
    "note: {n} of these rows have a type or a collection that was DELETED, "
    "so its values show under a raw id. Ask the user if such objects should "
    "be deleted for good. If yes: `for o in c.undefined_objects(s): "
    "c.delete_object(s, o)`")
_UNSYNCED_NOTE = (
    "note: {n} of these rows have a type or a collection that is not on this "
    "device yet, so its values show under a raw id. It is not deleted: the "
    "definition arrives with sync. Read again later, and do not delete "
    "these objects.")


class _Client:
    def __init__(self, base_url, bao_space=None):
        self._base = base_url.rstrip("/")
        self._undefined_noted = set()   # (space, note) pairs that are out (one per run)
        self._def_state = {}            # (space, id) -> "deleted" | "unknown", this run
        self._bao_space = bao_space   # the memory home (ADR-017 §0), runtime-wired
        # Per-space type/property catalog, memoized for the client's lifetime
        # (one cell). Resolves xKey<->id both ways so the agent reads/writes
        # types and properties by their stable xKey slug, never raw content
        # ids — ADR-006 §6. Invalidated after create_type / add_property.
        self._types_cache = {}   # space -> {"by_id", "by_xkey", "rows", "crows"}
        self._props_cache = {}   # (space, owner_id) -> [prop rows]
        # dataset name -> instant keys (ADR-019 §4); drafts add to it
        self._dataset_time_keys = {k: set(v) for k, v in _DATASET_TIME_KEYS.items()}
        self._spaces_cache = None   # space rows for name resolution (§8)
        self._bundle_children = {}  # (space, bundleId, seed) -> objectId
        self._ensured_stores = {}   # (space, xKey) -> {key: collection}
        self._minted_stores = set()  # (space, xKey) minted or healed listed this run
        self._stub_cache = {}   # space -> {objectId: {id, name, type, collections}}
        self._type_datasets = {}   # (space, typeId) -> [dataset rows]
        self._object_owners = {}   # (space, objectId) -> {"type", "collections"}
        self._chat_cache = {}      # space -> the general chat's root id
        self._members_cache = {}   # space -> member rows (BOB-192)
        self._identities_cache = None  # the account-global identities directory (BOB-192)
        self._wiki_cache = {}      # space -> {collectionId, parentId, pos, folder}
        self._catalog_cache = None  # the server's usecase catalog
        self._collections_ready = set()   # spaces whose collections app is set up
        self._context_pages = {}     # space -> Main Context page id | None
        self._quiet_defs = 0         # >0: internal definition writes, no contextPage nudge
        self._repo_spaces = None     # the overlay (agent / connectors repo) space ids
        self._tech_space_id = None   # the account's tech space (favourites live there)
        self._favorites = None       # (techSpaceId, rootId, entries collection)

    def _call(self, verb, path, body=None):
        payload = {"url": self._base + path}
        if body is not None:
            payload["json"] = _sanitize_nuls(body)   # write guard
        reply = effect("http." + verb, payload)  # noqa: F821 - guest global
        raw = reply.get("body") or ""
        if reply["status"] >= 400:
            try:
                data = json.loads(raw) if raw else {}
            except ValueError:
                data = {}
            err = data.get("error", {}) if isinstance(data, dict) else {}
            raise AnyError(reply["status"], err.get("code", "unknown"),
                           err.get("message", ""), err.get("details"))
        return json.loads(raw) if raw else {}

    # --- space-name resolution (ADR-010 §8) ----------------------------------
    # Spaces resolve by NAME the way types/props resolve by xKey: a
    # memoized list_spaces catalog, refresh-once-on-miss, loud errors
    # carrying the space list. Id-shaped strings skip the catalog. A
    # short space id resolves against the same list (ADR-035 §5).
    _SHORT_ID = re.compile(r"[a-z2-7]{5,52}")

    def _spaces(self):
        if self._spaces_cache is None:
            self._spaces_cache = self._call("get", "/v1/spaces").get("spaces", [])
        return self._spaces_cache

    def _resolve_space(self, sid, _retried=False):
        if "." in sid and " " not in sid and len(sid) >= 20:
            return sid                        # id-shaped: pass through
        active = [r for r in self._spaces() if r.get("status") == "active"]
        hits = [r for r in active if r.get("name") == sid]
        if not hits:
            hits = [r for r in active
                    if (r.get("name") or "").casefold() == sid.casefold()]
        if len(hits) == 1:
            return hits[0]["id"]
        if len(hits) > 1:
            raise ValueError(
                f'space name "{sid}" is ambiguous: '
                + ", ".join(f'"{h.get("name")}" ({h["id"]})' for h in hits)
                + " — pass the id")
        # a short space id (ADR-035 §5): the start of the id after
        # `bafyrei`, the shape the server reads for an object. A name
        # wins over it; `ref:space/<key>` is the same key.
        key = sid[len("ref:space/"):] if sid.startswith("ref:space/") else sid
        if self._SHORT_ID.fullmatch(key):
            hits = [r for r in active if r["id"].startswith("bafyrei" + key)]
            if len(hits) == 1:
                return hits[0]["id"]
            if len(hits) > 1:
                raise ValueError(
                    f'short space id "{key}" is ambiguous: '
                    + ", ".join(f'"{h.get("name")}" ({h["id"]})' for h in hits)
                    + " — pass the full id")
        if not _retried:
            self._spaces_cache = None         # fresh space? refresh once
            return self._resolve_space(sid, True)
        if not active:
            return sid    # degenerate env (no listable spaces): server decides
        names = ", ".join(f'"{r.get("name") or r["id"]}"' for r in active)
        raise ValueError(f'no space named "{sid}" — spaces: {names}')

    # --- short object ids (ADR-035 §5a) ---------------------------------------
    # The server reads the head of an object id where a request names an
    # object (any docs/03-api.md § Object ids): an optional `bafyrei`,
    # then 5 to 52 of the characters after it. A full id is 59.
    _SHORT_OBJECT_ID = re.compile(r"(?:bafyrei)?[a-z2-7]{5,52}")

    @classmethod
    def _is_short_object_id(cls, oid):
        return (isinstance(oid, str) and cls._SHORT_OBJECT_ID.fullmatch(oid) is not None
                and not (len(oid) == 59 and oid.startswith("bafyrei")))

    def _resolve_object(self, space, oid):
        """A short object id → the full id, with one read: the server
        resolves the head within the space and answers its 404 / 409
        (`object.ambiguous_id`, with the candidates) as for any request.
        A full id, and anything that is not a short id, passes as it is.
        """
        if not self._is_short_object_id(oid):
            return oid
        row = self._call("get", f"/v1/spaces/{space}/objects/{oid}")
        full = row.get("objectId") if isinstance(row, dict) else None
        return full if isinstance(full, str) and full else oid

    # --- outgoing link shape (ADR-010 §8) -------------------------------------
    # Names resolve in `space` ARGUMENTS only; inside an any:// URI the
    # space segment is always the id — `any://f/ta/<fid>` is a dead link
    # for every reader (server 404 space.not_found, UI "Couldn't download
    # the file"). The text writers judge every typed link they ship and
    # report `warnings` (the create_object key) — never rewrite, never
    # refuse: the body is the caller's, verbatim.
    _LINK = re.compile(r"any://[^\s<>\"'()\[\]]+")

    @staticmethod
    def _is_space_id(s):
        return "." in s and " " not in s and len(s) >= 20

    def _link_issue(self, uri):
        """Why a reader could not resolve `uri` — None when its shape is
        fine. Typed links only (`any://<kind>/<spaceId>/…`); the legacy
        bare forms live in stored data and pass.
        """
        path = uri[len("any://"):].split("?", 1)[0].split("#", 1)[0]
        parts = path.rstrip("/").split("/")
        kind = parts[0]
        if kind not in ("o", "f", "m", "s"):
            return None
        if len(parts) < (2 if kind == "s" else 3):
            return (f"{uri}: no space segment — a typed link is "
                    f"any://{kind}/<spaceId>/<id>")
        seg = parts[1]
        if self._is_space_id(seg):
            return None
        try:
            sid = self._resolve_space(seg)
        except (ValueError, AnyError):
            sid = seg
        if sid != seg:
            rest = "/".join(parts[2:])
            return (f'{uri}: "{seg}" is a space NAME — the space segment of '
                    f"a link is its id: any://{kind}/{sid}"
                    + (f"/{rest}" if rest else ""))
        return (f'{uri}: "{seg}" is not a space id — a typed link is '
                f"any://{kind}/<spaceId>/…")

    def _link_warnings(self, *texts):
        out = []
        for t in texts:
            if not isinstance(t, str):
                continue
            for m in self._LINK.finditer(t):
                uri = m.group(0)
                # a template, not a link: `any://o/<spaceId>/<id>` (the
                # match stops at "<") or `any://o/…` — skill and doc text
                # carries these and warned on every save (BOB-160 bench)
                if t[m.end():m.end() + 1] == "<" or "…" in uri or "..." in uri:
                    continue
                w = self._link_issue(uri)
                if w and w not in out:
                    out.append(w)
        return out

    @staticmethod
    def _warned(result, warnings):
        """Merge link warnings into a write's result; each also prints as
        a `warning:` line so it reaches the cell digest even when the
        call is not the cell's last expression.
        """
        if not warnings:
            return result
        if not isinstance(result, dict):
            result = {"result": result}
        result["warnings"] = [*(result.get("warnings") or []), *warnings]
        try:
            emit = print   # the cell's printer, bound for modules (ADR-003 §3)
        except NameError:  # an older kernel: the key alone
            return result
        for w in warnings:
            emit("warning: " + w)
        return result

    # --- xKey catalog + resolution (ADR-006 §6) ------------------------------
    # The server stores and validates by content-id: a value lives at
    # record[typeId][propId], and create/query take those ids verbatim (it
    # does NOT resolve xKeys). This layer is the bobrik-watch anyHelper
    # catalog ported to the guest client: memoize the type list + each type's
    # property defs per space, resolve readable xKeys -> ids on write, and
    # reverse-map records -> xKey-nested on read. Builtins (id == xKey) pass
    # through untouched.
    @staticmethod
    def _check_space(space):
        # a non-string space (a list_spaces() row or the whole list)
        # otherwise surfaces frames deep as an unhashable-key TypeError
        if not isinstance(space, str) or not space:
            raise TypeError(
                f"space must be a space id string, got {type(space).__name__}"
                " — pick one id from list_spaces()")

    def _list_types_raw(self, space):
        return self._call("get", f"/v1/spaces/{space}/types?includeHidden=true"
                          ).get("types", [])

    def _list_collections_raw(self, space):
        return self._call("get",
                          f"/v1/spaces/{space}/collections?includeHidden=true"
                          ).get("collections", [])

    def _list_defs(self, space):
        """Both definition surfaces, each row tagged `kind` ("type" |
        "collection"); one handle namespace (ADR-029 §2). The meta
        `collection` row lists on both — the type listing's copy wins.
        """
        out, seen = [], set()
        for kind, rows in (("type", self._list_types_raw(space)),
                           ("collection", self._list_collections_raw(space))):
            for t in rows:
                if not isinstance(t, dict) or not t.get("id") or t["id"] in seen:
                    continue
                seen.add(t["id"])
                out.append({**t, "kind": kind})
        return out

    def _catalog(self, space):
        self._check_space(space)
        cat = self._types_cache.get(space)
        if cat is None:
            by_id, by_xkey, rows, crows = {}, {}, [], []
            for t in self._list_defs(space):
                by_id[t["id"]] = t
                if t.get("xKey"):
                    by_xkey.setdefault(t["xKey"], t["id"])
                (rows if t["kind"] == "type" else crows).append(t)
            cat = {"by_id": by_id, "by_xkey": by_xkey, "rows": rows, "crows": crows}
            self._types_cache[space] = cat
        return cat

    def _def_kind(self, space, def_id):
        """"type" | "collection" for a definition id (builtins included)."""
        row = self._catalog(space)["by_id"].get(def_id)
        if row:
            return row["kind"]
        return "collection" if def_id in _BUILTIN_COLLECTION_IDS else "type"

    def _props_path(self, space, owner_id):
        # one property surface behind the owner's kind (ADR-029 §4)
        route = "collections" if self._def_kind(space, owner_id) == "collection" else "types"
        return f"/v1/spaces/{space}/{route}/{owner_id}/properties"

    def _props_split(self, space, owner_id):
        self._check_space(space)
        key = (space, owner_id)
        split = self._props_cache.get(key)
        if split is None:
            rows = [dict(p) for p in self._fetch_props(space, owner_id)
                    if isinstance(p, dict)]
            split = (_assign_handles([p for p in rows if not _is_archived(p)]),
                     [p for p in rows if _is_archived(p)])
            self._props_cache[key] = split
        return split

    def _type_props(self, space, owner_id):
        """The ACTIVE property definitions of an owner — a type or a
        collection. One archived in the app (`_is_archived`) is not
        among them: it has no handle, is not listed, and no read or
        write resolves it (ADR-027 §4).
        """
        return self._props_split(space, owner_id)[0]

    def _archived_props(self, space, owner_id):
        """The definitions the app archived — raw rows, no handles."""
        return self._props_split(space, owner_id)[1]

    def _find_archived(self, space, owner_id, seg):
        """The archived definition `seg` names (id, xKey or name), or
        None; more than one match errors with the ids.
        """
        rows = self._archived_props(space, owner_id)
        for field in ("id", "xKey", "name"):
            hits = [p for p in rows if seg and p.get(field) == seg]
            if len(hits) == 1:
                return hits[0]
            if len(hits) > 1:
                raise ValueError(
                    f'"{seg}" names {len(hits)} archived properties by {field}: '
                    + ", ".join(f'{p.get("name")} (id {p.get("id")})' for p in hits)
                    + ". Use the id.")
        return None

    def _prop_def(self, space, type_id, prop_id):
        return next((p for p in self._type_props(space, type_id)
                     if p.get("id") == prop_id), None)

    def _cat_invalidate(self, space):
        self._types_cache.pop(space, None)
        for k in [k for k in self._props_cache if k[0] == space]:
            self._props_cache.pop(k, None)

    @staticmethod
    def _is_user_def(row):
        # Builtins report xKey == id (page, dataview, miniapp, bin, any,
        # type, collection, spaceIndex) and `builtIn`; user definitions
        # (types and collections alike) have a CID id and a slug xKey —
        # only those are (reverse-)mapped.
        return (bool(row) and row.get("id") and row.get("id") != row.get("xKey")
                and not row.get("builtIn"))

    def _resolve_def(self, space, seg, _retried=False):
        """An xKey or id on EITHER surface -> definition id (or None).
        Refreshes the catalog once on miss so a fresh definition
        resolves.
        """
        cat = self._catalog(space)
        if (seg in cat["by_id"] or seg in _BUILTIN_TYPE_IDS
                or seg in _BUILTIN_COLLECTION_IDS):
            return seg
        did = cat["by_xkey"].get(seg)
        if did:
            return did
        if not _retried:
            self._cat_invalidate(space)
            return self._resolve_def(space, seg, True)
        return None

    def _resolve_type_seg(self, space, seg):
        """A type xKey or id -> type id; None when unknown OR a collection."""
        did = self._resolve_def(space, seg)
        return did if did and self._def_kind(space, did) == "type" else None

    def _resolve_prop_seg(self, space, type_id, seg, _retried=False):
        """A prop id, handle, name, or xKey under type_id -> prop id (or
        None). Tiers are tried in that order; a tier matching MORE than
        one property errors listing the candidates — never first-match
        (any-ui's marker xKeys make `select` name several, ADR-022 §1).
        """
        props = self._type_props(space, type_id)
        for field in ("id", "handle", "name", "xKey"):
            hits = [p for p in props if seg and p.get(field) == seg]
            if len(hits) == 1:
                return hits[0].get("id")
            if len(hits) > 1:
                cands = ", ".join(
                    f'"{p["handle"]}" ({p.get("name")}, id {p.get("id")})'
                    for p in hits)
                raise ValueError(
                    f'property key "{seg}" is ambiguous on this type — it '
                    f"matches {len(hits)} properties by {field}: {cands}. "
                    "Use the handle.")
        if not _retried:
            self._cat_invalidate(space)
            return self._resolve_prop_seg(space, type_id, seg, True)
        if self._find_archived(space, type_id, seg) is not None:
            raise ValueError(
                f'property "{seg}" was removed by the user in the app '
                "(archived): it is hidden there and takes no reads or writes. "
                "restore_property(space, <owner>, "
                f'"{seg}") brings it back with its values — only on the '
                "user's ask. "
                f"Active properties: {self._prop_handles(space, type_id)}")
        return None

    # --- dataset keys -> collections (ADR-027 §2) ----------------------------
    # A dataset's records live in the collection the server computed
    # at declaration (`<typeId>_<key>`, or a module's canonical
    # collection). The model and every program keep naming a store by
    # its KEY; this layer resolves the key against the types the host
    # object carries and never composes the string.
    def _datasets_of(self, space, type_id):
        key = (space, type_id)
        rows = self._type_datasets.get(key)
        if rows is None:
            try:
                r = self._call("get", f"/v1/spaces/{space}/types/{type_id}/datasets")
            except AnyError as e:
                if e.status != 404:
                    raise
                r = {}
            rows = [d for d in (r.get("datasets") or []) if isinstance(d, dict)]
            self._type_datasets[key] = rows
        return rows

    def _ds_invalidate(self, space, type_id=None, object_id=None):
        for k in [k for k in self._type_datasets
                  if k[0] == space and (type_id is None or k[1] == type_id)]:
            self._type_datasets.pop(k, None)
        for k in [k for k in self._object_owners
                  if k[0] == space and (object_id is None or k[1] == object_id)]:
            self._object_owners.pop(k, None)

    def _owners_of_object(self, space, object_id):
        """The object's ONE type and its collections, as ids:
        {"type": <id or marker or None>, "collections": [ids]}.
        """
        key = (space, object_id)
        owners = self._object_owners.get(key)
        if owners is None:
            rows = self._call("post", f"/v1/spaces/{space}/objects/query",
                              {"filter": {"id": object_id}, "limit": 1}
                              ).get("records") or []
            anyg = (rows[0].get("any") if rows and isinstance(rows[0], dict)
                    else None) or {}
            t = anyg.get("type")
            nm = anyg.get("name")
            owners = {"type": t if isinstance(t, str) else None,
                      "collections": [c for c in (anyg.get("collections") or [])
                                      if isinstance(c, str)],
                      "name": nm if isinstance(nm, str) else None}
            self._object_owners[key] = owners
        return owners

    def _is_collection(self, space, dataset):
        # a collection the server minted: `<typeId>_<key>` where the
        # prefix is a type of this space — passes through untouched
        if "_" not in dataset or not dataset.startswith("bafy"):
            return False
        return dataset.split("_", 1)[0] in self._catalog(space)["by_id"]

    def _dataset_hosts(self, space, object_id):
        """The definitions whose datasets the object holds: its ONE type
        — or, for a definition row (`__type__` in the slot), itself: a
        definition hosts its own datasets (the general-chat root).
        """
        t = self._owners_of_object(space, object_id)["type"]
        if t == "__type__":
            return [object_id]
        return [t] if t and t not in _DEF_MARKERS else []

    def _collection(self, space, object_id, dataset, _retried=False):
        """The collection for a dataset argument on `object_id`: a
        canonical or already-resolved collection passes through; a
        store KEY resolves against the datasets the object's type
        declares (ADR-029 §2), else an error naming the type and its
        keys.
        """
        if not isinstance(dataset, str) or not dataset:
            raise ValueError("dataset must be a non-empty string (a store key)")
        if dataset in _CANONICAL_COLLECTIONS or self._is_collection(space, dataset):
            return dataset
        hosts = self._dataset_hosts(space, object_id)
        for h in hosts:
            for d in self._datasets_of(space, h):
                if d.get("key") == dataset and d.get("collection"):
                    return d["collection"]
        if not _retried:
            self._ds_invalidate(space, object_id=object_id)
            return self._collection(space, object_id, dataset, True)
        keys = sorted({d.get("key") for h in hosts
                       for d in self._datasets_of(space, h) if d.get("key")})
        t = self._owners_of_object(space, object_id)["type"]
        raise ValueError(
            f'object {object_id} (type {self._dexify(space, t) if t else "unknown"}) '
            f'declares no dataset "{dataset}" — its type\'s datasets: '
            f"{keys or 'none'}. A store is declared on the object's ONE "
            "type.")

    @staticmethod
    def _collection_key(collection):
        """The store key inside a minted collection name (`<typeId>_<key>`
        → `<key>`); a canonical collection is its own key. The type id
        is recognised by SHAPE (a long alphanumeric content id, whatever
        its multibase prefix) — no catalog read, so hits from a foreign
        space (cross-space edges) resolve the same and the pre-wire
        instant guard stays offline.
        """
        if not isinstance(collection, str) or collection in _CANONICAL_COLLECTIONS \
                or "_" not in collection:
            return collection
        prefix, key = collection.split("_", 1)
        if len(prefix) >= 20 and prefix.isalnum():
            return key
        return collection

    def _prop_handles(self, space, type_id):
        return ", ".join(f'"{p["handle"]}"' for p in
                         self._type_props(space, type_id))

    def _type_handles(self, space):
        return ", ".join(f'"{t.get("xKey") or t.get("id")}" ({t.get("name")})'
                         for t in self._catalog(space)["rows"]
                         if t.get("id") not in _SYNTHETIC_TYPES)

    def _collection_handles(self, space):
        return ", ".join(f'"{t.get("xKey") or t.get("id")}" ({t.get("name")})'
                         for t in self._catalog(space)["crows"]
                         if t.get("id") not in _SYNTHETIC_TYPES)

    def _resolve_type_or_raise(self, space, seg):
        did = self._resolve_def(space, seg)
        if did is None:
            raise ValueError(
                f'type "{seg}" doesn\'t exist. Available types: '
                f"{self._type_handles(space)}")
        if self._def_kind(space, did) != "type":
            raise ValueError(
                f'"{seg}" is a collection, not a type — an object IS one type '
                'and is FILED UNDER collections: pass it in "collections" '
                f'(create_object) or add_to_collection(space, object_id, "{seg}")')
        return did

    def _resolve_collection_or_raise(self, space, seg):
        did = self._resolve_def(space, seg)
        if did is None:
            raise ValueError(
                f'collection "{seg}" doesn\'t exist. Available collections: '
                f"{self._collection_handles(space) or 'none'} — "
                "create_collection(space, {\"name\": …}) makes one")
        if self._def_kind(space, did) != "collection":
            raise ValueError(
                f'"{seg}" is a type, not a collection — an object IS one type '
                f'(set_type(space, object_id, "{seg}") / create_object '
                '{"type": …}) and is FILED UNDER collections')
        return did

    def _resolve_owner_or_raise(self, space, seg):
        """A property owner — a type or a collection — by xKey or id."""
        did = self._resolve_def(space, seg)
        if did is None:
            raise ValueError(
                f'"{seg}" is neither a type nor a collection. Types: '
                f"{self._type_handles(space)}; collections: "
                f"{self._collection_handles(space) or 'none'}")
        return did

    def _resolve_prop_groups(self, space, groups, ctx=None):
        """Nested write groups {typeXKey: {propXKey: val}} -> the id-keyed
        shape the server writes by {typeId: {propId: val}}. The reserved
        builtin group (any) passes through with literal prop keys.
        Unknown type/property keys ERROR — never silently dropped (a
        misplaced key once lost a whole batch of writes). With a write
        `ctx` (ADR-022 §2) every value is encoded against its
        definition; None values are collected as unsets.
        """
        out = {}
        for gk, gv in groups.items():
            if gk in _RESERVED_GROUPS:
                out[gk] = gv
                continue
            # the owner of a value group is the object's type or one of
            # its collections (ADR-029 §2)
            tid = self._resolve_owner_or_raise(space, gk)
            if not isinstance(gv, dict):
                raise ValueError(
                    f'value for group "{gk}" must be a {{prop: value}} '
                    f"object, got {type(gv).__name__}")
            resolved = {}
            for pk, pv in gv.items():
                pid = self._resolve_prop_seg(space, tid, pk)
                if not pid:
                    raise ValueError(
                        f'unknown property "{pk}" on "{gk}". Its '
                        f"properties: {self._prop_handles(space, tid)}")
                pdef = self._prop_def(space, tid, pid) or {}
                if ctx is None:
                    resolved[pid] = pv
                    continue
                wire = self._encode_value(space, tid, pdef, pv, ctx)
                if wire is _UNSET:
                    ctx["unsets"].append((tid, pdef))
                    continue
                if wire != pv:
                    ctx["resolved"][f'{gk}.{pdef.get("handle") or pk}'] = wire
                resolved[pid] = wire
            out[tid] = {**out.get(tid, {}), **resolved}
        return out

    # --- ADR-022 §2: definition-aware value encoding -------------------------
    @staticmethod
    def _write_ctx(create_options=True):
        return {"create_options": create_options, "resolved": {},
                "createdOptions": [], "warnings": [], "unsets": [],
                "option_patches": {}}

    def _encode_value(self, space, tid, pdef, value, ctx):
        """The wire value for `value` against its definition (ADR-027
        §4) — choice names → keys (minting missing options; always an
        array, one unless `config.multiple`), relation names/URIs →
        `["any://<id>"]`, dates → instants, scalars kind-checked; None
        ⇒ _UNSET. Raises ValueError naming the expected shape.
        """
        fmt = _slug(pdef)
        kind = pdef.get("kind")
        handle = pdef.get("handle") or pdef.get("name") or pdef.get("id")
        if value is None:
            return _UNSET
        if fmt == "choice":
            vals = value if isinstance(value, list) else [value]
            out = []
            for v in vals:
                k = self._option_key(space, tid, pdef, v, ctx)
                if k not in out:
                    out.append(k)
            if len(out) > 1 and not _multiple(pdef):
                raise ValueError(
                    f'"{handle}" is a single choice — pass one option, '
                    f"not {len(out)}")
            return out
        if fmt == "relation":
            vals = value if isinstance(value, list) else [value]
            out, explicit = [], []
            for v in vals:
                oid = _link_object_id(v)
                if oid is None:
                    if not isinstance(v, str) or not v.strip():
                        raise ValueError(
                            f'"{handle}" is a relation — pass object '
                            f"ids, any:// links, or object names, not "
                            f"{json.dumps(v)[:60]}")
                    oid = self._object_id_by_name(space, pdef, v.strip())
                elif oid not in explicit:
                    explicit.append(oid)
                uri = "any://" + oid
                if uri not in out:
                    out.append(uri)
            if len(out) > 1 and not _multiple(pdef):
                raise ValueError(
                    f'"{handle}" is a single relation — pass one object, '
                    f"not {len(out)}")
            # a relation value is the bare in-space id (no space
            # segment): an id from another space is unresolvable by
            # every reader, so an explicit id must exist HERE —
            # verified before any write, with the same batched lookup
            # hydration uses
            self._assert_links_in_space(space, handle, explicit)
            return out
        if fmt == "member":
            vals = value if isinstance(value, list) else [value]
            out = []
            for v in vals:
                uri = self._member_uri(space, handle, v)
                if uri not in out:
                    out.append(uri)
            if len(out) > 1 and not _multiple(pdef):
                raise ValueError(
                    f'"{handle}" is a single member — pass one person, not {len(out)}')
            return out
        if fmt in ("date", "datetime"):
            return self._encode_instant(handle, fmt, value)
        return self._encode_kind(handle, kind, value)

    def _member_uri(self, space, handle, v):
        """A member property's value: `any://u/<identity>` of a space
        member, from that link, a `list_members` row, an identity or
        a member's name (exactly one match).
        """
        if isinstance(v, dict):
            v = v.get("uri") or v.get("identity")
        rows = self.list_members(space)
        text = v.strip() if isinstance(v, str) else ""
        want = text.lower()
        if text.startswith("any://u/"):
            text = text[len("any://u/"):]
        hits = [m for m in rows if text and (m.get("identity") == text
                                             or (m.get("name") or "").lower() == want)]
        active = [m for m in hits if m.get("status") == "active"]
        if len(active) == 1:      # a member who left does not shadow one who is here
            hits = active

        def show(ms):
            return ", ".join(f'{m.get("name") or "(no name)"} ({m.get("uri")})' for m in ms[:12])
        if len(hits) != 1:
            raise ValueError(
                f'"{handle}" is a member property — pass a member of this space: '
                f"a name, an identity, or the `uri` of a list_members row; "
                f"{json.dumps(v)[:60]} matches {len(hits)}"
                + (f": {show(hits)} — pass the uri of one" if hits else
                   f". Members: {show(rows) or 'none'}")
                + ". Someone who is not a member is a page (a relation) or plain text.")
        return hits[0].get("uri") or f"any://u/{hits[0]['identity']}"

    def _assert_links_in_space(self, space, handle, ids):
        """Every explicit link id must be an object of `space` (links
        are in-space references). One `$in` query for the ids not
        already known to the stub cache; a miss raises before any
        write. Names never reach here — they resolved in-space.
        """
        stubs = self._stub_cache.setdefault(space, {})
        want = [i for i in ids if i not in stubs]
        if want:
            rows = self._call(
                "post", f"/v1/spaces/{space}/objects/query",
                {"filter": {"id": {"$in": want[:200]}},
                 "limit": 200}).get("records") or []
            for r in rows:
                if isinstance(r, dict) and r.get("id"):
                    anyg = r.get("any") or {}
                    t = anyg.get("type")
                    stubs[r["id"]] = {
                        "id": r["id"], "name": anyg.get("name"),
                        "type": self._dexify(space, t) if isinstance(t, str) else None,
                        "collections": self._dexify(space, anyg.get("collections") or [])}
        missing = [i for i in ids if i not in stubs]
        if missing:
            raise ValueError(
                f'"{handle}": object {missing[0]} is not in this space — '
                "relations are in-space references; for an object in "
                "another space put a typed link in the body instead: "
                "[Name](any://o/<spaceId>/<objectId>)")

    def _option_key(self, space, tid, pdef, value, ctx):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f'"{pdef.get("handle")}" takes an option name or key '
                f"(string), not {json.dumps(value)[:60]}")
        value = value.strip()
        opts = _options_of(pdef)
        pending = ctx["option_patches"].get((tid, pdef.get("id")), {})
        if value in opts or value in pending:
            return value
        by_name = [k for k, o in list(opts.items()) + list(pending.items())
                   if (o or {}).get("name") == value]
        if not by_name:
            by_name = [k for k, o in list(opts.items()) + list(pending.items())
                       if ((o or {}).get("name") or "").casefold()
                       == value.casefold()]
        if len(by_name) == 1:
            return by_name[0]
        if len(by_name) > 1:
            raise ValueError(
                f'option "{value}" on "{pdef.get("handle")}" is ambiguous: '
                f"keys {by_name} — pass the key")
        if not ctx["create_options"]:
            names = ", ".join(f'"{o["name"]}"' for o in _ordered_options(pdef))
            raise ValueError(
                f'"{value}" is not an option of "{pdef.get("handle")}" '
                f"(create_options=False). Options: {names or 'none'}")
        base = _slugify_option_key(value)
        key, n = base, 1
        while key in opts or key in pending:
            n += 1
            key = f"{base}_{n}"
        last = max([o["pos"] for o in _ordered_options(pdef) if o["pos"]]
                   + [o["pos"] for o in pending.values()] or [""])
        pending[key] = {"name": value, "color": _pick_color(key),
                        "pos": _lexid_after(last)}
        ctx["option_patches"][(tid, pdef.get("id"))] = pending
        ctx["createdOptions"].append(
            {"property": pdef.get("handle"), "key": key, "name": value,
             "color": pending[key]["color"]})
        return key

    def _object_id_by_name(self, space, pdef, name):
        """Exact `any.name` match (then casefold-unique) within the
        relation's `relation.filter` (a JSON-text query condition) and
        `relation.targetTypes` (type xKeys); 0 or >1 hits error with
        candidates.
        """
        rel = _xformat(pdef).get("relation") or {}
        cand_filter = rel.get("filter")
        if isinstance(cand_filter, str) and cand_filter.strip():
            try:
                cand_filter = json.loads(cand_filter)
            except ValueError:
                cand_filter = None
        filt = {"any.name": name}
        clauses = [filt]
        if isinstance(cand_filter, dict) and cand_filter:
            # the stored condition speaks xKeys, as every filter does
            stored = cand_filter
            try:
                cand_filter = self._resolve_filter(space, stored)
            except ValueError:
                cand_filter = stored   # a key that no longer resolves: sent as stored
            clauses.append(cand_filter)
        targets = [t for t in rel.get("targetTypes") or []
                   if isinstance(t, str) and self._resolve_type_seg(space, t)]
        if targets:
            clauses.append({"any.type": {"$in": [
                self._resolve_type_seg(space, t) for t in targets]}})
        if len(clauses) > 1:
            filt = {"$and": clauses}
        rows = self._call("post", f"/v1/spaces/{space}/objects/query",
                          {"filter": filt, "limit": 5}).get("records") or []
        rows = [r for r in rows if isinstance(r, dict)]
        if len(rows) == 1:
            return rows[0]["id"]
        if not rows:
            raise ValueError(
                f'no object named "{name}" for relation '
                f'"{pdef.get("handle")}" — search(space, "{name}") for '
                "the id, or create the object first (relations never mint)")
        cands = "; ".join(
            f'{r["id"]} ({self._dexify(space, (r.get("any") or {}).get("type") or "?")})'
            for r in rows)
        raise ValueError(
            f'"{name}" names {len(rows)} objects — pass an id: {cands}')

    @staticmethod
    def _encode_instant(handle, fmt, value):
        if _is_instant(value):
            secs = ts_s(value)  # noqa: F821 - guest global
        elif isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise ValueError(
                f'"{handle}" is a {fmt}: pass instant(seconds) / an ISO '
                f"string / epoch seconds, not {json.dumps(value)[:60]}")
        else:
            try:
                secs = ts_s(instant(value))  # noqa: F821 - guest globals
            except (TypeError, ValueError) as e:
                raise ValueError(
                    f'"{handle}" is a {fmt}: {value!r} is not a date '
                    f"({e})") from None
        if secs is None:
            raise ValueError(f'"{handle}": unreadable instant {value!r}')
        if fmt == "date":
            # a date is a calendar day stored at midnight UTC. Flooring the
            # raw instant lost a day east of UTC ("2026-10-09T00:00+02:00"
            # is 22:00 UTC on the 8th — BOB-160 bench 1.2), so: an ISO
            # string keeps the day as written; any other instant not already
            # on a UTC midnight is read as a moment in the user's zone
            if isinstance(value, str) and re.match(r"\d{4}-\d{2}-\d{2}", value):
                secs = ts_s(instant(value[:10]))  # noqa: F821 - guest globals
            elif secs % 86400:
                secs += tz_offset()  # noqa: F821 - guest global
            secs = secs - (secs % 86400)
        return instant(secs)  # noqa: F821 - guest global

    @staticmethod
    def _encode_kind(handle, kind, value):
        def bad(expect):
            raise ValueError(
                f'"{handle}" is kind {kind}: expected {expect}, got '
                f"{json.dumps(value)[:60]}")
        if kind == "number":
            if isinstance(value, bool):
                bad("a number")
            if isinstance(value, (int, float)):
                return value
            if isinstance(value, str):
                try:
                    f = float(value)
                except ValueError:
                    bad("a number")
                return int(f) if f.is_integer() and "." not in value else f
            bad("a number")
        if kind == "boolean":
            if isinstance(value, bool):
                return value
            if isinstance(value, str) and value.strip().lower() in (
                    "true", "false", "yes", "no"):
                return value.strip().lower() in ("true", "yes")
            bad("true/false")
        if kind == "string":
            if isinstance(value, str):
                return value
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return str(value)
            bad("a string")
        if kind == "array":
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                bad("a list")
            return [value]
        if kind == "object":
            if isinstance(value, dict):
                return value
            bad("an object")
        return value

    def _apply_option_patches(self, space, ctx):
        for (tid, pid), pending in ctx["option_patches"].items():
            sets = {}
            for key, o in pending.items():
                for leaf in ("name", "color", "pos"):
                    sets[f"xFormat.options.{key}.{leaf}"] = o[leaf]
            self._call("patch",
                       f"{self._props_path(space, tid)}/{pid}",
                       {"set": sets})
            self._props_cache.pop((space, tid), None)
        ctx["option_patches"] = {}

    def _apply_unsets(self, space, object_id, ctx):
        for tid, pdef in ctx["unsets"]:
            scope = pdef.get("scope") or "synced"
            if scope != "synced":
                raise ValueError(
                    f'"{pdef.get("handle")}" is scope {scope} — the server '
                    "has no unset route for non-synced properties; write "
                    "an empty value instead")
            self._call("post", f"/v1/spaces/{space}/modify", {
                "objectId": object_id, "dataset": "objects",
                "records": [{"id": object_id, "upsert": False, "ops": [
                    {"type": "$unset", "path": f'{tid}.{pdef.get("id")}'}]}]})
        ctx["unsets"] = []

    @staticmethod
    def _write_result(object_id, ctx):
        out = {"objectId": object_id}
        for k in ("resolved", "createdOptions", "warnings"):
            if ctx[k]:
                out[k] = ctx[k]
        return out

    def _resolve_path(self, space, path):
        """A readable dotted filter/sort key "typeXKey.propXKey" -> the
        server's "typeId.propId". Keys whose head is a builtin group
        (any.*, bare `id`) pass through unchanged. An
        unresolvable head or prop ERRORS — the store answers a typo'd
        key with a silent empty set, never an error (ADR-006 §6 makes
        both halves of that contract ours, reads like writes).
        """
        if not isinstance(path, str) or "." not in path:
            return path
        if path == "any.types":
            raise ValueError(_ANY_TYPES_ERR)
        if path in ("any.type", "any.collections"):
            return path   # the membership slots; values resolve separately
        head, _, tail = path.partition(".")
        if head == "_ver" or path in _CHAT_PATHS:
            return path
        if head in _RESERVED_GROUPS:
            # Builtin groups carry real property catalogs too (A19): an
            # unvalidated tail would ride the wire and silently match
            # nothing. `any` props with scope "derived" live TOP-LEVEL
            # on records — rewrite to the bare key (any.id -> id).
            props = self._type_props(space, head)
            p = next((q for q in props
                      if tail in (q.get("id"), q.get("xKey"), q.get("name"))),
                     None)
            if p is None:
                handles = ", ".join(f'"{q.get("id")}"' for q in props)
                raise ValueError(
                    f'unknown property "{tail}" on builtin group "{head}" '
                    f'(filter/sort key "{path}"). Available: {handles or "?"}')
            if head == "any" and p.get("scope") == "derived":
                return p["id"]
            return f"{head}.{p['id']}"
        tid = self._resolve_def(space, head)
        if tid is None:
            raise ValueError(
                f'"{head}" is neither a type nor a collection (filter/sort '
                f'key "{path}"). Types: {self._type_handles(space)}; '
                f"collections: {self._collection_handles(space) or 'none'}")
        row = self._catalog(space)["by_id"].get(tid)
        if not self._is_user_def(row):
            return path
        pid = self._resolve_prop_seg(space, tid, tail)
        if pid is None:
            raise ValueError(
                f'unknown property "{tail}" on "{head}" '
                f'(filter/sort key "{path}")')
        return f"{tid}.{pid}"

    def _prop_kind(self, space, resolved_key):
        """Kind of a RESOLVED "typeId.propId" key (None when unknown)."""
        if not isinstance(resolved_key, str) or "." not in resolved_key:
            return None
        tid, _, pid = resolved_key.partition(".")
        if (tid in _RESERVED_GROUPS or tid == "_ver"
                or resolved_key in _CHAT_PATHS):
            return None
        return next((p.get("kind") for p in self._type_props(space, tid)
                     if p.get("id") == pid), None)

    def _resolve_type_value(self, space, v):
        """Resolve type xKeys appearing as an `any.type` filter VALUE
        (string, list, or operator dict like {$in:[...]}) so the agent can
        filter by type xKey. An unknown handle ERRORS with the catalog —
        forwarding it would only ever match the empty set.
        """
        if isinstance(v, str):
            if v in _DEF_MARKERS:
                return v   # a definition marker, not a type
            return self._resolve_type_or_raise(space, v)
        if isinstance(v, list):
            return [self._resolve_type_value(space, x) for x in v]
        if isinstance(v, dict):
            return {op: self._resolve_type_value(space, iv)
                    for op, iv in v.items()}
        return v

    def _resolve_collection_value(self, space, v):
        """Collection xKeys in an `any.collections` filter VALUE (a
        membership test: scalar, $in / $nin / $all lists).
        """
        if isinstance(v, str):
            return self._resolve_collection_or_raise(space, v)
        if isinstance(v, list):
            return [self._resolve_collection_value(space, x) for x in v]
        if isinstance(v, dict):
            return {op: self._resolve_collection_value(space, iv)
                    for op, iv in v.items()}
        return v

    def _resolve_filter(self, space, filt):
        if not isinstance(filt, dict):
            return filt
        out = {}
        for k, v in filt.items():
            if k in ("$and", "$or", "$nor") and isinstance(v, list):
                out[k] = [self._resolve_filter(space, sub) for sub in v]
                continue
            rk = self._resolve_path(space, k)
            if k == "id":
                v = _id_filter_value(v)
            elif k == "any.type":
                v = self._resolve_type_value(space, v)
            elif k == "any.collections":
                v = self._resolve_collection_value(space, v)
            else:
                v = self._encode_filter_value(space, rk, v)
            out[rk] = v
        return out

    def _encode_filter_value(self, space, resolved_key, cond):
        """Display forms in filter VALUES → wire (ADR-022 §3): option
        names → keys, object names/links → `any://<id>`. Never mints.
        Only comparison operands are touched ($exists/$regex/… pass).
        """
        if not isinstance(resolved_key, str) or "." not in resolved_key:
            return cond
        tid, _, pid = resolved_key.partition(".")
        if (tid in _RESERVED_GROUPS or tid == "_ver"
                or resolved_key in _CHAT_PATHS):
            return cond
        pdef = self._prop_def(space, tid, pid)
        fmt = _slug(pdef)
        if fmt not in ("choice", "relation"):
            return cond
        ctx = self._write_ctx(create_options=False)

        def one(x):
            if fmt == "relation":
                oid = _link_object_id(x)
                if oid is None and isinstance(x, str) and x.strip():
                    oid = self._object_id_by_name(space, pdef, x.strip())
                return "any://" + oid if oid else x
            return self._option_key(space, tid, pdef, x, ctx) \
                if isinstance(x, str) else x
        if isinstance(cond, dict):
            out = {}
            for op, v in cond.items():
                if op in ("$in", "$nin", "$all") and isinstance(v, list):
                    out[op] = [one(x) for x in v]
                elif op in ("$eq", "$ne"):
                    out[op] = one(v)
                else:
                    out[op] = v
            return out
        if isinstance(cond, list):
            return [one(x) for x in cond]
        return one(cond)

    def _resolve_sort(self, space, sort):
        if not isinstance(sort, list):
            return sort
        out = []
        for e in sort:
            if isinstance(e, str) and e.startswith("-"):
                out.append("-" + self._resolve_path(space, e[1:]))
            elif isinstance(e, str):
                out.append(self._resolve_path(space, e))
            else:
                out.append(e)
        return out

    def _unknown_groups(self, space, recs):
        """The root group keys of `recs` that no definition in the
        cached catalog owns. The row-root instants (`createdAt`,
        `modifiedAt` — dicts, ADR-019) are the record's own fields,
        and the server's own groups (`chat`) have no definition:
        neither is a group of a type or a collection.
        """
        by_id = self._catalog(space)["by_id"]
        return {k for r in recs if isinstance(r, dict)
                for k, v in r.items()
                if isinstance(v, dict) and k not in by_id
                and k not in _RESERVED_GROUPS
                and k not in _ROW_ROOT_KEYS
                and k not in _SERVER_GROUPS}

    def _undefined_state(self, space, def_id, kind):
        """"deleted" or "unknown" for a type / collection id that the
        catalog does not list: the server answers 410 object.deleted
        for a deleted definition, and 404 for one it does not know
        or has not synced yet. One call for an id in a run.
        """
        key = (space, def_id)
        if key not in self._def_state:
            route = "collections" if kind == "collection" else "types"
            state = "unknown"
            try:
                self._call("get", f"/v1/spaces/{space}/{route}/{def_id}")
            except AnyError as e:
                if e.status == 410:
                    state = "deleted"
                elif e.status != 404:
                    raise
            self._def_state[key] = state
        return self._def_state[key]

    def _refresh_catalog_for(self, space, recs):
        """ONE catalog reload for a page of rows that carries a group
        the cached catalog does not know (a definition made out of
        band). A group that is still unknown after it belongs to a
        definition that is deleted, or not synced yet: a deleted
        definition leaves its id and its values on its objects, so
        such rows are a normal state, and they pass with the raw id.
        The bound is per page, not per row (BOB-202).
        """
        if not self._unknown_groups(space, recs):
            return
        self._cat_invalidate(space)
        if {(space, "deleted"), (space, "unknown")} <= self._undefined_noted:
            return
        # after the reload: the rows whose OWN type or collections are
        # still undefined (a group a row kept from a collection it
        # left is not one of these), sorted by what the server says
        # of the id. One line of each sort per space and run, and no
        # id in it: the ids are long and say nothing to the model.
        by_id = self._catalog(space)["by_id"]
        counts = {"deleted": 0, "unknown": 0}
        for r in recs:
            a = r.get("any") if isinstance(r, dict) else None
            if not isinstance(a, dict):
                continue
            owners = [(a.get("type"), "type"),
                      *((c, "collection") for c in a.get("collections") or [])]
            states = {self._undefined_state(space, o, kind) for o, kind in owners
                      if isinstance(o, str) and o.startswith("bafy") and o not in by_id}
            for st in states:
                counts[st] += 1
        try:
            emit = print   # the cell's printer, bound for modules (ADR-003 §3)
        except NameError:  # an older kernel has none
            return
        for st, note in (("deleted", _DELETED_NOTE), ("unknown", _UNSYNCED_NOTE)):
            if counts[st] and (space, st) not in self._undefined_noted:
                self._undefined_noted.add((space, st))
                emit(note.format(n=counts[st]))

    def _normalize_record(self, space, rec):
        """Reverse-map a raw wire record to the readable xKey-nested shape:
        record[ownerId][propId] -> out[ownerXKey][propXKey] for every
        owner (the type, each collection). Builtin groups (any, the
        meta rows, the built-ins) and scalars (id, …) pass through
        verbatim — their keys are already literal handles; `any.type`
        and `any.collections` VALUES become xKeys. `_ver` (CRDT
        version noise) is DROPPED — tokens the model can't use;
        normalize=False keeps it. `any.directCollections` (what the
        object was filed under by hand, as xKeys) is kept only when
        it differs from `any.collections` — a nested collection adds
        its ancestors there; absent = the two lists are the same.
        """
        if not isinstance(rec, dict):
            return rec
        cat = self._catalog(space)
        out = {}
        for k, v in rec.items():
            if k == "_ver":
                continue  # B5: version-vector noise, raw via normalize=False
            row = cat["by_id"].get(k)
            if not self._is_user_def(row) or not isinstance(v, dict):
                out[k] = v
                continue
            defs = {p["id"]: p for p in self._type_props(space, k)
                    if p.get("id")}
            gone = {p.get("id") for p in self._archived_props(space, k)}
            grp = {}
            for pk, pv in v.items():
                if pk in gone:
                    continue   # archived in the app: the UI hides the value
                pdef = defs.get(pk)
                if pdef is None:
                    grp[pk] = pv
                    continue
                grp[pdef["handle"]] = self._display_value(pdef, pv)
            out[row.get("xKey") or k] = grp
        # the membership slots carry ids on the wire — speak xKeys
        # (builtins and markers already are; unknown ids pass through)
        any_group = out.get("any")
        if isinstance(any_group, dict):
            ag = dict(any_group)
            if isinstance(ag.get("type"), str):
                ag["type"] = self._dexify(space, ag["type"])
            if isinstance(ag.get("collections"), list):
                ag["collections"] = self._dexify(space, ag["collections"])
            # the synced direct memberships (any v0.7): they repeat
            # `collections` while no collection has a parent — kept
            # only when an ancestor makes the two lists differ.
            direct = ag.pop("directCollections", None)
            if isinstance(direct, list):
                direct = self._dexify(space, direct)

                def filed(keys):   # the built-ins (bin, …) are never nested
                    return sorted(str(k) for k in keys
                                  if k not in _BUILTIN_COLLECTION_IDS and k != "template")
                if not isinstance(ag.get("collections"), list) \
                        or filed(direct) != filed(ag["collections"]):
                    ag["directCollections"] = direct
            out["any"] = ag
        return out

    # --- ADR-022 §3: hydrated reads -------------------------------------------
    @staticmethod
    def _display_value(pdef, v):
        """Choice keys → option names (a dangling key passes through);
        relations stay `any://` strings here and are resolved in bulk
        by _hydrate_links. Instants stay instants (ADR-019).
        """
        if _slug(pdef) != "choice":
            return v
        opts = _options_of(pdef)

        def name(k):
            o = opts.get(k) if isinstance(k, str) else None
            return (o or {}).get("name") or k
        return [name(k) for k in v] if isinstance(v, list) else name(v)

    def _hydrate_links(self, space, recs):
        """Replace relation values in normalized records with
        [{id, name, type, collections}] stubs (xKeys) — ONE batched $in
        query per page (cap 200 ids; the tail stays raw), memoized per
        client.
        """
        cat = self._catalog(space)
        slots = []   # (group dict, key, [uris])
        for rec in recs:
            if not isinstance(rec, dict):
                continue
            for gk, gv in rec.items():
                tid = cat["by_xkey"].get(gk)
                if not tid or not isinstance(gv, dict):
                    continue
                for p in self._type_props(space, tid):
                    if (_slug(p) == "relation"
                            and isinstance(gv.get(p["handle"]), list)):
                        slots.append((gv, p["handle"], gv[p["handle"]]))
        want = []
        for _, _, uris in slots:
            for u in uris:
                oid = _link_object_id(u) if isinstance(u, str) else None
                if oid and oid not in self._stub_cache.get(space, {}) \
                        and oid not in want:
                    want.append(oid)
        stubs = self._stub_cache.setdefault(space, {})
        if want:
            rows = self._call(
                "post", f"/v1/spaces/{space}/objects/query",
                {"filter": {"id": {"$in": want[:200]}},
                 "limit": 200}).get("records") or []
            for r in rows:
                if isinstance(r, dict) and r.get("id"):
                    anyg = r.get("any") or {}
                    t = anyg.get("type")
                    stubs[r["id"]] = {
                        "id": r["id"], "name": anyg.get("name"),
                        "type": self._dexify(space, t) if isinstance(t, str) else None,
                        "collections": self._dexify(space, anyg.get("collections") or [])}
            for oid in want[:200]:
                stubs.setdefault(oid, {"id": oid, "name": None, "type": None,
                                       "collections": []})
        for grp, key, uris in slots:
            out = []
            for u in uris:
                oid = _link_object_id(u) if isinstance(u, str) else None
                out.append(stubs.get(oid, u) if oid else u)
            grp[key] = out

    def _dexify(self, space, v):
        """Deep-map user definition ids (types AND collections) -> xKeys
        anywhere in a result payload (strings, list items, dict keys/
        values). Builtins are already their own xKey; unknown strings
        pass through untouched.
        """
        if isinstance(v, str):
            row = self._catalog(space)["by_id"].get(v)
            return (row.get("xKey") or v) if self._is_user_def(row) else v
        if isinstance(v, list):
            return [self._dexify(space, x) for x in v]
        if isinstance(v, dict):
            return {self._dexify(space, k) if isinstance(k, str) else k:
                    self._dexify(space, x) for k, x in v.items()}
        return v

    # --- objects -------------------------------------------------------------
    @_public('mutator',
             label="Creating {body.type} “{body.name|body.initialProperties.any.name}” in {space}")
    def create_object(self, space, body, create_options=True, parent=None,
                      folder=None):
        # ADR-006 §6, ADR-022 §2
        """Create an object → {link, objectId, resolved?, createdOptions?, warnings?}.

        Link an object in a reply with its `link` (rows of a read: `uri`),
        never with its id: an id is not a link.
        body: {"type"?, "collections"?, "initialProperties"?, "name"?,
        "description"?, "icon"?, "markdown"?}. An object IS exactly one
        `type` (its class — body, parts, fields; default `page`, the
        plain document — or, when exactly one of the named collections
        sets a `defaultType`, that type, echoed as `type` in the
        result — a catalog collection does too: `person` / `contact`
        rows are a `profile`) and is FILED UNDER any number of `collections`
        (tags; columns when they carry properties). Top-level `name` /
        `description` / `icon` route into the `any` group — `icon` is
        the object's OWN mark, optional: `{"emoji": "🌱"}` or
        `{"picture": "<any://f/… link of an image>"}` (attach_file
        returns the link); without one the object wears its type's
        glyph. `markdown` (alias
        `body`) becomes the editor body, PUT after the create. The
        editor shows the name above the body, so do not open the
        body with it (a leading `#` / `##` heading that repeats the
        name is dropped, `strippedTitle: true`). The
        object's TYPE must declare a body (`page` does; every type
        `create_type` mints does; a type without one errors here with
        the fix, nothing is retyped). `parent=` puts the object in the
        space's page tree (the Outline in the UI; the `wiki` collection):
        `""` for the top level or a parent object id — the object is
        filed under it with `parentId` and a position after the last
        sibling; `folder=True` marks it a folder. Without `parent` the
        object is outside every tree, reachable by search, links and
        queries. `type`, `collections` entries and `initialProperties`
        group + property keys are handles (or ids) resolved to the
        content-ids the server writes by — a group is keyed by its
        owner, the type or one of the collections; the `any` group
        passes through literal. Unknown keys — and unknown TOP-LEVEL
        keys, which the wire would silently drop — error. VALUES are
        encoded against each property's definition: select/multiselect
        take option NAMES or keys — a
        missing option is created (any-ui style key/color/pos; pass
        `create_options=False` to refuse) and reported in
        `createdOptions`; links take object names, ids or any://
        links (a name must match exactly one object; links never
        create objects); date/datetime take instant()/ISO/epoch and
        land as instants (dates at midnight UTC); number/boolean/
        string are kind-checked. `resolved` echoes every value that
        changed on the way to the wire.
        """
        body = dict(body or {})
        if "types" in body:
            raise ValueError(
                'create_object: there is no "types" — an object IS exactly one '
                '"type" (default "page") and is FILED UNDER any number of '
                '"collections": {"type": "book", "collections": ["reading_list"]}')
        unknown = set(body) - {"type", "collections", "initialProperties",
                               "name", "description", "icon", "markdown", "body"}
        if unknown:
            raise ValueError(
                f"create_object: unknown top-level key(s) {sorted(unknown)} "
                "would be rejected by the wire (it accepts type/collections/"
                "initialProperties). Properties go in initialProperties "
                'keyed by owner xKey — {"any": {"name": ...}} — or pass '
                "name/description/markdown at top level; parent= places "
                "the object in the page tree.")
        if isinstance(body.get("initialProperties"), dict):
            body["initialProperties"] = {
                k: dict(v) if k == "any" and isinstance(v, dict) else v
                for k, v in body["initialProperties"].items()}
            _any_group_icon(body["initialProperties"].get("any"))
        markdown = body.pop("markdown", None)
        body_md = body.pop("body", None)
        if markdown is None:
            markdown = body_md
        name = body.pop("name", None)
        description = body.pop("description", None)
        icon = _format_object_icon(body.pop("icon")) if body.get("icon") else None
        if name is not None or description is not None or icon is not None:
            grp = body.setdefault("initialProperties", {}).setdefault("any", {})
            if name is not None:
                grp.setdefault("name", name)
            if description is not None:
                grp.setdefault("description", description)
            if icon is not None:
                grp.setdefault("icon", icon)
        if name is None:
            # the name given in its group — the title strip compares
            # the body with it all the same
            grp = (body.get("initialProperties") or {}).get("any")
            nm = grp.get("name") if isinstance(grp, dict) else None
            name = nm if isinstance(nm, str) else None
        tkey = body.pop("type", None)
        ckeys = body.pop("collections", None) or []
        if not isinstance(ckeys, list):
            raise ValueError('"collections" must be a list of collection xKeys')
        defaulted = None
        if tkey is None:
            # the collection names the type of its rows (meta.defaultType);
            # exactly one such type among the named collections is used
            defaulted = self._default_type_of(space, ckeys)
            # else the default type: a plain document (ADR-029 §3)
            tkey = defaulted or _PAGE_TYPE
        bad = [k for k in [tkey, *ckeys] if k in _SYNTHETIC_TYPES]
        if bad:
            raise ValueError(
                f"{bad} are synthetic catalog rows (any/spaceIndex/type/"
                "collection) — they describe the space; no object has one as "
                'its type or is filed under one. Use "page" (a plain '
                "document) or a user type, and user collections.")
        tid = self._resolve_type_or_raise(space, tkey)
        cids = []
        for ck in ckeys:
            cid = self._resolve_collection_or_raise(space, ck)
            if cid not in cids:
                cids.append(cid)
        ctx = self._write_ctx(create_options)
        if isinstance(body.get("initialProperties"), dict):
            body["initialProperties"] = self._resolve_prop_groups(
                space, body["initialProperties"], ctx)
            # None at create = simply absent
            for g in list(body["initialProperties"]):
                if not body["initialProperties"][g]:
                    del body["initialProperties"][g]
        if markdown is not None:
            self._require_body(space, tid)   # never a silent retype (ADR-029 §3)
        if parent is not None:
            wiki = self._wiki(space)
            wcid = wiki["collectionId"]
            if wcid not in cids:
                cids.append(wcid)
            parent = self._tree_parent(parent)
            placement = {wiki["parentId"]: parent,
                         wiki["pos"]: self._next_tree_pos(space, wiki, parent)}
            if folder is not None:
                placement[wiki["folder"]] = bool(folder)
            groups = body.setdefault("initialProperties", {})
            groups[wcid] = {**groups.get(wcid, {}), **placement}
        body["type"] = tid
        if cids:
            body["collections"] = cids
        self._apply_option_patches(space, ctx)   # options before the value
        res = self._call("post", f"/v1/spaces/{space}/objects", body)
        object_id = res.get("objectId")
        if object_id:
            self._object_owners[(space, object_id)] = {"type": tid,
                                                       "collections": list(cids),
                                                       "name": name}
        stripped = False
        if markdown is not None and object_id:
            put = self._put_body(space, object_id, markdown, title=name)
            stripped = isinstance(put, dict) and put.get("strippedTitle") is True
        out = self._write_result(object_id, ctx)
        if defaulted:
            out["type"] = defaulted   # taken from the collection's defaultType
        if stripped:
            out["strippedTitle"] = True
        if object_id and self._is_space_id(space):
            # the link to paste — the space segment is the ID; building it
            # cost a turn or came out with the space NAME (BOB-160 bench)
            # first in the result: the wall gives a bare id a handle
            # only after a link showed it (ADR-035 §5)
            out = {"link": f"any://o/{space}/{object_id}", **out}
        return out

    def _default_type_of(self, space, ckeys):
        """The type xKey the named collections give a new row
        (`meta.defaultType`, any docs/29-client-model.md) when EXACTLY
        one type is named among them and the space has it; else None.
        """
        found = []
        for ck in ckeys:
            if not isinstance(ck, str) or ck in _SYNTHETIC_TYPES:
                continue
            cid = self._resolve_def(space, ck)
            cat = self._catalog(space)   # the cached listing: a miss is not refetched
            meta = (cat["by_id"].get(cid) or {}).get("meta")
            dt = meta.get("defaultType") if isinstance(meta, dict) else None
            if not isinstance(dt, str) or not dt or dt in _SYNTHETIC_TYPES:
                continue
            tid = dt if dt in cat["by_id"] or dt in _BUILTIN_TYPE_IDS \
                else cat["by_xkey"].get(dt)
            if tid is None or self._def_kind(space, tid) != "type":
                continue   # a handle no type here carries reads as absent
            if tid not in [t for t, _ in found]:
                found.append((tid, (cat["by_id"].get(tid) or {}).get("xKey") or dt))
        return found[0][1] if len(found) == 1 else None

    def _declares_body(self, space, type_ids):
        """Whether any of `type_ids` declares the editor body (`editor_blocks`)."""
        return any(d.get("collection") == "editor_blocks"
                   for tid in type_ids for d in self._datasets_of(space, tid))

    def _require_body(self, space, type_id):
        """A body needs the object's ONE type to declare an editor part
        (`page` does; every type bao mints does). Otherwise: an error
        naming the type and the fix — never a silent retype.
        """
        if not type_id or type_id == _PAGE_TYPE or type_id in _DEF_MARKERS \
                or self._declares_body(space, [type_id]):
            return
        xkey = self._dexify(space, type_id)
        raise ValueError(
            f'type "{xkey}" declares no body (no editor part), so its objects '
            'cannot hold markdown. create_type(space, {"name": …, "xKey": '
            f'"{xkey}"}}) once adds the body part to the type (every '
            'type bao mints has one) — then write again. A plain document is '
            'type "page".')

    def _check_body(self, space, object_id):
        """The body gate for a write on an existing object: its type
        must declare the canonical editor collection (no write sets a
        type — ADR-029 §3).
        """
        self._require_body(space, self._owners_of_object(space, object_id)["type"])

    # --- the page tree (the catalog's wiki usecase — a COLLECTION) ------------
    def _wiki(self, space):
        """The wiki collection and its three property ids, set up once
        per space per run (the catalog setup is idempotent).
        """
        w = self._wiki_cache.get(space)
        if w is None:
            r = self._call("post", "/v1/catalog/wiki/setup", {"spaceId": space})
            b = next((b for b in r.get("bundles") or []
                      if b.get("id") == _WIKI_BUNDLE), None) or {}
            props = b.get("properties") or {}
            if not b.get("collectionId") or not all(
                    k in props for k in ("parentId", "pos", "folder")):
                raise AnyError(500, "catalog.bad_reply",
                               f"wiki setup reply carries no collection/properties: {r}")
            w = {"collectionId": b["collectionId"],
                 **{k: props[k] for k in ("parentId", "pos", "folder")}}
            self._wiki_cache[space] = w
            self._cat_invalidate(space)   # the wiki collection is new to the catalog
        return w

    @staticmethod
    def _tree_parent(parent):
        """A tree parent as the server keys it: "" or a bare object id.
        Rows start with `uri`, so a caller often has the any://o/ link;
        stored verbatim it would file the child under a parent no client
        and no list_children(<id>) looks for.
        """
        if isinstance(parent, str) and parent.startswith("any://"):
            return parent.rstrip("/").rsplit("/", 1)[-1]
        return parent

    def _next_tree_pos(self, space, wiki, parent):
        """A lexid after the last sibling under `parent` (the client
        allocates positions; the server orders nothing).
        """
        wcid = wiki["collectionId"]
        rows = self._call("post", f"/v1/spaces/{space}/objects/query", {
            "filter": {f'{wcid}.{wiki["parentId"]}': parent},
            "sort": [f'-{wcid}.{wiki["pos"]}'], "limit": 1,
        }).get("records") or []
        last = ""
        if rows and isinstance(rows[0], dict):
            last = ((rows[0].get(wcid) or {}).get(wiki["pos"]) or "")
        return _lexid_after(last)

    @_public('mutator', label="Moving {object} in {space}")
    def move_object(self, space, object_id, parent, folder=None):
        """Place an object in the page tree (the Outline in the UI), or move it.

        `parent` is `""` for the top level or a parent object id; the object is
        filed under the `wiki` collection if it is not yet, `parentId` is set and
        a position after the last sibling allocated; `folder=True/False` sets
        the folder flag. Its type is untouched. "Take it out of the Outline" is
        `remove_from_collection(space, object_id, "wiki")`. Returns {"objectId",
        "parentId", "pos"}.
        """
        wiki = self._wiki(space)
        parent = self._tree_parent(parent)
        wcid = wiki["collectionId"]
        if wcid not in self._owners_of_object(space, object_id)["collections"]:
            self._call("post",
                       f"/v1/spaces/{space}/properties/{object_id}/collections/{wcid}")
            self._ds_invalidate(space, object_id=object_id)
        pos = self._next_tree_pos(space, wiki, parent)
        patch = {wiki["parentId"]: parent, wiki["pos"]: pos}
        if folder is not None:
            patch[wiki["folder"]] = bool(folder)
        self._call("post",
                   f"/v1/spaces/{space}/properties/{object_id}/set/{wcid}",
                   {"patch": patch})
        return {"objectId": object_id, "parentId": parent, "pos": pos}

    @_public('getter')
    def list_children(self, space, parent=""):
        """The page tree under `parent` ("" = top) → rows in sidebar order.

        Rows are query_objects-shaped: each starts with `uri`, the link of
        the page. A space whose tree (the Outline in the UI)
        was never set up has none: returns [].
        """
        if not any(b.get("id") == _WIKI_BUNDLE for b in self.list_bundles(space)):
            return []
        wiki = self._wiki(space)
        parent = self._tree_parent(parent)
        wcid = wiki["collectionId"]
        return self.query_objects(
            space,
            filter={f'{wcid}.{wiki["parentId"]}': parent},
            sort=[f'{wcid}.{wiki["pos"]}'])

    @_public('mutator', label="Updating {object} in {space}")
    def update_object(self, space, object_id, body, create_options=True):
        """Update an object's name / icon / properties by handle.

        The editor body is NOT written here: edit_markdown changes a
        part, append_markdown adds to the end, put_markdown replaces
        the whole body. A `markdown` / `body` key raises.

        `body`: {"name"?, "description"?, "icon"?,
        "<ownerXKey>": {prop: value}, …} — same nested group shape as
        create_object, a group keyed by the object's type or one of its
        collections (top-level name/description/icon route into the
        `any` group; `icon` = `{"emoji": "🌱"}` or `{"picture":
        "<any://f/… link>"}`, `None` clears it so the object wears its
        type's glyph). Property keys resolve to ids;
        groups are resolved and every value encoded against its
        definition BEFORE any write so a bad key or value can't land a
        partial update (value rules: see create_object — option names,
        object names, dates; `None` CLEARS a property via $unset).
        Patches go one per (type, scope). Returns {"objectId",
        "resolved"?, "createdOptions"?, "warnings"?}.
        """
        body = dict(body or {})
        for k in ("markdown", "body"):
            if k in body:
                # ADR-010 §8: one route per body write, each named for
                # what it does to a document other clients may be editing
                raise ValueError(
                    f'update_object does not write the editor body ("{k}"). '
                    'Change a part: edit_markdown(space, object_id, '
                    '[{"oldText": …, "newText": …}]). Add to the end: '
                    'append_markdown(space, object_id, content). Replace the '
                    'whole body: put_markdown(space, object_id, content) — it '
                    'overwrites what anyone wrote since you read it.')
        name = body.pop("name", None)
        description = body.pop("description", None)
        has_icon = "icon" in body
        icon = _format_object_icon(body.pop("icon", None)) if has_icon else None
        if isinstance(body.get("any"), dict):
            body["any"] = dict(body["any"])
            _any_group_icon(body["any"])
        ctx = self._write_ctx(create_options)
        groups = self._resolve_prop_groups(space, body, ctx)   # raises before write
        if name is not None:
            groups.setdefault("any", {}).setdefault("name", name)
        if description is not None:
            groups.setdefault("any", {}).setdefault("description", description)
        if has_icon:
            groups.setdefault("any", {}).setdefault("icon", icon)
        self._apply_option_patches(space, ctx)
        self._apply_unsets(space, object_id, ctx)
        for tid, patch in groups.items():
            for scoped in self._split_by_scope(space, tid, patch):
                self._call("post",
                          f"/v1/spaces/{space}/properties/{object_id}/set/{tid}",
                          {"patch": scoped})
        new_name = (groups.get("any") or {}).get("name")
        owners = self._object_owners.get((space, object_id))
        if owners is not None and isinstance(new_name, str):
            owners["name"] = new_name   # the title strip compares with it
        out = self._write_result(object_id, ctx)
        if object_id and self._is_space_id(space):
            out = {"link": f"any://o/{space}/{object_id}", **out}
        return out

    def _split_by_scope(self, space, tid, patch):
        """One patch per declared scope — the set route takes a single
        scope per call (data-types § Scopes).
        """
        if not patch:
            return []
        if tid in _RESERVED_GROUPS:
            return [patch]
        by_scope = {}
        for pid, v in patch.items():
            pdef = self._prop_def(space, tid, pid) or {}
            by_scope.setdefault(pdef.get("scope") or "synced", {})[pid] = v
        return list(by_scope.values())

    @_public('getter', label="Reading {object} in {space}")
    def get_object(self, space, object_id, normalize=True):
        """One object by id → its row, shaped like a query_objects row; None if it is gone.

        One call, with no filter to build: `uri` first, then `any`
        (name, type, collections), the property groups by xKey, and
        `createdAt` / `modifiedAt`. The body is `get_markdown`.
        `normalize=False` returns the raw wire record.
        """
        try:
            r = self._call("get", f"/v1/spaces/{space}/objects/{object_id}")
        except AnyError as e:
            if e.status == 404:
                return None
            raise
        rec = r.get("record")
        if not isinstance(rec, dict):
            return None
        if not normalize:
            return rec
        self._refresh_catalog_for(space, [rec])
        out = [self._normalize_record(space, rec)]
        self._hydrate_links(space, out)   # ADR-022 §3
        return self._linked(space, out[0], "id")

    @_public('getter', listed=False)
    def undefined_objects(self, space):
        """The ids of the objects whose type, or one of whose
        collections, was DELETED: the definition is gone, its id and
        its values stay on the objects. An object whose definition is
        only not synced yet is NOT in the list (the server tells the
        two apart: 410 object.deleted, 404). Unlisted: the note of a
        read names it (ADR-010 §8). One aggregate finds the ids that
        objects name and no definition carries, one read for each
        such id sorts it, then one object query. Returns [objectId].
        """
        r = self._call("post", f"/v1/spaces/{space}/objects/aggregate",
                       {"pipeline": _UNDEFINED_PIPELINE})
        rec = ((r or {}).get("records") or [{}])[0]
        conds = []
        for path, kind, rows in (("any.type", "type", rec.get("types")),
                                 ("any.collections", "collection", rec.get("collections"))):
            ids = [x["id"] for x in rows or []
                   if self._undefined_state(space, x["id"], kind) == "deleted"]
            if ids:
                conds.append({path: {"$in": ids}})
        if not conds:
            return []
        flt = conds[0] if len(conds) == 1 else {"$or": conds}
        out, page = [], 500
        while True:
            recs = self._call("post", f"/v1/spaces/{space}/objects/query",
                              {"filter": flt, "limit": page,
                               "offset": len(out)}).get("records", [])
            out.extend(x["id"] for x in recs)
            if len(recs) < page:
                return out

    @_public('mutator', label="Deleting {object} in {space}")
    def delete_object(self, space, object_id):
        """Delete an object permanently; returns {} (wire: 204).

        Removes the whole object — for records inside another object's
        dataset use modify/delete-records instead. No undo; confirm
        the id (query/search) before deleting.
        """
        return self._call("delete", f"/v1/spaces/{space}/objects/{object_id}")

    @_public('getter', label="Listing {filter.any.type} objects in {space}")
    def query_objects(self, space, *, normalize=True, **opts):
        # normalize is keyword-only: a positional dict here used to land
        # in `normalize` and silently drop the caller's filter — a query
        # for everything where a filtered query was intended.
        # ADR-006 §6, ADR-019
        """Cross-object query over a space's objects → xKey-nested rows.

        Each row starts with `uri`, the link of the object (link it in a
        reply as it is shown; `id` is the same object for a call).

        `filter` / `sort` accept readable dotted xKey paths (`task.status`,
        `reading_list.order` — the owner is a type or a collection),
        `{"any.type": "<type xKey>"}` (the object's ONE type; `$in` for several)
        and `{"any.collections": "<collection xKey>"}` (membership; `$in` /
        `$nin` / `$all` — `{"$nin": ["bin"]}` excludes trashed objects),
        resolved to the server's id paths. A choice filter value is the
        option's NAME or key (`{"task.status": "Done"}`); a value that is
        neither errors with the options. An UNKNOWN type, collection or
        property key errors with the catalog (a typo'd key would otherwise
        silently match nothing) — the builtin group (`any.*`) included;
        "any.types" is an error. A definition's own row never matches its
        members (its slot holds a marker). Derived `any` props resolve to the
        bare top-level record keys (`any.id` → `id`, `any.createdAt` →
        `createdAt`). Records come back NORMALIZED (user-type groups keyed by
        type xKey, props by prop xKey) unless normalize=False — pass that when
        you need the raw content ids (e.g. graph edges). Time is an
        INSTANT: `createdAt`/`modifiedAt` and every `date`/`datetime` property
        read as `{"$date": "<RFC 3339>"}` (`ts_s(v)` → seconds) and a filter
        compares them only to `instant(seconds)` — a bare number raises here
        (server-side it would silently match every row). The space's own
        index object (`spaceIndex` part, no `any` block) is omitted.
        """
        unknown = set(opts) - {"filter", "sort", "limit", "offset"}
        if unknown:
            # an unvisited key (e.g. `filters=`) would make the server
            # match EVERY object in the space as if it were intended
            raise ValueError(
                f"query_objects: unknown option(s) {sorted(unknown)}; "
                "the wire accepts filter/sort/limit/offset")
        if "filter" in opts:
            opts["filter"] = self._resolve_filter(space, opts["filter"])
            # ADR-019 §4: resolved keys — stamps are bare, user props
            # "typeId.propId" (kind from the catalog)
            _guard_filter(opts["filter"], _STAMP_KEYS,
                          lambda k: self._prop_kind(space, k) == "datetime")
        if "sort" in opts:
            opts["sort"] = self._resolve_sort(space, opts["sort"])
        recs = self._call("post", f"/v1/spaces/{space}/objects/query",
                          opts).get("records", [])
        if not normalize:
            return recs
        # The space's own index object (the row behind the space's
        # name/icon, `spaceIndexObjectId` on the space row) sits in
        # the objects index with ONLY its `spaceIndex` part — no
        # `any` block — and is the one row that part key identifies
        # (the handle is reserved, ADR-006 §6). Nothing on this
        # surface can name or act on it (ADR-029 §4), so an
        # unfiltered query omits it like list_types omits the meta
        # rows — an `o["any"]` over every row never hits it.
        self._refresh_catalog_for(space, recs)
        out = [self._normalize_record(space, r) for r in recs
               if "spaceIndex" not in r]
        self._hydrate_links(space, out)   # ADR-022 §3
        return [self._linked(space, r, "id") for r in out]

    def _linked(self, space, row, key):
        """`row` with the link of its object first: what a reply links,
        and what gives the id under `key` a handle on the wire
        (ADR-035 §5). A row with no id, or a space that is not an id,
        passes as it is.
        """
        if not (isinstance(row, dict) and isinstance(row.get(key), str)
                and row[key] and isinstance(space, str)
                and self._is_space_id(space)):
            return row
        return {"uri": f"any://o/{space}/{row[key]}", **row}

    @_public('getter')
    def list_programs(self, space, tools_only=False):
        # ADR-009 §2, ADR-010 §4
        """Programs deployed in a space: [{name, version, anyTool, summary, collections}].

        An overlay/repo or your own working space, sorted by name —
        `summary` is the program's one-liner;
        for depth, `use()` it and `help(mod)`. Import one from another
        space with `use("<alias-or-spaceId>:<name>@<version>")`.
        `collections` is what the program is filed under, as its source
        states it (`__any_collections__`): `{"connector": {}}` is an
        integration the app lists for the user, `{"plugin": {"name":
        "brain"}}` a part of a plugin, `{}` neither.
        """
        out = []
        if self._resolve_type_seg(space, "program") is None:
            return []   # no program type = nothing was ever deployed here
        for p in self.query_objects(
                space, filter={"$and": [{"any.type": "program"},
                                        {"any.collections": {"$nin": [_BIN]}}]},
                limit=200):
            prog = p.get("program") or {}
            if tools_only and not prog.get("any_tool"):
                continue
            filed = (p.get("any") or {}).get("collections") or []
            out.append({"name": prog.get("name") or "",
                        "version": prog.get("version") or "",
                        "anyTool": bool(prog.get("any_tool")),
                        # ADR-010 §4a: the closed set, values that are set
                        "collections": {
                            x: {k: v for k, v in (p.get(x) or {}).items()
                                if v is not None}
                            for x in _PROGRAM_COLLECTIONS if x in filed},
                        "summary": (prog.get("summary") or "").strip()})
        return sorted(out, key=lambda r: (r["name"], r["version"]))

    @_public('getter')
    def query(self, space, object_id, dataset, **opts):
        # ADR-019 §4
        """Per-object dataset query (chat_messages, agent_turns, …) → records.

        None-valued opts are dropped so callers can pass through optional
        filter/sort/limit unchecked. Stamps (`createdAt`, `modifiedAt`) and
        datetime fields (`validFrom`, `periodStart`/ `periodEnd`) are instants
        `{"$date": …}`: read with `ts_s`, filter with `instant(seconds)` — a
        bare number raises.
        """
        # ADR-019 §4: stamps + declared datetime fields take instants
        # only — checked on the KEY before anything reaches the wire
        _guard_filter(opts.get("filter"),
                      _STAMP_KEYS | self._dataset_time_keys.get(
                          self._collection_key(dataset), set()))
        body = {"objectId": object_id,
                "dataset": self._collection(space, object_id, dataset)}
        body.update({k: v for k, v in opts.items() if v is not None})
        return self._call("post", f"/v1/spaces/{space}/query", body).get("records", [])

    @_public('mutator', listed=False)
    def modify(self, space, body):
        """Low-level dataset write; prefer upsert_record / create_object.

        `body`: {objectId, dataset, records: [{id, upsert?, ops:
        [{type, path, value}]}]} — for partial ops. `dataset` is a
        store key (resolved against the object's types) or a
        collection.
        """
        body = dict(body or {})
        if body.get("objectId") and body.get("dataset"):
            body["dataset"] = self._collection(space, body["objectId"], body["dataset"])
        return self._call("post", f"/v1/spaces/{space}/modify", body)

    @_public('mutator')
    def upsert_record(self, space, object_id, dataset, record_id, value):
        """Write one dataset record (whole-value $set, upsert).

        `dataset` is the store KEY the owning program declared
        (agent_memory_items, email_messages, …), resolved against the
        datasets the host object's ONE type declares — the object must
        be of the declaring type (400 dataset.not_declared otherwise;
        a key its type does not declare errors here with the list). A
        store that was never declared cannot be written: keep ad-hoc
        state as object properties. For bulk ingest into an
        idRule: user dataset prefer upsert_records (idempotent, diffs
        mutable fields server-side).
        """
        return self.modify(space, {
            "objectId": object_id, "dataset": dataset,
            "records": [{"id": record_id, "upsert": True,
                         "ops": [{"type": "$set", "path": "", "value": value}]}]})

    @_public('mutator')
    def upsert_records(self, space, object_id, dataset, records,
                       page_size=None):
        # ADR-016
        """Batch-ingest into an `idRule: user` runtime dataset.

        records: [{"id": "<caller id>", "fields": {…}}] — the id is
        the idempotency key: absent ids are created, existing ids get
        only their declared-MUTABLE fields diffed (identical records
        skip), a changed write-once field rejects that record. Field
        keys are the dataset's plain declared keys (never xKeys).
        Returns {created, updated, skipped, rejections: [{index, id,
        code, reason}], pages} — 200 even with rejections, so CHECK
        rejections. One CRDT change per page (page_size default 500).
        The owning program declares the dataset; the host object is
        created with that type ({"type": "<xKey>"}).
        """
        body = {"objectId": object_id,
                "dataset": self._collection(space, object_id, dataset),
                "records": records}
        if page_size:
            body["pageSize"] = int(page_size)
        return self._call("post", f"/v1/spaces/{space}/upsert", body)

    @_public('mutator')
    def delete_records(self, space, object_id, dataset, record_ids):
        """Delete dataset records by id → {versionId, changeId, recordIds}.

        Tombstones: a deleted id is consumed forever (re-upserting it
        rejects with upsert.record_deleted). On deleteBy: author
        datasets non-author deletes are dropped at apply.
        """
        return self._call("post", f"/v1/spaces/{space}/delete-records",
                          {"objectId": object_id,
                           "dataset": self._collection(space, object_id, dataset),
                           "recordIds": list(record_ids)})

    # --- processes (server registry over the event bus; ADR-014 §2) ----------
    @_public('getter', scoped=False)
    def list_processes(self):
        """Live process view: running and just-finished processes.

        Returns [{identity, self, id, kind, title, scope, spaceId?, target?,
        state, done, total?, message?, error?, startedAt, updatedAt}].

        Account-level (no space): the server's last-event-wins registry
        of long-running work — bao jobs (kind "agent", published via
        agent:progress@v1) AND the server's own index.* producers
        (embed drain, fts pass, model download — the answer to "why is
        search incomplete right now"). Nothing is persisted: running
        rows expire 45s after their last heartbeat, terminal rows
        (done/failed/cancelled) linger 60s then vanish. A server
        without the facility 404s (request.not_found).
        """
        return self._call("get", "/v1/processes").get("processes") or []

    @_public('mutator', scoped=False)
    def cancel_process(self, process_id, identity=None):
        """Ask a process's owner to stop → {subscribers}.

        Emits process.cancel at the owner, who reacts and finishes —
        never a state change by itself (the row stays until the owner's
        terminal event or expiry). 409 process.ambiguous means several
        identities share the id — pass `identity` to pick one. The
        index.* producers ignore cancels by design.
        """
        body = {"identity": identity} if identity else {}
        return self._call("post", f"/v1/processes/{process_id}/cancel", body)

    @_public('getter', scoped=False)
    def list_devices(self):
        # ADR-015
        """The account's device registry → {self, active, devices}.

        Each device row flagged `self` / `active` / `bao`.

        `self` = this server's peerId; `active` = {appSlug: peerId},
        the server-computed winner per app ("bao" is the agent; a
        client app registers under its own slug); `devices` = [{peerId,
        name, os, version, apps: {slug: presence}, activeClaims:
        {slug: {seq, at, target?}}, self, active, bao}] — every device
        that has registered, live or not. `activeClaims` are the claims
        a device MADE (`target` = the device it handed the app to);
        read `active`, never them. Per row: `self` = the device THIS
        run executes on, `active` = the winning device (the one that
        answers chat), `bao` = has ever run bao (`apps.bao` present;
        its `version` sits there). Read-only: the winner rule is
        server-side and a switch is MANUAL — in Settings ▸ Agent ▸
        Devices the user clicks "Use this device" on the device they
        are at, or "Use <name>" to hand bao to another device that is
        running it (the new device takes over within one 10 s poll).
        Use it to tell the user which device answers right now, which
        others exist, and where to switch — never to claim from here.
        A server without the registry 404s (request.not_found).
        """
        reg = self._call("get", "/v1/devices")
        me = reg.get("self")
        winner = (reg.get("active") or {}).get("bao")
        for row in reg.get("devices") or []:
            peer = row.get("peerId")
            row["self"] = peer is not None and peer == me
            row["active"] = peer is not None and peer == winner
            row["bao"] = "bao" in (row.get("apps") or {})
        return reg

    # --- members (BOB-192): a chat message's `creator`, an object's
    # `author`/`modifiedBy` and a members row's `identity` are one
    # encoding — names resolve through the roster, never by scanning
    # mention links (any docs/08-clients.md § modifiedBy)
    @_public('getter')
    def list_members(self, space):
        """The space's members → [{identity, name, permission, status, uri}], active first.

        `uri` is `any://u/<identity>`: the link a `member` property takes
        (assignee, requester). A bare `identity` there is rejected.

        `identity` is the id that a chat message's `creator`, an object's
        `author`/`modifiedBy` carry — join on it to name who wrote what.
        `permission`: owner/writer/reader; `status`: active, joining,
        removed, …. A one-member space is the user alone. Cached per run.
        A writer who has since left the space is not here: `get_identity`
        still names them.
        """
        rows = self._members_cache.get(space)
        if rows is None:
            r = self._call("get", f"/v1/spaces/{space}/members")
            rows = [self._with_uri({k: m.get(k) for k in
                                    ("identity", "name", "permission", "status")})
                    for m in r.get("members") or []]
            rows.sort(key=lambda m: m.get("status") != "active")
            self._members_cache[space] = rows
        return list(rows)

    @_public('getter')
    def get_member(self, space, identity=None):
        """One member of the space → {identity, name, permission, status, uri}, or None.

        `uri` (`any://u/<identity>`) is the value a `member` property takes.

        Without `identity`: this account, so `permission` (owner /
        writer / reader) says what the agent may do in the space
        before it tries a write. Read fresh, not from the run's
        roster cache.
        """
        try:
            r = self._call("get", f"/v1/spaces/{space}/members/"
                           + (_urlquote(identity) if identity else "me"))
        except AnyError as e:
            if e.status == 404:
                return None
            raise
        if not r.get("identity"):
            return None
        return self._with_uri({k: r.get(k) for k in
                               ("identity", "name", "permission", "status")})

    # --- sharing: invites, the guest key, access control (parity §C10) --------
    # Every write here changes who can read or write a space. The
    # docstrings say "ask the user first": the agent proposes, the
    # user decides. Roles: reader, writer, admin, owner.
    def _acl(self, space, op, body=None):
        r = self._call("post", f"/v1/spaces/{space}/acl/{op}", body)
        self._members_cache.pop(space, None)
        return r

    @_public('getter')
    def list_invites(self, space, record_id=None):
        """The space's active invites → [{recordId, permission, inviteToken?}].

        `inviteToken` is the code a person joins with; only the
        account that made the invite reads it back, so it can be
        absent. `permission` is "none": the owner picks the role
        when they accept the join request. `record_id` narrows to
        one invite ([] when it is gone).
        """
        if record_id:
            try:
                r = self._call("get", f"/v1/spaces/{space}/invites/{_urlquote(record_id)}")
            except AnyError as e:
                if e.status == 404:
                    return []
                raise
            return [r] if r.get("recordId") else list(r.get("invites") or [])
        return self._call("get", f"/v1/spaces/{space}/invites").get("invites") or []

    @_public('mutator', label="Making an invite to {space}")
    def create_invite(self, space):
        """Make the space's invite → {spaceId, inviteToken}; ask the user first.

        It REPLACES an earlier invite. Whoever holds the token can
        ASK to join; the owner still accepts each request
        (list_join_requests, answer_join_request). Owner only (403
        acl.forbidden). It makes the space shared, which counts
        against the plan's shared spaces (409 acl.limit_reached;
        account_limits). Give the token to the user; do not post it
        anywhere yourself.
        """
        return self._call("post", f"/v1/spaces/{space}/invites")

    @_public('mutator', label="Revoking an invite to {space}")
    def revoke_invite(self, space, record_id=None):
        """Revoke one invite (`record_id` from list_invites) or, without it, all; returns {}.

        Ask the user first. The token stops working; members who
        already joined stay.
        """
        tail = f"/{_urlquote(record_id)}" if record_id else ""
        return self._call("delete", f"/v1/spaces/{space}/invites{tail}")

    @_public('mutator', label="Making a public read link for {space}")
    def create_guest_key(self, space):
        """Make the space's public READ-ONLY key → {spaceId, inviteToken}; ask the user first.

        ANYONE who holds the token reads the whole space, with no
        request and no approval. One for a space; a second call
        returns the same token. Owner only. Give the token to the
        user WHOLE in the reply (a shortened token opens nothing),
        and write it in no other place: no page, no memory.
        """
        return self._call("post", f"/v1/spaces/{space}/guest-key")

    @_public('mutator', label="Revoking the public read link of {space}")
    def revoke_guest_key(self, space):
        """Revoke the space's public read-only key; returns {}; ask the user first.

        Every guest stops receiving new content, and the old token
        is dead for good. 404 guest_key.not_found when there is
        none.
        """
        return self._call("delete", f"/v1/spaces/{space}/guest-key")

    @_public('mutator', scoped=False, label="Joining a space")
    def join_space(self, invite_token, name=None):
        """Join a space with an invite token → its space row; ask the user first.

        A normal invite: the row reads status "joining" until the
        owner accepts. A guest token: the space loads read-only at
        once. `name` is shown to the owner with the request. 400
        invite.invalid, 410 invite.revoked, 409 space.already_member.
        """
        body = {"inviteToken": invite_token}
        if name:
            body["metadata"] = {"name": name}
        r = self._call("post", "/v1/spaces/join", body)
        self._spaces_cache = None
        return _trim_space_row(r)

    @_public('mutator', scoped=False, label="Withdrawing a join request")
    def cancel_join(self, space_id):
        """Withdraw this account's pending request to join a space; returns {}.

        `space_id` is a row of list_spaces(status="joining").
        409 space.join_not_pending when the owner already answered:
        read the row again.
        """
        r = self._call("post", f"/v1/spaces/{space_id}/acl/cancel-join")
        self._spaces_cache = None
        return r

    @_public('mutator', scoped=False, label="Answering a space invite")
    def answer_space_invite(self, space_id, accept):
        """Accept or decline a space that another account added the user to; ask the user first.

        `space_id` is a row of list_spaces(status="invite_pending").
        `accept=True` loads the space → its row (the
        load can continue in the background). `accept=False` hides
        the invite on every device → {}; a later accept still
        works.
        """
        if accept:
            r = self._call("post", f"/v1/spaces/{space_id}/invite/accept")
            self._spaces_cache = None
            return _trim_space_row(r)
        return self._call("post", f"/v1/spaces/{space_id}/invite/decline")

    @_public('getter')
    def list_join_requests(self, space):
        """Who waits to join the space → [{recordId, identity, name?, description?}]."""
        return self._call("get", f"/v1/spaces/{space}/members/requests").get("requests") or []

    @_public('mutator', label="Answering a join request for {space}")
    def answer_join_request(self, space, identity, permission=None):
        """Accept or decline one join request; returns {}; ask the user first.

        `identity` from list_join_requests. `permission` "reader",
        "writer" or "admin" accepts with that role; None declines.
        409 acl.limit_reached = the plan has no free seat for that
        role.
        """
        if permission is None:
            return self._acl(space, "decline", {"identity": identity})
        req = next((r for r in self.list_join_requests(space)
                    if r.get("identity") == identity), None)
        if req is None:
            raise ValueError(f"no pending join request from {identity} — "
                             "list_join_requests(space) shows who waits")
        return self._acl(space, "accept", {"requestRecordId": req.get("recordId"),
                                           "permission": permission})

    @_public('mutator', label="Adding members to {space}")
    def add_members(self, space, accounts):
        """Add accounts to the space by identity, with no invite; returns {}; ask the user first.

        `accounts`: [{"identity", "permission": "reader" | "writer" |
        "admin"}]. Each account is a member AT ONCE, also
        one that was removed before: get_member reads status
        "active" and no invite row exists. On that account's own
        devices the space shows as pending until the account
        accepts it (answer_space_invite). Identities come from
        find_identities; the member's name comes from the
        account's own profile. It makes the space shared (409
        acl.limit_reached at the plan's limit).
        """
        rows = [{"identity": a.get("identity"), "permission": a.get("permission")}
                for a in accounts or []]
        return self._acl(space, "add", {"accounts": rows})

    @_public('mutator', label="Changing member roles in {space}")
    def set_member_permissions(self, space, changes):
        """Change members' roles → {}; ask the user first.

        `changes`: {identity: "reader" | "writer" | "admin"}. One
        batch. The owner's role moves only with
        transfer_ownership.
        """
        return self._acl(space, "permissions", {"changes": [
            {"identity": i, "permission": p} for i, p in dict(changes or {}).items()]})

    @_public('mutator', label="Removing members from {space}")
    def remove_members(self, space, identities):
        """Remove members from the space → {}; ask the user first; no undo.

        `identities`: [account id]. They lose access to everything
        written from now on (the read key rotates); what they
        already hold stays on their devices.
        """
        ids = [identities] if isinstance(identities, str) else list(identities or [])
        return self._acl(space, "remove", {"identities": ids})

    @_public('mutator', label="Handing over {space}")
    def transfer_ownership(self, space, new_owner, old_owner_permission="admin"):
        """Make another member the owner of the space → {}; ask the user first; no undo.

        `new_owner` is a member's identity. The user keeps the role
        `old_owner_permission` (admin / writer / reader). Only the
        new owner can give it back.
        """
        return self._acl(space, "ownership", {"newOwner": new_owner,
                                              "oldOwnerPerm": old_owner_permission})

    @_public('mutator', label="Leaving {space}")
    def leave_space(self, space):
        """Take the user out of a space that someone else owns → {}; ask the user first.

        The user loses access; the owner must add them again. The
        owner cannot leave: transfer_ownership first.
        """
        r = self._acl(space, "self-remove")
        self._spaces_cache = None
        return r

    @_public('mutator', label="Ending the sharing of {space}")
    def stop_sharing(self, space):
        """Remove EVERY other member and every invite from the space → {}; no undo.

        Ask the user first, and name the members who lose access
        (list_members). The space stays, private to the owner.
        """
        return self._acl(space, "stop-sharing")

    @staticmethod
    def _with_uri(row):
        """A person row plus its `uri` (`any://u/<identity>`): the link a
        `member` property takes, and the form the model wall turns into a
        handle (ADR-035). The bare `identity` stays for joins.
        """
        if row and row.get("identity"):
            row = dict(row)
            row["uri"] = f"any://u/{row['identity']}"
        return row

    # the account-global identities directory: every account this one
    # has met in a shared space, with the spaces shared (the server's
    # GET /v1/identities; docs/19-links.md § u — identities)
    _IDENTITY_KEYS = ("identity", "name", "description", "spaceIds")

    def _identities(self):
        if self._identities_cache is None:
            r = self._call("get", "/v1/identities")
            self._identities_cache = [
                self._with_uri({k: i.get(k) for k in self._IDENTITY_KEYS if k in i})
                for i in r.get("identities") or []]
        return self._identities_cache

    @_public('getter', scoped=False)
    def get_identity(self, identity):
        """One account id → {identity, name, description?, spaceIds, uri}, or None.

        `uri` (`any://u/<identity>`) is the value a `member` property takes.

        No space needed: the account-global directory knows every account
        this one has met in a shared space — a chat `creator`, an object's
        `author`/`modifiedBy`, a members row's `identity`. `spaceIds` are
        the spaces shared with them (`get_space` names one). None for an
        account never met.
        """
        try:
            r = self._call("get", f"/v1/identities/{identity}")
        except AnyError as e:
            if e.status == 404:
                return None
            raise
        if not r.get("identity"):
            return None
        return self._with_uri({k: r.get(k) for k in self._IDENTITY_KEYS if k in r})

    @_public('getter', scoped=False)
    def find_identities(self, name):
        """A display name → [{identity, name, description?, spaceIds, uri}], exact first.

        `uri` (`any://u/<identity>`) is the value a `member` property takes.

        No space needed: a case-insensitive match on the account-global
        directory (every account met in a shared space) — exact names
        first, then names containing the text. Names are not unique: a
        list, empty when nobody matches. `spaceIds` are the spaces shared
        with each. Cached per run. For "who is in THIS space" use
        `list_members`.
        """
        q = (name or "").strip().casefold()
        if not q:
            return []
        exact, partial = [], []
        for row in self._identities():
            n = (row.get("name") or "").strip().casefold()
            if n == q:
                exact.append(dict(row))
            elif q in n:
                partial.append(dict(row))
        return exact + partial

    @_public('getter', scoped=False)
    def me(self):
        """This account → {identity, name, uri}: the user this agent runs as.

        `uri` is `any://u/<identity>`, the value a `member` property takes.

        `identity` is the account id (`GET /v1/account` → `id`), the same
        encoding as `creator` / `author` / `modifiedBy` and a members row's
        `identity`; `name` is the account's display name.
        """
        r = self._call("get", "/v1/account")
        return self._with_uri({"identity": r.get("id"),
                               "name": (r.get("metadata") or {}).get("name")})

    # --- the account, this device, a space's private settings (parity §C10) ---
    def _raw(self, verb, path, data=None, mime=None):
        """One call whose body or reply is raw bytes → the effect reply.
        `data` (a Blob, bytes or str) goes up as the body.
        """
        payload = {"url": self._base + path}
        if data is not None:
            b = data if isinstance(data, Blob) else blob.of(data)  # noqa: F821 - guest globals
            if not isinstance(data, Blob) and mime:  # noqa: F821
                b = blob.from_bytes(bytes(b), mime)  # noqa: F821
            payload["body"] = b
            payload["headers"] = {"Content-Type": mime or b.mime}
        reply = effect("http." + verb, payload)  # noqa: F821 - guest global
        if reply["status"] >= 400:
            body = reply.get("body")
            try:
                data = json.loads(body) if isinstance(body, str) and body else {}
            except ValueError:
                data = {}
            err = data.get("error", {}) if isinstance(data, dict) else {}
            raise AnyError(reply["status"], err.get("code", "unknown"),
                           err.get("message", ""), err.get("details"))
        return reply

    def _icon(self, path):
        """An avatar route → {mime, size, blob}, None when there is none."""
        try:
            reply = self._raw("get", path)
        except AnyError as e:
            if e.status == 404:
                return None
            raise
        body = reply.get("body")
        mime = (reply.get("headers") or {}).get("content-type", "application/octet-stream")
        mime = mime.split(";", 1)[0].strip()
        b = (Blob.from_ref(body) if Blob.is_ref(body)  # noqa: F821 - guest globals
             else blob.from_bytes(body or "", mime))  # noqa: F821
        return {"mime": b.mime, "size": b.size, "blob": b}

    @_public('getter', scoped=False)
    def account_limits(self):
        """What the network grants this account → {"storage": {…}, "sharedSpaces": {…}}.

        `storage`: {limitBytes, usageBytes, fetchedAt}; `sharedSpaces`:
        {limit, fetchedAt}. `storage` is the file pool of all the account's spaces
        (`limitBytes` 0 = the network grants no storage);
        `sharedSpaces.limit` is how many shared spaces the account
        may own. A part that the network has not answered yet is
        absent. Read it before a large upload or before sharing a
        space.
        """
        return self._call("get", "/v1/account/limits")

    @_public('getter', scoped=False)
    def account_icon(self):
        """This account's avatar → {mime, size, blob}, or None when none is set.

        `blob` is a handle (see file_content). 409 file.not_available
        = the image is not on this device yet: retry later.
        """
        return self._icon("/v1/account/icon")

    @_public('getter', scoped=False)
    def identity_icon(self, identity):
        """Another account's avatar → {mime, size, blob}, or None when it has none.

        `identity` is an account id (a members row, a chat `creator`).
        The bytes come from that account: never run or render them as
        a document.
        """
        return self._icon(f"/v1/identities/{_urlquote(identity)}/icon")

    @_public('mutator', scoped=False)
    def set_account_icon(self, data, name=None, mime=None):
        """Set the user's avatar from an image → the profile {name, iconCid}; ask the user first.

        `data`: a Blob, or bytes. A raster image (PNG, JPEG, GIF,
        WebP, …; no SVG) of at most 1 MiB: 415 account.icon_not_image,
        413 account.icon_too_large. Every contact sees the new image.
        `data=None` removes the avatar and returns {}.
        """
        if data is None:
            return self._call("delete", "/v1/account/icon")
        reply = self._raw("put", "/v1/account/icon" + self._qs(name=name), data, mime)
        raw = reply.get("body")
        return json.loads(raw) if isinstance(raw, str) and raw else {}

    @_public('getter', scoped=False)
    def local_discovery(self):
        """Whether this device announces itself on the local network → {"enabled": bool}."""
        return self._call("get", "/v1/local-discovery")

    @_public('mutator', scoped=False)
    def set_local_discovery(self, enabled):
        """Switch local-network discovery on or off → {"enabled": bool}; ask the user first.

        Off: the device stops looking for peers on the LAN within
        seconds, so sync goes through the network nodes only. The
        reply is the resulting state; it stays False while p2p is
        off on the server.
        """
        return self._call("put", "/v1/local-discovery", {"enabled": bool(enabled)})

    @_public('getter', scoped=False)
    def unread_chats(self, space=None):
        """Chats and discussions that hold something unread for the user → rows.

        Answers "what did I miss?". No `space`: every active space.
        Each row is one object: {uri, id, space, spaceName, name, type,
        unread, mentions, reactions}, most unread first per space. `type`
        tells what the messages belong to: `general_chat` is the space's
        chat; a page, a task or any other type is the discussion on
        that object. A direct chat's `spaceName` is None: the other
        person in list_members(space) names it. Read the messages with
        `query(row["space"], row["id"], "chat_messages",
        filter={"unread": True}, sort=["_ver.id"])`.
        The chat you are answering in and trashed objects are left out.
        Nothing is marked read.
        """
        spaces = [self.get_space(_space(space))] if space else self.list_spaces()
        out = []
        for sp in spaces:
            if not space and sp.get("status") != "active":
                continue
            try:
                rows = self.query_objects(
                    sp["id"],
                    filter={"$and": [
                        {"$or": [{f"chat.{k}": {"$gt": 0}} for k in _CHAT_COUNTERS]},
                        {"any.collections": {"$nin": ["bin"]}}]},
                    sort=["-chat.unreadCount", "-id"], limit=1000)
            except AnyError as e:
                if space:
                    raise
                # one space that does not answer must not hide the others
                print(f"unread_chats: {sp.get('name') or sp['id']} not read: {e}")
                continue
            for o in rows:
                if (sp["id"], o["id"]) == _ANSWERING:
                    continue
                chat, meta = o.get("chat") or {}, o.get("any") or {}
                unread, mentions, reactions = (chat.get(k) or 0 for k in _CHAT_COUNTERS)
                kind = meta.get("type")
                if kind in _DEF_MARKERS:
                    # the general chat's root declares its own type
                    kind = (o.get("type") or {}).get("xkey") or kind
                out.append({"uri": o.get("uri"), "id": o["id"], "space": sp["id"],
                            "spaceName": sp.get("name"), "name": meta.get("name"),
                            "type": kind, "unread": unread,
                            "mentions": mentions, "reactions": reactions})
        return out

    @_public('getter')
    def list_unread(self, space, cursor=None, limit=None):
        """What became unread in ONE space on this device → {"changes": [...], "cursor"}.

        There is no call for the whole account: for every space,
        call it for each row of list_spaces. Each change:
        {objectId, dataset, recordIds, tags, changeId},
        oldest first; for chat, `tags` are message / mention /
        reaction and `recordIds` are message ids. Without `cursor`
        the call returns no changes and a cursor at the present: keep
        it and pass it later to get what arrived since. Only what is
        still unread is listed. For what is unread now, with counts:
        unread_chats(). `limit` defaults to 100, capped at 1000.
        """
        r = self._call("get", f"/v1/spaces/{space}/read-state/unread"
                       + self._qs(cursor=cursor, limit=limit))
        return {"changes": r.get("changes") or [], "cursor": r.get("cursor")}

    @_public('mutator', label="Changing the settings of {space}")
    def set_space_settings(self, space, set=None, unset=None):
        """Patch the user's PRIVATE settings of a space; returns {} (wire: 204).

        `set`: {key: value}, `unset`: [key]. The settings sync to the
        user's own devices and no other member sees them. The server
        reads `notifyMode` ("all" / "mentions" / "none") for push
        notifications; other keys are the clients' own. Keys are
        single-level, no dots. The name, description and icon of a
        space are not here: see patch_space.
        """
        body = {}
        if set:
            body["set"] = dict(set)
        if unset:
            body["unset"] = list(unset)
        if not body:
            raise ValueError("set_space_settings needs `set` and/or `unset`")
        return self._call("patch", f"/v1/spaces/{space}/settings", body)

    def _process_register(self, body):
        # progress@v1 plumbing (ADR-014 §1: programs report progress
        # ONLY through agent:progress@v1, never these three directly)
        return self._call("post", "/v1/processes", body)

    def _process_progress(self, process_id, body):
        return self._call("post", f"/v1/processes/{process_id}/progress", body)

    def _process_finish(self, process_id, body):
        return self._call("post", f"/v1/processes/{process_id}/finish", body)

    @_public('getter')
    def aggregate(self, space, pipeline, object_id=None, dataset=None):
        """Run a Mongo-style aggregation pipeline over the space's objects.

        Stages: $match, $group (_id + accumulators: {"$sum": 1},
        {"$count": {}}), $sort, $count. Field refs take xKeys like
        everywhere else — "$book.rating", "$any.type" — resolved in
        $match/$sort keys and $group refs; unknown ones error with the
        catalog. Avg rating per genre: [{"$group": {"_id":
        "$book.genre", "avg": {"$avg": "$book.rating"}}}]. Returns
        {"records": [...]} with ids mapped back to xKeys and a choice
        property's group keys as option NAMES (as query_objects reads
        them; filters take names or keys); unknown
        stages are a 400 (aggregate.bad_pipeline). With object_id +
        dataset the pipeline runs over that object's dataset records
        instead — field refs are then the dataset's PLAIN keys
        ("$internalDate"), no xKey resolution either way.
        """
        if bool(object_id) != bool(dataset):
            raise ValueError("aggregate over records takes BOTH object_id and "
                             "dataset (the object's dataset key); neither "
                             "aggregates the space's objects")
        if object_id and dataset:
            return self._call("post", f"/v1/spaces/{space}/aggregate",
                              {"objectId": object_id,
                               "dataset": self._collection(space, object_id, dataset),
                               "pipeline": pipeline})
        r = self._call("post", f"/v1/spaces/{space}/objects/aggregate",
                       {"pipeline": self._resolve_pipeline(space, pipeline)})
        if isinstance(r, dict) and isinstance(r.get("records"), list):
            r["records"] = self._choice_group_names(
                space, pipeline, self._dexify(space, r["records"]))
        return r

    def _choice_group_names(self, space, pipeline, recs):
        """A `$group` `_id` that is a plain "$type.prop" ref to a choice
        property comes back as stored option KEYS; query_objects reads
        the same property as option NAMES. Map the group keys to names
        so both reads agree (a skill built from aggregate's "to_do" never
        matched query_objects' "To do" — BOB-160 bench 11.2). Only when
        no stage after that `$group` reshapes `_id`; computed `_id`
        expressions stay keys.
        """
        if not isinstance(pipeline, list):
            return recs
        gi = max((i for i, st in enumerate(pipeline)
                  if isinstance(st, dict) and "$group" in st), default=None)
        if gi is None or any(
                set(st) - {"$sort", "$limit", "$skip", "$match"}
                for st in pipeline[gi + 1:] if isinstance(st, dict)):
            return recs
        gid = (pipeline[gi]["$group"] or {}).get("_id")
        refs = ({None: gid} if isinstance(gid, str)
                else dict(gid) if isinstance(gid, dict) else {})
        defs = {k: self._choice_def(space, ref) for k, ref in refs.items()}
        defs = {k: d for k, d in defs.items() if d}
        if not defs:
            return recs
        for rec in recs:
            if not isinstance(rec, dict):
                continue
            # the store returns the group key as `id` (not `_id`)
            gk = "id" if "id" in rec else "_id"
            for k, pdef in defs.items():
                if k is None:
                    rec[gk] = self._display_value(pdef, rec.get(gk))
                elif isinstance(rec.get(gk), dict) and k in rec[gk]:
                    rec[gk][k] = self._display_value(pdef, rec[gk][k])
        return recs

    def _choice_def(self, space, ref):
        """The property def behind a "$typeXKey.propXKey" ref when it is
        a choice property, else None (builtin groups, unknowns, other
        formats).
        """
        if not (isinstance(ref, str) and ref.startswith("$") and ref.count(".") == 1):
            return None
        head, _, tail = ref[1:].partition(".")
        if head in _RESERVED_GROUPS:
            return None
        tid = self._resolve_def(space, head)
        if tid is None:
            return None
        p = next((q for q in self._type_props(space, tid)
                  if tail in (q.get("id"), q.get("xKey"), q.get("handle"))), None)
        return p if p is not None and _slug(p) == "choice" else None

    def _resolve_pipeline(self, space, pipeline):
        """xKey field refs -> wire ids, only in the grammatically
        unambiguous positions: $match bodies resolve like query filters
        (keys + any.type / any.collections values, unknown keys error — A4), $sort dict
        keys via _resolve_path, "$type.prop" strings under $group.
        Value-position literals are never touched ($literal ambiguity).
        """
        if not isinstance(pipeline, list):
            return pipeline
        out = []
        for stage in pipeline:
            if not isinstance(stage, dict):
                out.append(stage)
                continue
            st = {}
            for op, body in stage.items():
                if op == "$match":
                    st[op] = self._resolve_filter(space, body)
                elif op == "$sort" and isinstance(body, dict):
                    st[op] = {self._resolve_path(space, k): v
                              for k, v in body.items()}
                elif op == "$group":
                    st[op] = self._resolve_field_refs(space, body)
                else:
                    st[op] = body
            out.append(st)
        return out

    def _resolve_field_refs(self, space, v):
        """'$typeXKey.propXKey' -> '$typeId.propId' inside $group values
        (dicts/lists recursed); reserved heads ("$any.type") and
        single-segment refs ("$creator") pass through literal.
        """
        if isinstance(v, str) and v.startswith("$") and "." in v:
            return "$" + self._resolve_path(space, v[1:])
        if isinstance(v, dict):
            return {k: self._resolve_field_refs(space, x) for k, x in v.items()}
        if isinstance(v, list):
            return [self._resolve_field_refs(space, x) for x in v]
        return v

    # --- object history (any docs/03-api.md § Version history) ----------------
    # Read-only and per object. A version is a ChangeId, the id every
    # write returns as `changeId`. The history holds the synced values
    # only, and no chat messages. `objects` is the dataset of the
    # object's own row (its name and properties); `editor_blocks` is
    # its body.
    @staticmethod
    def _qs(**params):
        """`?a=1&b=2` from the set parameters (None / "" / False drop)."""
        parts = []
        for k, v in params.items():
            if v is None or v == "" or v is False:
                continue
            if isinstance(v, (list, tuple)):
                v = ",".join(str(x) for x in v)
            parts.append(f"{k}={_urlquote('true' if v is True else v)}")
        return ("?" + "&".join(parts)) if parts else ""

    def _hist_dataset(self, space, object_id, dataset):
        if dataset is None or dataset in ("objects", "editor_blocks"):
            return dataset
        return self._collection(space, object_id, dataset)

    def _hist_rows(self, space, dataset, recs):
        """History rows without the version noise; a row of `objects`
        reads like a query_objects row.
        """
        out = []
        for r in recs or []:
            if not isinstance(r, dict):
                out.append(r)
                continue
            r = {k: v for k, v in r.items() if k not in ("_ver", "_addSeq", "_applySeq")}
            out.append(self._normalize_record(space, r) if dataset == "objects" else r)
        return out

    @_public('getter', label="Reading the history of {object} in {space}")
    def list_changes(self, space, object_id, limit=20, cursor=None, author=None,
                     dataset=None, record_id=None, grouped=False):
        """An object's changes, newest first → {"changes": [...], "cursor"}.

        Each change: {version, author, timestamp, dataset, touched:
        [{dataset, recordId, ops}], groupSize}. `version` names the
        state right after the change (get_version, diff_versions);
        `author` is an account id (get_identity names it); `timestamp`
        is the author's clock in Unix seconds, for display only.
        Dataset `objects` = the name and properties, `editor_blocks` =
        the body, else a store key. Filters: `author`, `dataset`,
        `record_id` (needs dataset). `grouped=True` folds one author's
        consecutive changes into one entry (`groupSize` > 1). `limit`
        is capped at 200; pass the returned `cursor` for the next
        page, None = no more. Chat messages have no history.
        """
        ds = self._hist_dataset(space, object_id, dataset)
        r = self._call("get", f"/v1/spaces/{space}/objects/{object_id}/history"
                       + self._qs(limit=limit, cursor=cursor, author=author,
                                  dataset=ds, recordId=record_id, coalesce=grouped))
        return {"changes": r.get("changes") or [], "cursor": r.get("cursor") or None}

    @_public('getter', label="Reading an old version of {object} in {space}")
    def get_version(self, space, object_id, version, dataset=None):
        """The object as it was at `version` → {"version", "datasets": [{dataset, records}]}.

        `version` comes from list_changes. `objects` holds one row,
        shaped like a query_objects row (name, properties);
        `editor_blocks` holds the body as blocks, in `nav.pos` order
        (`text`, `type`). `dataset` narrows to one. Only synced values
        have a history. To restore an old state, read it here and
        write it back with the normal calls: there is no revert call.
        A view that is too large raises 413 history.view_too_large:
        pass `dataset`, or use get_record_version.
        """
        ds = self._hist_dataset(space, object_id, dataset)
        r = self._call("get", f"/v1/spaces/{space}/objects/{object_id}/history/"
                       f"{version}" + self._qs(dataset=ds))
        return {"version": r.get("version"),
                "datasets": [{"dataset": d.get("dataset"),
                              "records": self._hist_rows(space, d.get("dataset"),
                                                         d.get("records"))}
                             for d in r.get("datasets") or []]}

    @_public('getter', label="Reading an old record of {object} in {space}")
    def get_record_version(self, space, object_id, version, dataset, record_id):
        """One record at `version` → {version, dataset, recordId, exists, deleted?, record?}.

        The cheap read for one block or one store record: no whole
        view is built. `exists: False` = the record was not there
        yet; `deleted: True` = it was deleted by then.
        """
        ds = self._hist_dataset(space, object_id, dataset)
        r = self._call("get", f"/v1/spaces/{space}/objects/{object_id}/history/"
                       f"{version}/datasets/{ds}/records/{_urlquote(record_id)}")
        if isinstance(r.get("record"), dict):
            r["record"] = self._hist_rows(space, ds, [r["record"]])[0]
        return r

    @_public('getter', label="Comparing versions of {object} in {space}")
    def diff_versions(self, space, object_id, version, base=None, dataset=None,
                      record_ids=None):
        """What changed → {"base", "version", "datasets": [{dataset, records}]}.

        Without `base`: what the one change `version` did. With
        `base`: everything between the two versions. Each record:
        {id, kind: added / removed / changed / deleted, fields:
        [{path, before?, after?}]}. In `objects` a path reads
        [owner, property] with the keys writes take (["any", "name"],
        ["task", "status"]); in `editor_blocks` it is a block field
        (["text"]). `dataset` and `record_ids` (needs dataset) narrow
        it.
        """
        ds = self._hist_dataset(space, object_id, dataset)
        r = self._call("get", f"/v1/spaces/{space}/objects/{object_id}/history/diff"
                       + self._qs(version=version, base=base, dataset=ds,
                                  recordIds=record_ids))
        for d in r.get("datasets") or []:
            if d.get("dataset") != "objects":
                continue
            for rec in d.get("records") or []:
                for fld in rec.get("fields") or []:
                    fld["path"] = self._hist_path(space, fld.get("path"))
        return r

    def _hist_path(self, space, path):
        """[ownerId, propId, …] of an `objects` diff → [ownerXKey, handle, …]."""
        if not (isinstance(path, list) and path and isinstance(path[0], str)):
            return path
        row = self._catalog(space)["by_id"].get(path[0])
        if not self._is_user_def(row):
            return path
        out = [row.get("xKey") or path[0], *path[1:]]
        if len(path) > 1:
            for p in self._type_props(space, path[0]):
                if p.get("id") == path[1]:
                    out[1] = p.get("handle") or path[1]
                    break
        return out

    # --- editor markdown (content, NOT markdown — wire landmine) --------------
    # The routes name the collection: the body `editor_blocks` an
    # object holds while its ONE type declares an editor part
    # (`page`, or a type with a body — ADR-029 §3). A write on an
    # object whose type declares none errors with the fix; no write
    # sets a type.
    def _md_path(self, space, object_id, tail=""):
        return f"/v1/spaces/{space}/objects/{object_id}/editor/editor_blocks/markdown{tail}"

    @_public('getter', label="Reading {object} in {space}")
    def get_markdown(self, space, object_id):
        """The object's editor body as markdown TEXT (a string, not a dict)."""
        r = self._call("get", self._md_path(space, object_id))
        return r.get("content", "")

    @_public('mutator', label="Writing {object} in {space}")
    def put_markdown(self, space, object_id, content):
        """Replace the object's editor body with `content` (markdown).

        Whole-body write: it overwrites what anyone wrote since you
        read the body. Prefer edit_markdown to change a part and
        append_markdown to add. A typed `any://`
        link in the body whose space segment is not a space id (a NAME, or
        missing) is reported under `warnings` (and printed), never rewritten —
        fix the text and write again. The editor shows the object's name
        above the body, so do not open the body with it: a leading `#` /
        `##` heading that repeats the name is dropped before the write
        (reported as `strippedTitle: true`).

        Write bodies in Any's spelling; anything else is rewritten on
        the first human edit: `**bold**` `*italic*` `~~strike~~`, `-`
        bullets, `#` headings, backtick fences with a language, display
        math as a ```math fence (inline `$x$` is fine, `$$` never).
        Keep every `<!-- any:… -->` comment exactly as read, where it
        sits: the `<!-- any:table … -->` line after a table is its id
        (column widths hang off it), so it stays directly below that
        table. Never write one yourself; delete a table or block
        together with its comments.
        """
        return self._put_body(space, object_id, content)

    def _put_body(self, space, object_id, content, title=None):
        """The body write behind put_markdown / create_object: body
        gate, then the duplicate-title strip against `title` (else
        the object's name, free from the owner lookup the gate already
        made), then the PUT.
        """
        self._check_body(space, object_id)
        if title is None:
            title = self._object_owners.get((space, object_id), {}).get("name")
        content, stripped = _strip_title_heading(content, title)
        r = self._call("put", self._md_path(space, object_id),
                       {"content": content})
        if stripped:
            if not isinstance(r, dict):
                r = {"result": r}
            r["strippedTitle"] = True
        return self._warned(r, self._link_warnings(content))

    @_public('mutator', label="Editing {object} in {space}")
    def edit_markdown(self, space, object_id, edits, new_text=None):
        """Surgical text edits on the editor body — THE point-edit path.

        (never get→replace→put, which clobbers concurrent edits).

        `edits`: [{"oldText", "newText", "replaceAll"?}] (one edit may
        also go as `edit_markdown(space, object_id, "<old>", "<new>")`) — matched
        server-side against current state (exact, then whole-line
        fuzzy). All-or-nothing; oldText must be unique unless
        replaceAll. Tick a checkbox: [{"oldText": "- [ ] Buy milk",
        "newText": "- [x] Buy milk"}]. Typed 400s say what to fix:
        markdown.no_match / ambiguous_match (add surrounding lines to
        disambiguate) / overlapping_edits. Returns PUT's {inserted,
        updated, deleted, unchanged}; a no-op edit is a clean 200. A
        mis-shaped `any://` link in a newText → `warnings` (see
        put_markdown), which also states the body spelling.
        """
        if isinstance(edits, str) and isinstance(new_text, str):
            edits = [{"oldText": edits, "newText": new_text}]
        elif new_text is not None:
            raise TypeError('edit_markdown(space, object_id, [{"oldText": …, "newText": …}]) '
                            'or edit_markdown(space, object_id, "<old>", "<new>")')
        if isinstance(edits, dict):
            edits = [edits]
        if isinstance(edits, list):   # the short key names a model reaches for
            alias = {"old": "oldText", "new": "newText", "old_text": "oldText",
                     "new_text": "newText"}
            edits = [{alias.get(k, k): v for k, v in e.items()} if isinstance(e, dict) else e
                     for e in edits]
        r = self._call("patch", self._md_path(space, object_id),
                       {"edits": edits})
        texts = [e.get("newText") for e in (edits or []) if isinstance(e, dict)]
        return self._warned(r, self._link_warnings(*texts))

    @_public('mutator', label="Adding to {object} in {space}")
    def append_markdown(self, space, object_id, content):
        """Append to the editor body (server-side append-only fast path).

        No read-modify-write, so it can't clobber the body the way a
        get+put race can. Returns the api.MarkdownSetResponse dict, plus
        `warnings` for a mis-shaped `any://` link (see put_markdown,
        which also states the body spelling). On an EMPTY body a
        leading `#` / `##` heading that repeats the object's name is
        dropped, as in put_markdown (`strippedTitle: true`).
        """
        self._check_body(space, object_id)
        # the first write of a body may open with the title too; a
        # body is read only when the content does open with it
        title = self._object_owners.get((space, object_id), {}).get("name")
        rest, stripped = _strip_title_heading(content, title)
        if stripped and self.get_markdown(space, object_id).strip():
            stripped = False
        if stripped:
            content = rest
        r = self._call("post", self._md_path(space, object_id, "/append"),
                       {"content": content})
        if stripped:
            if not isinstance(r, dict):
                r = {"result": r}
            r["strippedTitle"] = True
        return self._warned(r, self._link_warnings(content))


    # --- editor blocks: the body, one block at a time (parity §C10) ----------
    def _blocks_path(self, space, object_id, block_id=None):
        return (f"/v1/spaces/{space}/objects/{object_id}/editor/editor_blocks/blocks"
                + (f"/{_urlquote(block_id).replace('%3A', ':')}" if block_id else ""))

    @_public('mutator', label="Adding a block to {object} in {space}")
    def create_block(self, space, object_id, block):
        """Add ONE block to an object's body → {versionId, changeId, recordIds}.

        `recordIds[0]` is the new block id. `block`: {"type", "text"?,
        "style"?, "nav"?}. `type`: paragraph, heading, list_item,
        check_list_item, code, quote, divider, table, image.
        `text` is INLINE markdown only (bold, links); the block
        syntax lives in `type` + `style`: {"level": 1..6} heading,
        {"ordered": True} list_item, {"checked": bool}
        check_list_item, {"lang": "go"} code. `nav`: {"parentId":
        <block id>} nests it, {"pos": <lexid>} places it; default =
        top level, at the end. Read blocks with query(space,
        object_id, "editor_blocks", sort=["nav.pos", "id"]). For
        ordinary writing, the markdown calls are simpler; blocks are
        for an exact structural edit.
        """
        self._check_body(space, object_id)
        r = self._call("post", self._blocks_path(space, object_id), block)
        text = block.get("text") if isinstance(block, dict) else None
        return self._warned(r, self._link_warnings(text))

    @_public('mutator', label="Editing a block of {object} in {space}")
    def patch_block(self, space, object_id, block_id, set=None, unset=None):
        """Change fields of one block → {versionId, changeId, recordIds}.

        `set`: {path: value} with DOTTED paths, each one field:
        {"text": "new", "style.checked": True, "nav.pos": "…"}
        ("style": {…} replaces the whole style). `unset`: [path].
        Writable: type, text, style[.key], nav[.parentId|.pos]; type
        and nav cannot be unset. Tick one checkbox, retype a block,
        or move it under another parent without touching the rest of
        the body. 404 blocks.not_found.
        """
        body = {}
        if set:
            body["set"] = dict(set)
        if unset:
            body["unset"] = list(unset)
        if not body:
            raise ValueError("patch_block needs `set` and/or `unset`")
        r = self._call("patch", self._blocks_path(space, object_id, block_id), body)
        return self._warned(r, self._link_warnings((set or {}).get("text")))

    @_public('mutator', label="Deleting a block of {object} in {space}")
    def delete_block(self, space, object_id, block_id):
        """Delete one block → {versionId, changeId, recordIds}.

        Its child blocks are NOT deleted with it: delete them too
        (query editor_blocks for `nav.parentId` == the block), or they
        stay without a parent. The object history keeps the block.
        """
        return self._call("delete", self._blocks_path(space, object_id, block_id))

    # --- spaces & ui context ---------------------------------------------------
    @_public('getter', scoped=False, label="Reading the list of spaces")
    def list_spaces(self, raw=False, status=None):
        """Every space on the account → trimmed space rows.

        Rows: `{id, name, description?, status, ownRole, spaceType, createdAt}`
        rows.

        Sync internals (push key material, settings, index pointers) are
        TRIMMED — `raw=True` returns the wire rows. Operate on
        `status == "active"` unless asked otherwise. Without `status`
        only the active spaces list. `status="all"` lists every row;
        one value lists that status: "invite_pending" (another account
        added the user: answer_space_invite), "one_to_one_pending" (a
        direct chat request: answer_direct_space), "joining" (the
        user's own request waits: cancel_join), "deleted".
        """
        if status:
            rows = self._call("get", "/v1/spaces" + self._qs(status=status)).get("spaces", [])
            return rows if raw else [_trim_space_row(r) for r in rows]
        rows = self._call("get", "/v1/spaces").get("spaces", [])
        self._spaces_cache = rows       # doubles as the name catalog (§8)
        return rows if raw else [_trim_space_row(r) for r in rows]

    @_public('getter')
    def get_space(self, space, raw=False):
        """One space's row; also THE explicit name resolver (`get_space("dev")`).

        Returns {id, name, description, status, ownRole, spaceType, createdAt};
        also THE explicit name resolver — `get_space("dev")` works.

        No chat id on the row: the space's chat is `general_chat(space)`.
        Sync internals are trimmed like list_spaces (`raw=True` for the
        wire row).
        """
        r = self._call("get", f"/v1/spaces/{space}")
        return r if raw else _trim_space_row(r)

    @_public('getter')
    def general_chat(self, space):
        """The space's general chat → its id (a string).

        Every space has exactly one GENERAL chat, the same object on
        every device and member; this call adopts or installs it, so
        never create one or pick it from a query. Other chats are
        discussions: every page, task and bookmark has its own, and its
        chat id is the object's id. Post via `chat_send`; read either kind
        via `query(space, chat_id, "chat_messages", sort=["-_ver.id"],
        limit=n)`. Cached per run.
        """
        chat = self._chat_cache.get(space)
        if chat is None:
            chat = self._catalog_chat(space)
            self._chat_cache[space] = chat
        return chat

    def _catalog_chat(self, space):
        r = self._call("post", "/v1/catalog/general-chat/setup", {"spaceId": space})
        b = next((b for b in r.get("bundles") or []
                  if b.get("id") == _GENERAL_CHAT_BUNDLE), None) or {}
        row = b.get("bundle") or {}
        root = row.get("rootId")
        if not root:
            raise AnyError(500, "catalog.bad_reply",
                           f"general-chat setup reply carries no rootId: {r}")
        if row.get("derived") is not True:
            raise AnyError(409, "chat.not_derived",
                           f"the catalog's general chat in {space} is bound to "
                           f"non-derived object {root} — unsupported server")
        return root

    @_public('mutator', scoped=False, label="Creating the space “{name}”")
    def create_space(self, name, description=None):
        """Create a top-level space with its general chat.

        Returns the (trimmed) space row + `generalChatId`.

        Right after the POST the catalog's `general-chat` usecase is
        set up (a derived root — the same id every member and device
        computes), so `generalChatId` is the chat everyone lands on —
        write chat there, never create chat objects (`general_chat(id)`
        returns the same id later). The space starts empty: resolve/
        create types against it before typed writes (types and xKeys
        are per-space). Check `list_spaces()` first — don't mint a
        duplicate of an existing active space.
        """
        # no spaceType: empty = server default on every vintage (the
        # literal "anytype.space" is rejected since SDK v0.0.10)
        body = {"name": name}
        if description:
            body["description"] = description
        r = self._call("post", "/v1/spaces", body)
        self._spaces_cache = None    # new space -> refresh the name catalog
        row = _trim_space_row(r)
        row["generalChatId"] = self.general_chat(row["id"])
        return row

    @_public('getter', scoped=False, label="Reading the list of spaces")
    def query_spaces(self, **opts):
        """The account's RAW space rows, filtered and sorted → rows; every status included.

        `opts`: filter / sort / limit / offset over the row fields:
        {id, name, spaceType, localStatus, remoteStatus, ownRole,
        createdAt}. For a filter or a sort that list_spaces cannot
        do: direct chats alone are filter={"spaceType":
        "any.onetoone"}. The rows carry the stored status pair, not
        the `status` of list_spaces: for pending rows use
        list_spaces(status=…). The key material of a row is
        trimmed.
        """
        body = {k: v for k, v in opts.items() if v is not None}
        recs = self._call("post", "/v1/spaces/query", body).get("records", [])
        return [{k: v for k, v in r.items()
                 if k not in ("push", "_ver", "_addSeq", "_applySeq", "settings")}
                for r in recs if isinstance(r, dict)]

    @_public('mutator', label="Changing the space {space}")
    def patch_space(self, space, name=None, description=None, icon_cid=None):
        """Rename a space, or change its description or icon; returns {} (wire: 204).

        EVERY member sees the change: ask the user first in a shared
        space. `description=""` clears it. The owner or a writer
        can; a reader gets 403. get_space shows the change a moment
        later, not at once. The user's private settings of a space
        are set_space_settings.
        """
        body = {k: v for k, v in (("name", name), ("description", description),
                                  ("iconCid", icon_cid)) if v is not None}
        if not body:
            raise ValueError("patch_space needs name, description or icon_cid")
        r = self._call("patch", f"/v1/spaces/{space}", body)
        self._spaces_cache = None    # the name catalog moved
        return r

    # A direct (1-1) space: two accounts, derived from both identities,
    # no invite. "Accept" and "decline" gate what THIS device loads.
    @_public('mutator', scoped=False, label="Opening a direct chat")
    def open_direct_space(self, identity):
        """Open the direct (1-1) space with another account → its space row; ask the user first.

        `identity` is the other account's id (find_identities, a
        members row). The other person gets a request to accept.
        Idempotent: the same two accounts always give the same space;
        it also takes back an earlier decline. 400
        request.invalid_field for an id that does not decode, or for
        your own.
        """
        r = self._call("post", "/v1/spaces/one-to-one", {"otherIdentity": identity})
        self._spaces_cache = None
        return _trim_space_row(r)

    @_public('mutator', scoped=False, listed=False)
    def register_incoming_direct(self, identity, display_hint=None):
        """Record a direct-chat request learned out of band → {} (wire: 204).

        Unlisted: the server's inbox does this by itself. A pending
        row appears (list_spaces(status="one_to_one_pending")),
        nothing is loaded. `display_hint`:
        {name?, description?, iconCid?} for the UI.
        """
        body = {"peerIdentity": identity}
        if display_hint:
            body["displayHint"] = dict(display_hint)
        return self._call("post", "/v1/spaces/one-to-one/register-incoming", body)

    @_public('mutator', scoped=False, label="Answering a direct chat request")
    def answer_direct_space(self, space_id, accept):
        """Accept or decline a pending direct (1-1) space; ask the user first.

        `space_id` is the id of a row from
        list_spaces(status="one_to_one_pending"). `accept=True` loads the
        space on this device → its space row. `accept=False`
        declines on every device of the account → {}; the request
        does not come back, and only open_direct_space reverses
        it.
        """
        if accept:
            r = self._call("post", f"/v1/spaces/{space_id}/one-to-one/accept")
            self._spaces_cache = None
            return _trim_space_row(r)
        return self._call("post", f"/v1/spaces/{space_id}/one-to-one/decline")

    @_public('mutator')
    def open_in_ui(self, space, object_id=None):
        # device scope: user decision 2026-08-19
        """Open a space, or one object in it, in the user's any-ui on THIS device.

        Returns {subscribers}.

        Publishes a `ui.open_space` / `ui.open_object` event on the
        device-scope event bus (the transient "show the user what I
        mean" navigation directive — at-most-once, nothing stored).
        Device scope on purpose: the view
        changes only on the device this server runs on, never on the
        account's other machines. `subscribers: 0` simply means no UI
        window is connected right now — not an error, nothing is
        queued. Use for "open it / show me" asks; the READ side (where
        the user already is) is the `currentUserSpace` global — the
        view stamped on the message they sent.
        """
        data = {"spaceId": space, "source": "bao"}
        etype = "ui.open_space"
        if object_id:
            data["objectId"] = object_id
            etype = "ui.open_object"
        return self._call("post", "/v1/events",
                          {"type": etype, "scope": "device", "data": data})

    # --- types, collections & properties (catalog source) ---------------------
    @_public('getter', label="Reading the types of {space}")
    def list_types(self, space):
        """Every type in the space — what an object can BE — hidden ones included.

        Rows of {link?, id, xKey, name, hidden?, builtIn?, layout?} (`link`: a
        user type's own link — what a reply links), hidden ones
        included (the built-in `page` — the default, a plain document — and
        `dataview`; bao's store types; a catalog app's hidden types). The meta
        rows (any, spaceIndex, type, collection) are not listed: nothing has
        them as a type. Collections (what an object is FILED UNDER: the wiki,
        contact, miniapp, bin, a user's tags) are `list_collections`.
        """
        return self._linked_rows(space, [t for t in self._list_types_raw(space)
                                         if t.get("id") not in _SYNTHETIC_TYPES])

    @_public('getter')
    def list_collections(self, space):
        """Every collection in a space — what an object can be FILED UNDER.

        Rows of {link?, id, xKey, name, parent, hidden?, builtIn?, meta?}. `link`
        is the collection's own link — what a reply links. `parent` is
        the xKey of the collection this one is nested under, or None (wire
        `parentId`). A collection is a tag; with
        properties (`list_properties(space, "<xKey>")`) a supertag whose columns
        its members carry. Included: the catalog's (`wiki`, `contact`,
        `investor`, …) and the user's; omitted: the meta row `collection` and
        the built-ins `miniapp` (the sidebar) / `bin` (the trash) — reachable by
        name (`trash` / `restore`, `list_apps`), never listed as tags.
        """
        rows = [c for c in self._list_collections_raw(space)
                if c.get("id") not in _SYNTHETIC_TYPES
                and c.get("id") not in _BUILTIN_COLLECTION_IDS]
        keys = {c.get("id"): c.get("xKey") or c.get("id") for c in rows}
        return self._linked_rows(space, [
            {**c, "parent": (keys.get(c["parentId"], c["parentId"])
                             if c.get("parentId") else None)} for c in rows])

    @_public('getter', label="Reading the type {type_key} in {space}")
    def get_type(self, space, type_key):
        """One type, read fresh → {link?, id, xKey, name, description?, icon?, layout?, hidden?}.

        `type_key` is the xKey or the id. The cheap read
        when one type matters and its row may have changed in this
        run (a rename, a new icon); `list_properties` reads its
        properties.
        """
        tid = self._resolve_type_or_raise(space, type_key)
        return self._linked_rows(space, [self._call("get", f"/v1/spaces/{space}/types/{tid}")])[0]

    @_public('getter', label="Reading the collection {collection_key} in {space}")
    def get_collection(self, space, collection_key):
        """One collection, read fresh → {link?, id, xKey, name, description?, icon?, meta?}.

        `collection_key` is the xKey or the id; the built-ins
        `miniapp` and `bin` resolve too.
        """
        cid = self._resolve_collection_or_raise(space, collection_key)
        return self._linked_rows(
            space, [self._call("get", f"/v1/spaces/{space}/collections/{cid}")])[0]

    @_public('getter', label="Reading the properties of {type_key} in {space}")
    def list_properties(self, space, type_key, archived=False):
        """A type's or collection's property definitions, in display order.

        [{handle, id, name, xKey, kind, scope, xFormat?, options?, meta?}].

        `handle` is THE key to read/write the property by (the xKey,
        else the name). `kind` is the storage shape (string | number |
        boolean | array | object | datetime); `xFormat` the descriptor
        — {"type": <slug>, "options"?, "relation"?: {"targetTypes",
        "filter"?}, "config"?: {"multiple"?, …}, "pos"?, "icon"?}.
        Slugs and what they take: `choice` (option NAME or key — a new
        name mints an option; one unless config.multiple; values store
        an ARRAY of keys), `relation` (object names/ids/any:// links;
        one unless config.multiple), `date`/`datetime` (instant()/ISO/
        epoch; a date is the day as written, or the user's day),
        `text`/`longtext`/`markdown`/`url`/`email`/`phone` (a string), `number`/
        `currency`/`percent`/`rating`/`duration` (a number),
        `checkbox` (a bool), `period`/`money`/`geo` (the object). A
        property without a descriptor is its plain kind. `options` is
        the ordered [{key, name, color}] of a choice. `scope` is the
        write/sync class (local-scope props exist only per-peer).
        `type_key` is the owner's xKey — a type's or a collection's
        (builtins: xKey == id); an unknown key ERRORS with the catalog
        — the server would answer a nonexistent id with a silent [].
        A property the user removed in the app (archived) is NOT listed and
        resolves nowhere; `archived=True` lists those instead (no `handle`;
        `restore_property` brings one back, `delete_property` removes it for
        good).
        """
        tid = self._resolve_owner_or_raise(space, type_key)
        self._props_cache.pop((space, tid), None)   # a listing reads fresh
        rows = []
        src = (self._archived_props if archived else self._type_props)(space, tid)
        for p in sorted(src, key=_prop_sort_key):
            row = dict(p)
            if _options_of(p):
                row["options"] = [{k: o[k] for k in ("key", "name", "color")}
                                  for o in _ordered_options(p)]
            rows.append(row)
        return rows

    def _fetch_props(self, space, owner_id):
        # wire read by resolved id — internals (catalog, normalize) call
        # this directly so resolution can't recurse into itself; the
        # route follows the owner's kind (a type or a collection)
        r = self._call("get", self._props_path(space, owner_id))
        return r.get("properties", r) if isinstance(r, dict) else r

    def _definition_guards(self, space, xkey, want):
        """The shared handle rules of the two definition surfaces (one
        namespace, ADR-029 §2): a handle held by the OTHER kind, a
        builtin, a catalog app's, or a record-root key is refused; an
        existing user definition of the same kind is returned for
        reuse. → (row or None).
        """
        row = next((t for t in self._list_defs(space)
                    if t.get("xKey") == xkey or t.get("id") == xkey), None)
        other = "collection" if want == "type" else "type"
        if row is not None and row["kind"] != want:
            fix = (f'reshape it with add_property(space, "{xkey}", …); an object is '
                   'FILED UNDER it (add_to_collection)'
                   if row["kind"] == "collection" else
                   'an object IS it (create_object {"type": …}, set_type)')
            raise ValueError(
                f'"{xkey}" is already the handle of the {other} '
                f'"{row.get("name")}" — types and collections share one '
                f"namespace, so a {want} cannot take it: {fix}. Pick another "
                'name, or pass an explicit "xKey".')
        if row is not None and not self._is_user_def(row):
            raise ValueError(
                f'"{xkey}" is the handle of the builtin {row["kind"]} '
                f'"{row.get("name")}" — builtins cannot be created or '
                "reshaped. Pick another name, or pass an explicit "
                'non-reserved "xKey".')
        if xkey in _SYNTHETIC_TYPES:
            raise ValueError(
                f'"{xkey}" is a synthetic catalog row — pick another name, or '
                'pass an explicit "xKey".')
        if xkey in self._catalog_handles():
            raise ValueError(
                f'"{xkey}" is the {want if row is None else row["kind"]} of a '
                "catalog app (`list_available_apps`) — catalog definitions "
                "cannot be created or reshaped; `setup_app` installs the app. "
                "To make your own, keep the name and pass a free handle, e.g. "
                f'"xKey": "my_{xkey}" — the user sees the name, never the xKey.')
        if row is None:
            # The record-root guard gates MINTING only: an existing
            # definition keeps its handle (refusing here would lock the
            # agent out of reshaping one minted before the rule).
            rooted = self._row_root_keys(space)
            if xkey in rooted:
                raise ValueError(
                    f'"{xkey}" is a record-root key every object carries '
                    f'({", ".join(sorted(rooted))}) — a group under it '
                    "would shadow the record's own field on normalized reads. "
                    f'Keep the name and pass an explicit xKey such as "{xkey}_{want}" '
                    "(the xKey is the programmatic handle, never shown to the user).")
        return row

    def _def_slug(self, space, name):
        """The xKey a name gives a new definition — ASCII; a definition
        minted under the old, untransliterated slug of the same name
        keeps answering to it, so an ensure never mints a twin.
        """
        new, old = _slugify_xkey(name), _slugify_raw(name)
        if old != new and old in self._catalog(space)["by_xkey"]:
            return old
        return new

    def _add_missing_props(self, space, owner_id, props):
        # A draft whose xKey an ARCHIVED definition holds is skipped like
        # an existing one: the user removed that property in the app, and a
        # repeated ensure must neither restore it nor mint a twin each run.
        added = {}
        if props:
            have = {p.get("xKey") for p in self._fetch_props(space, owner_id)}
            for p in props:
                pxkey = p.get("xKey") or _slugify_xkey(p.get("name") or "")
                if pxkey in have or (not p.get("xKey")
                                     and _slugify_raw(p.get("name") or "") in have):
                    continue
                extra = {k: p[k] for k in ("kind", "meta", "xFormat", "scope",
                                           "description") if k in p}
                extra["name"] = p.get("name") or pxkey
                extra["xKey"] = pxkey
                added[pxkey] = self._post_property(space, owner_id, extra)["propId"]
        return added

    @_public('mutator', label="Creating the type “{body.name}” in {space}")
    def create_type(self, space, body):
        # ADR-029 §3
        """Create a type — ONLY for a thing that needs its own layout or records.

        A group of like things with shared fields ("track my books") is
        a COLLECTION whose rows stay `page` (`create_collection`);
        "different properties" is never a reason for a type (the user
        asking for "a type" by that word is); a new
        value on things that have a home is `add_property`. Reuse a
        fitting type before making one. Give it a one-line
        `description`. A changed result carries `contextPage` (see
        `get_space_context`).
        body: {"name", "icon", "xKey"?, "description"?, "hidden"?,
        "layout"?, "meta"?, "body"?: false, "properties"?: [{"name",
        "xKey"?, "kind"?, "xFormat"?}]}. **`icon` is REQUIRED on a listed
        type** — the glyph the user sees on every object of it and in
        every picker; a mint without one ERRORS. `{"glyph": "<Lucide
        icon name>"}` — a Lucide glyph, never an emoji (the client's
        type picker has none), no colour (the user's, in the picker);
        pick what the type IS: `{"glyph": "receipt"}` for an invoice,
        `{"glyph": "sprout"}` for a plant. A hidden type needs none.
        On an existing type the icon
        is healed only when it has none (the user's pick is never
        overwritten; `set_type_icon` changes it). kind ∈ string | number | boolean | array |
        object | datetime — NOTHING else ("text" and "date" are
        descriptor SLUGS, not kinds): {"xFormat": {"type": "date"}},
        a pick-list {"xFormat": {"type": "choice", "options": ["To do",
        "Done"]}} (see add_property for the slug table); with a slug
        the kind may be omitted. xKeys default to a slug of the name.
        Idempotent: an existing USER type (by xKey) is reused, only
        MISSING properties are added. It NEVER reshapes what exists:
        a draft that differs from the type (its name, a property's
        name, slug or kind) changes nothing and is named in
        `unchangedFields` / `unchangedProps` — patch_type takes the
        same body and applies it. **Every type has a body**: the
        editor body part is declared on a new type and healed onto
        an existing one that lacks it, so a user type is "page plus
        fields" — its objects hold markdown like a page does;
        `"body": false` opts out (bao's hidden stores). A name or
        xKey that collides with a builtin handle (any, spaceIndex,
        type, collection, page, dataview, miniapp, bin), a catalog
        definition's (task, wiki, person, contact, …) or an existing
        COLLECTION's ERRORS — types and collections share one handle
        namespace. So does MINTING one under a record-root key (id,
        author, createdAt, modifiedAt, modifiedBy, spaceId): every
        object carries those bare, and a group under the same xKey
        would shadow them on normalized reads — keep the display
        name, pass an explicit xKey (`author_type`); the xKey is a
        programmatic handle the user never sees. `hidden: True` keeps
        the type out of pickers (bao's stores are). Minting a listed
        type also sets up the space's `collections` app (the client's
        types feature switch) when it lacks one, so the type and its
        objects show in the UI. Returns {"link", "typeId", "xKey", "created",
        "addedProps": {xKey: propId}} (`link`: the type's own link, for
        a reply) — reference everything by xKey
        afterwards. A TAG — what an object is filed under — is
        `create_collection`.
        """
        body = dict(body or {})
        props = body.pop("properties", None) or []
        want_body = body.pop("body", True)
        if "weight" in body:
            raise ValueError(
                '"weight" does not exist: an object has exactly one type, '
                "nothing ranks them")
        xkey = body.get("xKey") or self._def_slug(space, body.get("name") or "")
        icon = _format_type_icon(body["icon"]) if body.get("icon") else None
        row = self._definition_guards(space, xkey, "type")
        tid = row["id"] if row else None
        created = False
        if tid is None:
            if icon is None and not body.get("hidden"):
                raise ValueError(
                    f'a type needs an "icon" — the glyph the user sees on every '
                    f'"{body.get("name")}" object and in every picker. Pass '
                    f'"icon": {_TYPE_ICON_SHAPE} and call create_type again.')
            req = {k: body[k] for k in ("name", "description", "hidden", "layout", "meta")
                   if k in body}
            req["xKey"] = xkey
            if icon is not None:
                req["iconCid"] = icon
            tid = self._call("post", f"/v1/spaces/{space}/types", req)["typeId"]
            created = True
        elif icon is not None and not row.get("iconCid"):
            # heal an icon onto a row minted before the rule; a row
            # that has one keeps it (the user's pick wins)
            self._call("patch", f"/v1/spaces/{space}/types/{tid}", {"iconCid": icon})
        kept = {} if created else self._unchanged(space, tid, row, body, props)
        added = self._add_missing_props(space, tid, props)
        if want_body:
            self._ensure_body_part(space, tid)
        self._cat_invalidate(space)   # freshly (re)shaped type -> refresh xKey map
        if created and not body.get("hidden"):
            self._ensure_collections_app(space)
        out = {"typeId": tid, "xKey": xkey, "created": created,
               "addedProps": added, **kept}
        hidden = body.get("hidden") if created else (row or {}).get("hidden")
        if tid and self._is_space_id(space):
            out = {"link": f"any://o/{space}/{tid}", **out}
        self._wants_description(out, body, created, "type")
        return self._nudged(space, out, changed=created or bool(added), hidden=hidden)

    def _ensure_body_part(self, space, type_id):
        """Declare the editor body on a type that lacks it (the
        default-type rule, ADR-029 §3). True when added.
        """
        if self._declares_body(space, [type_id]):
            return False
        self._call("post", f"/v1/spaces/{space}/types/{type_id}/parts", _BODY_PART)
        self._ds_invalidate(space, type_id=type_id)
        return True

    @_public('mutator')
    def set_type_icon(self, space, type_key, icon):
        """Change a user type's icon — the glyph on its objects and in pickers.

        `icon`: {"glyph": "<Lucide icon name>"} — the shape
        create_type takes (a Lucide glyph, never an emoji; the colour
        is the user's). `type_key` is the type's xKey (or id); a builtin or a
        catalog type ERRORS (their icons are the client's). Returns
        {"typeId", "icon"}.
        """
        value = _format_type_icon(icon)
        cat = self._catalog(space)
        tid = self._resolve_def(space, type_key)
        row = cat["by_id"].get(tid) if tid else None
        if row is None or row.get("kind") != "type":
            raise ValueError(
                f'"{type_key}" is not a type. Types: {self._type_handles(space)}')
        if not self._is_user_def(row) or row.get("xKey") in self._catalog_handles():
            raise ValueError(
                f'"{type_key}" is a builtin or catalog type — its icon is the '
                "client's; only a user type's icon can be set.")
        self._call("patch", f"/v1/spaces/{space}/types/{tid}", {"iconCid": value})
        self._cat_invalidate(space)
        return {"typeId": tid, "icon": value}

    def _plan_props(self, space, owner_id, owner_key, props):
        """The `properties` drafts of patch_type / patch_collection,
        checked and with no write: a missing property is to be added,
        an existing one gets its changed name / description / slug,
        one of another kind is to be moved to that kind, and NOTHING
        is removed. → (missing drafts, [(xKey, id, sets)], [(id,
        kind, draft)]).
        """
        have = {p.get("xKey"): p for p in self._fetch_props(space, owner_id)}
        missing, patches, moves = [], [], []
        for p in props or []:
            pxkey = p.get("xKey") or _slugify_xkey(p.get("name") or "")
            if not p.get("xKey") and pxkey not in have \
                    and _slugify_raw(p.get("name") or "") in have:
                pxkey = _slugify_raw(p.get("name") or "")   # minted before keys were ASCII
            cur = have.get(pxkey)
            if cur is None:
                missing.append(p)
                continue
            if _is_archived(cur):
                continue   # removed in the app: no draft reshapes it
            slug = (p.get("xFormat") or {}).get("type")
            want = p.get("kind") or (_KIND_OF_SLUG.get(slug, "string") if slug else None)
            if want and cur.get("kind") and want != cur["kind"]:
                if want not in _KINDS or want == "null":
                    raise ValueError(f'property "{pxkey}": kind must be one of '
                                     f"{[k for k in _KINDS if k != 'null']}, got {want!r}")
                moves.append((cur["id"], want, p))
                continue
            sets = {}
            if p.get("name") and p["name"] != (cur.get("name") or pxkey):
                sets["name"] = p["name"]
            if "description" in p and (p["description"] or "") != (cur.get("description") or ""):
                sets["description"] = p["description"] or ""
            if slug and slug != (cur.get("xFormat") or {}).get("type"):
                sets["xFormat.type"] = slug
            if sets:
                patches.append((pxkey, cur["id"], sets))
        return missing, patches, moves

    @_public('mutator', label="Changing the kind of {prop_key} on {type_key} in {space}")
    def change_property_kind(self, space, type_key, prop_key, kind, xFormat=None):
        """Give a property another kind: a NEW property takes its place and the values move.

        patch_type / patch_collection do the same for a draft of
        another kind; this is the call for one property. A kind
        (string, number, boolean, datetime, array, object) never
        changes in place. First check that you need this: a
        slug moves within one kind with patch_property (text ↔ url,
        number ↔ currency, date ↔ datetime). Else this call does the
        whole move, in order: the old property takes the handle
        `<xKey>_old`; a new property is added with the name, the
        xKey and the scope of the old one, `kind`, and `xFormat`
        (default: the plain slug of the kind); every object's value
        is converted and written under it; the old property is
        removed. A value with no honest reading in the new kind
        ("soon" as a number) is NOT guessed: it is listed under
        `failed`, and then the old property STAYS as `<xKey>_old`
        so nothing is lost. It stays on the owner, so EVERY object
        keeps its old value under it, also the objects that
        converted — fix the failed values and delete_property it.
        `type_key` is the owner, a type or a collection. Not
        atomic: an edit of the old property on another device
        during the move is not copied, so do it while nobody edits
        the type. A view or a filter saved in the UI that names the
        old property must be set again by the user. Returns
        {"propId", "xKey", "kind", "converted", "failed":
        [{"objectId", "value"}], "old": "removed" | "<xKey>_old"}.
        """
        if kind not in _KINDS or kind == "null":
            raise ValueError(f"kind must be one of {[k for k in _KINDS if k != 'null']}")
        tid = self._resolve_owner_or_raise(space, type_key)
        pid = self._resolve_prop_or_raise(space, tid, prop_key)
        old = next(p for p in self._fetch_props(space, tid) if p.get("id") == pid)
        if old.get("kind") == kind:
            raise ValueError(
                f'"{prop_key}" is already of kind {kind}; a slug moves with '
                'patch_property(…, set={"xFormat.type": <slug>})')
        r = self._move_kind(space, tid, old, kind, {"xFormat": xFormat} if xFormat else {})
        self._cat_invalidate(space)
        return r

    def _move_kind(self, space, tid, old, kind, draft):
        """The move of one property to another kind (any website,
        "Change a kind"): free the xKey, add the new property, copy
        the values converted, remove the old property when every
        value moved. `draft` may carry the new name, description and
        xFormat.
        """
        pid = old["id"]
        xFormat = draft.get("xFormat")
        xkey = old.get("xKey") or _slugify_xkey(old.get("name") or "")
        taken = {p.get("xKey") for p in self._fetch_props(space, tid)}
        temp, n = f"{xkey}_old", 1
        while temp in taken:
            n += 1
            temp = f"{xkey}_old{n}"
        path = self._props_path(space, tid)
        # 1. free the xKey  2. the new property, under a new id
        self._call("patch", f"{path}/{pid}", {"set": {"xKey": temp}})
        new = {"name": draft.get("name") or old.get("name") or xkey, "xKey": xkey,
               "kind": kind}
        if old.get("scope"):
            new["scope"] = old["scope"]
        desc = draft["description"] if "description" in draft else old.get("description")
        if desc:
            new["description"] = desc
        if xFormat:
            new["xFormat"] = dict(xFormat)
        new_pid = self._post_property(space, tid, new)["propId"]
        # 3. copy the values, object by object
        member = ("any.collections" if self._def_kind(space, tid) == "collection"
                  else "any.type")
        converted, failed, offset, page = 0, [], 0, 200
        while True:
            recs = self._call("post", f"/v1/spaces/{space}/objects/query",
                              {"filter": {member: tid}, "limit": page,
                               "offset": offset}).get("records", [])
            for r in recs:
                v = (r.get(tid) or {}).get(pid)
                if v is None:
                    continue
                nv = _convert_value(v, kind)
                if nv is _NO_VALUE:
                    failed.append({"objectId": r.get("id"), "value": v})
                    continue
                self._call("post", f"/v1/spaces/{space}/properties/{r['id']}/set/{tid}",
                           {"patch": {new_pid: nv}})
                converted += 1
            if len(recs) < page:
                break
            offset += page
        # 5. remove the old property — only when every value moved
        if not failed:
            self._call("delete", f"{path}/{pid}")
        self._props_cache.pop((space, tid), None)
        return {"propId": new_pid, "xKey": xkey, "kind": kind, "converted": converted,
                "failed": failed, "old": "removed" if not failed else temp}

    def _unchanged(self, space, did, row, body, props):
        """What a create_* call on an EXISTING definition left as it
        is, although the draft says otherwise → the extra result keys.
        A create never reshapes; patch_type / patch_collection do.
        """
        out = {}
        fields = [k for k in ("name", "description", "hidden", "layout", "meta")
                  if k in body and body[k] != row.get(k)
                  and not (body[k] in (None, "", False) and row.get(k) in (None, "", False))]
        if fields:
            out["unchangedFields"] = fields
        if not props:
            return out   # no drafts → nothing to compare, no read
        try:
            _, patches, moves = self._plan_props(space, did, row.get("xKey") or did, props)
        except ValueError:
            patches, moves = [], []
        by_id = {p.get("id"): p.get("xKey") for p in self._fetch_props(space, did)}
        keys = [x for x, _, _ in patches] + [by_id.get(pid) for pid, _, _ in moves]
        if keys:
            out["unchangedProps"] = keys
        return out

    _PATCH_KEYS = {"types": ("name", "description", "hidden", "icon", "layout", "meta",
                             "properties"),
                   "collections": ("name", "description", "hidden", "icon", "meta",
                                   "properties", "parent", "defaultType")}

    def _patch_def(self, space, route, did, owner_key, body):
        """The shared body of patch_type / patch_collection: the
        definition's own fields in one PATCH, then the property
        drafts. Everything is checked before the first write.
        """
        fn = "patch_type" if route == "types" else "patch_collection"
        body = dict(body or {})
        unknown = sorted(set(body) - set(self._PATCH_KEYS[route]))
        if unknown:
            raise ValueError(f"{fn}: unknown key(s) {unknown}; the body takes "
                             f"{list(self._PATCH_KEYS[route])}")
        props = body.pop("properties", None)
        row = self._catalog(space)["by_id"].get(did) or {}
        wire = {}
        for k in ("name", "description", "hidden", "meta"):
            if body.get(k) is not None:
                wire[k] = body[k]
        if "layout" in body:
            wire["layout"] = body["layout"]          # None clears it
        if "parent" in body:
            # None (or "") un-nests; a cycle / too deep a chain is the
            # server's 409 collection.cycle / 400 collection.depth_exceeded
            wire["parentId"] = (self._parent_id(space, body["parent"], did)
                                if body["parent"] else "")
        if "defaultType" in body:   # None / "" clears it
            wire["meta"] = {**(wire.get("meta") or {}),
                            "defaultType": (self._default_type_value(space, body["defaultType"])
                                            if body["defaultType"] else "")}
        if "icon" in body:
            what = "type" if route == "types" else "collection"
            if not self._is_user_def(row) or row.get("xKey") in self._catalog_handles():
                raise ValueError(
                    f'"{owner_key}" is a builtin or catalog {what} — its icon is the '
                    f"client's; only a user {what}'s icon can be set.")
            wire["iconCid"] = _format_type_icon(body["icon"], what)
        if not wire and not props:
            raise ValueError(f"{fn}: nothing to change — the body takes "
                             f"{list(self._PATCH_KEYS[route])}")
        missing, patches, moves = (self._plan_props(space, did, owner_key, props)
                                   if props else ([], [], []))
        if wire:
            self._call("patch", f"/v1/spaces/{space}/{route}/{did}", wire)
        for _, pid, sets in patches:
            self._call("patch", f"{self._props_path(space, did)}/{pid}", {"set": sets})
        added = self._add_missing_props(space, did, missing)
        changes = []
        if moves:
            have = {p.get("id"): p for p in self._fetch_props(space, did)}
            changes = [self._move_kind(space, did, have[pid], kind, draft)
                       for pid, kind, draft in moves]
        self._cat_invalidate(space)
        names = {"iconCid": "icon", "parentId": "parent"}
        out = {("typeId" if route == "types" else "collectionId"): did,
               "xKey": row.get("xKey") or did,
               "changed": [names.get(k, k) for k in wire],
               "addedProps": added, "patchedProps": [x for x, _, _ in patches],
               "kindChanges": changes}
        # a definition that is hidden and stays hidden is not the user's structure
        hidden = row.get("hidden") and wire.get("hidden", True)
        if self._is_space_id(space) and self._is_user_def(row):
            out = {"link": self._def_link(space, did), **out}
        return self._nudged(space, out, hidden=hidden)

    def _parent_id(self, space, parent, child_id=None):
        """The id of the collection a `parent` xKey names — never the
        collection itself.
        """
        pid = self._resolve_collection_or_raise(space, parent)
        if pid == child_id:
            raise ValueError(f'a collection cannot be its own parent ("{parent}")')
        return pid

    # --- nesting: what a change takes out of view ------------------------------
    def _parent_map(self, space):
        """{collection id: parent id} of the space's nested collections."""
        return {c["id"]: c["parentId"] for c in self._catalog(space)["crows"]
                if c.get("id") and c.get("parentId")}

    @staticmethod
    def _closure(direct, parents):
        """Direct memberships plus every ancestor — what `any.collections`
        holds (any docs/29-client-model.md).
        """
        out = []
        for d in direct:
            seen = 0
            while d and d not in out and seen < 32:
                out.append(d)
                d = parents.get(d)
                seen += 1
        return out

    def _nesting_impact(self, space, cid, parents_after, gone=None):
        """What the members of `cid` (its sub-collections' too) lose
        when the nesting becomes `parents_after` (`gone` = a deleted
        collection): {"left": {xKey: objects}, "hidden": {xKey:
        objects with values there}, "capped": bool}. One query, 1000
        members at most.
        """
        before = self._parent_map(space)
        rows = self._call("post", f"/v1/spaces/{space}/objects/query",
                          {"filter": {"any.collections": cid}, "limit": 1000}
                          ).get("records") or []
        cat = self._catalog(space)["by_id"]
        left, hidden, touched = {}, {}, 0
        for r in rows:
            anyg = r.get("any") if isinstance(r, dict) else None
            if not isinstance(anyg, dict):
                continue
            direct = anyg.get("directCollections")
            if not isinstance(direct, list):
                direct = anyg.get("collections") or []
            old = self._closure(direct, before)
            new = self._closure([d for d in direct if d != gone], parents_after)
            blind = False
            for lost in old:
                if lost in new and lost != gone:
                    continue
                key = (cat.get(lost) or {}).get("xKey") or lost
                left[key] = left.get(key, 0) + 1
                if isinstance(r.get(lost), dict) and r[lost]:
                    hidden[key] = hidden.get(key, 0) + 1
                    blind = True
            touched += blind
        capped = len(rows) >= 1000
        # `n` — the objects that lose sight of values; the number a
        # confirmed call must repeat. Past the cap nobody counted the rest:
        # the members read stand in
        return {"left": left, "hidden": hidden, "capped": capped,
                "n": len(rows) if capped else touched}

    @staticmethod
    def _impact_text(impact):
        def each(d):
            return ", ".join(f"{n} from {k}" for k, n in d.items())
        text = f"objects left collections: {each(impact['left'])}"
        if impact["hidden"]:
            text += ("; their values there are stored but no longer shown: "
                     + each(impact["hidden"]))
        if impact["capped"]:
            text += " (only the first 1000 members were counted: there are more)"
        return text + " (objects in the bin count too)"

    def _nesting_guard(self, space, fn, what, impact, confirm):
        """Refuse a nesting change that hides values unless confirmed;
        → the `warning` text for the result (None when nothing leaves).
        """
        if impact["hidden"] or impact["capped"]:
            # the value is the interlock, computed from the state NOW: True, a
            # guess, or the value of an earlier refusal after the state changed
            # is no yes to THIS impact. Every owner with its count, so the
            # same total over other owners fails; past the cap, the members read
            n = impact["n"]
            if impact["hidden"] and not impact["capped"]:
                n = ",".join(f"{k}:{c}" for k, c in sorted(impact["hidden"].items()))
            if not self._interlock((fn, what, n), confirm, n):
                raise ValueError(
                    f"{fn}: {what} would hide values — {self._impact_text(impact)}. "
                    "Nothing was changed. Tell the user exactly this first; after their "
                    f"yes call again with confirm={n!r} "
                    + ("(that number, not True)." if isinstance(n, int)
                       else "(exactly that text, not True)."))
        return self._impact_text(impact) if impact["left"] else None

    @staticmethod
    def _filled(group):
        """The property ids of a record group that hold a value."""
        if not isinstance(group, dict):
            return []
        return [k for k, v in group.items() if v not in (None, "", [], {})]

    def _prop_names(self, space, owner_id, prop_ids):
        names = {p.get("id"): p.get("name") or p.get("handle")
                 for p in self._type_props(space, owner_id)}
        return [names.get(i) or i for i in prop_ids]

    @staticmethod
    def _interlock(key, confirm, token):
        """True when `confirm` repeats the value the refusal named. The yes
        itself is the model's to wait for: a refusal's value does not survive
        to the user's next message, so the confirming run reads it again, and
        a rule against "refused and confirmed in one message" blocks every
        honest yes (measured: 0 of 3 on the un-nest scenario; ADR-039).
        """
        return not isinstance(confirm, bool) and confirm == token

    def _confirm_number(self, fn, what, n, confirm):
        """The interlock of a write that hides or loses filled values:
        refused until the call repeats the number it reported.
        """
        if n and not self._interlock((fn, what, n), confirm, n):
            raise ValueError(
                f"{fn}: {what}. Nothing was changed. Copy each filled value to a new "
                "home or name it in the plan, tell the user exactly this, and after "
                f"their yes call again with confirm={n} (that number, not True).")

    def _default_type_value(self, space, type_key):
        """`meta.defaultType` holds the type's xKey (any docs/29-client-model.md)."""
        tid = self._resolve_type_or_raise(space, type_key)
        row = self._catalog(space)["by_id"].get(tid) or {}
        return row.get("xKey") or tid

    @_public('mutator', label="Changing the type {type_key} in {space}")
    def patch_type(self, space, type_key, body):
        """Change an EXISTING type: its name, description, icon, layout and properties.

        The body of create_type, for a type that exists: {"name"?,
        "description"?, "hidden"?, "icon"?, "layout"?, "meta"?,
        "properties"?: [{"name", "xKey"?, "kind"?, "xFormat"?,
        "description"?}]}; only the keys you pass change. `type_key`
        is the xKey (or id); the xKey never changes, so writes and
        filters keep working. `description: ""` clears it; `layout:
        None` clears the layout; `icon` is {"glyph": "<Lucide
        name>"} (a builtin or catalog type refuses); `hidden: True`
        takes the type out of the picker, its objects stay.
        `properties` are matched by xKey: a missing one is ADDED, an
        existing one gets its changed name, description and slug
        (`xFormat.type`, within its kind), and one whose draft has
        ANOTHER KIND moves to that kind — a new property takes the
        xKey, every object's value is converted and copied, the old
        one is removed (change_property_kind; a value that does not
        convert is listed under `failed`, and the old property then
        stays as `<xKey>_old`, with the old value of EVERY object,
        also of the objects that converted). Nothing is ever removed: a property
        that the list leaves out stays (delete_property). Every key
        and draft is checked before the first write. Options of a
        choice: set_option. Returns {"typeId", "xKey", "changed":
        [keys], "addedProps": {xKey: id}, "patchedProps": [xKey],
        "kindChanges": [change_property_kind results],
        "contextPage"?}; read each
        `failed` list and tell the user what did not move.
        create_type is the other half: it makes a type or adds what
        is missing, and never reshapes.
        """
        tid = self._resolve_type_or_raise(space, type_key)
        return self._patch_def(space, "types", tid, type_key, body)

    @_public('mutator', label="Changing the collection {collection_key} in {space}")
    def patch_collection(self, space, collection_key, body, confirm=False):
        """Change an EXISTING collection: its name, description, meta and properties.

        The body of create_collection, for a collection that exists:
        {"name"?, "description"?, "hidden"?, "icon"?, "meta"?,
        "parent"?, "defaultType"?, "properties"?}; only the keys you
        pass change. `parent` (a collection xKey; None un-nests) —
        nesting hides values: moving or un-nesting a collection drops
        its members out of the old parent and stops showing that
        parent's values; do not use unless the user asks for a nested
        collection by that word. A move out of a parent that would
        hide values is REFUSED with the counts; list them to the user,
        and after their yes repeat the call with `confirm=<the value
        the refusal names>` (True is refused); the result then carries
        `warning`. A loop or too deep a chain errors
        (collection.cycle / collection.depth_exceeded).
        `defaultType` is a type xKey; None clears it.
        `icon` is
        {"glyph": "<Lucide name>"}, never an emoji. `collection_key` is the xKey
        (or id); the xKey never changes. `description: ""` clears
        it; `meta` is patched key by key; `hidden: True` takes it
        out of the tag pickers, the members stay filed. `properties`
        as in patch_type: missing ones are added, existing ones get
        their changed name, description and slug, another kind
        moves the property to that kind, nothing is removed. A
        built-in collection refuses (400 collection.registered).
        Returns {"collectionId", "xKey", "changed", "addedProps",
        "patchedProps", "kindChanges", "contextPage"?}.
        """
        cid = self._resolve_collection_or_raise(space, collection_key)
        warning = None
        if isinstance(body, dict) and "parent" in body:
            before = self._parent_map(space)
            new_pid = self._parent_id(space, body["parent"], cid) if body["parent"] else None
            if before.get(cid) and before.get(cid) != new_pid:
                after = {k: v for k, v in before.items() if k != cid}
                if new_pid:
                    after[cid] = new_pid
                warning = self._nesting_guard(
                    space, "patch_collection",
                    f'taking "{collection_key}" out of its parent',
                    self._nesting_impact(space, cid, after), confirm)
        out = self._patch_def(space, "collections", cid, collection_key, body)
        if warning:
            out["warning"] = warning
        return out

    @_public('mutator')
    def create_collection(self, space, body):
        """Create a collection — the DEFAULT home for a group of like things; rows stay `page`.

        "Track my X" = a collection "X" (plural, Title case, with a
        one-line description) carrying the shared fields as properties;
        reuse a fitting one first. Organize FLAT: a subset with fields
        of its own (enterprise clients), or a field two kinds of thing
        share, is its own small collection that an object is filed
        under IN ADDITION — an object can be in any number of them.
        `parent` (a collection xKey) nests instead — nesting hides
        values: moving or un-nesting a collection drops its members
        out of the old parent and stops showing that parent's values;
        do not use unless the user asks for a nested collection by
        that word.
        body: {"name", "xKey"?, "description"?, "hidden"?, "icon"?,
        "meta"?, "parent"?, "defaultType"?: <type xKey — the type
        create_object gives a row filed here when none is named>,
        "properties"?: [{"name", "xKey"?, "kind"?,
        "xFormat"?}]} (the property drafts of create_type). `icon` is
        optional: {"glyph": "<Lucide icon name>"}, a glyph and never
        an emoji, as for a type; on an existing collection it is set
        only when the collection has none. An empty collection is a
        plain tag; with properties it is a supertag: its members carry
        those columns under the collection's group (`{"reading_list":
        {"order": 1}}` in create_object / update_object) and lose them
        from view when unfiled (values stay). No layout, no body, no
        datasets — a collection has no behaviour; what an object IS is
        its type. Idempotent by xKey, and it never reshapes what
        exists (a differing draft is named in `unchangedFields` /
        `unchangedProps`; patch_collection applies it); the same handle rules as
        create_type (one namespace with types, builtins, the catalog's
        `wiki` / `contact` / …, record-root keys). Returns
        {"link", "collectionId", "xKey", "created", "addedProps",
        "contextPage"?} — `link` is the collection's own link, the
        one to use when a reply links it. File objects
        with `add_to_collection` / `{"collections": [...]}` on create;
        list members with `{"any.collections": "<xKey>"}`.
        """
        body = dict(body or {})
        props = body.pop("properties", None) or []
        parent = body.pop("parent", None)
        default_type = body.pop("defaultType", None)
        if default_type:
            body["meta"] = {**(body.get("meta") or {}),
                            "defaultType": self._default_type_value(space, default_type)}
        parent_id = self._parent_id(space, parent) if parent else None
        xkey = body.get("xKey") or self._def_slug(space, body.get("name") or "")
        if "iconCid" in body:
            raise ValueError('a collection takes "icon": ' + _TYPE_ICON_SHAPE
                             + ' — there is no "iconCid" key')
        icon = _format_type_icon(body["icon"], "collection") if body.get("icon") else None
        row = self._definition_guards(space, xkey, "collection")
        cid = row["id"] if row else None
        created = False
        if cid is not None and icon is not None and not row.get("iconCid"):
            # as create_type: an icon is healed onto a row that has
            # none; a row that has one keeps it (the user's pick wins)
            self._call("patch", f"/v1/spaces/{space}/collections/{cid}", {"iconCid": icon})
        if cid is None:
            req = {k: body[k] for k in ("name", "description", "hidden", "meta")
                   if k in body}
            req["xKey"] = xkey
            if icon is not None:
                req["iconCid"] = icon
            if parent_id:
                req["parentId"] = parent_id
            cid = self._call("post", f"/v1/spaces/{space}/collections", req)["collectionId"]
            created = True
            # the property route needs the owner's KIND before any
            # listing catches up: seed the catalog with what was minted
            cat = self._catalog(space)
            row = {"id": cid, "xKey": xkey, "name": body.get("name"),
                   "kind": "collection"}
            cat["by_id"][cid] = row
            cat["by_xkey"].setdefault(xkey, cid)
            cat["crows"].append(row)
        kept = {} if created else self._unchanged(space, cid, row, body, props)
        if not created and parent_id and (row.get("parentId") or None) != parent_id:
            kept["unchangedFields"] = [*kept.get("unchangedFields", []), "parent"]
        added = self._add_missing_props(space, cid, props)
        self._cat_invalidate(space)
        out = {"collectionId": cid, "xKey": xkey, "created": created,
               "addedProps": added, **kept}
        hidden = body.get("hidden") if created else row.get("hidden")
        if cid and self._is_space_id(space):
            out = {"link": f"any://o/{space}/{cid}", **out}
        self._wants_description(out, body, created, "collection")
        return self._nudged(space, out, changed=created or bool(added), hidden=hidden)

    def _row_root_keys(self, space):
        """The keys a record carries at its root beside the type groups:
        the SDK's stamped fields (`_ROW_ROOT_KEYS`) plus whatever the
        space's `any` catalog reports as scope "derived".
        """
        live = {p.get("id") for p in self._type_props(space, "any")
                if p.get("scope") == "derived" and p.get("id")}
        return _ROW_ROOT_KEYS | live

    def _ensure_collections_app(self, space):
        """A user type is invisible in the client until the space has
        the catalog's `collections` app (the types feature switch, a
        bare miniapp root — ADR-027 §5): set it up once per space per
        run when a listed type is minted. Idempotent on the server;
        best-effort here (a space that cannot install still holds the
        type).
        """
        if space in self._collections_ready:
            return
        try:
            if not any(b.get("id") == "system:collections/v1"
                       for b in self.list_bundles(space)):
                self._call("post", "/v1/catalog/collections/setup", {"spaceId": space})
        except AnyError:
            return
        self._collections_ready.add(space)

    def _list_dataset_defs(self, space, type_key):
        tid = self._resolve_type_or_raise(space, type_key)
        self._ds_invalidate(space, type_id=tid)   # a listing reads fresh
        return list(self._datasets_of(space, tid))

    @_public('getter')
    def list_datasets(self, space, type_or_object):
        """The record stores an object carries → [{key, fields, …}].

        `type_or_object` is a type xKey ("mailbox") or an object id — then
        its type is used. Each row: {key, displayName?, idRule, fields:
        [{key, kind}], searchScope?} — `key` is what query /
        upsert_record / delete_records take, `fields` the record keys
        (plain, never xKey-nested), `searchScope` where c.search finds
        them. Records are not objects: read them with
        `query(space, object_id, key, filter=…)`.
        """
        try:
            tid = self._resolve_type_or_raise(space, type_or_object)
        except (ValueError, AnyError):
            tid = self._owners_of_object(space, type_or_object).get("type")
            if not tid or not isinstance(tid, str):
                raise
        self._ds_invalidate(space, type_id=tid)
        out = []
        for d in self._datasets_of(space, tid):
            row = {"key": d.get("key"), "idRule": d.get("idRule"),
                   "fields": [{"key": f.get("key"), "kind": f.get("kind")}
                              for f in d.get("fields") or [] if isinstance(f, dict)]}
            if d.get("displayName"):
                row["displayName"] = d["displayName"]
            if d.get("module"):
                row["module"] = d["module"]
            if (d.get("search") or {}).get("scope"):
                row["searchScope"] = d["search"]["scope"]
            out.append(row)
        return out

    def create_dataset(self, space, type_key, draft):
        tid = self._resolve_type_or_raise(space, type_key)
        if "name" in (draft or {}):
            raise ValueError("create_dataset: \"name\" is not a dataset field — "
                             "the store is addressed by \"key\"")
        if (draft or {}).get("module") in ("editor", "chat"):
            # a module part: the module's canonical collection (`editor`
            # gives the type's objects the page body); `chat` is the
            # server's — the wire refuses it. `shared` is a records-only
            # flag: the wire 400s it on a module dataset
            if "shared" in draft:
                raise ValueError("create_dataset: a module dataset takes no "
                                 "\"shared\" — it is always the module's "
                                 "canonical collection; drop the field")
            canonical = "editor_blocks" if draft["module"] == "editor" else "chat_messages"
            for d in self._list_dataset_defs(space, type_key):
                if d.get("collection") == canonical:
                    return {"datasetDefId": d.get("id"), "collection": canonical,
                            "created": False}
            self._call("post", f"/v1/spaces/{space}/types/{tid}/parts",
                       {"key": draft.get("part") or "body", "datasets": [
                           {"module": draft["module"]}]})
            self._ds_invalidate(space, type_id=tid)
            d = next((d for d in self._datasets_of(space, tid)
                      if d.get("collection") == canonical), None) or {}
            return {"datasetDefId": d.get("id"), "collection": canonical,
                    "created": True}
        key = (draft or {}).get("key") or ""
        if not key:
            raise ValueError("create_dataset: the draft needs a \"key\" (the store key)")
        # ADR-019 §4: this run's queries guard the draft's dates
        self._dataset_time_keys.setdefault(key, set()).update(_datetime_keys(draft))
        for d in self._list_dataset_defs(space, type_key):
            if d.get("key") == key:
                out = {"datasetDefId": d.get("id"),
                       "collection": d.get("collection"), "created": False}
                want = (draft or {}).get("search") or {}
                have = d.get("search") or {}

                def _text_norm(v):
                    # search.text is string-or-array (SYN-179); the
                    # server stores single-element arrays as the bare
                    # string, so drift-compare normalized lists
                    return v if isinstance(v, list) else ([v] if v else [])

                set_ops, unset = {}, []
                for leaf in ("title", "text", "scope"):
                    w = want.get(leaf) or ""
                    h = have.get(leaf) or ""
                    same = (_text_norm(w) == _text_norm(h)
                            if leaf == "text" else w == h)
                    if not same:
                        if w:
                            set_ops[f"search.{leaf}"] = w
                        else:
                            unset.append(f"search.{leaf}")
                if set_ops or unset:
                    body = {}
                    if set_ops:
                        body["set"] = set_ops
                    if unset:
                        body["unset"] = unset
                    self._call(
                        "patch",
                        f"/v1/spaces/{space}/types/{tid}/datasets/{d.get('id')}",
                        body)
                    out["patched"] = sorted(list(set_ops) + unset)
                # fields the draft declares that the stored def lacks are
                # added (a field the code grew — agent_turns.context — would
                # otherwise never reach an existing space); never removed
                have_keys = {f.get("key") for f in d.get("fields") or []}
                added = []
                for f in ((draft or {}).get("fields") or []) if "fields" in d else []:
                    if f.get("key") and f["key"] not in have_keys and not f.get("stamp"):
                        # best-effort: the store stays usable without it —
                        # a refusal here must never fail the chat-log boot
                        try:
                            self._call("post", f"/v1/spaces/{space}/types/{tid}/datasets/"
                                       f"{d.get('id')}/fields", f)
                            added.append(f["key"])
                        except AnyError as e:
                            out.setdefault("fieldsFailed", []).append(f"{f['key']}: {e}")
                if added:
                    self._ds_invalidate(space, type_id=tid)
                    out["fieldsAdded"] = added
                return out
        # one part per store, the dataset inline under the same key
        self._call("post", f"/v1/spaces/{space}/types/{tid}/parts",
                   {"key": key, "datasets": [draft]})
        self._ds_invalidate(space, type_id=tid)
        d = next((d for d in self._datasets_of(space, tid) if d.get("key") == key),
                 None)
        if d is None:
            raise AnyError(500, "dataset.not_listed",
                           f"dataset {key!r} declared on {type_key} but not listed")
        return {"datasetDefId": d.get("id"), "collection": d.get("collection"),
                "created": True}

    def remove_dataset(self, space, type_key, dataset_def_id):
        tid = self._resolve_type_or_raise(space, type_key)
        r = self._call(
            "delete", f"/v1/spaces/{space}/types/{tid}/datasets/{dataset_def_id}")
        self._ds_invalidate(space, type_id=tid)
        return r

    def add_dataset_field(self, space, type_key, dataset_def_id, field):
        tid = self._resolve_type_or_raise(space, type_key)
        r = self._call(
            "post",
            f"/v1/spaces/{space}/types/{tid}/datasets/{dataset_def_id}/fields",
            field)
        return {"fieldDefId": r.get("fieldDefId")}

    def remove_dataset_field(self, space, type_key, dataset_def_id, field_def_id):
        tid = self._resolve_type_or_raise(space, type_key)
        return self._call(
            "delete",
            f"/v1/spaces/{space}/types/{tid}/datasets/{dataset_def_id}/fields/{field_def_id}")

    def patch_dataset_field(self, space, type_key, dataset_def_id, field_def_id,
                            set=None, unset=None):
        tid = self._resolve_type_or_raise(space, type_key)
        body = {}
        if set:
            body["set"] = dict(set)
        if unset:
            body["unset"] = list(unset)
        if not body:
            raise ValueError("patch_dataset_field needs `set` and/or `unset`")
        r = self._call(
            "patch",
            f"/v1/spaces/{space}/types/{tid}/datasets/{dataset_def_id}/fields/{field_def_id}",
            body)
        self._ds_invalidate(space, type_id=tid)
        return r

    def add_dataset_index(self, space, type_key, dataset_def_id, index):
        tid = self._resolve_type_or_raise(space, type_key)
        r = self._call(
            "post",
            f"/v1/spaces/{space}/types/{tid}/datasets/{dataset_def_id}/indexes", index)
        self._ds_invalidate(space, type_id=tid)
        return {"indexDefId": r.get("indexDefId")}

    def remove_dataset_index(self, space, type_key, dataset_def_id, index_def_id):
        tid = self._resolve_type_or_raise(space, type_key)
        r = self._call(
            "delete",
            f"/v1/spaces/{space}/types/{tid}/datasets/{dataset_def_id}/indexes/{index_def_id}")
        self._ds_invalidate(space, type_id=tid)
        return r

    # --- a shared dataset, read across its objects (parity §C10) --------------
    def _shared_collection(self, space, type_key, dataset):
        """The storage collection of a type's SHARED dataset, by store key."""
        tid = self._resolve_type_or_raise(space, type_key)
        rows = self._datasets_of(space, tid)
        for d in rows:
            if dataset in (d.get("key"), d.get("collection")) and d.get("collection"):
                if not d.get("shared"):
                    raise ValueError(
                        f'dataset "{dataset}" of type "{type_key}" is not shared: '
                        "its records are read one object at a time, with "
                        "query(space, object_id, dataset). A dataset is shared "
                        'only when its declaration says "shared": true.')
                return d["collection"]
        keys = sorted(d.get("key") for d in rows if d.get("key"))
        raise ValueError(f'type "{type_key}" declares no dataset "{dataset}" — '
                         f"its datasets: {keys or 'none'}")

    @_public('getter', label="Reading {dataset} records across {space}")
    def query_dataset(self, space, type_key, dataset, **opts):
        """The records of a SHARED dataset across every object of its type → records.

        One read where query() needs one call for each object.
        `type_key` is the type that declares the store, `dataset` the
        store key. `opts`: filter / sort / limit / offset /
        projection, with the dataset's plain field keys. Each record
        has `id` = "<objectId>/<recordId>" and `_objectId`. Records of
        different objects share no version order: sort on a declared
        field. Time fields are instants (see query). Only a dataset
        declared `shared` reads this way (list_datasets shows it);
        the read covers what this device has synced.
        """
        coll = self._shared_collection(space, type_key, dataset)
        _guard_filter(opts.get("filter"),
                      _STAMP_KEYS | self._dataset_time_keys.get(
                          self._collection_key(coll), set()))
        body = {"dataset": coll}
        body.update({k: v for k, v in opts.items() if v is not None})
        return self._call("post", f"/v1/spaces/{space}/datasets/query",
                          body).get("records", [])

    @_public('getter', label="Aggregating {dataset} records across {space}")
    def aggregate_dataset(self, space, type_key, dataset, pipeline):
        """A pipeline over a SHARED dataset across every object of its type → {"records": [...]}.

        The stages of aggregate(), with the dataset's plain field
        keys ("$start"); `_objectId` groups by object. Count the
        events of every calendar in one call: [{"$group": {"_id":
        "$_objectId", "n": {"$count": {}}}}]. Shared datasets only
        (see query_dataset).
        """
        coll = self._shared_collection(space, type_key, dataset)
        return self._call("post", f"/v1/spaces/{space}/datasets/aggregate",
                          {"dataset": coll, "pipeline": pipeline})

    @_public('mutator', label="Adding the property “{body.name}” to {type_key} in {space}")
    def add_property(self, space, type_key, body):
        """Add one property to a type or collection — a new value on things that have a home.

        Prefer it to a new collection or type when the things already
        live under an owner: `choice` for a closed set of labels,
        `relation` for things that are objects, a member for people;
        a short noun without the owner's name. Unknown keys error
        with the catalog. body: {"name", "xKey"?, "kind"?,
        "xFormat"?, "scope"?, "description"?, "meta"?}. kind ∈ string | number |
        boolean | array | object | datetime (default from the slug, else
        "string"). `xFormat` is the descriptor: {"type": <slug>, "options"?:
        {key: {name, color?}} (choice), "relation"?: {"targetTypes": [type
        xKeys], "filter"?: <query condition>} (relation), "config"?:
        {"multiple": true, …}}. Slugs: `text` `longtext` `markdown` `url`
        `email` `phone` (string), `choice` (array of option keys — one unless
        config.multiple), `relation` (array of any:// links — one unless
        config.multiple), `member` (a MEMBER of this space — write a member's
        name or `list_members` uri; a person who is not a member is a
        relation to their page, or text), `date` `datetime` (datetime, written as instant(…)),
        `number` `currency` `percent` `rating` `duration` (number), `checkbox`
        (boolean), `period` `money` `geo` (object). `meta` takes only `index` (a
        search scope, or "none"). `scope` ∈ synced (default) | account | local —
        pinned like kind. The property is appended to the owner's display order
        (xFormat.pos). `type_key` names a type OR a collection (a column on a
        supertag). Returns {"propId", "xKey", "contextPage"?}. When a property the user removed
        in the app (archived) still holds the xKey of the name, the new one
        takes `<xKey>_2` — use the returned xKey; an explicit `xKey` an
        archived property holds is refused.
        """
        tid = self._resolve_owner_or_raise(space, type_key)
        body = dict(body or {})
        self._props_cache.pop((space, tid), None)
        held = {p.get("xKey") for p in self._archived_props(space, tid)}
        if body.get("xKey"):
            if body["xKey"] in held:
                raise ValueError(
                    f'xKey "{body["xKey"]}" is held by a property the user '
                    "removed in the app (archived). Pass another xKey, or omit it "
                    "and the name gives a free one; restore_property brings the "
                    "old one back, on the user's ask.")
        else:
            stem = _slugify_xkey(body.get("name") or "")
            taken = held | {p.get("xKey") for p in self._type_props(space, tid)}
            xkey, n = stem, 1
            while stem in held and xkey in taken:   # any-ui's uniquifier
                n += 1
                xkey = f"{stem}_{n}"
            body["xKey"] = xkey
        res = self._post_property(space, tid, body)
        if not isinstance(res, dict):
            return res
        return self._nudged(space, {**res, "xKey": body["xKey"]}, owner=tid)

    def _post_property(self, space, type_id, body):
        body = dict(body or {})
        body.setdefault("xKey", _slugify_xkey(body.get("name") or ""))
        if "format" in body or "xKind" in body:
            raise ValueError(
                'a property carries "xFormat" ({"type": <slug>, …}) — '
                'there is no "format" or "xKind"')
        fmt = body.get("xFormat")
        if fmt is not None and not isinstance(fmt, dict):
            raise ValueError("xFormat must be an object")
        fmt = dict(fmt or {})
        slug = fmt.get("type")
        if slug is not None and slug not in _KIND_OF_SLUG and slug not in _TEXT_SLUGS:
            raise ValueError(
                f"unknown xFormat.type {slug!r} — the valid slugs: "
                f"{', '.join([*_TEXT_SLUGS, *_KIND_OF_SLUG])}. A pick-list is "
                '"choice": {"type": "choice", "options": ["To do", "Done"]}; a person '
                'is "member" (a member of this space) or "relation" (a page)')
        if body.get("kind") is None:
            body["kind"] = _KIND_OF_SLUG.get(slug, "string")
        if body["kind"] not in _KINDS:
            raise ValueError(
                f'kind must be one of {list(_KINDS)}, got {body["kind"]!r} — '
                'dates/relations/choices are descriptor SLUGS '
                '({"xFormat": {"type": …}})')
        opts = fmt.get("options")
        if isinstance(opts, list):   # names only: keys slug from them
            opts = {_slugify_xkey(str(n)): n for n in opts}
        if isinstance(opts, dict):
            fmt["options"] = {}
            last = ""
            for k, o in opts.items():
                o = dict(o or {}) if isinstance(o, dict) else {"name": o}
                o.setdefault("name", k)
                o.setdefault("color", _pick_color(k))
                last = o.setdefault("pos", _lexid_after(last))
                fmt["options"][k] = o
        rel = fmt.get("relation")
        if isinstance(rel, dict) and isinstance(rel.get("filter"), dict):
            fmt["relation"] = {**rel, "filter": json.dumps(rel["filter"])}
        if "pos" not in fmt:   # appended to the type's display order
            last = max([_xformat(p).get("pos") or ""
                        for p in (*self._type_props(space, type_id),
                                  *self._archived_props(space, type_id))] or [""])
            fmt["pos"] = _lexid_after(last)
        body["xFormat"] = fmt
        meta = body.get("meta")
        if meta is not None:
            extra = set(meta) - {"index"}
            if extra:
                raise ValueError(
                    f"meta takes only \"index\" (a search scope or \"none\"); "
                    f"{sorted(extra)} belong under xFormat")
            body["meta"] = {k: str(v) for k, v in meta.items()}
        res = self._call("post", self._props_path(space, type_id), body)
        self._cat_invalidate(space)   # new prop -> refresh the propId map
        return res

    # --- ADR-022 §4: definition surface ---------------------------------------
    def _resolve_prop_or_raise(self, space, tid, prop_key):
        pid = self._resolve_prop_seg(space, tid, prop_key)
        if not pid:
            raise ValueError(
                f'unknown property "{prop_key}" — properties: '
                f"{self._prop_handles(space, tid)}")
        return pid

    @_public('mutator')
    def patch_property(self, space, type_key, prop_key, set=None, unset=None):
        """Patch a property definition: `set` {path: leaf} / `unset` [path].

        Mutable paths: name, description, xKey, meta.index (a search scope or
        "none"), and every leaf under xFormat — xFormat.type (the slug moves
        within the pinned kind), xFormat.pos / .icon,
        xFormat.options.<key>.{name,color, pos}, xFormat.relation.targetTypes (a
        list) / .filter (a query condition: a dict or its JSON text),
        xFormat.config.<k>. kind / scope / items
        / properties are pinned — refused here (define a new property instead).
        A `set` must hit a LEAF (never an object — containers are unset-only);
        `unset` may name a container (unsetting `xFormat.options.<key>` deletes
        the option). `type_key` is the owner — a type or a collection. Returns
        {}.
        """
        tid = self._resolve_owner_or_raise(space, type_key)
        pid = self._resolve_prop_or_raise(space, tid, prop_key)
        body = {}
        for path in list((set or {}).keys()) + list(unset or []):
            if path in _PINNED_PATHS or path.split(".")[0] in ("id", "key"):
                raise ValueError(
                    f'"{path}" is pinned at first write (400 '
                    "property.immutable) — kind/scope never change; add "
                    "a new property instead")
        if set:
            # the relation's filter is ONE leaf: a JSON text; a dict is taken as that
            set = {k: (json.dumps(v) if isinstance(v, dict) and k.endswith("relation.filter")
                       else v) for k, v in set.items()}
            for k, v in set.items():
                if isinstance(v, dict):
                    raise ValueError(
                        f'"{k}": a set targets a leaf — containers are '
                        "unset-only; set each leaf under it "
                        "(xFormat.options.<key>.name, xFormat.config.<k>); only "
                        "xFormat.relation.filter takes a whole condition")
            body["set"] = {k: (v if k.startswith("xFormat.") else str(v))
                           for k, v in set.items()}
        if unset:
            body["unset"] = list(unset)
        if not body:
            raise ValueError("patch_property: nothing to set or unset")
        self._call("patch", f"{self._props_path(space, tid)}/{pid}", body)
        self._props_cache.pop((space, tid), None)
        return {}

    @_public('mutator')
    def set_option(self, space, type_key, prop_key, option, name=None,
                   color=None, pos=None):
        """Create or update one option of a choice property.

        `option` is an existing key or name (matched like writes do), or a NEW
        name — then the key is minted (slug, uniquified) with `color` (one of
        grey yellow orange red pink purple blue ice teal green; default picked)
        and appended `pos`. Rename with `name=`, recolor with `color=`. Colors
        need not be unique across options. Returns {"key", "name", "color",
        "created"}.
        """
        tid = self._resolve_owner_or_raise(space, type_key)
        pid = self._resolve_prop_or_raise(space, tid, prop_key)
        pdef = self._prop_def(space, tid, pid) or {}
        if _slug(pdef) != "choice":
            raise ValueError(
                f'"{pdef.get("handle")}" is not a choice (options live on '
                "the choice slug only)")
        ctx = self._write_ctx(True)
        key = self._option_key(space, tid, pdef, option, ctx)
        created = bool(ctx["createdOptions"])
        cur = dict(_options_of(pdef).get(key) or
                   ctx["option_patches"].get((tid, pid), {}).get(key) or {})
        sets = {}
        if created:
            sets.update({f"xFormat.options.{key}.{leaf}": cur[leaf]
                         for leaf in ("name", "color", "pos")})
        if name is not None:
            sets[f"xFormat.options.{key}.name"] = name
        if color is not None:
            if color not in _OPTION_COLORS:
                raise ValueError(f"color must be one of {list(_OPTION_COLORS)}")
            sets[f"xFormat.options.{key}.color"] = color
        if pos is not None:
            sets[f"xFormat.options.{key}.pos"] = pos
        if sets:
            self._call("patch", f"{self._props_path(space, tid)}/{pid}",
                       {"set": sets})
            self._props_cache.pop((space, tid), None)
        return {"key": key, "name": name or cur.get("name") or key,
                "color": color or cur.get("color"), "created": created}

    @_public('mutator')
    def remove_option(self, space, type_key, prop_key, option):
        """Delete an option of a choice property (by key or name) → {key}.

        Values still holding the key stay as dangling keys — by design; rewrite
        them first if that matters. Returns {"key"}.
        """
        tid = self._resolve_owner_or_raise(space, type_key)
        pid = self._resolve_prop_or_raise(space, tid, prop_key)
        pdef = self._prop_def(space, tid, pid) or {}
        ctx = self._write_ctx(False)
        key = self._option_key(space, tid, pdef, option, ctx)
        self._call("patch", f"{self._props_path(space, tid)}/{pid}",
                   {"unset": [f"xFormat.options.{key}"]})
        self._props_cache.pop((space, tid), None)
        return {"key": key}

    @_public('mutator')
    def reorder_property(self, space, type_key, prop_key, after=None):
        """Move a property in the owner's display order → {order}.

        After the property `after` (a handle), or first when `after=""`; `None`
        = last. Re-expresses xFormat.pos for the whole type (sequential writes —
        the server serializes schema edits). Returns {"order": [handles]}.
        """
        tid = self._resolve_owner_or_raise(space, type_key)
        pid = self._resolve_prop_or_raise(space, tid, prop_key)
        rows = sorted(self._type_props(space, tid), key=_prop_sort_key)
        target = next(p for p in rows if p["id"] == pid)
        rest = [p for p in rows if p["id"] != pid]
        if after is None:
            rest.append(target)
        elif after == "":
            rest.insert(0, target)
        else:
            aid = self._resolve_prop_or_raise(space, tid, after)
            idx = next(i for i, p in enumerate(rest) if p["id"] == aid)
            rest.insert(idx + 1, target)
        pos = ""
        for p in rest:
            pos = _lexid_after(pos)
            if _xformat(p).get("pos") != pos:
                self._call("patch", f"{self._props_path(space, tid)}/{p['id']}",
                           {"set": {"xFormat.pos": pos}})
        self._props_cache.pop((space, tid), None)
        return {"order": [p["handle"] for p in rest]}

    @_public('mutator', label="Restoring the property {prop_key} of {type_key} in {space}")
    def restore_property(self, space, type_key, prop_key):
        """Bring back a property the user removed in the app (archived).

        The definition returns with its id, its values and its place in the
        order — what Undo in the app does. `prop_key` is the xKey, the name or
        the id (`list_properties(…, archived=True)` shows the archived ones).
        Only on the user's ask: they removed it. There is no opposite verb —
        removal is `delete_property`. `type_key` is the owner — a type or a
        collection. Returns {"propId", "xKey"}.
        """
        tid = self._resolve_owner_or_raise(space, type_key)
        self._props_cache.pop((space, tid), None)
        p = self._find_archived(space, tid, prop_key)
        if p is None:
            if any(prop_key in (q.get("id"), q.get("handle"), q.get("name"), q.get("xKey"))
                   for q in self._type_props(space, tid)):
                raise ValueError(f'property "{prop_key}" is not archived — it is active')
            names = ", ".join(f'"{q.get("xKey") or q.get("name") or q.get("id")}"'
                              for q in self._archived_props(space, tid))
            raise ValueError(f'no archived property "{prop_key}" — archived: '
                             f"{names or 'none'}")
        self._call("patch", f"{self._props_path(space, tid)}/{p['id']}",
                   {"unset": ["xFormat.anyui.archived"]})
        self._props_cache.pop((space, tid), None)
        return {"propId": p["id"], "xKey": p.get("xKey")}

    @_public('mutator')
    def delete_property(self, space, type_key, prop_key, confirm=False):
        """Remove a property — PERMANENT; confirm with the user first.

        THE way to remove a property. A CRDT tombstone: the id never comes
        back, stored values stay as orphans and nothing undoes it — so name the
        property and what is lost, and get the user's yes, before every call.
        Reaches a property the user removed in the app (archived) too, by its
        xKey, name or id (`list_properties(…, archived=True)`). `type_key` is
        the owner — a type or a collection. One query counts the objects that
        hold a value there: when any does, the call is REFUSED with the count
        until it is repeated with `confirm=<that number>` (True is refused).
        The `<xKey>_old` leftover of change_property_kind counts only the
        objects with no value under the new property: once every value has
        moved it deletes at once. Returns {"contextPage"?, "orphanedValues"?}.
        """
        tid = self._resolve_owner_or_raise(space, type_key)
        self._props_cache.pop((space, tid), None)
        gone = self._find_archived(space, tid, prop_key)
        pid = gone["id"] if gone else self._resolve_prop_or_raise(space, tid, prop_key)
        # one query: the objects that hold a value there lose sight of it for good
        rows = self._call("post", f"/v1/spaces/{space}/objects/query",
                          {"filter": {f"{tid}.{pid}": {"$exists": True}}, "limit": 1000}
                          ).get("records") or []
        # the `<xKey>_old` leftover of change_property_kind: a value whose
        # object holds one under the new property too has moved, it is not lost
        key = next((q.get("xKey") or "" for q in self._fetch_props(space, tid)
                    if q.get("id") == pid), "")
        twin = key.endswith("_old") and next(
            (q.get("id") for q in self._fetch_props(space, tid)
             if q.get("xKey") == key[:-4]), None)
        n = len([r for r in rows if isinstance(r, dict)
                 and pid in self._filled(r.get(tid))
                 and not (twin and twin in self._filled(r.get(tid)))])
        self._confirm_number(
            "delete_property", f'{n}{"+" if len(rows) >= 1000 else ""} object(s) hold a '
            f'value in "{prop_key}"; deleting the property orphans those values for good',
            n, confirm)
        self._call("delete", f"{self._props_path(space, tid)}/{pid}")
        self._props_cache.pop((space, tid), None)
        out = {"orphanedValues": n} if n else {}
        return self._nudged(space, out, owner=tid)

    # --- deleting a definition (ADR-029 §4) -------------------------------------
    @_public('mutator', label="Deleting the type {type_key} in {space}")
    def delete_type(self, space, type_key, confirm=False):
        """PERMANENTLY delete a user type — confirm with the user first.

        Deletes the DEFINITION only, never its objects: each keeps the dead type
        (its id in `any.type`, its values under that id) and its body takes no
        more writes. So first give the objects another type (set_type) or trash
        them, unless the user wants them left as they are. No undo. Built-in
        and catalog types refuse. One query (up to 1000 objects of the type)
        counts those that hold filled values under it: when any does, the call
        is REFUSED with the property names until it is repeated with
        `confirm=<the number the refusal names>` (True is refused). Returns
        {"contextPage"?, "hiddenOn"?}.
        """
        tid = self._resolve_type_or_raise(space, type_key)
        hidden = (self._catalog(space)["by_id"].get(tid) or {}).get("hidden")
        rows = self._call("post", f"/v1/spaces/{space}/objects/query",
                          {"filter": {"any.type": tid}, "limit": 1000}).get("records") or []
        held = [r for r in rows if isinstance(r, dict) and self._filled(r.get(tid))]
        n = len(rows) if len(rows) >= 1000 else len(held)
        props = sorted({i for r in held for i in self._filled(r.get(tid))})
        self._confirm_number(
            "delete_type", f'{len(held)}{"+" if len(rows) >= 1000 else ""} of {len(rows)} '
            f'object(s) of "{type_key}" hold filled values under it that would be shown '
            f"nowhere: {', '.join(map(str, self._prop_names(space, tid, props)))}",
            n, confirm)
        self._call("delete", f"/v1/spaces/{space}/types/{tid}")
        self._cat_invalidate(space)
        out = {"hiddenOn": len(held)} if held else {}
        return self._nudged(space, out, hidden=hidden)

    @_public('mutator', label="Deleting the collection {collection_key} in {space}")
    def delete_collection(self, space, collection_key, confirm=False):
        """PERMANENTLY delete a user collection — confirm with the user first.

        Deletes the DEFINITION only: its members stay, each still filed under
        the dead id with the values it held there (out of view; unfile one with
        remove_from_collection by that id). No undo. Built-in and catalog
        collections refuse. One query (up to 1000 members) counts
        what goes out of view first: the values its members hold
        under it, and — nested, or with sub-collections — the parents
        they held through it. When values would be hidden the call is
        REFUSED with the counts; list them to the user, and after
        their yes repeat it with `confirm=<the value the refusal
        names>` (True is refused). An empty collection, or one whose
        members hold no values there, deletes at once. Returns
        {"contextPage"?, "warning"?}.
        """
        cid = self._resolve_collection_or_raise(space, collection_key)
        hidden = (self._catalog(space)["by_id"].get(cid) or {}).get("hidden")
        before = self._parent_map(space)
        after = {k: v for k, v in before.items() if k != cid and v != cid}
        warning = self._nesting_guard(
            space, "delete_collection", f'deleting "{collection_key}"',
            self._nesting_impact(space, cid, after, gone=cid), confirm)
        self._call("delete", f"/v1/spaces/{space}/collections/{cid}")
        self._cat_invalidate(space)
        out = {"warning": warning} if warning else {}
        return self._nudged(space, out, hidden=hidden)

    # --- membership: the one type, the collections (ADR-029 §4) ---------------
    @_public('mutator', label="Changing the type of {object} to {type_key} in {space}")
    def set_type(self, space, object_id, type_key, confirm=False):
        """Change what an object IS: replace its one type.

        Values under the old type stay stored as orphans (and show again if the
        type comes back); the new type's body / fields apply from now on. There
        is no "unset" — every object has a type ("page" for a plain document).
        Returns {}. One read of the object first: when it holds filled values
        under its OLD type, they would go out of view — the call is REFUSED
        naming those properties; copy each to a new home (or name it in the
        plan), and after the user's yes repeat it with `confirm=<the number
        the refusal names>` (True is refused). The result then carries
        `hidden`: [property names].
        """
        tid = self._resolve_type_or_raise(space, type_key)
        rec = self.get_object(space, object_id, normalize=False) or {}
        old = (rec.get("any") or {}).get("type")
        lost = self._filled(rec.get(old)) if old and old != tid else []
        names = self._prop_names(space, old, lost) if lost else []
        self._confirm_number(
            "set_type", f'this object holds {len(lost)} filled value(s) under its '
            f'type "{self._dexify(space, old)}" that would stay stored but be shown '
            f"nowhere: {', '.join(map(str, names))}", len(lost), confirm)
        self._call("post",
                   f"/v1/spaces/{space}/properties/{object_id}/type/{tid}")
        self._ds_invalidate(space, object_id=object_id)
        return {"hidden": names} if names else {}

    @_public('mutator', label="Adding {object} to {collection_key} in {space}")
    def add_to_collection(self, space, object_id, collection_key):
        """File an object under a collection (a tag); idempotent.

        (a tag; a supertag's columns become writable on it). Idempotent; the
        type is untouched. Unknown collection errors with the list; a TYPE
        handle here is refused (that is `set_type`). Returns {}.
        """
        cid = self._resolve_collection_or_raise(space, collection_key)
        self._call("post",
                   f"/v1/spaces/{space}/properties/{object_id}/collections/{cid}")
        self._ds_invalidate(space, object_id=object_id)
        return {}

    @_public('mutator')
    def remove_from_collection(self, space, object_id, collection_key, keep_parent=True,
                               confirm=False):
        """Unfile an object from a collection; idempotent, values stay stored.

        Idempotent; the values it held under that collection stay stored (back
        in view if refiled); the type is untouched. `"wiki"` takes a page out of
        the page tree. Returns {}. From a NESTED collection: an object that is
        in the parent only through this child would leave the parent too and
        lose sight of its values there — so it is filed directly under the
        nearest parent first, and the result says so: {"keptIn": [parent
        xKey]}. `keep_parent=False` takes it out of the parents as well:
        when it holds filled values under them the call is REFUSED naming
        them, until repeated with `confirm=<the value the refusal names>`. An
        object that is in the collection only through a sub-collection is NOT
        removed: {"removed": False, "heldThrough": [sub-collection xKeys]} —
        unfile it from those.
        """
        cid = self._resolve_collection_or_raise(space, collection_key)
        kept = []
        parents = self._parent_map(space)
        if parents.get(cid) or cid in parents.values():
            rec = self.get_object(space, object_id, normalize=False) or {}
            anyg = rec.get("any") or {}
            direct = anyg.get("directCollections")
            if not isinstance(direct, list):
                direct = anyg.get("collections") or []
            cat = self._catalog(space)["by_id"]

            def xkey(i):
                return (cat.get(i) or {}).get("xKey") or i
            if cid not in direct:
                # a member only through a sub-collection: unfiling here does nothing
                via = [d for d in direct if cid in self._closure([d], parents)]
                if via:
                    return {"removed": False, "heldThrough": [xkey(d) for d in via]}
            elif keep_parent and parents.get(cid):
                pid = parents[cid]
                if pid not in self._closure([d for d in direct if d != cid], parents):
                    self._call("post", f"/v1/spaces/{space}/properties/{object_id}"
                                       f"/collections/{pid}")
                    kept = [xkey(pid)]
            elif parents.get(cid):
                # out of the parents too: the values under each owner it leaves
                after = self._closure([d for d in direct if d != cid], parents)
                lost = {xkey(o): len(self._filled(rec.get(o)))
                        for o in self._closure([cid], parents)
                        if o != cid and o not in after and self._filled(rec.get(o))}
                token = ",".join(f"{k}:{c}" for k, c in sorted(lost.items()))
                if lost and not self._interlock(
                        ("remove_from_collection", object_id, cid, token), confirm, token):
                    raise ValueError(
                        f'remove_from_collection: with keep_parent=False the object leaves '
                        f'"{xkey(cid)}" and its parents, and its filled values there are '
                        f"stored but no longer shown ({token}). Nothing was changed. Tell "
                        "the user exactly this first; after their yes call again with "
                        f'confirm="{token}" — or leave keep_parent at True.')
        self._call("delete",
                   f"/v1/spaces/{space}/properties/{object_id}/collections/{cid}")
        self._ds_invalidate(space, object_id=object_id)
        return {"keptIn": kept} if kept else {}

    @_public('mutator', label="Moving {object} to the bin in {space}")
    def trash(self, space, object_id):
        """Move an object to the bin — reversible with restore(); prefer it to deleting.

        (file it under the built-in `bin` collection): it leaves every ordinary
        listing — `{"any. collections": {"$nin": ["bin"]}}` — and keeps
        everything else; the server stamps `bin.movedAt` / `movedBy`. Reversible
        (`restore`); prefer it over `delete_object`, which is permanent. Returns
        {}.
        """
        return self.add_to_collection(space, object_id, _BIN)

    @_public('mutator', label="Restoring {object} in {space}")
    def restore(self, space, object_id):
        """Bring an object back from the bin, as it was. Returns {}."""
        return self.remove_from_collection(space, object_id, _BIN)

    # --- the Main Context page (ADR-039) ---------------------------------------
    def _context_page_id(self, space, fresh=False):
        """The Main Context page id of a space, or None — one registry
        read, cached per run (a miss too: `ensure_space_context` sets
        it). Any other error (409 bundle.not_ready, 403, …) raises and
        caches nothing.
        """
        if fresh or space not in self._context_pages:
            try:
                row = self.get_bundle(space, _CONTEXT_BUNDLE)
                self._context_pages[space] = row.get("rootId") or None
            except AnyError as e:
                if e.status != 404:
                    raise
                self._context_pages[space] = None
        return self._context_pages[space]

    def _is_repo_space(self, space):
        """An overlay space (the agent / connectors repo): programs and
        skills live there, never a user's structure.
        """
        if self._repo_spaces is None:
            try:
                aliases = effect("runtime.get", {"key": "overlays.aliases"})["value"] or {}  # noqa: F821
            except Exception:  # noqa: BLE001 - a run without overlays
                aliases = {}
            self._repo_spaces = {v for v in aliases.values() if isinstance(v, str)}
        return space in self._repo_spaces and space != self._bao_space

    def _nudged(self, space, out, changed=True, hidden=False, owner=None):
        """A structural mutator's result plus `contextPage` — the
        code-level nudge to keep an existing Main Context page current.
        Left out for a space without the page, a call that changed
        nothing, a hidden definition, bao's own stores and the overlay
        spaces. One cached read; a failed lookup never fails the mutator.
        """
        if not changed or hidden or self._quiet_defs or self._is_repo_space(space):
            return out
        if out.get("xKey") in _BAO_OWN_DEFS:
            return out
        try:
            if owner is not None:
                row = self._catalog(space)["by_id"].get(owner) or {}
                if row.get("hidden") or row.get("xKey") in _BAO_OWN_DEFS:
                    return out
            oid = self._context_page_id(space)
        except (AnyError, LookupError, TypeError, ValueError):
            return out   # the write is done: the nudge is best-effort
        if oid:   # no page: nothing to keep current
            out["contextPage"] = {"objectId": oid, "hint": (
                _CONTEXT_HINT_DEF if owner is None else _CONTEXT_HINT_PROP)}
        return out

    def _def_link(self, space, def_id):
        """A definition is an object: its link is what a reply links."""
        return f"any://o/{space}/{def_id}"

    def _linked_rows(self, space, rows):
        if not self._is_space_id(space):
            return rows
        return [{"link": self._def_link(space, r["id"]), **r}
                if isinstance(r, dict) and self._is_user_def(r) else r for r in rows]

    def _wants_description(self, out, body, created, what):
        """A new listed definition without a description: one reminder key."""
        if created and not body.get("hidden") and not self._quiet_defs \
                and out.get("xKey") not in _BAO_OWN_DEFS \
                and not (body.get("description") or "").strip():
            out["descriptionMissing"] = (
                f'give it a one-line description: c.patch_{what}(space, '
                f'"{out.get("xKey")}", {{"description": "<what belongs here>"}})')
        return out

    def _structure(self, space, registry, counts=True, props=True):
        """The live structure an organizer cares about: listed user
        types and collections, with member counts (binned objects and
        templates left out) when `counts`. `registry` = the space's
        bundle rows: a definition that is the root of an installed
        catalog bundle belongs to that app. Two listings (the cached
        catalog) and at most one aggregate.
        """
        cat = self._catalog(space)
        apps = {}   # definition id -> usecase id, installed apps only
        if registry:
            roots = {b.get("id"): b.get("rootId") for b in registry if isinstance(b, dict)}
            try:
                for u in self._catalog_usecases():
                    for b in u.get("bundles") or []:
                        for bid in self._bundle_ids(b):
                            if roots.get(bid):
                                apps.setdefault(roots[bid], u.get("id") or True)
            except AnyError:
                pass

        def visible(row):
            return (self._is_user_def(row) and not row.get("hidden")
                    and row.get("xKey") not in _BAO_OWN_DEFS)

        trows = [t for t in cat["rows"] if visible(t)]
        crows = [c for c in cat["crows"] if visible(c)]
        tally = None
        if counts and len(trows) + len(crows) <= _NO_COUNT_ABOVE:
            tally = {"types": {}, "collections": {}}
            try:
                r = self._call("post", f"/v1/spaces/{space}/objects/aggregate", {"pipeline": [
                    {"$match": {"any.collections": {"$nin": [_BIN, "template"]}}},
                    {"$facet": {
                        "types": [{"$group": {"_id": "$any.type", "n": {"$sum": 1}}}],
                        "collections": [{"$unwind": "$any.collections"},
                                        {"$group": {"_id": "$any.collections",
                                                    "n": {"$sum": 1}}}]}}]})
                facets = ((r.get("records") or [{}])[0]) if isinstance(r, dict) else {}
                for side in tally:
                    for g in facets.get(side) or []:
                        gid = g.get("id", g.get("_id")) if isinstance(g, dict) else None
                        if isinstance(gid, str):   # the wire names the group key `id`
                            tally[side][gid] = g.get("n") or 0
            except AnyError:
                tally = None   # the listing still stands, counts read None

        def count(side, row):
            return None if tally is None else tally[side].get(row["id"], 0)

        def link(row):
            return ({"link": self._def_link(space, row["id"])}
                    if self._is_space_id(space) else {})

        def names(i, row):
            # one cached property read per collection, the first few only
            if not props or i >= _STRUCTURE_PROPS_FOR:
                return {}
            try:
                got = [p.get("name") or p.get("handle") for p in
                       sorted(self._type_props(space, row["id"]), key=_prop_sort_key)]
            except AnyError:
                return {}
            got = [n for n in got if n][:_STRUCTURE_PROPS_MAX]
            return {"props": got} if got else {}

        keys = {c.get("id"): c.get("xKey") or c.get("id") for c in cat["crows"]}
        types = [{"key": t.get("xKey") or t["id"], "name": t.get("name") or "",
                  "count": count("types", t), **link(t),
                  **({"app": apps[t["id"]]} if t["id"] in apps else {})}
                 for t in trows]
        colls = [{"key": c.get("xKey") or c["id"], "name": c.get("name") or "",
                  "parent": keys.get(c["parentId"], c["parentId"]) if c.get("parentId") else None,
                  "count": count("collections", c),
                  "description": c.get("description") or "",
                  "app": apps.get(c["id"], False), **link(c), **names(i, c)}
                 for i, c in enumerate(crows)]
        return {"types": types, "collections": colls}

    @_public('getter', label="Reading the Main Context of {space}")
    def get_space_context(self, space, counts=True, props=True):
        """What a space is for and how it is organized: its Main Context page + live structure.

        Read-only: it never creates the page. → {"objectId": <page id>|None, "markdown":
        <the page body, "" when there is none>, "structure": {"types":
        [{"key", "name", "count", "link", "app"?}], "collections":
        [{"key", "name", "parent": <xKey>|None, "count", "description",
        "app": <app id>|False, "link", "props"?: [names]}]},
        "pageUnavailable"?: <error code>, "doubledHeadings"?: <what to
        do>}. `link` is the definition's
        own link — what a reply links; `props` = the first 6 property
        names of the first 12 collections (`props=False` skips those
        reads).
        `structure` is live and wins over the page: the user's listed
        types and collections (xKey as `key`) with their member counts
        (binned objects and templates left out; a nested collection's
        members count for its ancestors too). `counts=False` skips the
        count read — every `count` is then None, as it is in a space
        with more than 200 definitions or when the read failed. Hidden
        and built-in definitions (page, dataview, miniapp, bin,
        template) and bao's own stores are left out; `app` names the
        installed catalog app a definition belongs to. `pageUnavailable` = the page
        could not be read right now (the space is still syncing, no
        access): `objectId` None then says nothing about whether it
        exists — do not create one, read again later.
        """
        self._check_space(space)
        self._cat_invalidate(space)   # live: what this run listed before is not reused
        out = {"objectId": None, "markdown": ""}
        registry = []
        try:
            registry = self.list_bundles(space)
            row = next((b for b in registry if isinstance(b, dict)
                        and b.get("id") == _CONTEXT_BUNDLE), None)
            out["objectId"] = (row or {}).get("rootId") or None
            self._context_pages[space] = out["objectId"]
            if out["objectId"]:
                md = self.get_markdown(space, out["objectId"])
                out["markdown"] = md if isinstance(md, str) else ""
                heads = [ln.strip().lower() for ln in out["markdown"].splitlines()
                         if ln.startswith("## ")]
                if len(heads) != len(set(heads)):
                    out["doubledHeadings"] = (
                        "two members created this page at the same moment: "
                        "c.ensure_space_context(space) removes the doubled "
                        "headings; do it before you edit the page")
        except AnyError as e:
            out["pageUnavailable"] = e.code
        out["structure"] = self._structure(space, registry, counts, props)
        return out

    @_public('mutator', label="Noting a line in the Main Context of {space}")
    def note_space_context(self, space, section, line, replaces=None, user_rule=False):
        """Write ONE line of the Main Context page under its section — THE way to edit it.

        → {"objectId", "section", "changed", "created"?}. `section`:
        "purpose" | "where" | "conventions" | "decisions" | "do_not"
        (the heading's own text, or its number 1–5, works too). The page
        is created when the space has none (`created`). `line` is added
        as a bullet at the END of that section; "purpose" holds one
        line, which is replaced. `replaces="<text>"` changes the one
        line of that section that contains the text (a rename), and
        with `line=None` removes it (a delete); no match, or several,
        errors with the section's lines. Only that line is written —
        headings and the user's lines are never touched. Refused:
        "do_not" without `user_rule=True` (only a prohibition the USER
        stated, in their words); a line with an xKey in backticks or an
        `any://` link (the page holds what the structure cannot say,
        never schema or inventory); more than one line or over 200
        characters; a line that takes the page over 400 words (drop one
        first). The same line twice is `changed: False`.
        """
        self._check_space(space)
        idx = self._context_section(section)
        name = _CONTEXT_SECTIONS[idx]
        if line is None and not replaces:
            raise ValueError("note_space_context: pass a `line`, or `replaces` with "
                             "line=None to remove a line")
        if line is not None:
            if not isinstance(line, str) or not line.strip():
                raise ValueError("note_space_context: `line` is one line of text")
            line = line.strip()
            while line[:2] in ("- ", "* "):
                line = line[2:].strip()
            if "\n" in line or len(line) > _CONTEXT_LINE_MAX:
                raise ValueError(
                    f"note_space_context writes ONE line of at most {_CONTEXT_LINE_MAX} "
                    "characters per call — say it shorter, or make one call per line")
            if "any://" in line or _KEY_TOKEN.search(line):
                raise ValueError(
                    "note_space_context: this reads as schema or inventory (a key in "
                    "backticks, a link). The page holds only what the live structure "
                    "cannot say — name things as the user does, in plain words")
            if idx == 4 and not user_rule:
                raise ValueError(
                    'note_space_context: "do_not" takes only a prohibition the USER '
                    "stated, in their words — then pass user_rule=True. Your own rule "
                    'or a convention goes under "conventions"')
        made = self.ensure_space_context(space)
        oid = made["objectId"]
        rows = [r for r in self.query(space, oid, "editor_blocks",
                                      sort=["nav.pos", "id"], limit=500)
                if isinstance(r, dict) and not (r.get("nav") or {}).get("parentId")]
        heads = [i for i, r in enumerate(rows) if r.get("type") == "heading"
                 and (r.get("style") or {}).get("level") == 2]
        named = [i for i in heads if _CONTEXT_SECTION_NAMES.get(
            (rows[i].get("text") or "").strip().lower()) == idx]
        if named:
            at = named[0]
        elif len(heads) == len(_CONTEXT_SECTIONS):
            at = heads[idx]      # the page's own headings (another language), by position
        else:
            raise ValueError(
                "note_space_context: the Main Context page does not have its five "
                '"## " headings (Purpose / Where things go / Conventions / Decisions / '
                f"Do not): {[rows[i].get('text') for i in heads]}. Restore them with "
                "edit_markdown, then call again")
        end = next((i for i in heads if i > at), len(rows))
        body = [r for r in rows[at + 1:end] if (r.get("text") or "").strip()]
        out = {"objectId": oid, "section": name, "changed": True}
        if made.get("created"):
            out["created"] = True
        if idx and heads and not any(
                (r.get("text") or "").strip()
                for r in rows[heads[0] + 1:(heads[1] if len(heads) > 1 else len(rows))]):
            out["purposeEmpty"] = ('add what this space is for, in one line: '
                                   'c.note_space_context(space, "purpose", "<line>")')
        words = sum(len((r.get("text") or "").split()) for r in rows)
        target = None
        if replaces:
            want = replaces.strip().lower()
            hits = [r for r in body if want in (r.get("text") or "").lower()]
            if len(hits) != 1:
                raise ValueError(
                    f'note_space_context: {len(hits)} lines under "{name}" contain '
                    f'"{replaces}"; the lines there: '
                    f'{[(r.get("text") or "")[:80] for r in body] or "none"}')
            target = hits[0]
        elif idx == 0 and body:
            target = body[0]     # Purpose is one line
        elif any((r.get("text") or "").strip() == line for r in body):
            out["changed"] = False
            return out
        if line is not None:
            grows = len(line.split()) - (len((target.get("text") or "").split())
                                         if target is not None else 0)
            if grows > 0 and words + grows > _CONTEXT_WORDS_MAX:
                raise ValueError(
                    f"note_space_context: the page holds {words} words and this takes it "
                    f"over {_CONTEXT_WORDS_MAX}. The page is a map: drop a line the "
                    'structure now says by itself first (replaces="<text>", line=None), '
                    "then call again")
        if target is not None:
            if line is None:
                self.delete_block(space, oid, target["id"])
            elif (target.get("text") or "").strip() == line:
                out["changed"] = False
            else:
                self.patch_block(space, oid, target["id"], set={"text": line})
            return out
        last = rows[end - 1]
        block = {"type": "paragraph" if idx == 0 else "list_item", "text": line}
        after = (last.get("nav") or {}).get("pos")
        if end < len(rows):
            before = (rows[end].get("nav") or {}).get("pos")
            block["nav"] = {"pos": _lexid_between(after, before)}
        elif after:
            block["nav"] = {"pos": _lexid_after(after)}
        self.create_block(space, oid, block)
        return out

    @staticmethod
    def _context_section(section):
        if isinstance(section, int) and not isinstance(section, bool) and 1 <= section <= 5:
            return section - 1
        key = str(section or "").strip().lower().lstrip("# ").replace("-", "_")
        if key.isdigit() and 1 <= int(key) <= 5:
            return int(key) - 1
        if key in _CONTEXT_SECTION_NAMES:
            return _CONTEXT_SECTION_NAMES[key]
        raise ValueError(
            f"note_space_context: section {section!r} is not one of "
            f"{list(_CONTEXT_SECTIONS)} (or a number 1–5)")

    def _heal_context(self, space, oid, body):
        """Remove doubled section headings from a Main Context page →
        how many blocks were deleted. Two members that created the page
        at the same moment each wrote the headings, and the merged body
        holds both sets. The rule reads only the document, so every
        device repairs it the same way (the model-checked rule,
        ADR-039): of the copies of one heading that sit side by side
        (only lines between), the first stays and the others are
        deleted; their lines then sit under the first, no line is
        touched. Copies with another heading between them are left
        for the user. No read past
        the body the caller already holds unless a heading repeats.
        """
        heads = [ln.strip().lower() for ln in body.splitlines()
                 if ln.startswith("## ")]
        if len(heads) == len(set(heads)):
            return 0
        rows = [r for r in self.query(space, oid, "editor_blocks",
                                      sort=["nav.pos", "id"], limit=500)
                if isinstance(r, dict) and not (r.get("nav") or {}).get("parentId")]
        copies, prev = {}, None   # heading key -> [(block id, the heading before is a copy)]
        for r in rows:
            if r.get("type") == "heading":
                key = ((r.get("style") or {}).get("level"),
                       (r.get("text") or "").strip().lower())
                copies.setdefault(key, []).append((r.get("id"), prev == key))
                prev = key
        n = 0
        for group in copies.values():
            for bid, follows_copy in group[1:]:
                if not follows_copy:
                    break   # another heading sits between: deleting would move lines to it
                if bid:
                    self.delete_block(space, oid, bid)
                    n += 1
        return n

    def _seed_context(self, space, oid, markdown):
        """Write the first body of a Main Context page → True when this
        call seeded it. The page is read and written under the body's
        `version` (`ifVersion`): when anything landed since the read —
        another device's seed, a line the user typed — the server
        answers 409 markdown.conflict, nothing is written, and the page
        counts as seeded. The five headings go first, the caller's
        markdown as a second conditional write. A server that reports
        no version is seeded by append, which can delete nothing.
        """
        got = self._call("get", self._md_path(space, oid))
        have, version = got.get("content", ""), got.get("version")
        if isinstance(have, str) and have.strip():
            return False, have
        if not version:
            self.append_markdown(space, oid, markdown if markdown is not None
                                 else _CONTEXT_SKELETON)
            return True, ""
        try:
            put = self._call("put", self._md_path(space, oid),
                             {"content": _CONTEXT_SKELETON, "ifVersion": version})
        except AnyError as e:
            if e.code != "markdown.conflict":
                raise
            details = e.details if isinstance(e.details, dict) else {}
            return False, details.get("content") or ""
        if markdown is not None and markdown.strip() != _CONTEXT_SKELETON.strip() \
                and isinstance(put, dict) and put.get("version"):
            try:
                self._call("put", self._md_path(space, oid),
                           {"content": markdown, "ifVersion": put["version"]})
            except AnyError as e:
                if e.code != "markdown.conflict":
                    raise   # someone wrote in between: their text stands
        return True, ""

    @_public('mutator', label="Setting up the Main Context of {space}")
    def ensure_space_context(self, space, markdown=None):
        """Ensure the space's one Main Context page → {link, objectId, created, markdown}.

        (`id` repeats `objectId`; `markdown` is the page's body now.)

        Idempotent: the page is the same object for every device and
        member. `markdown` is only the body of a page that has NONE
        (omitted: five empty sections — Purpose / Where things go /
        Conventions / Decisions / Do not); a page with a body is
        returned as it is, `created: False`, nothing written. Rarely
        needed: `note_space_context` creates the page itself and is THE
        way to edit it. Also returns
        `link`, and `healed: n` when it removed headings doubled by two
        members creating the page at the same moment.
        """
        self._check_space(space)
        if self._is_repo_space(space):
            raise ValueError("the agent / connectors repo spaces hold programs and "
                             "skills — they take no Main Context page")
        res = self.ensure_bundle(space, _CONTEXT_BUNDLE, name=_CONTEXT_NAME, derived=True)
        bundle = res.get("bundle") if isinstance(res.get("bundle"), dict) else res
        oid = bundle.get("rootId")
        self._context_pages[space] = oid or None
        created = False
        healed = 0
        if oid:
            # seeded by what the body holds, not by `installed`: an install
            # that died before its body is healed. Two members that seed
            # at the same moment (neither has the other's write yet) BOTH
            # write a body, and the merge keeps both: so every seed starts
            # with the same five headings at the same positions (the
            # doubles then sit in pairs, each member's lines under the
            # right pair), and the doubles are removed on a later call.
            created, have = self._seed_context(space, oid, markdown)
            if not created and have:
                healed = self._heal_context(space, oid, have)
        # `id` repeats `objectId` (callers reach for either); `markdown` is
        # the body as it stands, so nobody reads the page again to edit it
        body = have
        if created or healed:
            try:
                body = self.get_markdown(space, oid) or ""
            except AnyError:
                body = have or ""
        out = {"objectId": oid, "id": oid, "created": created, "markdown": body or ""}
        if healed:
            out["healed"] = healed
        if oid and self._is_space_id(space):
            out = {"link": f"any://o/{space}/{oid}", **out}
        return out

    # --- bundles (SYN-163 / ADR-017 §0) ----------------------------------------
    def _bundle_path(self, space, bundle_id, tail=""):
        # bundle ids carry a slash ("bao/v1") and the catalog's a colon
        # ("system:wiki/v1") — percent-encoded in path segments,
        # verbatim in bodies
        enc = bundle_id.replace("/", "%2F").replace(":", "%3A")
        return f"/v1/spaces/{space}/bundles/{enc}{tail}"

    @_public('mutator', listed=False)
    def ensure_bundle(self, space, bundle_id, name=None, root_type=None,
                      root_collections=None, root_properties=None, derived=False):
        """Adopt-or-install a bundle → {bundle, installed}.

        Returns {bundle: {id, name, rootId, roots, losers, derived}, installed}.

        A bundle is one install: one root object registered under a
        permanent id in the space's bundles registry. With a winner
        already registered this is a local read (installed: False);
        otherwise the root is minted with its ONE type `root_type`
        ("page" when omitted — every object has a type), filed under
        `root_collections`, and registered in one change. derived=True
        installs on the root
        DERIVED from the bundle id — the same id on every device,
        computed offline, so the install can never fork; the price is
        permanence (a derived root is undeletable, so no uninstall).
        Ids under `system:` are the server's catalog (409
        bundle.reserved — `setup_app` installs those). Without it the root is
        created fresh and rootId is provisional until the space syncs.
        409 bundle.not_ready (a winner's tree hasn't landed on this
        device) is retryable. Ids are permanent — never reuse one for
        a successor install. `bao/v1` is the harness's own bundle:
        serve registers it in the bao space and nowhere else (memory
        lives there — `get_brain` takes no space); it is refused
        here.
        """
        if bundle_id == _BAO_BUNDLE:
            raise ValueError(
                f"{_BAO_BUNDLE} is the harness bundle — serve registers it in "
                "the bao space only; memory lives there (get_brain() / "
                "create_memory() take no space), never in a user space")
        body = {"id": bundle_id,
                "rootType": self._resolve_type_or_raise(space, root_type or _PAGE_TYPE)}
        if name:
            body["name"] = name
        if root_collections:
            body["rootCollections"] = [self._resolve_collection_or_raise(space, c)
                                       for c in root_collections]
        if root_properties:
            body["rootProperties"] = root_properties
        if derived:
            body["derived"] = True
        return self._call("post", f"/v1/spaces/{space}/bundles", body)

    @_public('getter', listed=False)
    def list_bundles(self, space):
        """The space's bundles registry rows → [{id, name, rootId, roots, losers?}].

        Read-only; non-empty `losers` = a resolved concurrent install whose
        losing root may hold content.
        """
        r = self._call("get", f"/v1/spaces/{space}/bundles")
        return r.get("bundles") or []

    @_public('mutator', listed=False)
    def uninstall_bundle(self, space, bundle_id):
        """Uninstall a bundle: delete its root(s) and what they hold; returns {} (wire: 204).

        Unlisted, and NOT how an app is removed for a user: that is
        remove_app (the UI hides the app and keeps its content). This
        deletes the install: every losing root, then the winner,
        with the records on them. No undo; a later install starts
        empty. Idempotent. A derived bundle (the general chat, bao's
        own) cannot be uninstalled. 409 bundle.not_ready while the
        registry has not synced.
        """
        r = self._call("delete", self._bundle_path(space, bundle_id))
        self._cat_invalidate(space)
        return r

    @_public('getter', listed=False)
    def get_bundle(self, space, bundle_id):
        """One bundles registry row → {id, name, rootId, roots, losers?, derived, synced}.

        404 bundle.not_found when nobody ensured it yet. The wire is a locked
        read `{bundle, synced}` — `synced` False means the registry may still be
        arriving from peers.
        """
        r = self._call("get", self._bundle_path(space, bundle_id))
        row = r.get("bundle") if isinstance(r.get("bundle"), dict) else r
        return {**row, "synced": r.get("synced", True)}

    @_public('mutator')
    def bundle_child(self, space, bundle_id, seed, type_key=None,
                     collections=None):
        """Derive a setup object under the bundle's winner → {objectId}.

        Deterministic per (space, root, seed) — the same id on every
        device, materialized on first call with its ONE type
        (`type_key`, "page" when omitted; ignored once it exists) and
        its collections, cascade-deleted with the root. Seeds are
        permanent. 409 bundle.not_ready until the winner's tree is
        local (retryable). Cached per run.
        """
        key = (space, bundle_id, seed)
        if key not in self._bundle_children:
            tid = self._resolve_type_or_raise(space, type_key or _PAGE_TYPE)
            cids = [self._resolve_collection_or_raise(space, c)
                    for c in (collections or [])]
            body = {"seed": seed, "type": tid}
            if cids:
                body["collections"] = cids
            r = self._call("post",
                           self._bundle_path(space, bundle_id, "/children"),
                           body)
            self._bundle_children[key] = r.get("objectId") or ""
            if self._bundle_children[key] and type_key:
                # the child carries exactly the type it was derived with
                self._object_owners[(space, self._bundle_children[key])] = {
                    "type": tid, "collections": cids}
        return {"objectId": self._bundle_children[key]}

    @_public('mutator', listed=False)
    def resolve_loser(self, space, bundle_id, loser_root_id):
        """Cascade-delete a losing bundle root after merging what matters out of it.

        Returns {} (idempotent). 409 bundle.loser_not_ready until the loser's
        tree has settled (retry); 409 bundle.not_loser for the winner or an
        unclaimed root. The server never merges — merge first, resolve second.
        """
        return self._call("post", self._bundle_path(space, bundle_id, "/resolve"),
                          {"loserRootId": loser_root_id})

    # --- favourites: the account's favorites/v1 bundle (any docs/25-favorites.md) ---
    # Account-level, cross-space, private to the user: one records dataset
    # on a bundle root in the TECH space, one record per starred object
    # (its canonical link IS the record id) or folder (`f:<token>`).
    # Removal is soft (`removed: true`): a hard delete tombstones the
    # link and the object could never be starred again.
    def _tech_space(self):
        if self._tech_space_id is None:
            tid = self._call("get", "/v1/account").get("techSpaceId")
            if not isinstance(tid, str) or not tid:
                raise AnyError(501, "favorites.unavailable",
                               "this any server reports no techSpaceId — favourites "
                               "need a newer server")
            self._tech_space_id = tid
        return self._tech_space_id

    def _favorites_root(self, install=False):
        """(techSpaceId, rootId, entries collection), or None when the
        account has no favourites yet and `install` is False. The
        install is the UI's canonical request, so the two converge.
        """
        if self._favorites is None:
            tech = self._tech_space()
            rows = self._call("get", f"/v1/spaces/{tech}/bundles").get("bundles") or []
            row = next((b for b in rows if isinstance(b, dict)
                        and b.get("id") == _FAVORITES_BUNDLE and b.get("rootId")), None)
            if row is None:
                if not install:
                    return None
                r = self._call("post", f"/v1/spaces/{tech}/bundles",
                               {"id": _FAVORITES_BUNDLE, "name": "Favorites",
                                "hidden": True, "parts": _FAVORITES_PARTS})
                row = r.get("bundle") if isinstance(r.get("bundle"), dict) else r
                if not row.get("rootId"):
                    raise AnyError(409, "bundle.not_ready",
                                   "the favourites root is not on this device yet; retry")
            root = row["rootId"]
            # the root is its own type; its `entries` dataset is served
            # namespaced (`<rootId>_entries`) — read, never composed
            coll = next((d["collection"] for d in self._datasets_of(tech, root)
                         if d.get("key") == "entries" and d.get("collection")), None)
            if not coll:
                raise AnyError(500, "favorites.bad_root",
                               f"favourites root {root} declares no entries dataset")
            self._favorites = (tech, root, coll)
        return self._favorites

    def _favorite_entries(self, fav, **opts):
        tech, root, coll = fav
        body = {"objectId": root, "dataset": coll, "sort": ["parentId", "pos"]}
        body.update({k: v for k, v in opts.items() if v is not None})
        return [r for r in self._call("post", f"/v1/spaces/{tech}/query", body
                                      ).get("records") or [] if isinstance(r, dict)]

    @staticmethod
    def _favorite_row(rec):
        row = {"id": rec.get("id"), "parentId": rec.get("parentId", ""),
               "pos": rec.get("pos", ""), "name": rec.get("name")}
        m = _FAVORITE_LINK_RE.match(row["id"] or "")
        if m:
            row.update({"kind": "object", "link": row["id"],
                        "spaceId": m.group(1), "objectId": m.group(2)})
            if m.group(3):
                row.update({"dataset": m.group(3), "recordId": m.group(4)})
            if rec.get("types"):
                row["types"] = rec["types"]
            if rec.get("miniAppId"):
                row["miniAppId"] = rec["miniAppId"]
        else:
            row["kind"] = "folder"
        return row

    def _favorite_entry_id(self, space, object_id):
        """The entry id for a target: an any://o/ link verbatim, else
        the object's canonical link in `space`.
        """
        if isinstance(object_id, str) and object_id.startswith("any://"):
            if not _FAVORITE_LINK_RE.match(object_id):
                raise ValueError(
                    f"{object_id!r} is not an object or record link "
                    "(any://o/<spaceId>/<objectId>[/<dataset>/<recordId>])")
            return object_id
        if not isinstance(object_id, str) or not object_id:
            raise ValueError("object_id must be an object id or an any://o/ link")
        return f"any://o/{space}/{object_id}"

    def _favorite_mirror(self, entry_id):
        """The display fields an entry carries so the sidebar renders it
        without loading its space: the target's name, icon and owners.
        """
        m = _FAVORITE_LINK_RE.match(entry_id)
        if m.group(3):
            return {}   # a dataset record: no object row to mirror
        sid, oid = m.group(1), m.group(2)
        rows = self._call("post", f"/v1/spaces/{sid}/objects/query",
                          {"filter": {"id": oid}, "limit": 1}).get("records") or []
        if not rows or not isinstance(rows[0], dict):
            raise AnyError(404, "object.not_found", f"no object {oid} in space {sid}")
        anyg = rows[0].get("any") or {}
        mirror = {}
        if isinstance(anyg.get("name"), str):
            mirror["name"] = anyg["name"]
        icon = anyg.get("icon") or anyg.get("iconCid")
        if isinstance(icon, str) and icon:
            mirror["iconCid"] = icon
        owners = ([anyg["type"]] if isinstance(anyg.get("type"), str) else []) + [
            c for c in (anyg.get("collections") or []) if isinstance(c, str)]
        if owners:
            mirror["types"] = owners
        return mirror

    def _favorite_folder(self, fav, entries, name):
        """A live favourites folder by name (case-insensitive), created
        at the top level when missing → its record id.
        """
        want = name.strip().casefold()
        for e in entries:
            if (not _FAVORITE_LINK_RE.match(e.get("id") or "") and e.get("removed") is not True
                    and isinstance(e.get("name"), str) and e["name"].strip().casefold() == want):
                return e["id"]
        token = re.sub(r"[^A-Za-z0-9_-]+", "-", name.strip()).strip("-")[:64] or "folder"
        fid = f"f:{token}"
        self._favorite_upsert(fav, fid, "", entries, {"name": name.strip()})
        return fid

    def _favorite_upsert(self, fav, entry_id, parent_id, entries, fields):
        tech, root, coll = fav
        siblings = sorted(e.get("pos") or "" for e in entries
                          if e.get("parentId", "") == parent_id
                          and e.get("removed") is not True and e.get("id") != entry_id)
        rec = {"id": entry_id, "fields": {"parentId": parent_id,
                                          "pos": _lexid_after(siblings[-1] if siblings else ""),
                                          "removed": False, **fields}}
        r = self._call("post", f"/v1/spaces/{tech}/upsert",
                       {"objectId": root, "dataset": coll, "records": [rec]})
        rej = r.get("rejections") or []
        if rej:
            first = rej[0] if isinstance(rej[0], dict) else {}
            raise AnyError(400, first.get("code") or "upsert.rejected",
                           first.get("reason") or f"favourite {entry_id} rejected")
        return r

    @_public('getter', scoped=False)
    def list_favorites(self):
        """The user's favourites (the UI's starred sidebar) → entries in sidebar order.

        Account-level and cross-space: favourites are not a collection
        or a property. Rows: {"id", "kind": "object"|"folder", "name",
        "parentId", "pos", …}; an object row adds "link" (= its id,
        `any://o/<spaceId>/<objectId>`, or a record link with "dataset"
        + "recordId"), "spaceId", "objectId" and the mirrored "types".
        A folder's id is `f:…`; a child's parentId names its folder, ""
        is the top level. Soft-removed entries are left out. [] when the
        account has no favourites yet.
        """
        fav = self._favorites_root()
        if fav is None:
            return []
        return [self._favorite_row(e) for e in self._favorite_entries(fav)
                if e.get("removed") is not True]

    @_public('mutator')
    def add_favorite(self, space, object_id, folder=None, name=None):
        """Star an object: add it to the user's favourites → {"id", "parentId", "created"}.

        Idempotent — the entry id is the object's canonical link, so a
        second star re-places the same entry (and revives a removed one).
        `object_id` may also be a full any://o/ link (a record link stars
        one dataset row — a chat message, an email); then `space` is
        only the cell's. `folder` is a favourites folder NAME: an existing
        one is used, else created at the top level. `name` overrides the
        mirrored label (a record has none). The first star installs the
        account's favourites. "Favourite / star / pin X" means this,
        never a collection or a property.
        """
        entry_id = self._favorite_entry_id(space, object_id)
        fav = self._favorites_root(install=True)
        entries = self._favorite_entries(fav)
        parent = self._favorite_folder(fav, entries, folder) if folder else ""
        mirror = self._favorite_mirror(entry_id)
        if name:
            mirror["name"] = name
        r = self._favorite_upsert(fav, entry_id, parent, entries, mirror)
        return {"id": entry_id, "parentId": parent, "created": bool(r.get("created"))}

    @_public('mutator')
    def remove_favorite(self, space, object_id):
        """Un-star an object: drop it from the user's favourites → {"id", "removed"}.

        Soft: the entry is marked removed (the link stays re-starrable);
        the object itself is untouched. `object_id` may be an any://o/
        link. removed False = it was not a favourite.
        """
        entry_id = self._favorite_entry_id(space, object_id)
        fav = self._favorites_root()
        live = fav and [e for e in self._favorite_entries(fav, filter={"id": entry_id})
                        if e.get("removed") is not True]
        if not live:
            return {"id": entry_id, "removed": False}
        tech, root, coll = fav
        self._call("post", f"/v1/spaces/{tech}/modify",
                   {"objectId": root, "dataset": coll, "records": [
                       {"id": entry_id, "ops": [{"type": "$set", "path": "removed",
                                                 "value": True}]}]})
        return {"id": entry_id, "removed": True}

    # --- agent turns / chunks (client-assigned seq, ADR-017 §2) ----------------
    @_public('getter')
    def chat_log(self, space, chat_id):
        # ADR-017 §0, ADR-017 §0a
        """The chat's log object hosting agent_turns + agent_chunks → {objectId}.

        The `bao/log/v1` child of the chat's own bundle: deterministic,
        ensured with the agent_log type + datasets on first use. Query
        turns/chunks on THIS object, never on the chat itself. The chat
        must be a bundle root (the general chat is the catalog's
        `system:general-chat/v1`).
        """
        return {"objectId": self._chat_log(space, chat_id)}

    def _chat_log(self, space, chat_id):
        key = (space, "log-of", chat_id)
        if key not in self._bundle_children:
            row = next((b for b in self.list_bundles(space)
                        if b.get("rootId") == chat_id), None)
            if row is None:
                raise AnyError(404, "bundle.not_found",
                               f"chat {chat_id} is not a bundle root — "
                               "no log child (ADR-017 §0a)")
            self._ensure_store(space, "agent_log", "Agent Log",
                               [_TURNS_DATASET, _CHUNKS_DATASET])
            child = self.bundle_child(space, row["id"], "bao/log/v1", "agent_log")
            self._bundle_children[key] = child["objectId"]
        return self._bundle_children[key]

    def _next_seq(self, space, host, dataset):
        # ADR-017 §2: the next free id is one past the highest id EVER
        # written, tombstones included — a deleted id never reuses
        # (upsert.record_deleted), and the live maximum drops below the
        # burned ones as soon as anything was deleted. Tombstones carry
        # no `seq` (content wiped), so the probe sorts on the record id,
        # which IS the zero-padded seq. One primary-key read.
        rows = self.query(space, host, dataset, includeDeleted=True,
                          sort=["-id"], limit=1)
        return (int(rows[0]["id"]) if rows else 0) + 1

    @_public('mutator', listed=False)
    def append_turn(self, space, chat_id, body):
        """Append an agent_turns record on the chat's log child (harness-level).

        Conversations write these for you. Fields: `{seq?, fromAgent?,
        userName?, userText?, think?, replies?, effects?, context?,
        bootAnchor?, messageIds?, traceRef?, interrupted?, llm?}` — llm
        subkeys `{stopReason, inTokens, outTokens, cacheRead, cacheWrite,
        bootTokensEst, model, costUsd, costSource, costUnknownCalls,
        fuelUsed, cells}`. seq absent → one past the highest id ever written, deleted rows included
        (client-assigned; safe under the ADR-015 single active writer, a
        duplicate seq write rejects). Returns {recordIds, seq}.
        """
        return self._append_log(space, chat_id, "agent_turns", body,
                                search_text=True)

    @_public('mutator', listed=False)
    def create_chunk(self, space, chat_id, body):
        """Append a compressed history chunk record (harness-level; rollup).

        Fields: `{seq?, level?, fromAgent?, summary, periodStart, periodEnd,
        fromSeq, toSeq, unitsCovered?}`. seq absent → max+1. Returns {recordIds,
        seq}.
        """
        return self._append_log(space, chat_id, "agent_chunks", body)

    def _append_log(self, space, chat_id, dataset, body, search_text=False):
        host = self._chat_log(space, chat_id)
        f = dict(body or {})
        seq = int(f.get("seq") or 0) or self._next_seq(space, host, dataset)
        f["seq"] = seq
        if search_text:
            # client-materialized index text (ADR-017 §1): the
            # conversational content, question first
            parts = [f.get("userText") or ""] + list(f.get("replies") or [])
            f["searchText"] = " ".join(p for p in parts if p).strip()
        rid = f"{seq:08d}"
        r = self.upsert_records(space, host, dataset,
                                [{"id": rid, "fields": f}])
        rej = r.get("rejections") or []
        if rej:
            raise AnyError(409, "log.seq_collision",
                           f"{dataset} seq {seq} rejected: {rej[0]}")
        return {"recordIds": [rid], "seq": seq}

    # --- chat messages ---------------------------------------------------------
    @_public('mutator')
    def chat_send(self, space, chat_id, body):
        """Post a message to a chat, or to the discussion on an object.

        `body`: `{"text": ...}` — accepted fields exactly `{text,
        replyToMessageId?, agent?, attachments?}`; the server rejects any
        other key (400 request.unknown_field naming the set). The message is
        signed with your own name: leave `agent` out. `agent` is `{done,
        name?, react?}`; "from X" means `name` = "X", no signature in `text`.
        `"agent": None` posts with no label, as if the user typed it: only
        when the user asks for exactly that. `react: true` asks the agent
        serving that chat to start a run on the message (a job's result it
        must report); without it the agent skips the message. `chat_id` is
        `general_chat(space)` for the space's conversation, or the id of a
        page, task or bookmark for the discussion on it: the first message
        starts it, nothing to create. `replyToMessageId` (a message's `id`)
        answers in that thread; without it the message is a new comment.
        400 dataset.not_declared: objects of that type have no discussion.
        To READ messages: `query(space, chat_id, "chat_messages",
        sort=["-_ver.id"], limit=n)` (agent_turns is the agentlog, not the
        conversation). A typed `any://` link in `text` or in an attachment
        whose space segment is a NAME or missing ships as written and is
        reported under `warnings` (and printed) — the chip or
        download it renders is dead until the text is fixed.
        The chat you are answering in takes progress bubbles only (`agent.done:
        false`): your reply is posted there for you.
        """
        if (space, chat_id) == _ANSWERING and not (
                isinstance(body, dict) and (body.get("agent") or {}).get("done") is False):
            raise ValueError(
                "that is the chat you are answering in: your reply lands there by "
                "itself — just answer. chat_send is for other chats (only progress "
                "bubbles, agent.done=false, go here)")
        if isinstance(body, dict):
            if "agent" not in body:
                # every message of the agent is signed (ADR-006 §3)
                body = {**body, "agent": {"done": True}}
            elif body["agent"] is None:
                body = {k: v for k, v in body.items() if k != "agent"}
        agent = body.get("agent") if isinstance(body, dict) else None
        if isinstance(agent, dict):
            if (space, chat_id) == _ANSWERING and agent.get("react"):
                raise ValueError("agent.react in the chat you are answering in "
                                 "would start a run on your own message")
            if not agent.get("name"):
                agent = {**agent, "name": _agent_name()}
                body = {**body, "agent": agent}
            if agent.get("react"):
                try:
                    return self._post_message(space, chat_id, body)
                except AnyError as e:
                    # Bridge (2027-01-01, ADR-009 §8): a server without
                    # `agent.react` refuses the field; nothing was written
                    if e.status != 400:
                        raise
                    body = {**body, "agent": {k: v for k, v in agent.items()
                                              if k != "react"}}
        return self._post_message(space, chat_id, body)

    # The agent runs as the user's account: "own" below is every message
    # of that account, the ones the user typed included, and a reaction
    # or a read mark is the user's own.
    def _msg_path(self, space, chat_id, message_id, tail=""):
        return (f"/v1/spaces/{space}/objects/{chat_id}/chat/messages/"
                f"{_urlquote(message_id)}{tail}")

    @_public('mutator', label="Editing a message in {space}")
    def chat_edit(self, space, chat_id, message_id, text):
        """Replace the text of a message this account sent → {versionId, changeId, recordIds}.

        `message_id` is the `id` of a `chat_messages` record. Own
        messages only (403 chat.not_author; 404 chat.not_found): the
        ones you posted and the ones the user typed. Edit a message
        the user typed only when they ask. The text is required, at
        most 32 KiB; link warnings as in chat_send.
        """
        r = self._call("patch", self._msg_path(space, chat_id, message_id),
                       {"text": text})
        return self._warned(r, self._link_warnings(text))

    @_public('mutator', label="Deleting a message in {space}")
    def chat_delete(self, space, chat_id, message_id):
        """Delete a message this account sent → {versionId, changeId, recordIds}; no undo.

        Own messages only (403 chat.not_author). The message goes for
        every member. Delete a message the user typed only when they
        ask for exactly that.
        """
        return self._call("delete", self._msg_path(space, chat_id, message_id))

    @_public('mutator', label="Reacting to a message in {space}")
    def chat_react(self, space, chat_id, message_id, emoji):
        """Toggle a reaction on a message → {versionId, changeId, recordIds}.

        A second call with the same emoji removes it. The reaction
        shows as the USER's own (the agent has no identity of its
        own), on any member's message. `emoji` is one emoji, at most
        64 bytes (400 chat.emoji_invalid). Read the result on the
        message's `reactions`.
        """
        return self._call("post", self._msg_path(space, chat_id, message_id,
                                                 "/reactions/" + _urlquote(emoji)))

    @_public('mutator', label="Marking messages read in {space}")
    def chat_mark_read(self, space, chat_id, message_id=None, reactions=False):
        """Mark chat messages read FOR THE USER; returns {} (wire: 204).

        No `message_id`: the whole chat. With one: that message and
        every message before it; `reactions=True` clears the unread
        reactions on that one message instead. Forward only: nothing
        marks a message unread again. The user's unread badges drop
        on every device, so do it only when the user asks for it:
        never on your own after you read or summarized the messages.
        """
        if message_id is None:
            if reactions:
                raise ValueError("reactions=True needs the message_id whose "
                                 "reactions are read")
            return self._call("post", f"/v1/spaces/{space}/objects/{chat_id}/chat/read-all")
        return self._call("post", self._msg_path(
            space, chat_id, message_id, "/reactions-read" if reactions else "/read"))

    def _post_message(self, space, chat_id, body):
        r = self._call("post",
                       f"/v1/spaces/{space}/objects/{chat_id}/chat/messages", body)
        if isinstance(body, dict):
            atts = body.get("attachments") or {}
            links = [a.get("link") for a in atts.values()
                     if isinstance(a, dict)] if isinstance(atts, dict) else []
            r = self._warned(r, self._link_warnings(body.get("text"), *links))
        return r

    # --- search & graph ----------------------------------------------------------
    @_public('getter', label="Searching for “{query}” in {space}")
    def search(self, space, query, scopes=None, limit=None, mode=None,
               enrich=True, require=None, exclude=None, filter=None,
               passages=None, max_data=None, **kw):
        """Index search; returns the `{hits, mode, vectorStatus}` envelope.

        `query` is free text; inside it `"a phrase"` and a prefix `foo*`
        work (the analyzer does not stem and has no fuzzy match: a prefix
        is the recall tool). `mode`: "hybrid" (default), "fts", "vector",
        or "title" (objects whose NAME matches the typed words, one hit
        each, no scopes). `limit` default 10, max 100. Options, all
        keyword:
        `require` / `exclude` — lists of terms a hit must / must not
        contain, in every mode (they narrow; the query text only ranks);
        a term may be a "phrase", a prefix*, a "phrase pre"* or an
        ^anchored clause. `filter` — keeps the hits
        whose OBJECT matches a condition, the grammar of query_objects
        (`{"any.type": "task"}`, `{"any.collections": "reading_list"}`,
        `{"book.year": {"$gt": 1960}}`), applied while ranking: "the best
        rows of this collection" is one call, not a post-filter. When it
        reads more than the budget the reply sets `truncated`.
        `passages` (0-10) adds up to that many further matching chunks per
        hit on `hit["passages"]` (a missing `chunk` is chunk 0).
        `max_data` bounds each hit's `data` to a
        window of that many characters around the first match (-1 = the
        whole chunk; `dataOffset` / `dataTotal` locate the window).

        Each hit is a matched RECORD, not a resolved object:
        `{uri (the link of the object that holds the record — what a
        reply links), data (the matched text), dataset (the
        collection), key (the store key inside it —
        `agent_memory_items`, `chat_messages`, …), objectId, recordId,
        scope, score}`; a title hit also has `match` (its tier). With
        enrich=True
        (default) every hit also gets `title`
        (the object's any.name) and `type` (its type's display name) —
        and prop-dataset hits gain `prop` ("book.author": which
        property matched, as xKeys, under the type or a collection) —
        resolved in ONE batch query. Pass
        enrich=False to skip the extra query when you only need
        objectIds.
        """
        if kw:   # A18: the guessed types= kwarg gets a redirect, not a bare TypeError
            raise TypeError(
                f"search() got unexpected keyword(s) {sorted(kw)} — the "
                "options are scopes, limit, mode, require, exclude, "
                "filter, passages, max_data, enrich. For a type or a "
                "collection use filter={'any.type': '<xKey>'} or "
                "filter={'any.collections': '<xKey>'}.")
        body = {"query": query}
        if scopes:
            body["scopes"] = scopes
        if limit:
            body["limit"] = limit
        if mode:
            body["mode"] = mode
        for name, terms in (("require", require), ("exclude", exclude)):
            if terms is None:
                continue
            if isinstance(terms, str):
                terms = [terms]
            if not (isinstance(terms, (list, tuple))
                    and all(isinstance(t, str) for t in terms)):
                raise ValueError(f"search: {name} is a list of strings")
            if terms:
                body[name] = list(terms)
        if filter:
            body["filter"] = self._resolve_filter(space, filter)
            _guard_filter(body["filter"], _STAMP_KEYS,
                          lambda k: self._prop_kind(space, k) == "datetime")
        if passages is not None:
            if not (isinstance(passages, int) and 0 <= passages <= 10):
                raise ValueError("search: passages is an integer, 0 to 10")
            if passages:
                body["passages"] = passages
        if max_data is not None:
            if not isinstance(max_data, int):
                raise ValueError("search: max_data is an integer (-1 = the whole chunk)")
            body["maxData"] = max_data
        result = self._call("post", f"/v1/spaces/{space}/search", body)
        for h in result.get("hits") or []:
            if isinstance(h, dict) and isinstance(h.get("dataset"), str):
                h["key"] = self._collection_key(h["dataset"])
        if enrich:
            self._enrich_hits(space, result.get("hits") or [])
        if isinstance(result.get("hits"), list):
            result["hits"] = [self._linked(space, h, "objectId")
                              for h in result["hits"]]
        return result

    # established scopes every space has (docs/13-index.md); dataset
    # declarations mint the rest (`search.scope`) — the set is open
    _FIXED_SCOPES = ("basic", "chat", "props")

    @_public('getter')
    def list_search_scopes(self, space):
        """The search scopes this space's index can answer → sorted list.

        E.g. ["agent", "basic", "chat", "email", "history", "props"]. `basic`
        (object names + editor text), `chat` (messages) and `props` (property
        values, FTS-only) always; every runtime dataset declared with a
        `search.scope` adds its own (`email` for synced mail, `agent`/`history`
        for bao's memory and turns). `search(space, q)` with no `scopes` covers
        ALL of them; pass a subset to narrow. Costs one datasets listing + one
        call per declaring type.
        """
        scopes = set(self._FIXED_SCOPES)
        rows = self._call("get", f"/v1/spaces/{space}/datasets").get("datasets", [])
        owners = sorted({o for r in rows if r.get("module") == "records"
                         for o in (r.get("owners") or []) if isinstance(o, str)})
        for type_id in owners:
            for d in self._datasets_of(space, type_id):
                sc = (d.get("search") or {}).get("scope")
                if sc:
                    scopes.add(sc)
        return sorted(scopes)

    def _enrich_hits(self, space, hits):
        """Add `title` + `type` to each search hit in place, best-effort:
        one $in query resolves object names/types, the catalog maps the
        one type to its display name. Never raises — enrichment is
        additive, a failure leaves the raw hits untouched.
        """
        ids = list({h["objectId"] for h in hits if h.get("objectId")})
        if not ids:
            return
        try:
            objs = self.query_objects(space, filter={"id": {"$in": ids}})
            by_id = {o["id"]: o for o in objs}
            rows = self._catalog(space)["rows"]        # memoized per space
            type_name = {t["id"]: t.get("name") for t in rows}
            type_name.update({t.get("xKey"): t.get("name") for t in rows
                              if t.get("xKey")})
        except AnyError:
            return
        for h in hits:
            obj = by_id.get(h.get("objectId"))
            if not obj:
                continue
            meta = obj.get("any") or {}
            h["title"] = meta.get("name")
            if _BIN in (meta.get("collections") or []):
                h["inBin"] = True   # the index keeps a trashed object: say so
            tkey = meta.get("type")   # normalized rows carry xKeys (A3)
            h["type"] = type_name.get(tkey, tkey)
            # prop-dataset hits carry a raw propId as recordId — name the
            # matched property as "ownerXKey.propXKey" under whichever
            # owner declares it (builtin name/description recordIds are
            # already readable)
            rid = h.get("recordId")
            if h.get("dataset") == "prop" and rid not in ("name",
                                                          "description"):
                owners = [tkey, *(meta.get("collections") or [])]
                for okey in owners:
                    tid = self._resolve_def(space, okey) if isinstance(okey, str) else None
                    row = self._catalog(space)["by_id"].get(tid or "")
                    if not self._is_user_def(row):
                        continue
                    p = next((p for p in self._type_props(space, tid)
                              if p.get("id") == rid), None)
                    if p:
                        h["prop"] = (f'{row.get("xKey") or tid}.'
                                     f'{p.get("xKey") or p.get("name") or rid}')
                        break

    def _edges(self, space, rows):
        """`_edge` over a list, less the references that sit in a
        property archived in the app — the user no longer sees them.
        """
        out = []
        for e in rows or []:
            src = e.get("source") or {}
            tid = src.get("ownerId") or src.get("typeId")
            if (src.get("dataset") == "prop" and tid
                    and tid in self._catalog(space)["by_id"]
                    and any(p.get("id") == src.get("recordId")
                            for p in self._archived_props(space, tid))):
                continue
            out.append(self._edge(space, e))
        return out

    def _edge(self, space, e):
        """One link-index edge → `{uri, objectId, dataset?, key?,
        recordId?, kind, type?, prop?, spaceId?, target}`: the link of
        the referencing object and its id, where the reference sits (a
        block, a message, a record, or a property value: `prop` as
        "typeXKey.propXKey"), and the target URI. Ids read as xKeys where the catalog knows them.
        """
        src = e.get("source") or {}
        out = {"objectId": src.get("objectId"), "kind": e.get("kind"),
               "target": (e.get("target") or {}).get("uri")}
        if src.get("spaceId") and src.get("spaceId") != space:
            out["spaceId"] = src["spaceId"]
        ds = src.get("dataset")
        if ds and ds != "prop":
            out["dataset"] = ds
            out["key"] = self._collection_key(ds)
            if src.get("recordId"):
                out["recordId"] = src["recordId"]
        elif ds == "prop":
            tid = src.get("ownerId") or src.get("typeId")
            pid = src.get("recordId")
            row = self._catalog(space)["by_id"].get(tid) if tid else None
            prop = pid
            if row:
                for p in self._type_props(space, tid):
                    if p.get("id") == pid:
                        prop = p.get("xKey") or p.get("name") or pid
                        break
            out["prop"] = f'{(row or {}).get("xKey") or tid}.{prop}'
        return self._linked(src.get("spaceId") or space, out, "objectId")

    @_public('getter', label="Reading what links to {object} in {space}")
    def backlinks(self, space, object_id):
        """What links HERE → {object: [edge], parts: [edge], truncated?}.

        The link index's edges pointing at the object (`object`) and at its
        records or property values (`parts`) → {"object": [edge], "parts":
        [edge], "truncated"?}. An edge: `{uri (the link of the referencing
        object), objectId, kind, target,
        dataset?/key?/recordId? (a block, message or record), prop? ("type.prop"
        for a relation value), spaceId? (when foreign)}`. Edges come from editor
        blocks, chat messages, and relation / markdown properties; the index
        catches up a few hundred ms after a write. 409 index.disabled when the
        search index is off.
        """
        r = self._call("get", f"/v1/spaces/{space}/objects/{object_id}/backlinks")
        out = {"object": self._edges(space, r.get("object")),
               "parts": self._edges(space, r.get("parts"))}
        if r.get("truncated"):
            out["truncated"] = True
        return out

    @_public('getter')
    def links(self, space, object_id):
        """What this object links TO → [edge] (the backlinks edge shape).

        The forward edges out of its blocks, messages, records and relation
        values → [edge] (the backlinks edge shape; `objectId` is this object).
        """
        r = self._call("get", f"/v1/spaces/{space}/objects/{object_id}/links")
        return self._edges(space, r.get("links"))

    @_public('getter', scoped=False)
    def backlinks_everywhere(self, target_uri, object_id=None):
        """Account-wide backlinks to one target across every indexed space.

        Returns [{spaceId, object: [edge], parts: [edge]}]. `target_uri` is the
        GLOBAL form: `any://o/<spaceId>/<objectId>` (also `any://m/…` for a
        member, `any://f/…` for a file); `(space, object_id)` works too.
        """
        if object_id is not None:
            sp = target_uri
            if isinstance(sp, dict):
                sp = sp.get("spaceId") or sp.get("id")
            target_uri = f"any://o/{self._resolve_space(sp)}/{object_id}"
        if not (isinstance(target_uri, str) and target_uri.startswith("any://")):
            raise ValueError(
                "backlinks_everywhere(target_uri) takes the global link "
                "any://o/<spaceId>/<objectId> — or (space, object_id) — "
                f"not {target_uri!r}")
        r = self._call("get", f"/v1/backlinks?target={_urlquote(target_uri)}")
        out = []
        for sp in r.get("spaces") or []:
            sid = sp.get("spaceId") or ""
            out.append({"spaceId": sid,
                        "object": self._edges(sid, sp.get("object")),
                        "parts": self._edges(sid, sp.get("parts"))})
        return out

    # --- apps: the sidebar, the registry, the catalog (ADR-027 §5) ------------
    def _catalog_usecases(self):
        if self._catalog_cache is None:
            self._catalog_cache = self._call("get", "/v1/catalog").get("usecases") or []
        return self._catalog_cache

    def _usecase_row(self, usecase):
        row = next((u for u in self._catalog_usecases() if u.get("id") == usecase), None)
        if row is None:
            known = ", ".join(sorted(u.get("id") for u in self._catalog_usecases()
                                     if u.get("id")))
            raise AnyError(404, "catalog.not_found",
                           f"no app '{usecase}' in the server's catalog; known: {known}")
        return row

    @staticmethod
    def _bundle_ids(bundle):
        """Every registry id a space may hold for `bundle`: its own and
        the ones it supersedes — one step, a superseded bundle supersedes
        nothing (any docs/28-well-known-bundles.md § Superseding); a space
        keeps the shape it was set up with for life.
        """
        return [bundle.get("id")] + [s for s in bundle.get("supersedes") or []
                                     if isinstance(s, str)]

    @staticmethod
    def _sidebar_bundle(usecase_row):
        """The bundle whose root is the app's sidebar entry — it declares
        `miniapp`; None for a building block (people, contact, …) the
        UI never draws as a tile.
        """
        return next((b for b in usecase_row.get("bundles") or []
                     if isinstance(b, dict) and b.get("id") and "miniapp" in b), None)

    def _sidebar_rows(self, space):
        """The sidebar: `miniapp` carriers minus the bin, in `miniapp.pos`
        order (ADR-029 §6) — hidden rows included; raw rows.
        """
        return self.query_objects(
            space, normalize=False,
            filter={"$and": [{"any.collections": _MINIAPP},
                             {"any.collections": {"$nin": [_BIN]}}]},
            sort=[f"{_MINIAPP}.pos"])

    def _registry(self, space):
        return {b["id"]: b for b in self.list_bundles(space)
                if isinstance(b, dict) and b.get("id")}

    def _app_state(self, usecase_row, registry, sidebar):
        """{installed, rootId, hidden, on} for one usecase — the UI's tile
        rule (any-ui `space-apps.ts`): installed = every bundle (or one it
        supersedes) is in the registry; on = installed AND its sidebar
        root is not `miniapp.hidden`. A building block is on when
        installed. On a fork the registry's winner is the root.
        """
        bundles = [b for b in usecase_row.get("bundles") or []
                   if isinstance(b, dict) and b.get("id")]
        # the catalog lists a superseded bundle as a row of its own too
        # (project/v1 beside project/v2): a space holds ONE of the two, so
        # the old row is no requirement — its successor's row covers it
        old = {i for b in bundles for i in self._bundle_ids(b)[1:]}
        need = [b for b in bundles if b["id"] not in old] or bundles
        installed = bool(bundles) and all(
            any(i in registry for i in self._bundle_ids(b)) for b in need)
        st = {"installed": installed, "rootId": None, "hidden": False, "on": installed}
        sb = self._sidebar_bundle(usecase_row)
        if sb is None:
            return st
        ids = self._bundle_ids(sb)
        winners = {registry[i].get("rootId") for i in ids if i in registry}
        rows = [r for r in sidebar if (r.get(_MINIAPP) or {}).get("bundle") in ids]
        row = next((r for r in rows if r.get("id") in winners), rows[0] if rows else None)
        if row is None:
            st["on"] = False
            st["rootId"] = next((w for w in winners if w), None)
            return st
        st["rootId"] = row.get("id")
        st["hidden"] = bool((row.get(_MINIAPP) or {}).get("hidden"))
        st["on"] = installed and not st["hidden"]
        return st

    def _apps_space(self, space):
        """The space of an app verb: the home space when `space` is None
        (what the user means by "my tasks"), else the one it names.
        """
        return self.bao_space() if space is None else self._resolve_space(_sid(space))

    def _set_miniapp(self, space, root_id, patch):
        """A `miniapp` value on a sidebar root — the collection's own
        set route (any docs/03-api.md § Built-in collections).
        """
        self._call("post", f"/v1/spaces/{space}/properties/{root_id}/set/{_MINIAPP}",
                   {"patch": patch})

    @staticmethod
    def _last_pos(sidebar):
        """The `miniapp.pos` of the last VISIBLE entry ("" = none): a new
        entry goes after it, as the UI places it.
        """
        return max(((r.get(_MINIAPP) or {}).get("pos") or "" for r in sidebar
                    if not (r.get(_MINIAPP) or {}).get("hidden")), default="")

    def _show_in_sidebar(self, space, object_id, show):
        """An object with no bundle in the sidebar (ADR-008 §6): file it
        under `miniapp`, position it when it has no position, and set
        `hidden`. Never unfiles. → {pos, hidden}.
        """
        sidebar = self._sidebar_rows(space)
        row = next((r for r in sidebar if r.get("id") == object_id), None)
        if row is None:
            self.add_to_collection(space, object_id, _MINIAPP)
        pos = ((row or {}).get(_MINIAPP) or {}).get("pos")
        patch = {"hidden": not show}
        if not (isinstance(pos, str) and pos):
            pos = patch["pos"] = _lexid_after(self._last_pos(sidebar))
        self._set_miniapp(space, object_id, patch)
        return {"pos": pos, "hidden": patch["hidden"]}

    def _place_apps(self, space, usecase_row, rows, show):
        """After a setup, what any-ui's `turnSpaceAppOn` does next: every
        sidebar root the reply names and that has no `miniapp.pos` gets
        one after the last positioned entry (a root without one sorts to
        the HEAD of a list the user arranged); with `show`, the app's own
        root and its direct requirements' are un-hidden (setup installs a
        missing dependency but never resets `hidden`, so a Contacts the
        user hid would stay hidden under a fresh CRM). Best-effort: a
        failed write is a cosmetic gap, never a failed install.
        """
        try:
            sidebar = self._sidebar_rows(space)
        except AnyError:
            return
        by_root = {r.get("id"): r for r in sidebar if r.get("id")}
        last = self._last_pos(sidebar)
        wanted = {usecase_row.get("id"), *(usecase_row.get("requires") or [])}
        for row in rows:
            root = by_root.get(row.get("rootId"))
            if root is None:
                continue    # a type-only bundle: no sidebar entry
            mini = root.get(_MINIAPP) or {}
            patch = {}
            if not (isinstance(mini.get("pos"), str) and mini["pos"]):
                last = _lexid_after(last)
                patch["pos"] = last
            if show and mini.get("hidden") and row.get("usecase") in wanted:
                patch["hidden"] = False
            if not patch:
                continue
            try:
                self._set_miniapp(space, root["id"], patch)
            except AnyError:
                continue
            if "pos" in patch:
                row["pos"] = patch["pos"]
            if "hidden" in patch:
                row["shown"] = True

    def _catalog_handles(self):
        """The handles the catalog's apps bring — types (person, deal, …)
        AND collections (wiki, contact, …) — reserved: a user definition
        of either kind may not take one. One read per run; a server
        without a catalog reserves nothing.
        """
        try:
            usecases = self._catalog_usecases()
        except AnyError:
            return set()
        out = set()
        for u in usecases:
            for b in u.get("bundles") or []:
                for slot in ("type", "collection"):
                    xk = (b.get(slot) or {}).get("xKey")
                    if xk:
                        out.add(xk)
        return out

    def _usecase_of_bundle(self, bundle_id):
        for u in self._catalog_usecases():
            for b in u.get("bundles") or []:
                if b.get("id") == bundle_id:
                    return u, b
        return None, None

    def _app_row(self, space, r):
        """One `list_apps` row from a raw sidebar row."""
        anyg = r.get("any") or {}
        mini = r.get(_MINIAPP) or {}
        bundle = mini.get("bundle")
        kind = "builtin" if bundle else "pinned"
        if not bundle and self._dexify(space, anyg.get("type")) == _APPLET_TYPE:
            kind = "applet"
        row = {"name": anyg.get("name"), "kind": kind, "rootId": r.get("id"),
               "description": anyg.get("description") or "",
               "hidden": bool(mini.get("hidden")), "pinned": not bundle}
        if r.get("id") and self._is_space_id(space):
            row = {"link": self._def_link(space, r["id"]), **row}
        if bundle:
            row["bundleId"] = bundle
            u, b = self._usecase_of_bundle(bundle)
            if u:
                row["usecase"] = u.get("id")
                row["description"] = (row["description"] or b.get("description")
                                      or u.get("description") or "")
        return row

    @_public('getter')
    def list_apps(self, space):
        """The mini apps a space has — what shows in its sidebar.

        Returns [{link, name, kind, bundleId?, rootId, usecase?,
        description, hidden, pinned}], in sidebar order. `link` is the
        only linkable field: link an app in a reply with it, never with
        `rootId` or `bundleId`.

        `kind`: "builtin" = an app of the server's catalog (wiki, tasks,
        contacts, …; `bundleId` is its install), "applet" = a custom
        mini app you wrote (`applet@v1` reads and changes it), "pinned"
        = any other object the user put in the sidebar. `pinned` is True
        for every row without a bundle. The user calls the first two
        "mini apps". `name` is the title the user sees; `description` is
        the object's own, else the catalog's.
        Never assume a wiki or contacts exists — read this. What one of
        them is and how it is used: `describe_app`. To offer more,
        `list_available_apps`; to install, `setup_app`.
        """
        return [self._app_row(space, r) for r in self._sidebar_rows(space)]

    def _data_model(self, usecase_row, registry):
        """What a usecase's bundles declare: {"types"?: {xKey: [property
        xKey]}, "collections"?: {…}}. Of a bundle and the one it
        supersedes only one can be in a space: the installed one, else
        the newer.
        """
        bundles = [b for b in usecase_row.get("bundles") or [] if isinstance(b, dict)]
        superseded = {i for b in bundles for i in self._bundle_ids(b)[1:]}
        out = {}
        for b in bundles:
            older = self._bundle_ids(b)[1:]
            if b.get("id") not in registry and (
                    b.get("id") in superseded or any(i in registry for i in older)):
                continue
            for slot in ("type", "collection"):
                d = b.get(slot) or {}
                if d.get("xKey"):
                    out.setdefault(slot + "s", {})[d["xKey"]] = [
                        p.get("xKey") or _slugify_xkey(p.get("name") or "")
                        for p in d.get("properties") or []]
        return out

    def _find_app(self, space, app, sidebar):
        """(sidebar row | None, usecase row | None) that `app` names: a
        root id, then a usecase id, then a name, then a short root id.
        """
        row = next((r for r in sidebar if r.get("id") == app), None)
        if row is not None:
            return row, None
        usecases = self._catalog_usecases()
        u = next((u for u in usecases if u.get("id") == app), None)
        if u is not None:
            return None, u

        def named(rows, name_of):
            hits = [r for r in rows if name_of(r) == app]
            return hits or [r for r in rows
                            if (name_of(r) or "").casefold() == app.casefold()]
        hits = named(sidebar, lambda r: (r.get("any") or {}).get("name"))
        if len(hits) > 1:
            raise ValueError(
                f'{len(hits)} entries of the sidebar are named "{app}": '
                + ", ".join(str(r.get("id")) for r in hits) + " — pass the root id")
        if hits:
            return hits[0], None
        hits = named(usecases, lambda u: u.get("name"))
        if hits:
            return None, hits[0]
        if self._is_short_object_id(app):   # ADR-035 §5
            head = "bafyrei" + app.removeprefix("bafyrei")
            hits = [r for r in sidebar if (r.get("id") or "").startswith(head)]
            if len(hits) == 1:
                return hits[0], None
        return None, None

    @_public('getter')
    def describe_app(self, space, app):
        """What one mini app is and how the user uses it — read it before you explain or fill one.

        `app` is a root id (`list_apps`), a usecase id
        (`list_available_apps`; it need not be installed) or a name; a
        custom mini app that is not in the sidebar is found too. Returns
        {name, kind, rootId?, usecase?, description, guide, dataModel?,
        descriptionStale?}. `kind` is as in `list_apps`. `guide` is the
        catalog's markdown about the app, its screens and main flows
        ("" = none). `dataModel` is what the app declares: {"types"?:
        {xKey: [property xKey]}, "collections"?: {…}}. For an "applet"
        `description` holds all of that, and `descriptionStale` True =
        its source changed since the description was written: read the
        source before you rely on it.
        """
        if not isinstance(app, str) or not app.strip():
            raise ValueError("describe_app: `app` is a root id, a usecase id or a name")
        app = _object_id_of(app.strip())
        sidebar = self._sidebar_rows(space)
        row, u = self._find_app(space, app, sidebar)
        if row is None and u is None:
            info = None
            if any(t.get("xKey") == _APPLET_TYPE for t in self._catalog(space)["rows"]):
                info = use("applet@v1")._describe(space, app)  # noqa: F821 - guest global
            if info is None:
                known = [(r.get("any") or {}).get("name") for r in sidebar] + [
                    x.get("id") for x in self._catalog_usecases()]
                raise AnyError(404, "app.not_found",
                               f'no mini app "{app}" in this space or the catalog; known: '
                               + ", ".join(sorted({n for n in known if n})))
            return {"name": info["title"], "kind": "applet", "rootId": info["id"],
                    "description": info["description"], "guide": "",
                    "descriptionStale": info["descriptionStale"]}
        registry = None
        if row is None:
            registry = self._registry(space)
            root = self._app_state(u, registry, sidebar)["rootId"]
            row = next((r for r in sidebar if root and r.get("id") == root), None)
        if row is None:
            out = {"name": u.get("name"), "kind": "builtin", "usecase": u.get("id"),
                   "description": u.get("description") or "", "guide": u.get("guide") or ""}
        else:
            entry = self._app_row(space, row)
            out = {k: entry[k] for k in ("name", "kind", "rootId", "usecase", "description")
                   if k in entry}
            out["guide"] = ""
            if entry["kind"] == "applet":
                info = use("applet@v1")._describe(space, row["id"])  # noqa: F821
                if info:
                    out["descriptionStale"] = info["descriptionStale"]
                return out
            if "usecase" in entry:
                u = self._usecase_row(entry["usecase"])
                out["guide"] = u.get("guide") or ""
        if u is not None:
            model = self._data_model(u, self._registry(space) if registry is None else registry)
            if model:
                out["dataModel"] = model
        return out

    @_public('getter', scoped=False)
    def list_available_apps(self, space=None):
        """The mini app catalog, with what a space has and shows (default: the home space).

        Leave `space` out for the home space — what the user sees at the
        root of the sidebar and calls "my tasks" or just "tasks", never
        a space; name another space when the user means that one.
        Returns [{link?, usecase, name, description, requires, kind,
        installed, on, rootId?, hidden?}]. `link` (an installed app only)
        is the only linkable field — never link `rootId`; an app that is
        not installed has nothing to link. `kind` is "app" (it has a
        sidebar entry, a Mini apps tile) or "building-block" (people,
        contact, …: definitions an app pulls in, never a tile).
        `installed` = the registry has it (an older generation counts);
        `on` = it is showing — installed and its sidebar root not hidden;
        `hidden` True = the user hid it in the UI (the install stays;
        `setup_app` brings it back). `setup_app(usecase)` adds one,
        dependencies too; the user removes one (`remove_app` says how);
        `describe_app(space, usecase)` is the guide to one.
        """
        space = self._apps_space(space)
        registry = self._registry(space)
        sidebar = self._sidebar_rows(space)
        out = []
        for u in self._catalog_usecases():
            st = self._app_state(u, registry, sidebar)
            row = {"usecase": u.get("id"), "name": u.get("name"),
                   "description": u.get("description") or "",
                   "requires": list(u.get("requires") or []),
                   "kind": "app" if self._sidebar_bundle(u) else "building-block",
                   "installed": st["installed"], "on": st["on"]}
            if st["rootId"]:
                row["rootId"] = st["rootId"]
                if self._is_space_id(space):
                    row = {"link": self._def_link(space, st["rootId"]), **row}
            if st["hidden"]:
                row["hidden"] = True
            out.append(row)
        return out

    @_public('mutator', scoped=False)
    def setup_app(self, usecase, space=None, show=True):
        """Add a catalog mini app to a space (default: the home space), dependencies first.

        The user asking for the app ("add tasks", "I want contacts") is
        the yes; when it is your own idea, offer first. Leave `space` out
        for the home space — the root of the user's sidebar, which they
        never call a space; pass the space the user names, or the one
        they are in when they ask for the app there. Returns [{link,
        usecase, bundleId, rootId, installed, typeId?, collectionId?,
        xKey?, properties?, pos?, shown?}] (`link` is the only linkable
        field: the row's root object, the app itself on the row of its
        sidebar bundle) — a bundle declares
        a TYPE (what its objects are: profile, deal, journal) or a COLLECTION
        (what objects are filed under: wiki, person, contact, organization,
        investor). A contact is a `profile` filed under `contact`; write with
        the returned xKeys, never guessed ones. `properties` is that
        definition's xKey → propId map. Idempotent: run it again and
        everything adopts. What the UI's Add does, too: a new sidebar root
        is placed at the end of the sidebar (`pos`), and the app (plus its
        direct requirements) is un-hidden when the user had hidden it
        (`shown`) — `show=False` only installs the definitions.
        """
        space = self._apps_space(space)
        u = self._usecase_row(usecase)
        r = self._call("post", f"/v1/catalog/{usecase}/setup", {"spaceId": space})
        self._cat_invalidate(space)
        out = []
        for b in r.get("bundles") or []:
            row = {"usecase": b.get("usecase"), "bundleId": b.get("id"),
                   "rootId": (b.get("bundle") or {}).get("rootId"),
                   "installed": bool(b.get("installed"))}
            if b.get("typeId"):
                row["typeId"] = b["typeId"]
            if b.get("collectionId"):
                row["collectionId"] = b["collectionId"]
            if b.get("properties"):
                row["properties"] = b["properties"]
            out.append(row)
        by_id = self._catalog(space)["by_id"] if out else {}
        for row in out:
            d = by_id.get(row.get("typeId") or row.get("collectionId") or "")
            if d and d.get("xKey"):
                row["xKey"] = d["xKey"]
        self._place_apps(space, u, out, show)
        if self._is_space_id(space):
            out = [{"link": self._def_link(space, row["rootId"]), **row}
                   if row.get("rootId") else row for row in out]
        return out

    @_public('getter', scoped=False)
    def remove_app(self, usecase, space=None):
        """Removing an app is the user's, in the UI — this writes nothing: it tells you what to say.

        Returns {usecase, name, on, how}: `how` is the steps for the user
        in that space (leave `space` out for the home space). The UI hides the
        app; the install, its types and its objects stay, and Add brings it back whole. There is no
        uninstall. Never hide, unfile or delete an app's root yourself:
        "remove / hide / turn off <app>" means telling the user `how`.
        `on` False = it is not showing already.
        """
        space = self._apps_space(space)
        u = self._usecase_row(usecase)
        st = self._app_state(u, self._registry(space), self._sidebar_rows(space))
        name = u.get("name") or usecase
        if space == self._bao_space:
            where, path = "Agent space settings", "Agent ▸ Space settings"
        else:
            label = next((r.get("name") for r in self._spaces() if r.get("id") == space),
                         None) or "that"
            where, path = f"the settings of the {label} space", f"{label} ▸ Space settings"
        how = (f"In the sidebar, right-click on {name} mini app and press Hide. Or you "
               f"can also do it in {where}. The app's content stays, and "
               f"you can add it back in {where}.")
        if self._sidebar_bundle(u) is None:
            how = (f"{name} is a building block other apps use, not a tile in the UI: "
                   "it has no remove. Hide the app that uses it instead "
                   f"({path} ▸ Mini apps ▸ Hide).")
        return {"usecase": usecase, "name": name, "on": st["on"], "how": how}

    # --- agent memory (write path; reads go through /query on the brain) --------
    def _ensure_store(self, space, xkey, name, datasets, listed=False, icon=None):
        """Lazily provision a guest-owned agent store (ADR-017 §1,
        ADR-027 §2): ensure the bodiless user type by xKey + one part
        per dataset draft. Hidden unless `listed` (the brain): a listed
        store is minted without `hidden`, and `hidden: false` is healed
        onto a row an older writer minted hidden — the `program` /
        `agent_skill` precedent (ADR-029 §7). Idempotent; the dataset
        ensure reconciles mutable search.* leaves. Cached per run →
        {key: collection}; a mint or heal lands in `_minted_stores`.
        """
        key = (space, xkey)
        if key in self._ensured_stores:
            return self._ensured_stores[key]
        decl = {"name": name, "xKey": xkey, "body": False}
        if not listed:
            decl["hidden"] = True
        if icon is not None:
            decl["icon"] = icon
        self._quiet_defs += 1   # bao's own store: no Main Context nudge
        try:
            made = self.create_type(space, decl)
        finally:
            self._quiet_defs -= 1
        if made["created"]:
            self._minted_stores.add(key)
        elif listed:
            row = self._catalog(space)["by_id"].get(made["typeId"]) or {}
            if row.get("hidden") is True:
                self._call("patch", f"/v1/spaces/{space}/types/{made['typeId']}",
                           {"hidden": False})
                self._cat_invalidate(space)
                self._ensure_collections_app(space)
                self._minted_stores.add(key)
        colls = {}
        for d in datasets:
            colls[d["key"]] = self.create_dataset(space, xkey, d)["collection"]
        self._ensured_stores[key] = colls
        return colls

    @_public('getter', scoped=False)
    def get_skill(self, name):
        # ADR-009 §3
        """A skill's markdown body by name — read it before you plan, then follow it.

        On-demand skills ride `## Skills` as one line each;
        this is how their body is read. Looks in the bao space first (a
        skill of your own shadows a shipped one), then the agent repo,
        then the connectors repo; a blank body never shadows. An unknown
        name raises LookupError listing the known skills.
        """
        spaces = self._skill_spaces()
        for space in spaces:
            body = self._skill_body(space, name)
            if body is not None:
                return body
        known = sorted({n for sp in spaces for n, _ in self._skills_of(sp)
                        if not n.startswith("_")})
        raise LookupError(f"no skill named {name!r}; known: {', '.join(known)}")

    @_public('mutator', scoped=False)
    def create_skill(self, name, markdown, description=None):
        """Save a skill of your own — a playbook to reuse → {objectId}.

        For "remember how we do X", "make this a checklist", "capture this
        workflow". It lands in the bao space as an `agent_skill` object and
        joins the `## Skills` index from the next turn as its name plus
        `description` (else the body's first sentence) — so make that line
        say WHEN it applies, in the user's words ('when the user says
        "status"'), never the steps: a description that reads like the
        whole instruction gets acted on without get_skill(name).

        - `name` reads like a task ("review-pr", "plan-weekly-sync"), not a
          noun. A leading `_` is refused (those are the deploy-managed
          system skills), and so is a name you already have; a name a
          shipped skill uses is allowed and shadows it on purpose.
        - `markdown` is the body: the steps, not a wiki page — it is a
          prompt read whenever the skill applies. Keep it under ~3.5KB so
          one get_skill() returns it whole.
        - Edit it later on the returned objectId in baoSpaceConfig:
          edit_markdown (surgical, all-or-nothing — never get→replace→put),
          append_markdown to add a step, put_markdown only to rewrite it.

        The `_`-prefixed skills are the system skills, composed into every
        prompt and overwritten on each deploy. `_soul` is your identity:
        to change who you are, the user edits a `_soul` skill of their own
        in the working space (it shadows the shipped one; a blank body
        does not).
        """
        name = (name or "").strip() if isinstance(name, str) else ""
        if not name:
            raise ValueError("create_skill: name is required")
        if name.startswith("_"):
            raise ValueError(
                f"create_skill: {name!r} — a leading '_' marks the deploy-managed "
                "system skills; pick a task-like name such as 'review-pr'")
        space = self.bao_space()
        if any(n == name for n, _ in self._skills_of(space)):
            raise ValueError(
                f"create_skill: you already have a skill named {name!r} — edit it "
                "with edit_markdown / append_markdown instead")
        if not any((t.get("xKey") or t.get("key")) == "agent_skill"
                   for t in self.list_types(space)):
            # the shape deploy mints in the overlays (deploy.rs skill_schema)
            self._quiet_defs += 1   # bao's own store: no Main Context nudge
            try:
                self.create_type(space, {"name": "Agent Skill", "xKey": "agent_skill",
                                         "icon": {"glyph": "sparkles"},
                                         "properties": [{"name": "Name", "xKey": "name",
                                                         "kind": "string"}]})
            finally:
                self._quiet_defs -= 1
        props = {"name": name}
        if description:
            props["description"] = description
        res = self.create_object(space, {"type": "agent_skill",
                                         "initialProperties": {"any": props,
                                                               "agent_skill": {"name": name}},
                                         "markdown": markdown or ""})
        return {"objectId": res["objectId"]}

    def _skill_spaces(self):
        """get_skill's lookup order: the bao space, then the overlays the
        runtime wires as `overlays.aliases` — agent, then connectors.
        """
        order = [self._bao_space]
        try:
            aliases = effect("runtime.get", {"key": "overlays.aliases"})["value"] or {}  # noqa: F821
        except Exception:  # noqa: BLE001 - a run without overlays
            aliases = {}
        order += [aliases.get("agent"), aliases.get("connectors")]
        out = []
        for sp in order:
            if sp and sp not in out:
                out.append(sp)
        return out

    def _skills_of(self, space):
        """[(name, objectId)] of the agent_skill objects in one space —
        [] when the space has no skill type.
        """
        if not any((t.get("xKey") or t.get("key")) == "agent_skill"
                   for t in self.list_types(space)):
            return []
        return [((o.get("any") or {}).get("name") or "", o["id"])
                for o in self.query_objects(space, filter={"any.type": "agent_skill"})]

    def _skill_body(self, space, name):
        for n, oid in self._skills_of(space):
            if n == name:
                body = self.get_markdown(space, oid) or ""
                return body if body.strip() else None
        return None

    @_public('getter', scoped=False, listed=False)
    def bao_space(self):
        """The bao space id — memory's only home (ADR-017 §0).

        Wired by the runtime (serve; `run --from-space` or a `bao.space` config
        key); raises when this run has none.
        """
        if not self._bao_space:
            raise ValueError(
                "no bao space wired for this run (runtime.get bao.space): "
                "memory lives in the bao space only — serve, or "
                "`anyrt run --from-space`")
        return self._bao_space

    @_public('getter', scoped=False)
    def get_brain(self):
        # ADR-017 §0
        """The brain object hosting agent_memory_items → {objectId}.

        It is the bao space's `bao/v1` bundle's `bao/brain/v1` child, with
        the `agent_brain` type + datasets ensured lazily (guest-owned
        store). `{objectId}` — deterministic, no create race. Memory has ONE
        home: the bao space (`bao_space()`); there is no per-space brain, facts
        about a space go in `context`/`tags`. The type is LISTED and the
        object named (ADR-027 §2): a client shows the memory records.
        """
        space = self.bao_space()
        key = (space, "agent_brain")
        self._ensure_store(space, "agent_brain", "Agent Brain",
                           [_MEM_DATASET, _JOB_STATE_DATASET,
                            _ROI_DATASET], listed=True,
                           icon={"glyph": "brain"})
        child = self.bundle_child(space, _BAO_BUNDLE, "bao/brain/v1", "agent_brain")
        if key in self._minted_stores:
            # once per account: on the mint, or on the heal of a hidden row
            self.update_object(space, child["objectId"], {"name": _BRAIN_NAME})
            self._minted_stores.discard(key)
        return child

    @_public('getter', listed=False)
    def collection(self, space, type_key, dataset_key):
        """The storage collection a type's dataset lives in (`<typeId>_<key>`).

        For callers that address the wire themselves — every any@v1 call already
        takes the key. None when the type declares no such dataset.
        """
        tid = self._resolve_type_or_raise(space, type_key)
        return next((d.get("collection") for d in self._datasets_of(space, tid)
                     if d.get("key") == dataset_key), None)

    @_public('mutator', scoped=False, listed=False, label="Saving a memory")
    def create_memory(self, fields):
        """Create a memory item (category + context required) in the brain.

        Memory's only home is the bao space's brain.

        Writes the brain child's agent_memory_items dataset. Returns
        ModifyResult — recordIds[0] is the item id. Fields:
        `{fromAgent?, category, context, body?, tags?, entities?,
        keywords?, confidence?, importance?, salience?, validFrom?,
        edges?, chatId?, source?, provenance?}` — `source` is a
        lowercase slug ("extraction", "user", …), `provenance` exactly
        `{fromSeq}`; both create-only (not evolvable). Stray keys
        raise. Scoring defaults when absent: confidence 5, importance
        5, salience 10, accessCount 0, validFrom now. `validFrom` is an
        instant — `instant(seconds)` (ADR-019 §2). `chatId` defaults to
        the chat the loop is answering in (`_answering_in`); a cron
        writer passes its own, a store-wide sweep leaves it empty.
        """
        f = dict(fields or {})
        if "chatId" not in f and _ANSWERING is not None:
            f["chatId"] = _ANSWERING[1]
        allowed = set(_MEM_MUTABLE) | set(_MEM_CREATE_ONLY)
        unknown = sorted(set(f) - allowed)
        if unknown:
            raise AnyError(400, "request.unknown_field",
                           f"unknown memory fields {unknown}; accepted: "
                           f"{sorted(allowed)}")
        for req in ("category", "context"):
            if not (isinstance(f.get(req), str) and f[req].strip()):
                raise AnyError(400, "request.missing_field",
                               f"{req} required (non-empty string)")
        self._mem_check_ranges(f)
        f.setdefault("confidence", 5)
        f.setdefault("importance", 5)
        f.setdefault("salience", 10)
        f.setdefault("accessCount", 0)
        f.setdefault("validFrom", instant(now()))  # noqa: F821 - guest globals
        if not _is_instant(f["validFrom"]):
            raise AnyError(400, "request.invalid_field",
                           "validFrom must be an instant — instant(seconds) "
                           "(ADR-019 §2)")
        brain = self.get_brain()["objectId"]
        ops = [{"type": "$set", "path": k, "value": v} for k, v in f.items()]
        return self.modify(self.bao_space(), {
            "objectId": brain, "dataset": "agent_memory_items",
            "records": [{"id": "", "upsert": True, "ops": ops}]})

    @_public('mutator', scoped=False, listed=False)
    def evolve_memory(self, item_id, fields):
        """Evolve a memory item's mutable fields (author-only).

        modifiedAt is bumped by its stamp on apply. Mutable allow-list
        exactly `{salience, accessCount, confidence, importance,
        context, body, tags, edges}` — anything else (including
        source/provenance) raises; the declaration enforces the same
        for other identities.
        """
        f = dict(fields or {})
        unknown = sorted(set(f) - set(_MEM_MUTABLE))
        if unknown:
            raise AnyError(400, "request.unknown_field",
                           f"not evolvable: {unknown}; mutable: "
                           f"{sorted(_MEM_MUTABLE)}")
        if "context" in f and not (isinstance(f["context"], str)
                                   and f["context"].strip()):
            raise AnyError(400, "request.invalid_field",
                           "context must stay a non-empty string")
        self._mem_check_ranges(f)
        brain = self.get_brain()["objectId"]
        ops = [{"type": "$set", "path": k, "value": v} for k, v in f.items()]
        return self.modify(self.bao_space(), {
            "objectId": brain, "dataset": "agent_memory_items",
            "records": [{"id": item_id, "ops": ops}]})

    @_public('mutator', scoped=False, listed=False)
    def delete_memory(self, item_id):
        """Delete a memory item by id (author-only).

        The dataset's deleteBy gate.
        """
        brain = self.get_brain()["objectId"]
        return self.delete_records(self.bao_space(), brain,
                                   "agent_memory_items", [item_id])

    @staticmethod
    def _mem_check_ranges(f):
        for k, lo, hi in (("confidence", 0, 10), ("salience", 0, 10),
                          ("importance", 1, 10)):
            if k in f:
                v = f[k]
                if not isinstance(v, (int, float)) or not lo <= v <= hi:
                    raise AnyError(400, "request.invalid_field",
                                   f"{k} must be a number in {lo}..{hi}")
        if "accessCount" in f:
            v = f["accessCount"]
            if not isinstance(v, (int, float)) or v < 0:
                raise AnyError(400, "request.invalid_field",
                               "accessCount must be a number >= 0")

    # --- files (files v2; ADR-020 §2) -----------------------------------------
    @staticmethod
    def _parse_file_link(link):
        """(spaceId, fileId, query) from an `any://f/<sid>/<fid>[?…]` link."""
        link, _, query = link.partition("?")
        parts = link[len("any://f/"):].split("/")
        if len(parts) != 2 or not all(parts):
            raise AnyError(400, "request.invalid_field",
                           f"malformed file link {link!r} (any://f/<spaceId>/<fileId>)")
        return parts[0], parts[1], query

    def _file_target(self, fn, first, second):
        """(spaceId, fileId, query) for the file functions' three forms:
        `fn(link)`, `fn(spaceConfig, fileId)`, `fn(spaceConfig, link)`.
        A FileInfo / attachment dict stands in for the link. Anything
        else is a TypeError naming the forms; a link whose space is not
        the given one is refused rather than silently rerouted.
        """
        forms = (f"{fn}(link) | {fn}(spaceConfig, fileId) | {fn}(spaceConfig, link)"
                 " — link is any://f/<spaceId>/<fileId>")
        if isinstance(second, dict):
            second = (second.get("uri") or second.get("link")
                      or second.get("fileId") or second.get("id"))
        if second is None:
            if isinstance(first, dict):
                first = first.get("uri") or first.get("link")
            if not isinstance(first, str) or not first.startswith("any://f/"):
                raise TypeError(
                    f"{fn}({first!r}): one argument must be a file link; forms: {forms}")
            return self._parse_file_link(first)
        if not isinstance(second, str) or not second:
            raise TypeError(
                f"{fn}: file must be a fileId or a file link, got {second!r}; forms: {forms}")
        if second.startswith("any://") and not second.startswith("any://f/"):
            raise TypeError(
                f"{fn}: {second!r} is not a file link; forms: {forms}")
        if second.startswith("any://f/"):
            sid, fid, query = self._parse_file_link(second)
            space = self._resolve_space(_sid(first))
            if sid != space:
                raise AnyError(400, "request.invalid_field",
                               f"link {second!r} is in space {sid}, not the given {space}: "
                               f"pass just the link, or the matching space")
            return sid, fid, query
        fid, _, query = second.partition("?")
        if "/" in fid or not fid:
            raise TypeError(f"{fn}: {second!r} is not a fileId; forms: {forms}")
        return self._resolve_space(_sid(first)), fid, query

    @_public('getter', label="Reading the files of {object} in {space}")
    def list_files(self, space, object_id=None):
        """Files in the space → [{fileId, objectId, name, mime, size, …}].

        `object_id` narrows to one object's attachments. Files are addressed
        `any://f/<spaceId>/<fileId>` (chat attachments arrive as such lines);
        read one with file_content / llm.read, add one with attach_file.
        """
        q = f"?objectId={object_id}" if object_id else ""
        return self._call("get", f"/v1/spaces/{space}/files{q}").get("files", [])

    @_public('getter', label="Reading the file rows of {object} in {space}")
    def query_files(self, space, object_id, **opts):
        """One object's file rows, filtered and sorted → [{id, rootCid, size, objectId}].

        The windowed read for an object with MANY files: `opts` are
        filter / sort / limit / offset over the row fields (`size`,
        `id`). The rows carry no name and no mime: list_files has
        those. An object with no file yet reads as [].
        """
        body = {k: v for k, v in opts.items() if v is not None}
        try:
            r = self._call("post", f"/v1/spaces/{space}/objects/{object_id}/files/query",
                           body)
        except AnyError as e:
            if e.status == 404 and e.code == "file.not_found":
                return []
            raise
        return r.get("records", [])

    @_public('getter')
    def file_stats(self, space):
        """Backup counts of the space's files → {total, durable, inflight, limited, planRequired}.

        `durable` = safe on the network; `inflight` = the upload
        still runs; `limited` = the upload waits because the
        account's storage is full (see account_limits);
        `planRequired` = the upload waits because the account has no
        sync plan, and resumes when it gets one.
        """
        return self._call("get", f"/v1/spaces/{space}/files/stats")

    @_public('getter', scoped=False)
    def file_info(self, link, file=None):
        """One file's facts and backup state, no bytes → FileInfo + `uri` + `state`.

        {fileId, objectId, name?, mime?, size, durable, cached,
        state, attempts?, lastErr?}. `state`: durable / inflight /
        limited / plan_required (see file_stats); `cached` = the bytes are on this
        device. Forms as file_content: `file_info(link)` or
        `file_info(spaceConfig, fileId)`. Check it before you tell
        the user that an upload is safe, or when a download answers
        409 file.not_available.
        """
        space, file_id, _ = self._file_target("file_info", link, file)
        info = dict(self._call("get", f"/v1/spaces/{space}/files/{file_id}"))
        st = self._call("get", f"/v1/spaces/{space}/files/{file_id}/status")
        info.update({k: st[k] for k in ("state", "cached", "attempts", "lastErr")
                     if k in st})
        info["uri"] = f"any://f/{space}/{info.get('fileId') or file_id}"
        return info

    def _file_op(self, fn, op, link, file):
        space, file_id, _ = self._file_target(fn, link, file)
        return self._call("post", f"/v1/spaces/{space}/files/{file_id}/{op}")

    @_public('mutator', scoped=False)
    def pin_file(self, link, file=None):
        """Fetch a file's bytes to this device in the background; returns {} (wire: 204).

        For a file that must open offline or fast later. file_info's
        `cached` turns True when the fetch is done.
        """
        return self._file_op("pin_file", "pin", link, file)

    @_public('mutator', scoped=False)
    def offload_file(self, link, file=None):
        """Drop a file's bytes from this device and keep the file; returns {} (wire: 204).

        Frees local disk; the file stays in the space and downloads
        again on the next read. Refused while this device holds the
        only copy: 409 file.not_durable.
        """
        return self._file_op("offload_file", "offload", link, file)

    @_public('mutator', scoped=False)
    def retry_file(self, link, file=None):
        """Run a file's waiting upload or fetch now; returns {} (wire: 204).

        For a file that file_info shows as inflight or limited with
        a `lastErr`, after the cause is gone (network back, storage
        freed).
        """
        return self._file_op("retry_file", "retry", link, file)

    @_public('getter', scoped=False)
    def file_content(self, link, file=None):
        # ADR-026 §5
        """The file as a Blob → {fileId, mime, size, blob}.

        `file_content(link)` with the `any://f/<spaceId>/<fileId>` link (a
        chat `[attachment …]` line, attach_file's `uri`; `?variant=thumb`
        passes through). Also `file_content(spaceConfig, fileId)` and
        `file_content(spaceConfig, link)` — the link's space must be that
        space. `blob` is a handle, zero bytes in the cell: pass it to
        `llm.read`, a File part, `attach_file`, an http `body=`;
        `bytes(blob)` / `blob.text()` pull the payload in only when you must.
        """
        space, file_id, query = self._file_target("file_content", link, file)
        url = self._base + f"/v1/spaces/{space}/files/{file_id}/content"
        if query:
            url += "?" + query
        reply = effect("http.get", {"url": url})  # noqa: F821
        body = reply.get("body")
        if reply["status"] >= 400:
            try:
                data = json.loads(body) if isinstance(body, str) and body else {}
            except ValueError:
                data = {}
            err = data.get("error", {}) if isinstance(data, dict) else {}
            raise AnyError(reply["status"], err.get("code", "unknown"),
                           err.get("message", ""), err.get("details"))
        mime = (reply.get("headers") or {}).get("content-type", "application/octet-stream")
        mime = mime.split(";", 1)[0].strip()
        # a text/* file comes back as text (ADR-026 §3) — still a handle
        b = (Blob.from_ref(body) if Blob.is_ref(body)  # noqa: F821 - guest globals
             else blob.from_bytes(body or "", mime))  # noqa: F821
        return {"fileId": file_id, "mime": b.mime, "size": b.size, "blob": b}

    @_public('mutator', label="Attaching “{name}” to {object} in {space}")
    def attach_file(self, space, object_id, name, data, mime=None):
        # ADR-026 §5
        """Attach a file to an object → FileInfo + `uri` (any://f/…).

        The write half. `data`: a Blob (an `http.get(...).blob`,
        `file_content(...)["blob"]`, a `tempfile` writer's `.blob`) or
        `bytes`/`str` (wrapped into one); `mime` defaults to the Blob's. One raw
        upload — the host streams the bytes, the trace keeps the ref. Returns
        the server's FileInfo plus `uri` (`any://f/<sid>/<fileId>`) — THE file
        link: paste it verbatim into markdown (`![alt](<uri>)` — the editor
        renders images from any://f/ links only; `[name](<uri>)` for a download)
        or into `chat_send` attachments. Never compose a file link yourself: its
        space segment is the space ID, and a NAME there (`any://f/ta/…`) is a
        dead link. There is no file without an object: to "create a file", pick
        or create the object it belongs to first.
        """
        b = data if isinstance(data, Blob) else blob.of(data)  # noqa: F821 - guest globals
        if not isinstance(data, Blob) and mime:  # noqa: F821
            b = blob.from_bytes(bytes(b), mime)  # noqa: F821
        mime = mime or b.mime
        url = (self._base + f"/v1/spaces/{space}/objects/{object_id}/files"
               f"?name={_urlquote(name)}")
        reply = effect("http.post", {"url": url, "body": b,  # noqa: F821 - guest global
                                     "headers": {"Content-Type": mime}})
        raw = reply.get("body") or ""
        if reply["status"] >= 400:
            try:
                data = json.loads(raw) if isinstance(raw, str) and raw else {}
            except ValueError:
                data = {}
            err = data.get("error", {}) if isinstance(data, dict) else {}
            raise AnyError(reply["status"], err.get("code", "unknown"),
                           err.get("message", ""), err.get("details"))
        info = json.loads(raw) if isinstance(raw, str) and raw else {}
        if info.get("fileId"):
            info["uri"] = f"any://f/{space}/{info['fileId']}"
        return info

    @_public('mutator', scoped=False)
    def delete_file(self, link, file=None):
        """Delete a file for every member of the space; returns {} (wire: 204).

        `delete_file(link)` with the `any://f/<spaceId>/<fileId>` link; also
        `delete_file(spaceConfig, fileId)` and `delete_file(spaceConfig, link)`
        (the link's space must be that space). Permanent, no bin: the payload
        row goes in one synced change and the file leaves the object's
        attachments on every device; a variant goes with its original. The
        object itself stays — a file is an attachment, so to drop one file
        use this; to drop the whole page trash() the object. A link still
        pointing at the file is dead after this: edit the markdown that
        embeds it. Already gone → 404 file.not_found. Confirm the id with
        list_files before deleting.
        """
        space, file_id, _ = self._file_target("delete_file", link, file)
        return self._call("delete", f"/v1/spaces/{space}/files/{file_id}")


def _urlquote(s):
    """Percent-encode one query value (RFC 3986 unreserved kept)."""
    out = []
    for ch in str(s).encode("utf-8"):
        c = chr(ch)
        if c.isalnum() and ch < 128 or c in "-._~":
            out.append(c)
        else:
            out.append(f"%{ch:02X}")
    return "".join(out)


# --- flat module surface (ADR-010 §8) ----------------------------------------
# One private _Client instance carries the connection + per-space xKey
# catalog caches; the public API is module functions (describe() lists
# module functions only), GENERATED at the end of this file from the
# @_public-marked methods — one definition per method, its docstring on
# the code. Internal self.<method> calls stay unspanned (no nested spans,
# no mock interception of a facade's own queries).

_instance = None
# (space id, chat id) of the chat the running toolcaller answers in — set
# by its cell prelude; chat_send refuses a final post there (the loop
# posts the reply itself, a second one duplicates it)
_ANSWERING = None


def _answering_in(space, chat_id):
    global _ANSWERING
    _ANSWERING = (space, chat_id)


def _agent_name(fallback=None):
    """The agent's name (ADR-006 §3). Bridge (2027-01-01): a runtime
    that does not serve `agent.name` gets `fallback`, else "bao".
    """
    try:
        return effect("runtime.get", {"key": "agent.name"})["value"]  # noqa: F821
    except Exception as e:
        if not str(e).startswith("KeyError"):
            raise   # a failed config read stays loud
        return fallback or "bao"


def _post_reply(space, chat_id, body):
    """The loop's own reply post: the one sender the guard lets through."""
    return _c()._post_message(space, chat_id, body)


def _c():
    global _instance
    if _instance is None:
        base = effect("runtime.get", {"key": "any.base_url"})["value"]  # noqa: F821
        try:   # absent in a run without a bao space (memory is then off)
            bao = effect("runtime.get", {"key": "bao.space"})["value"]  # noqa: F821
        except Exception:  # noqa: BLE001 - the effect's KeyError, whatever its class
            bao = None
        _instance = _Client(base, bao)
    return _instance


def _sid(sc):
    # Shape guard only — string content (id vs name) is judged by
    # _resolve_space against the live space list, so names may carry
    # whitespace. Rejected here: what cannot be a space ref at all.
    if isinstance(sc, str) and sc.strip():
        return sc
    if isinstance(sc, dict):
        sid = sc.get("spaceId") or sc.get("id")
        if isinstance(sid, str) and sid:
            return sid
    if sc is None:
        raise TypeError(
            "spaceConfig is None — currentUserSpace is None when the message "
            "carried no view. Pass the space by NAME (\"Garden\") or id; "
            "c.list_spaces() lists them.")
    raise TypeError(
        "spaceConfig (the FIRST argument) must name a space: a space "
        "NAME or id string, a list_spaces() row, or a bound cell global "
        f"(currentUserSpace, baoSpaceConfig) — got {sc!r}"[:300])


def _space(sc):
    return _c()._resolve_space(_sid(sc))


# `_`-private (hidden from the tool inventory, ADR-010 §1): dataset
# DECLARATION is program plumbing — a program that owns a store ensures
# its type + datasets (ADR-017 §1); the chat agent only reads/writes
# records. Records stay public: query / upsert_record(s) / delete_records.
def _list_datasets(spaceConfig, type_key):
    """The datasets a type declares (by xKey) → [defs].

    Each def: {id, key, collection, module, shared?, indexes?, partId,
    displayName?, idRule, idPattern?, deleteBy, skipHistory?,
    search?, fields: [{id, key, kind, scope, required?, mutableBy,
    stamp?, xFormat?}], invalid?, invalidReason?}. `collection` is
    where the records live — the server's name, read here and
    never composed; `key` is what query/upsert take. `invalid`
    marks a declaration that never registers or accepts data —
    remove it (remove_dataset) and re-declare.
    """
    return _c()._list_dataset_defs(_space(spaceConfig), type_key)


def _create_dataset(spaceConfig, type_key, draft):
    """Ensure a records dataset on a USER type — one part per store
    (ADR-016, ADR-027 §2). A module part instead — `{"module":
    "editor", "part"?: "body"}` — gives the type's objects the page
    body (the canonical `editor_blocks`; `shared` is records-only).

    draft: {"key": "<store key>", "displayName"?, "idRule":
    "auto"|"user", "deleteBy": "anyone"|"author", "skipHistory"?,
    "search"?: {"title": "<field key>", "text": "<field key>" |
    ["<field key>", ...], "scope"?: "<index scope slug>"},
    "fields": [{"key", "kind"?: string|number|boolean|array|
    object, "required"?, "mutableBy"?: "author"|"any", "stamp"?:
    "creator"|"createTime"|"modifyTime"}]}. Fields default
    write-once; author gates (mutableBy/deleteBy "author") need a
    {"stamp": "creator"} field; idRule "user" = caller-supplied
    record ids (the upsert idempotency key). search.scope picks
    the index scope the records land under (absent = "basic");
    recall must query that scope to see them. search.text may name
    SEVERAL fields (SYN-179) — the indexer joins their values in
    mapping order; the server stores a single-element array as the
    bare string. Behavioral parts pin
    first-write — to change them remove and re-declare.
    Idempotent by collection name: an existing def is reused, but
    the draft stays authoritative for the mutable search.* leaves
    — a drifted title/text/scope is PATCHed back (already-indexed
    records keep their stored scope until they re-index) →
    {"datasetDefId", "collection", "created", "patched"?: [paths]}.
    Records live per host object in `collection` (the server's
    `<typeId>_<key>`): write with upsert_records, read with
    query(space, object_id, "<key>") — the key resolves against
    the object's types; plain field keys in filter/sort.
    Registered built-in types refuse (400 type.registered).
    """
    return _c().create_dataset(_space(spaceConfig), type_key, draft)


def _remove_dataset(spaceConfig, type_key, dataset_def_id):
    """Tombstone a runtime dataset definition; returns {} (wire: 204).

    dataset_def_id from list_datasets. Existing record data is NOT
    cleaned up; subsequent writes drop once peers apply; the
    search index evicts lazily.
    """
    return _c().remove_dataset(_space(spaceConfig), type_key, dataset_def_id)


def _add_dataset_field(spaceConfig, type_key, dataset_def_id, field):
    """Add ONE field to an existing dataset definition (additive
    evolution, ADR-017 §1) → {fieldDefId}.

    field: {"key", "kind"?: string|number|boolean|array|object,
    "required"?, "mutableBy"?: "author"|"any", "stamp"?:
    "creator"|"createTime"|"modifyTime", "scope"?: "local",
    "name"?, "shape"?}. Existing records simply lack the key
    (a `required` field only gates writes from now on). The
    alternative — remove + re-declare — drops the declaration's
    pinned behaviour; adding a field keeps it. dataset_def_id from
    list_datasets. 404 dataset.not_found when the def is gone.
    """
    return _c().add_dataset_field(_space(spaceConfig), type_key, dataset_def_id, field)


def _remove_dataset_field(spaceConfig, type_key, dataset_def_id, field_def_id):
    """Remove ONE field definition from a dataset (wire: 204) →
    {}.

    field_def_id = the `id` inside list_datasets' `fields`. Stored
    values under that key are NOT cleaned up — the key becomes an
    undeclared (any-typed) field for readers; a later add under
    the same key re-declares it.
    """
    return _c().remove_dataset_field(_space(spaceConfig), type_key, dataset_def_id,
                                     field_def_id)


def _patch_dataset_field(spaceConfig, type_key, dataset_def_id, field_def_id,
                         set=None, unset=None):
    """Edit the DISPLAY leaves of one dataset field (wire: 204) → {}.

    `set`: {path: value}, `unset`: [path]. Mutable: `name`,
    `description`, and the paths under `xFormat` (a set targets a
    leaf). The behaviour — key, kind, shape, scope, required,
    mutableBy, stamp — is pinned: 400 dataset.immutable; change it
    by removing the field and adding another. Ids from
    list_datasets (`id` of the def, `id` inside `fields`).
    """
    return _c().patch_dataset_field(_space(spaceConfig), type_key, dataset_def_id,
                                    field_def_id, set, unset)


def _add_dataset_index(spaceConfig, type_key, dataset_def_id, index):
    """Declare a secondary index on a records dataset → {indexDefId}.

    index: {"key": "<slug>", "fields": [1 to 4 paths, "-" prefix =
    descending], "sparse"?}. A path names a declared field of kind
    string / number / boolean / datetime, or `_ver.id`; a shared
    dataset also takes `_objectId`. A filter or sort on a leading
    run of the fields becomes a range read. At most 8 for a
    dataset, none unique, every part pinned (replace = remove and
    add). Works on a dataset that holds records. 400
    dataset.decl_invalid on a bad draft, 409 dataset.module_owned
    on a module dataset.
    """
    return _c().add_dataset_index(_space(spaceConfig), type_key, dataset_def_id, index)


def _remove_dataset_index(spaceConfig, type_key, dataset_def_id, index_def_id):
    """Remove one declared index (wire: 204) → {}.

    index_def_id = the `id` inside list_datasets' `indexes`. The
    records stay; reads that used the index scan again.
    """
    return _c().remove_dataset_index(_space(spaceConfig), type_key, dataset_def_id,
                                     index_def_id)


# `_`-private (hidden from the tool inventory): applet@v1's sidebar entry
def _show_in_sidebar(spaceConfig, object_id, show):
    return _c()._show_in_sidebar(_space(spaceConfig), object_id, show)


# `_`-private (hidden from the tool inventory): progress@v1's transport
def _process_register(body):
    return _c()._process_register(body)


def _process_progress(process_id, body):
    return _c()._process_progress(process_id, body)


def _process_finish(process_id, body):
    return _c()._process_finish(process_id, body)


# --- ADR-022 §4: definition surface -----------------------------------------


# --- export: one module function per @_public method -------------------------

def _named(bound):
    """A bound call as parameter-keyed kwargs — the span input shape the
    hand-written wrappers recorded (ADR-003 §4b): `**opts` merged flat.
    """
    out = {}
    for k, v in bound.arguments.items():
        if bound.signature.parameters[k].kind is inspect.Parameter.VAR_KEYWORD:
            out.update(v)
        else:
            out[k] = v
    return out


# label placeholders the host derives by argument-name rule (ADR-034 §3)
_LABEL_DERIVED = {"space", "object", "type", "query", "domain", "command", "n"}


_OBJECT_LINK = re.compile(r"any://o/[^/\s]+/([^/\s?#]+)")


def _object_id_of(value):
    """An object link where an object id belongs is that object: the
    model holds a handle, and a handle reaches a cell as the link
    (ADR-035 §5). A record or block link, and any other text, pass as
    they are.
    """
    m = _OBJECT_LINK.fullmatch(value)
    return m.group(1) if m else value


def _id_filter_value(cond):
    """The `id` condition of a filter with each object link read as its
    object id: the model writes the handle of a row there, and the
    handle reaches the cell as the link (ADR-035 §5). The server
    matches `id` on the id alone, so a link there matched nothing,
    with no error.
    """
    def one(x):
        return _object_id_of(x) if isinstance(x, str) else x
    if isinstance(cond, list):
        return [one(x) for x in cond]
    if isinstance(cond, dict):
        return {op: [one(x) for x in v] if isinstance(v, list) else one(v)
                for op, v in cond.items()}
    return one(cond)


def _export(name, method):
    kind, scoped, listed, label = method.__any_public__
    sig = inspect.signature(method)
    params = list(sig.parameters.values())[1:]            # drop self
    target = params[0].name if scoped else None           # the method's `space`
    if scoped:
        params[0] = params[0].replace(name="spaceConfig")
    public = sig.replace(parameters=params)

    # the label rides only when one is set: a span without it stays the
    # shape every kernel takes
    labeled = {"label": label} if label else {}
    known = {p.name for p in params} | _LABEL_DERIVED
    open_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params)
    for ph in re.findall(r"\{([^{}]*)\}", label or ""):
        if open_kw:     # **opts: any name may arrive
            break
        if any(path.split(".", 1)[0] not in known for path in ph.split("|")):
            raise ValueError(f"{name}: label placeholder {{{ph}}} names no argument")

    @span(name=f"{__name__}.{name}", kind=kind, **labeled)  # noqa: F821 - guest global
    def facade(**named):
        if scoped:
            named[target] = _space(named.pop("spaceConfig"))
        return getattr(_c(), name)(**named)

    def fn(*args, **kwargs):
        try:
            bound = public.bind(*args, **kwargs)
        except TypeError as e:
            raise TypeError(f"{name}() {e}") from None
        named = _named(bound)
        # a discussion's chat id is the id of its object, so the model
        # holds it as a handle too
        for key in ("object_id", "chat_id"):
            if not isinstance(named.get(key), str):
                continue
            named[key] = _object_id_of(named[key])
            # the span's input holds the full id (ADR-035 §5a): what the
            # run touched is read from it, and a short id there is a
            # second, dead link to the same object (BOB-242)
            if scoped and _Client._is_short_object_id(named[key]):
                named[key] = _c()._resolve_object(
                    _space(named["spaceConfig"]), named[key])
        return facade(**named)

    fn.__name__ = fn.__qualname__ = name
    fn.__doc__ = method.__doc__
    fn.__signature__ = public
    fn.__span_kind__ = kind
    fn.__any_listed__ = listed
    return fn


# the module namespace (no globals() in the guest): any function's __globals__
for _n, _m in list(_Client.__dict__.items()):
    if hasattr(_m, "__any_public__"):
        _c.__globals__[_n] = _export(_n, _m)
del _n, _m
