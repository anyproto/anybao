"""The connectors-repo shim over anybao's kernelenv: a kernel whose
local module resolution roots at THIS repo's programs/. (Deliberately
NOT a conftest.py — that module name collides with the root suite's
conftest under pytest's rootdir import mode.)"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_ANYBAO_TESTS = str(HERE.parents[2] / "tests")
if _ANYBAO_TESTS not in sys.path:
    sys.path.insert(0, _ANYBAO_TESTS)

import kernelenv  # noqa: E402

PROGRAMS_DIR = HERE.parent / "programs"
_AGENT_PROGRAMS = HERE.parents[2] / "repos" / "_agent" / "programs"


# What an owner plants in a connectors space (ADR-011 §3): the OAuth
# client is a program of the space, never a file of this repo.
GOOGLE_CLIENT = {"client_id": "test-client.apps.example",
                 "client_secret": "test-client-secret"}
_GOOGLE_CLIENT_SOURCE = (
    f'CLIENT_ID = "{GOOGLE_CLIENT["client_id"]}"\n'
    f'CLIENT_SECRET = "{GOOGLE_CLIENT["client_secret"]}"\n')


def _agent_repo_source(spec):
    """Cross-repo deps (`agent:<name>@vN`, ADR-009) resolve to the REAL
    agent-repo source — except any@v1/llm@v1, which kernelenv shims to
    the test fakes before this hook is consulted."""
    if spec.startswith("agent:"):
        return kernelenv.local_source(spec.split(":")[-1], _AGENT_PROGRAMS)
    return None


def connector_kernel(effect=None, any_client=None, llm_chat=None, google_client=True):
    """`google_client=False` models a connectors space where nobody
    planted `googleOAuthClient@v1`."""
    def source(spec):
        if google_client and spec.split(":")[-1] == "googleOAuthClient@v1":
            return _GOOGLE_CLIENT_SOURCE
        return _agent_repo_source(spec)

    return kernelenv.load_kernel(effect=effect, any_client=any_client,
                                 llm_chat=llm_chat,
                                 programs_dir=PROGRAMS_DIR,
                                 module_source=source)


GOOGLE_CRED = {"ref": "connector.oauth.google", "header": "Authorization",
               "prefix": "Bearer "}


class AccountFake:
    """The effect boundary for the several-accounts tests (ADR-011
    §11.5): `oauth.status` answers as a runtime that lists accounts,
    every http effect gets `reply` (a dict, or a function of the
    payload). Records (effect, payload) of the http effects."""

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
