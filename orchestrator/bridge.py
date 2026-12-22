"""Inactive bridge: orchestrator -> Claude Code cloud task -> Codex GitHub review.

There is no HTTP client in this package. The adapters build requests and judge
responses through an injected ``http(method, url, headers, body)`` callable, and
stay blocked while the configuration is disabled or any control in PENDING is
unresolved. See docs/cloud-bridge.md.

    python -m orchestrator.bridge      # local preflight; exit 2 = blocked
"""

import json
import re
import time
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

from .adapters import DispatchRejected, Receipt, Report
from .redaction import has_secret
from .task_spec import canonical_json

DEFAULT_CONFIG = Path(__file__).with_name("bridge.json")
FIRE_URL = "https://api.anthropic.com/v1/claude_code/routines/{}/fire"
GITHUB = "https://api.github.com"
MAX_TEXT = 65_536  # documented limit of the fire endpoint
MAX_FILES = 300  # GitHub truncates a comparison here
MAX_QUOTA_AGE_SECONDS = 3_600
CODEX_BOT_ID = 199175422  # chatgpt-codex-connector[bot], seen on PR #10

# Controls that nothing here can guarantee. A real http client stays blocked until
# a reviewed change removes each entry. Configuration cannot.
PENDING = {
    "http_client": "no real HTTP client is included",
    "usage_observation": "neither provider reports quota, extra usage or turns to this package",
    "model_observation": "the fire API does not report the model or effort that ran",
    "cancellation": "the fire API cannot cancel; a person must archive the session",
    "session_state": "the fire API cannot be queried; no answer never proves absence",
    "sandbox": "write scope is only checked on the resulting diff, after the fact",
    "artifact_modes": "symlinks, submodules and file modes in the diff are not checked",
    "isolated_verifier": "the only verifier is a fake; a real one needs a killable, isolated process",
    "secret_store": "no secret store is connected",
    "verified_route": "the catalog has no verified cloud-routine route",
}
# What the owner must have checked by hand for each cloud task.
ATTESTATIONS = ("model_and_effort_confirmed", "usage_credits_disabled", "connectors_removed",
                "network_limited", "single_repository", "saved_prompt_matches_runbook")
_ERRORS = {400: "invalid_request_error", 401: "authentication_error", 403: "permission_error",
           404: "not_found_error", 429: "rate_limit_error"}
_SHA = re.compile(r"[a-f0-9]{40}")


class BridgeError(Exception):
    """Something could not be established. Never read it as success or absence."""


@dataclass(frozen=True)
class Response:
    status: int
    body: str


def load_config(path=DEFAULT_CONFIG):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _json(response):
    try:
        return json.loads(response.body)
    except (TypeError, ValueError):
        raise BridgeError("response is not JSON") from None


def delivery_branch(key, digest):
    """The only branch a run may push. It binds the attempt and the approval."""
    return "claude/orch-" + sha256(f"{key}\n{digest}".encode("utf-8")).hexdigest()[:24]


class _Adapter:
    simulated = False  # even with a fake http: operators must be authenticated

    def __init__(self, config, *, http=None, secrets=None, clock=time.time):
        self.config, self.http, self.secrets, self.clock = config, http, secrets, clock

    def blockers(self):
        """Every reason why nothing may be sent."""
        found = []
        if self.config.get("protocol") != 1:
            found.append("unsupported bridge configuration")
        if self.config.get("enabled") is not True:
            found.append("bridge is disabled")
        if type(self.config.get("owner_id")) is not int:
            found.append("owner identity is not configured")
        if not self.config.get("github_token_ref"):
            found.append("GitHub credential reference is not configured")
        if self.http is None or self.secrets is None:
            found.append("no transport or secret store is connected")
        if getattr(self.http, "simulated", False) is not True:
            found += [f"pending control {name}: {why}" for name, why in PENDING.items()]
        return found

    def available(self):
        return not self.blockers()

    def _call(self, method, url, token_ref, body=None, headers=None):
        if self.blockers():
            raise DispatchRejected("bridge is blocked")
        headers = {**(headers or {}), "Authorization": "Bearer " + self.secrets(token_ref),
                   "Content-Type": "application/json"}
        return self.http(method, url, headers, body)

    def _github(self, method, path, body=None):
        return self._call(method, GITHUB + path, self.config["github_token_ref"], body,
                          {"Accept": "application/vnd.github+json"})

    def _read(self, path):
        response = self._github("GET", path)
        if response.status != 200:
            raise BridgeError(f"GitHub answered {response.status}")
        return _json(response)

    def head_sha(self, repository, branch):
        data = self._read(f"/repos/{repository}/git/ref/heads/{branch}")
        try:
            return data["object"]["sha"]
        except (KeyError, TypeError):
            raise BridgeError("unexpected ref") from None


