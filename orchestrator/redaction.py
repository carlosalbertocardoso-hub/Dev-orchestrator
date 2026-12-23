"""Heuristic secret detection. It catches common shapes, not every secret."""

import re

_SECRET = re.compile(
    r"sk-[A-Za-z0-9_-]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|KGAT_[0-9A-Fa-f]{16,}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|(?i:bearer)\s+[A-Za-z0-9._~+/-]{16,}"
    r"|(?i:password|passwd|secret|token|api[_-]?key)\s*[=:]\s*[^\s\"',}]{6,}"
)


def has_secret(text):
    return bool(_SECRET.search(text))


def redact(text):
    return _SECRET.sub("[redacted]", text)
