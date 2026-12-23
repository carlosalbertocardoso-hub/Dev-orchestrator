"""Operator authentication with per-operator HMAC keys.

Why not a GitHub login: cloud tasks act on GitHub as the owner, so a comment by
the owner does not prove that a person wrote it. Keys must live in a secret store
that no agent can read; whoever can read them can sign.
"""

import hmac
from dataclasses import dataclass
from hashlib import sha256

from .task_spec import canonical_json

MAX_LIFETIME_SECONDS = 3_600


class AuthenticationError(ValueError):
    """The credential does not prove who is asking for this exact action."""


@dataclass(frozen=True)
class Operator:
    kind: str  # "human" or "dot"
    key: bytes

    def __repr__(self):  # never print the key
        return f"Operator(kind={self.kind!r})"


@dataclass(frozen=True)
class Credential:
    operator: str
    nonce: str  # single use
    expires_at: float
    signature: str


def _mac(key, action, payload, operator, nonce, expires_at):
    message = canonical_json({"action": action, "payload": payload, "operator": operator,
                              "nonce": nonce, "expires_at": expires_at})
    return hmac.new(key, message.encode("utf-8"), sha256).hexdigest()


def sign(key, action, payload, operator, nonce, expires_at):
    """For the operator's own tool, outside the engine."""
    return Credential(operator, nonce, expires_at,
                      _mac(key, action, payload, operator, nonce, expires_at))


class Operators:
    def __init__(self, operators):
        for name, item in operators.items():
            if (type(item) is not Operator or item.kind not in ("human", "dot")
                    or type(item.key) is not bytes or len(item.key) < 32 or not name):
                raise ValueError("operators need a kind and a key of at least 32 bytes")
        if len({item.key for item in operators.values()}) != len(operators):
            raise ValueError("operators must not share keys")
        self._operators = dict(operators)

    def verify(self, action, payload, credential, now):
        """Return the operator's kind, or raise. The caller must consume the nonce."""
        if (type(credential) is not Credential or type(credential.operator) is not str
                or type(credential.nonce) is not str or len(credential.nonce) < 16
                or type(credential.expires_at) not in (int, float)
                or type(credential.signature) is not str or not credential.signature.isascii()):
            raise AuthenticationError("a valid operator credential is required")
        operator = self._operators.get(credential.operator)
        if operator is None:
            raise AuthenticationError("unknown operator")
        expected = _mac(operator.key, action, payload, credential.operator,
                        credential.nonce, credential.expires_at)
        if not hmac.compare_digest(expected, credential.signature):
            raise AuthenticationError("signature does not match this action")
        if not now < credential.expires_at <= now + MAX_LIFETIME_SECONDS:
            raise AuthenticationError("credential expired or valid for too long")
        return operator.kind