class RoutineBridge(_Adapter):
    """Claude Code through one API-triggered cloud task per model and effort."""

    agent, surface = "claude-code", "cloud-routine"

    def _problem(self, profile, repository):
        if not re.fullmatch(r"trig_[A-Za-z0-9]+", str(profile.get("routine_id"))):
            return "routine_id is missing"
        if not re.fullmatch(r"claude-[a-z0-9.-]+", str(profile.get("model_id"))):
            return "exact model is unknown"
        if not profile.get("token_ref"):
            return "token reference is missing"
        if profile.get("repository") != repository:
            return "authorized for another repository"
        missing = [name for name in ATTESTATIONS if (profile.get("attested") or {}).get(name) is not True]
        if missing:
            return "not confirmed by the owner: " + ", ".join(missing)
        quota = profile.get("quota") or {}
        age = self.clock() - quota["observed_at"] if type(quota.get("observed_at")) in (int, float) else None
        if quota.get("state") != "available" or age is None or not 0 <= age <= MAX_QUOTA_AGE_SECONDS:
            return "quota is unknown, exhausted or stale"
        if quota.get("incremental_cost_cents") != 0 or type(quota["incremental_cost_cents"]) is not int:
            return "absence of incremental cost is not confirmed"
        return None

    def resolve(self, options, spec):
        """Map a policy choice to an authorized cloud task. The payload cannot do it."""
        problems = []
        for option in options:
            wanted = f"{option.family}/{option.effort_requested}"
            found = [p for p in self.config["routines"]
                     if (p.get("family"), p.get("effort")) == (option.family, option.effort_requested)]
            if len(found) != 1:
                problems.append(f"{wanted}: {'no' if not found else 'more than one'} authorized cloud task")
                continue
            profile = found[0]
            problem = self._problem(profile, spec.repository)
            if not problem and spec.preferred_model not in (None, profile["model_id"]):
                problem = "conflicts with preferred_model"
            if problem:
                problems.append(f"{wanted}: {problem}")
                continue
            return replace(option, model_requested=profile["model_id"], profile=profile["routine_id"],
                           quota="available", incremental_cost_cents=0), []
        return None, problems

    def dispatch(self, request):
        """One POST. The endpoint has no idempotency key, so nothing is retried."""
        profiles = [p for p in self.config["routines"]
                    if (p.get("model_id"), p.get("effort")) == (request.model, request.effort)]
        if (self.blockers() or len(profiles) != 1 or self._problem(profiles[0], request.repository)
                or request.agent != self.agent or request.role != "execute"
                or not _SHA.fullmatch(request.base_sha)
                or not re.fullmatch(r"[a-f0-9]{64}", request.digest or "")):
            raise DispatchRejected("request does not match an authorized cloud task")
        delivery = delivery_branch(request.key, request.digest)
        text = canonical_json({
            "protocol": 1, "key": request.key, "task_id": request.task_id, "digest": request.digest,
            "agent": request.agent, "model": request.model, "effort": request.effort,
            "repository": request.repository, "branch": request.branch, "base_sha": request.base_sha,
            "delivery_branch": delivery, "writable_paths": request.writable_paths,
            "excluded_paths": request.excluded_paths, "max_turns": request.max_turns,
            "timeout_seconds": request.timeout_seconds, "fingerprint": request.fingerprint,
            "feedback": request.feedback, "assignment": request.prompt})
        if len(text) > MAX_TEXT or has_secret(text):
            raise DispatchRejected("payload is too long or looks like it contains a secret")
        response = self._call("POST", FIRE_URL.format(profiles[0]["routine_id"]), profiles[0]["token_ref"],
                              json.dumps({"text": text}), {"anthropic-version": "2026-10-21"})
        if response.status in _ERRORS:
            error = _json(response)
            if (isinstance(error, dict) and error.get("type") == "error"
                    and isinstance(error.get("error"), dict)
                    and error["error"].get("type") == _ERRORS[response.status]):
                raise DispatchRejected(f"cloud task refused the run ({response.status})")
        if response.status != 200:  # includes 500 and 503: a session may exist
            raise BridgeError(f"ambiguous answer {response.status}")
        data = _json(response)
        session = data.get("claude_code_session_id") if isinstance(data, dict) else None
        if (not re.fullmatch(r"session_[A-Za-z0-9]+", str(session)) or data.get("type") != "routine_fire"
                or data.get("claude_code_session_url") != f"https://claude.ai/code/{session}"):
            raise BridgeError("unexpected fire response")
        # The locator carries what poll needs, so it also works after a restart.
        return Receipt(f"routine|{request.repository}|{request.base_sha}|{delivery}|{session}",
                       session, data["claude_code_session_url"])

    def poll(self, job_id):
        """Look for the result on GitHub. Text written there is never interpreted."""
        match = re.fullmatch(r"routine\|([\w.-]+/[\w.-]+)\|([a-f0-9]{40})\|(claude/orch-[a-f0-9]{24})\|\w+", job_id)
        if not match:
            raise BridgeError("unknown job")
        repository, base, delivery = match.groups()
        owner = repository.split("/")[0]
        pulls = self._read(f"/repos/{repository}/pulls?state=all&head={owner}:{delivery}&per_page=2")
        if pulls == []:
            return Report("running")
        try:
            pull, = pulls
            head = pull["head"]
            if (head["ref"] != delivery or head["repo"]["full_name"] != repository
                    or pull["user"]["id"] != self.config["owner_id"] or not _SHA.fullmatch(head["sha"])
                    or pull["state"] != "open" or pull["draft"] is not True):
                raise BridgeError("pull request is not the expected draft")
            diff = self._read(f"/repos/{repository}/compare/{base}...{head['sha']}")
            files = diff["files"]
            if len(files) >= MAX_FILES:
                raise BridgeError("diff is too large to check")
            changed = {f["filename"] for f in files} | {
                f["previous_filename"] for f in files if f.get("previous_filename")}
            reference = f"{repository}/pull/{int(pull['number'])}@{head['sha']}"
            return Report("succeeded", diff["merge_base_commit"]["sha"], output=reference,
                          changed_paths=tuple(sorted(changed)), result_ref=reference,
                          evidence=(f"https://github.com/{repository}/pull/{int(pull['number'])}",
                                    f"{len(files)} files compared by GitHub"))
        except (KeyError, TypeError, ValueError):
            raise BridgeError("unexpected GitHub answer") from None

    def find(self, key):
        raise BridgeError("the fire API cannot be searched; check the task history by hand")

    def cancel(self, job_id):
        raise BridgeError("the fire API cannot cancel; archive the session by hand")


