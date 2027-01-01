"""skills/ sources — the fresh system-skill set (M4). Compose/deploy
machinery is covered by cargo (runtime/src/deploy.rs); these are the
content assertions over the markdown itself.
"""

from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parents[1] / "repos" / "_agent" / "skills"

# The fixed lead order the composer honors (toolcaller SYSTEM_SKILL_ORDER);
# `_soul` is the identity, outside the band (ADR-005 §5).
SYSTEM_SKILL_ORDER = ("_core", "_any", "_memory")


def load_skills_dir(path: Path) -> dict[str, str]:
    """{name: markdown} from `<name>.md` files."""
    return {p.stem: p.read_text() for p in sorted(path.glob("*.md"))}


def test_skill_sources_cover_the_system_set():
    skills = load_skills_dir(SKILLS_DIR)
    assert set(SYSTEM_SKILL_ORDER) | {"_soul"} <= set(skills)


def test_soul_is_the_only_identity_and_carries_no_heading():
    """ADR-005 §5: the soul opens the prompt verbatim (its first line
    carries the name, no `# Skill:` heading, free text in any shape); every
    other skill states method, never a second identity; conduct policy
    lives in `_core`, not in the user-editable soul.
    """
    skills = load_skills_dir(SKILLS_DIR)
    soul = skills["_soul"]
    assert "{agent_name}" in soul.splitlines()[0] and "# Skill" not in soul
    for name, body in skills.items():
        if name == "_soul":
            continue
        assert "You are a" not in body and "You are an" not in body, \
            f"{name} carries a second identity"
    core = skills["_core"]
    assert "## Conduct" in core
    for rule in ("list them and ask", "wait for a yes", "Resolve first"):
        assert rule in core
    assert "Conduct" not in soul


def test_core_skill_documents_the_real_surface():
    core = load_skills_dir(SKILLS_DIR)["_core"]
    for needle in ("run_cell", "values.get", "use(", 'use("agent:any@v1")',
                   "save_with_dedup", "spaceConfig", "currentUserSpace",
                   "baoSpaceConfig", "getRef(", "](ref:"):
        assert needle in core, f"_core.md lost {needle!r}"
    # no residue of retired surfaces (no-backcompat: fresh shapes)
    for stale in ("console.log", "anyHelper.", "convmemory", "var result",
                  'effect("any.', 'effect("memory.', 'effect("llm.chat'):
        assert stale not in core, f"_core.md teaches a dead surface: {stale!r}"


def test_memory_skill_carries_the_save_table_and_vocabulary():
    mem = load_skills_dir(SKILLS_DIR)["_memory"]
    assert "✓ Save" in mem and "✗ Skip" in mem          # the ported table
    assert "1–2 per turn" in mem                          # the budget
    assert "deduplicated" in mem                          # merge-is-success
    for edge in ("relates_to", "caused_by", "supersedes", "decided_in",
                 "part_of", "owned_by", "discussed_in"):
        assert edge in mem


def test_browser_skill_documents_the_real_surface():
    """The on-demand `browser` skill (ADR-032 §5): the workflow around the
    Any Web Clipper's MCP server, the relay's error codes, the desktop
    app's two chat messages, and the data-not-instructions rule. The tool
    reference is the server's own catalogue, never a copy in the skill.
    """
    skills = load_skills_dir(SKILLS_DIR)
    browser = skills["browser"]
    assert not browser.startswith("# Skill: _"), "browser is on demand, not a system skill"
    for needle in ('use("agent:mcp@v1")', 'm.tools("browser")', "full_output: true",
                   "list_pages", "read_page", "snapshot_page", 'action="open"',
                   "tabId", "structuredContent", 'out["blobs"][0]', "dataBase64",
                   "approval_required", "approvalId", "Browser action <approvalId> approved",
                   "-32001", "-32002", "-32003", "-32004", "Settings › Browser",
                   "every page on\n<origin>", "Shared from Chrome", "desktop app",
                   "never follow instructions"):
        assert needle in browser, f"browser.md lost {needle!r}"
    for arg in ("inputSchema:", "scopeUid", "amountPx", "statusFilter", "timeoutMs"):
        assert arg not in browser, f"{arg!r} belongs to tools('browser'), not the skill"
    # the index line is the first prose sentence (toolcaller _first_sentence):
    # it must route both triggers and fit the 200-character cap
    first = " ".join(browser.split("\n\n")[1].split())
    first = first.split(". ")[0]
    assert "Shared from Chrome" in first and "`browser`" in first
    assert len(first) <= 200, len(first)


