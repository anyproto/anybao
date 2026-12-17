"""The exception an `accept` check raises for an object it does not want.

`llm@v1` `json_values(text, accept)` catches it and lists the message in
`rejected`; any other exception is a bug in the check and reaches the
caller. The checks of `schemas@v1` raise it. In your own check:
`raise use("rejected@v1").Rejected("no title")`.
"""

# ADR-005 §1.8. A program of its own: a class matches in `except` only
# when both sides loaded the same copy, and a deploy in mid-run gives a
# second copy of every program it changed. Keep this one unchanged.


class Rejected(Exception):
    """This object is not the wanted item; the message says why."""