class CodexReviewBridge(_Adapter):
    """Codex through its existing GitHub review. It is not a Codex Cloud launcher."""

    agent, surface = "codex", "github-review"

    def resolve(self, options, spec):
        return options[0], []  # the model stays unknown, and is recorded as such

    def dispatch(self, request):
        match = re.fullmatch(r"([\w.-]+/[\w.-]+)/pull/(\d+)@([a-f0-9]{40})", request.result_ref or "")
        if (self.blockers() or not match or request.agent != self.agent or request.role != "review"
                or match[1] != request.repository or request.sandbox != "read-only"):
            raise DispatchRejected("only an exact pull request commit can be reviewed")
        repository, number, sha = match.groups()
        marker = sha256(request.key.encode("utf-8")).hexdigest()[:24]
        # Fixed text: nothing from the task reaches the comment.
        body = f"@codex review commit `{sha}`. Read only.\n\n<!-- orchestrator:{marker} -->"
        response = self._github("POST", f"/repos/{repository}/issues/{number}/comments",
                                json.dumps({"body": body}))
        if response.status in (401, 403, 404, 410, 422):
            raise DispatchRejected(f"GitHub refused the comment ({response.status})")
        data = _json(response) if response.status == 201 else None
        if not isinstance(data, dict) or type(data.get("id")) is not int:
            raise BridgeError(f"ambiguous answer {response.status}")
        return Receipt(f"codex|{repository}|{number}|{sha}|{data['id']}",
                       url=f"https://github.com/{repository}/pull/{number}#issuecomment-{data['id']}")

    def poll(self, job_id):
        """Accept only the bot's own state record, for exactly this commit.

        The format was observed on PR #10; it is not a documented contract.
        """
        match = re.fullmatch(r"codex\|([\w.-]+/[\w.-]+)\|(\d+)\|([a-f0-9]{40})\|\d+", job_id)
        if not match:
            raise BridgeError("unknown job")
        repository, number, sha = match.groups()
        states = []
        for page in range(1, 11):
            comments = self._read(f"/repos/{repository}/issues/{number}/comments?per_page=100&page={page}")
            for comment in comments:
                user = comment.get("user") or {}
                if user.get("id") != CODEX_BOT_ID or user.get("type") != "Bot":
                    continue
                found = re.search(r"<!-- codex-review-state:v1 (\{.*?\}) -->", comment.get("body") or "")
                if found:
                    states.append((json.loads(found[1]).get("code_review") or {}, comment.get("id")))
            if len(comments) < 100:
                break
        else:
            raise BridgeError("too many comments to read them all")
        states = [item for item in states if item[0].get("commit_sha") == sha]
        if len(states) > 1:
            raise BridgeError("more than one review state for this commit")
        if not states or states[0][0].get("status") != "completed":
            return Report("running")
        findings, comment_id = states[0][0].get("has_any_findings"), states[0][1]
        reference = f"{repository}/pull/{number}@{sha}"
        return Report(
            "succeeded", approved=not findings if type(findings) is bool else None,
            evidence=(f"https://github.com/{repository}/pull/{number}#issuecomment-{comment_id}",),
            feedback=f"Codex reported findings on {sha}; read them on the pull request" if findings else "",
            result_ref=reference)

    def find(self, key):
        raise BridgeError("a missing comment does not prove that it was never posted")

    def cancel(self, job_id):
        raise BridgeError("a requested review cannot be cancelled")