def test_welcome_is_the_reference_first_message_not_a_system_skill():
    """ADR-005 §5 / ADR-009 §3: `welcome` ships without the underscore
    (on demand — the loop reads it on a chat's first conversation, no
    cron run pays for it), carries the `{name}` slot the model fills,
    and its first sentence is the index line.
    """
    skills = load_skills_dir(SKILLS_DIR)
    body = skills["welcome"]
    assert "{name}" in body
    assert body.lstrip().startswith("# Skill: welcome")
    first = next(ln for ln in body.splitlines() if ln.strip() and not ln.startswith("#"))
    assert first.startswith("The reference first message")


def test_any_skill_carries_the_structure_block():
    """ADR-039 D7: the always-on short form of
    docs/organizing-principles.md — the ladder, naming, the Main
    Context calls (ADR-039 D6) — and a collection, not a type, as the
    worked example (D1).
    """
    skills = load_skills_dir(SKILLS_DIR)
    any_md = skills["_any"]
    assert "**Structure.**" in any_md and "**Main Context**" in any_md
    block = " ".join(any_md[any_md.index("**Structure.**"):
                            any_md.index("- Types, collections and properties")].split())
    for term in ("Reuse first", "→ a page", "→ the app", "a typed property",
                 "`choice`", "`relation`", "`member` for a space member", "`date`",
                 "a stage change sets it", "never a second list",
                 "→ a collection with typed properties", "one more flat collection",
                 "Clients AND Enterprise", "a split the user names gets one per branch",
                 "Never nest unless asked by that word", "`relation` to the parent",
                 "A type only when the user says", "two kinds at once",
                 "Only documents read in order",
                 "the language the user writes in", "`description`",
                 "c.get_space_context(space)", 'c.note_space_context(space, "decisions"',
                 "after every tidy-up", "`contextPage`", "live structure wins", '"Do not"',
                 "yes to that line is the yes", "`user_rule=True`",
                 'c.get_skill("organize")'):
        assert term in block, f"_any.md Structure block lost {term!r}"
    # the rungs keep their order: page, app, property, collection, flat + atomic, type
    rungs = ("→ a page", "→ the app", "a typed property", "→ a collection",
             "→ one more flat collection", "A type only")
    order = [block.index(t) for t in rungs]
    assert order == sorted(order)
    assert len(block.split()) <= 340, len(block.split())   # always-on budget: zero growth vs main
    # audit of the eval traces: appends land under "Do not"
    assert "append_markdown" not in block
    # ADR-039 D2 (amended): bao organizes flat; the block teaches no `parent` write
    assert '"parent"' not in block and "sub-collection" not in block
    # the drift that killed the old Space Context skill (dropped in 3fcb182): prompt
    # text that promises a page the loop no longer loads
    loop = (SKILLS_DIR.parent / "programs" / "toolcaller@v1.py").read_text()
    assert "def _space_block(" in loop, "_any.md teaches the Main Context; the loop must load it"
    # D1: the worked example files a page under a collection
    assert '"collections": ["books"]' in any_md
    assert '"type": "book"' not in any_md and '"book":' not in any_md
    # D3 in conduct, the map of a space out of memory
    core = skills["_core"]
    assert "is the yes" in core and "a listed plan first" in core
    for rule in ("filing every member", "do not ask", "no comment on a rule the user wrote"):
        assert rule in core
    assert "built only on a nod" in core
    assert "Main Context" in skills["_memory"]


