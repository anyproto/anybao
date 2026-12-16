"""The connectors-repo shim over anybao's kernelenv: a kernel whose
local module resolution roots at THIS repo's programs/. (Deliberately
NOT a conftest.py — that module name collides with the root suite's
conftest under pytest's rootdir import mode.)
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_ANYBAO_TESTS = str(HERE.parents[2] / "tests")
if _ANYBAO_TESTS not in sys.path:
    sys.path.insert(0, _ANYBAO_TESTS)

import kernelenv  # noqa: E402

PROGRAMS_DIR = HERE.parent / "programs"
_AGENT_PROGRAMS = HERE.parents[2] / "repos" / "_agent" / "programs"


# What an owner writes into a connectors space (ADR-011 §3a): the OAuth
# client is an `oauth_client` object of the space, never a file of
# this repo.
GOOGLE_CLIENT = {"client_id": "test-client.apps.example",
                 "client_secret": "test-client-secret"}
CONNECTORS_SPACE = "sp-connectors"


def client_row(oid="obj1", created="2026-12-01T00:00:00Z", provider="google",
               **pair):
    """One `oauth_client` object as any@v1 returns it."""
    return {"id": oid, "createdAt": {"$date": created},
            "oauth_client": {"provider": provider, **(pair or GOOGLE_CLIENT)}}


class ConnectorsSpace:
    """any@v1 as the connectors space answers it: the `oauth_client`
    objects (`clients`: a list of rows, None = the type is not
    declared, an Exception = the read fails). Every other space and
    method goes to `inner`, the test's own any fake.
    """

    def __init__(self, clients, inner=None):
        self.clients = clients
        self.inner = inner
        self.reads = 0

    def list_types(self, space):
        if space != CONNECTORS_SPACE:
            return self.inner.list_types(space)
        self.reads += 1
        if isinstance(self.clients, Exception):
            raise self.clients
        return [] if self.clients is None else [{"xKey": "oauth_client"}]

    def query_objects(self, space, *args, **opts):
        if space != CONNECTORS_SPACE:
            return self.inner.query_objects(space, *args, **opts)
        assert opts == {"filter": {"any.type": "oauth_client"}}, opts
        return list(self.clients)

    def __getattr__(self, name):
        if self.inner is None:
            raise AttributeError(name)
        return getattr(self.inner, name)


def _agent_repo_source(spec):
    """Cross-repo deps (`agent:<name>@vN`, ADR-009) resolve to the REAL
    agent-repo source — except any@v1/llm@v1, which kernelenv shims to
    the test fakes before this hook is consulted.
    """
    if spec.startswith("agent:"):
        return kernelenv.local_source(spec.split(":")[-1], _AGENT_PROGRAMS)
    return None


def connector_kernel(effect=None, any_client=None, llm_chat=None, google_client=True,
                     connectors_space=True, real_any=False):
    """`google_client`: True = the space holds GOOGLE_CLIENT; False =
    nobody wrote a client (no `oauth_client` type); a list of
    `client_row`s, or an Exception for a read that fails.
    `connectors_space=False` models a run with no connectors space
    wired. The kernel's `.connectors` is the ConnectorsSpace fake.
    `real_any=True` runs the REAL any@v1 over the test's http effects
    (no fake client, so no connectors space either).
    """
    clients = ([client_row()] if google_client is True
               else None if google_client is False else google_client)
    space = ConnectorsSpace(clients, any_client)

    def with_aliases(name, payload):
        if name == "runtime.get" and payload.get("key") == "overlays.aliases":
            return {"value": {"connectors": CONNECTORS_SPACE} if connectors_space else {}}
        if effect is None:
            raise AssertionError(f"unhandled effect {name}")
        return effect(name, payload)

    kernel = kernelenv.load_kernel(effect=with_aliases,
                                   any_client=None if real_any else space,
                                   llm_chat=llm_chat,
                                   programs_dir=PROGRAMS_DIR,
                                   module_source=_agent_repo_source)
    kernel.connectors = space
    return kernel


GOOGLE_CRED = {"ref": "connector.oauth.google", "header": "Authorization",
               "prefix": "Bearer "}


class AccountFake:
    """The effect boundary for the several-accounts tests (ADR-011
    §11.5): `oauth.status` answers as a runtime that lists accounts,
    every http effect gets `reply` (a dict, or a function of the
    payload). Records (effect, payload) of the http effects.
    """

    def __init__(self, reply):
        self.reply = reply
        self.requests = []

    def __call__(self, name, payload):
        if name == "oauth.status":
            return {"connected": True, "accounts": []}
        if name == "time.now":
            return {"epoch": 1785456000.0}
        if name == "uuid4":
            return {"hex": "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"}
        assert name.startswith("http."), f"unexpected effect {name}"
        self.requests.append((name, payload))
        return self.reply(payload) if callable(self.reply) else self.reply

    def credentials(self):
        return [payload["credential"] for _, payload in self.requests]


def for_account(account):
    """The credential a request for `account` must name."""
    return {**GOOGLE_CRED, "account": account}