def check_record(comment, expected, owner_id):
    """Compare a GitHub comment that asks for a dispatch with the local record.

    Returns the problems. Passing is NOT an approval: cloud runs post as the owner,
    so only a signed approval authorizes anything. The comment's prose is ignored.
    """
    user = comment.get("user") or {}
    if type(owner_id) is not int or user.get("id") != owner_id or user.get("type") != "User":
        return ["comment is not from the configured owner"]
    if not comment.get("created_at") or comment.get("created_at") != comment.get("updated_at"):
        return ["comment was edited"]
    blocks = re.findall(r"```json\n(.*?)\n```", comment.get("body") or "", re.S)
    try:
        record, = map(json.loads, blocks)
        same_shape = set(record) == set(expected)
    except (TypeError, ValueError):
        return ["exactly one JSON block is required"]
    if not same_shape:
        return ["unexpected or missing fields"]
    return [f"{name} does not match" for name in sorted(expected) if record[name] != expected[name]]


def expected_record(approval_request):
    """The fields such a comment must repeat, from Engine.approval_request()."""
    selection = approval_request["plan"]["selection"]
    return {"protocol": 1, "task_id": approval_request["task_id"], "digest": approval_request["digest"],
            "base_sha": approval_request["base_sha"], "agent": approval_request["agent"],
            "model": selection["model_requested"], "effort": selection["effort_requested"]}


def main():
    config = load_config()
    report = {adapter.agent: adapter.blockers() for adapter in (RoutineBridge(config), CodexReviewBridge(config))}
    blocked = any(report.values())
    print(json.dumps({"activation": "blocked" if blocked else "possible", "blockers": report}, indent=2))
    return 2 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