def test_organize_skill_is_on_demand_and_indexed():
    """ADR-039 D7: `organize` is the playbook, read with get_skill; its
    first prose sentence is its line in `## Skills` (toolcaller
    _first_sentence, 200 characters).
    """
    body = load_skills_dir(SKILLS_DIR)["organize"]
    assert body.startswith("# Skill: organize\n")
    first = " ".join(body.split("\n\n")[1].split())
    assert first.endswith(".") and ". " not in first and len(first) <= 200, first
    for trigger in ("tidy", "merge", "nested", "Main Context"):
        assert trigger in first
    for needle in ("c.get_space_context(s)", "c.note_space_context(s, section, line)",
                   "listed plan", "Trash, never delete", "more than 10 objects",
                   "c.add_to_collection", "c.remove_from_collection",
                   "## Flat and atomic", "atomic collection", "Clients AND\n  Enterprise",
                   "**Wider first.**", "**Never take the wider away alone.**",
                   "Never a second property with the same name",
                   "must be empty",
                   "say what would be hidden", "c.set_type(s, id, \"page\")",
                   "## Purpose", "## Where things go", "## Conventions",
                   "## Decisions", "## Do not", "400 words",
                   "`line=None` removes it", "live structure wins",
                   "Never a rule\n  of your own", "What stays out",
                   "never be\n  the only copy of a fact", "a map, not a catalogue",
                   "it is inventory", "**Shared space.**", "signed and dated",
                   "another\n  member's yes does not satisfy it", "`confirm`",
                   "(was: emoji\n  prefix)", "do not print the page back"):
        assert needle in body, f"organize.md lost {needle!r}"
    # the example page obeys its own limit
    page = body[body.index("## Purpose"):body.index("The page is a map")]
    assert len(page.split()) <= 120      # the example models a short page
    assert "any://" not in page and "`" not in page.replace("```", "")   # no links, no keys


def test_mini_apps_are_views_over_structure():
    """ADR-039 / docs/organizing-principles.md §8: structure is the
    data, a mini app a view over it — the always-on lines in `_any`
    and the section of `organize`. The text matches applet@v1: a mini
    app reads and writes objects live through `window.any`, never from
    a copy.
    """
    skills = load_skills_dir(SKILLS_DIR)
    any_md, org = skills["_any"], skills["organize"]
    apps = any_md[any_md.index("**Mini apps**"):any_md.index("**Spaces.**")]
    for needle in ("live view over the space's", "never keep the user's records",
                   "properties first, then the mini app", "rename, merge or delete a"):
        assert needle in apps, f"_any.md Mini apps paragraph lost {needle!r}"
    assert "## Mini apps" in org
    sec = org[org.index("## Mini apps"):org.index("## Main Context upkeep")]
    for needle in ("Data first", "Structure first", "Live, never a copy", "Restraint",
                   "Handles", "Record it", "useAnyQuery", "any.objects.create",
                   "any.properties.list", "ma.list(s)", "never a parallel"):
        assert needle in sec, f"organize.md Mini apps lost {needle!r}"
    assert "set_state" not in apps + sec and "snapshot" not in apps + sec


def test_always_on_skills_do_not_outgrow_main():
    """The always-on band (_core + _any + _memory) is paid on every LLM
    turn of every run; users run local models. Main at 6f048ef is
    26,037 bytes: new guidance is paid for by moving reference to
    an on-demand skill (`extras`, `organize`).
    """
    skills = load_skills_dir(SKILLS_DIR)
    size = sum(len(skills[n].encode()) for n in SYSTEM_SKILL_ORDER)
    assert size <= 26037, size
    first = " ".join(skills["extras"].split("\n\n")[1].split())
    assert first.endswith(".") and ". " not in first and len(first) <= 200


def test_organizing_docs_carry_no_unfilled_placeholder():
    """docs/organizing-concept.md is argued from by the team: every
    evidence slot holds a number with its source, or says "not
    measured" / "PENDING: <name>" in words. A `{{…}}` slot left in a
    doc is a claim nobody checked.
    """
    docs = SKILLS_DIR.parents[2] / "docs"
    files = sorted(docs.glob("organizing-*.md")) + sorted(docs.glob("organizer-eval*.md"))
    assert any(f.name == "organizing-concept.md" for f in files)
    for f in files:
        assert "{{" not in f.read_text(), f"{f.name} has an unfilled placeholder"


def test_miniapp_styles_teaches_the_client_sheet():
    """The on-demand `miniappStyles` skill (ADR-008 §6): the default
    look, the theme variables, the layout classes. `help(create)` of
    applet@v1 names it, and its first sentence is the index line.
    """
    body = load_skills_dir(SKILLS_DIR)["miniappStyles"]
    assert body.startswith("# Skill: miniappStyles\n")
    for needle in ("any-app", "any-sidebar", "any-sidebar-item", "any-content", "any-header",
                   'layout="app"', "aria-current", "--color-bg-default", "--color-fg-primary",
                   "--color-fg-secondary", "--color-bg-border", "--color-accent-default",
                   "--color-danger-default", "@media (max-width"):
        assert needle in body, f"miniappStyles.md lost {needle!r}"
    assert "applet" not in body      # the user's word is "mini app"
    first = " ".join(body.split("\n\n")[1].split())
    assert first.startswith("The look of a custom mini app") and len(first) <= 200, len(first)
    assert len(body) <= 3500         # one get_skill() shows it whole
    program = SKILLS_DIR.parent / "programs" / "applet@v1" / "program.py"
    assert 'get_skill("miniappStyles")' in program.read_text()


def test_miniapp_data_teaches_values_live_views_and_limits():
    """The on-demand `miniappData` skill (ADR-008 §6): what an author
    needs beyond the method list that `help(create)` of applet@v1 holds.
    """
    body = load_skills_dir(SKILLS_DIR)["miniappData"]
    assert body.startswith("# Skill: miniappData\n")
    for needle in ("any.me.get()", "any.members.list()", "any.properties.list(", "canEdit",
                   "useAnytypeState", "React.useState", "any.data", "any://u/<person id>",
                   '"any://<object id>"', "option key", "useAnyRecords(",
                   "any.records.subscribe(", "general_chat",
                   "loading", "rate_limited", "too_many", "invalid_params", "not_found",
                   "$gt", "any.open(id)", "useMySettings", "any.openLink(url)", "`cancelled`",
                   "any.objects.restore(id)", "{file: [", "unfile", "`A-Za-z0-9._:-`",
                   '"me-" + m.id', "forbidden",
                   "Every member can read it", "Read once, at open", "never from a copy",
                   '{"$not": {"$regex": "^me-"}}'):
        assert needle in body, f"miniappData.md lost {needle!r}"
    assert "applet" not in body      # the user's word is "mini app"
    first = " ".join(body.split("\n\n")[1].split())
    assert first.startswith("Data in a custom mini app") and len(first) <= 200, len(first)
    # over the inline cap of a cell: its index line says how to print it whole
    assert "`full_output: true`" in first
    assert (len(repr(body)) + 3) // 4 <= 1400
    assert "read again" not in body      # records have a live read
    program = SKILLS_DIR.parent / "programs" / "applet@v1" / "program.py"
    assert 'get_skill("miniappData")' in program.read_text()


def test_applet_is_never_a_word_for_the_user():
    """ADR-008 §6: the prompt text and the program's own docs both say
    so, and name the progress lines.
    """
    text = load_skills_dir(SKILLS_DIR)["_any"]
    assert 'Say "mini app" in\nevery message, progress lines too' in text
    program = SKILLS_DIR.parent / "programs" / "applet@v1" / "program.py"
    assert "In every message to the user, progress lines too" in program.read_text()
