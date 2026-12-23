"""The single orchestration entry point. Simulation only: adapters are fakes.

Every check fails closed. Claude Code develops, Codex reviews, and nothing here
ever replaces one with the other.
"""

import json
import threading
import time
from dataclasses import asdict, dataclass, replace
from hashlib import sha256

from .adapters import DispatchRejected, FakeAgent, Receipt, Report, Request, Verdict
from .model_policy import candidates
from .operators import AuthenticationError
from .policies import _path, validate
from .prompt_compiler import compile_prompt
from .redaction import has_secret, redact
from .router import load_catalog, route
from .store import TERMINAL, Conflict, IncidentOpen, Replayed, Store, Unaccounted, expired, load_spec
from .task_spec import Limits, TaskSpec, canonical_json

_REPORT_STATUS = ("running", "succeeded", "failed", "cancelled")


_LEGACY = "stored report has no result reference; new verifiable evidence is needed"


class Rejected(ValueError):
    """The request was refused and nothing was stored or changed."""


@dataclass(frozen=True)
class Approval:
    """An authorization for exactly one digest. Without ``operators`` (simulation
    only) the caller is trusted to say who gave it."""

    digest: str
    approver: str
    approver_kind: str  # "human" or "dot"
    accept_unknown_usage: bool = False
    authorize_high_impact: bool = False


def review_spec(spec):
    """The read-only Codex review that follows a development task."""
    return replace(spec, task_type="review", permissions=("read",),
                   required_capabilities=("review",), preferred_model=None)


def _context_size(text):
    return "small" if len(text) <= 4_000 else "medium" if len(text) <= 20_000 else "large"


def _digest(value):
    return sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _within(path, roots):
    return any((path + "/").startswith(root + "/") for root in roots)


def _strings(value):
    return type(value) is tuple and all(type(item) is str for item in value)


def _count(value):
    return value is None or (type(value) is int and value >= 0)


def _well_formed(report):
    return (type(report) is Report and report.status in _REPORT_STATUS
            and all(value is None or type(value) is str for value in
                    (report.result_ref, report.model_effective, report.effort_effective))
            and _count(report.actual_cents) and _count(report.subscription_units)
            and _count(report.turns) and type(report.output) is str
            and type(report.feedback) is str and _strings(report.evidence)
            and _strings(report.changed_paths))


class Engine:
    def __init__(self, path, adapters, verifier, *, catalog=None, limits=Limits(), clock=time.time,
                 operators=None, verify_timeout_seconds=60):
        if set(adapters) != {"claude-code", "codex"} or any(
                adapter.agent != name for name, adapter in adapters.items()):
            raise Rejected("exactly one adapter each for claude-code and codex is required")
        if operators is None and any(
                type(adapter) is not FakeAgent for adapter in adapters.values()):
            raise Rejected("adapters that are not simulated need authenticated operators")
        self.operators, self.verify_timeout = operators, verify_timeout_seconds
        self.adapters, self.verifier = dict(adapters), verifier
        self.catalog = catalog if catalog is not None else load_catalog()
        self.limits, self.clock = limits, clock
        self.store = Store(path, clock)

    # -- planning: reuse the compiler and the router, then make them agree -----

    def _plan(self, spec, failures=0):
        """Return (prompt result, route and model choice, blockers) for one assignment."""
        claude = self.adapters["claude-code"].available() is True
        result = compile_prompt(spec, claude_available=claude, limits=self.limits)
        if result.prompt is None:
            return result, None, list(result.incidents)
        decision = route({
            "id": spec.task_id,
            "type": spec.task_type,
            "difficulty": spec.complexity,
            "risk": spec.risk,
            "context": _context_size(spec.context),
            "required_capabilities": sorted({c.strip().casefold() for c in spec.required_capabilities}),
            "acceptance_criteria": list(spec.acceptance_criteria),
        }, self.catalog)
        selected = decision["selected"]
        if not selected:
            return result, None, [f"router: {decision['block_reason']}"]
        if selected["agent"] != result.recipient:
            return result, None, [f"router selected {selected['agent']}, prompt is for {result.recipient}"]
        adapter = self.adapters[result.recipient]
        if adapter.available() is not True:
            return result, None, [f"{result.recipient} unavailable"]
        options = candidates(spec, failures)
        selection = options[0]
        if type(adapter) is not FakeAgent:  # an adapter cannot declare itself simulated
            if selected["surface"] != adapter.surface:
                return result, None, [f"route is for {selected['surface']}, not {adapter.surface}"]
            selection, blockers = adapter.resolve(options, spec)
            if blockers:
                return result, None, blockers
            if selected["model_requested"] not in (None, selection.model_requested):
                return result, None, ["route and authorized profile disagree on the model"]
        return result, {"route_id": selected["route_id"], "selection": asdict(selection)}, []

    def _gate(self, spec):
        """Everything that must hold right before any activation."""
        # Failed attempts can raise the model, which changes what was approved.
        failures = sum(1 for a in self.store.attempts(spec.task_id, "execute") if a["signature"])
        result, plan, blockers = self._plan(spec, failures)
        review, review_plan = None, None
        if not blockers and spec.task_type == "development":
            review, review_plan, blockers = self._plan(review_spec(spec))
        if not blockers:
            head = self.adapters[result.recipient].head_sha(spec.repository, spec.branch)
            if head != spec.base_sha:
                blockers = ["base_sha does not match the branch head"]
        if spec.budget.api_used_cents or any(c.actual_cents for c in spec.provider_costs):
            blockers = blockers + ["task records spent money; escalate to Dot"]
        if self.store.open_incidents():
            blockers = blockers + ["unacknowledged spend incident"]
        if blockers:
            return None, None, blockers
        request = {
            "task_id": spec.task_id,
            "fingerprint": result.fingerprint,
            "agent": result.recipient,
            "plan": plan,
            "review_fingerprint": review.fingerprint if review else None,
            "review_plan": review_plan,
            "scope": {key: getattr(spec, key) for key in
                      ("repository", "branch", "allowed_paths", "excluded_paths", "permissions")},
            "base_sha": spec.base_sha,
            "budget": {
                "money": asdict(spec.budget),
                "providers": [asdict(c) for c in spec.provider_costs],
                "max_turns": spec.max_turns,
                "timeout_seconds": spec.timeout_seconds,
                "max_iterations": spec.max_iterations,
            },
        }
        return {"request": request, "digest": _digest(request), "result": result,
                "review": review}, plan, []

    # -- submission and authorization ----------------------------------------

    def _check_input(self, spec):
        if type(spec) is not TaskSpec or type(spec.task_id) is not str or not spec.task_id.strip():
            raise Rejected("a TaskSpec with a task_id is required")
        try:
            text = spec.serialize()
        except (TypeError, ValueError):
            raise Rejected("TaskSpec is not serializable") from None
        try:  # everything stored must be readable after a restart
            intact = load_spec(text).serialize() == text
        except (TypeError, KeyError, ValueError):
            intact = False
        if not intact:
            raise Rejected("TaskSpec is malformed")
        if has_secret(text):
            raise Rejected("TaskSpec looks like it contains a secret")

    def submit(self, spec):
        """Queue and validate a task. Resubmitting the same spec is a no-op."""
        self._check_input(spec)
        if not self.store.create(spec):
            task = self.store.get(spec.task_id)
            if task.spec.serialize() != spec.serialize():
                raise Rejected("task_id already used by a different TaskSpec; use revise")
            return self._specify(task)
        return self._specify(self.store.get(spec.task_id))

    def revise(self, spec):
        """Replace a spec that is waiting for approval. Old approvals stop counting."""
        self._check_input(spec)
        task = self.store.get(spec.task_id)
        if task.state != "awaiting_approval":
            raise Rejected("only a task awaiting approval can be revised")
        return self._specify(self.store.move(task, "specified", spec=spec, approval=None))

    def _specify(self, task):
        """Advance queued -> awaiting_approval, resuming wherever it stopped."""
        try:
            claude = self.adapters["claude-code"].available() is True
            errors = validate(task.spec, claude_available=claude, limits=self.limits)
            if task.state in ("queued", "specified", "prompt_validated") and errors:
                return self.store.move(task, "blocked", reason="; ".join(errors))
            if task.state == "queued":
                task = self.store.move(task, "specified")
            if task.state == "specified":
                gate, _, blockers = self._gate(task.spec)
                if blockers:
                    return self._block(task, "; ".join(blockers))
                task = self.store.move(task, "prompt_validated",
                                       detail={"fingerprint": gate["result"].fingerprint})
            if task.state == "prompt_validated":
                task = self.store.move(task, "awaiting_approval")
        except Conflict:
            task = self.store.get(task.task_id)
        return task

    def approval_request(self, task_id):
        """What an approver is being asked to authorize, with its digest."""
        task = self.store.get(task_id)
        # A review whose approval expired waits in "review", keeping the finished work.
        if task.state != "awaiting_approval" and not (task.state == "review" and not task.approval):
            raise Rejected("task is not awaiting approval")
        gate, _, blockers = self._gate(task.spec)
        if blockers:
            raise Rejected("; ".join(blockers))
        return {"digest": gate["digest"], **gate["request"]}

    def _authenticate(self, action, payload, credential):
        """Return (kind, nonce), or (None, None) in simulation without operators."""
        if self.operators is None:
            return None, None
        try:
            kind = self.operators.verify(action, payload, credential, self.clock())
        except AuthenticationError as error:
            raise Rejected(str(error)) from None
        return kind, credential.nonce

    def approve(self, task_id, approval, credential=None):
        task = self.store.get(task_id)
        current = self.approval_request(task_id)["digest"]
        spec = task.spec
        if (type(approval) is not Approval or approval.approver_kind not in ("human", "dot")
                or type(approval.approver) is not str or not approval.approver.strip()):
            raise Rejected("invalid approval")
        if approval.digest != current:
            raise Rejected("approval does not match the current request")
        kind, nonce = self._authenticate("approve", {
            "task_id": task_id, "digest": approval.digest,
            "accept_unknown_usage": approval.accept_unknown_usage,
            "authorize_high_impact": approval.authorize_high_impact}, credential)
        if nonce and (kind, credential.operator) != (approval.approver_kind, approval.approver):
            raise Rejected("approval names a different operator")
        # Quota is never observable in this phase, so usage is always unknown.
        if approval.accept_unknown_usage is not True:
            raise Rejected("unknown cost and quota must be accepted explicitly")
        if spec.risk == "critical" or spec.reversibility == "irreversible":
            if approval.approver_kind != "human" or approval.authorize_high_impact is not True:
                raise Rejected("critical or irreversible work needs specific human authorization")
        record = dict(asdict(approval), approver=redact(approval.approver), at=self.clock(),
                      expires_at=credential.expires_at if nonce else None)
        try:
            return self.store.move(task, task.state, approval=record,
                                   detail={"approval": record}, nonce=nonce)
        except Replayed as error:
            raise Rejected(str(error)) from None

    # -- activation -----------------------------------------------------------

    def dispatch(self, task_id):
        """Activate the approved agent. A no-op unless the task awaits approval."""
        task = self.store.get(task_id)
        if task.state != "awaiting_approval" or not task.approval:
            return task
        spec = task.spec
        try:
            gate, _, blockers = self._gate(spec)
            if blockers:
                return self._block(task, "; ".join(blockers))
            if task.approval["digest"] != gate["digest"]:
                return self.store.move(task, "awaiting_approval", approval=None,
                                       reason="approval invalidated: the request changed")
            if expired(task.approval, self.clock()):
                return self.store.move(task, "awaiting_approval", approval=None,
                                       reason="approval expired")
            done = self.store.attempts(task_id, "execute")
            if len(done) >= min(spec.max_iterations, self.limits.max_iterations):
                return self.store.move(task, "failed", reason="iteration limit reached")
            attempt = self._attempt(task_id, "execute", len(done) + 1, gate["result"].recipient)
            used = self._turns_used(task_id)
            if used is None:
                return self._block(task, "earlier turn usage is unknown")
            if used >= spec.max_turns:
                return self._block(task, "turn budget exhausted")
            task = self.store.move(task, "dispatched", attempt=attempt,
                                   detail={"key": attempt["key"], "digest": gate["digest"],
                                           "selection": gate["request"]["plan"]["selection"],
                                           "prompt_version": spec.prompt_version,
                                           "catalog_version": self.catalog.get("version")})
        except Conflict:
            return self.store.get(task_id)
        except IncidentOpen:
            return self._settle_block(task, "unacknowledged spend incident")
        except Unaccounted:
            return self._hold(task)
        feedback = done[-1]["feedback"] if done else None
        return self._send(task, attempt, spec, gate["result"], feedback,
                          turns_left=spec.max_turns - used, digest=gate["digest"],
                          selection=gate["request"]["plan"]["selection"])

    def _hold(self, task):
        """Not an error of this task: wait until the other job is accounted for."""
        self.store.note(task.task_id, "dispatch_held",
                        {"reason": "a stopped task may still have a live job"})
        return task

    @staticmethod
    def _attempt(task_id, role, number, agent):
        return {"key": f"{task_id}:{role}:{number}", "role": role, "number": number, "agent": agent}

    def _turns_used(self, task_id, excluding=None):
        """Turns across all attempts of the task, or None if a finished one is unknown."""
        total = 0
        for attempt in self.store.attempts(task_id):
            if attempt["key"] == excluding:
                continue
            if attempt["turns"] is None and attempt["status"] in ("succeeded", "failed"):
                return None
            total += attempt["turns"] or 0
        return total

    def _send(self, task, attempt, spec, result, feedback, review_of=None, *, turns_left,
              digest, selection, result_ref=None):
        """The intent is already durable. Call the adapter exactly once."""
        key, adapter = attempt["key"], self.adapters[attempt["agent"]]
        write = "write" in spec.permissions and attempt["role"] == "execute"
        request = Request(
            key=key, agent=attempt["agent"], role=attempt["role"], prompt=result.prompt,
            fingerprint=result.fingerprint, repository=spec.repository, branch=spec.branch,
            base_sha=spec.base_sha, max_turns=turns_left, timeout_seconds=spec.timeout_seconds,
            writable_paths=spec.allowed_paths if write else (),
            excluded_paths=spec.excluded_paths, verification_commands=spec.verification_commands,
            feedback=feedback, review_of=review_of, sandbox="workspace-write" if write else "read-only",
            result_ref=result_ref, task_id=task.task_id, digest=digest,
            model=selection["model_requested"], effort=selection["effort_requested"],
        )
        problem = self.store.begin_send(key)
        if problem == "superseded" or (problem and self.store.get(task.task_id).state in TERMINAL):
            return self.store.get(task.task_id)
        if problem:
            return self._settle_block(task, problem)
        try:
            receipt = adapter.dispatch(request)
            if type(receipt) is not Receipt or type(receipt.job_id) is not str or not receipt.job_id:
                raise TypeError("malformed receipt")
        except DispatchRejected:
            self.store.set_attempt(key, status="rejected")
            return self._settle(task, "failed", reason="adapter rejected the dispatch")
        except Exception as error:  # ambiguous: the job may exist. Never resend.
            self.store.set_attempt(key, status="unknown")
            return self._settle(task, "dispatch_unknown",
                                reason=f"ambiguous dispatch ({type(error).__name__})")
        before = self.store.adopt_receipt(key, receipt.job_id, receipt.session_id)
        state = "running" if attempt["role"] == "execute" else "review"
        moved = self._settle(task, state, detail={"key": key, "job_id": receipt.job_id,
                                                  "session_id": receipt.session_id,
                                                  "url": receipt.url})
        return self._compensate(moved, key, superseded=before == "not_found")

    def _compensate(self, task, key, *, superseded):
        """Stop a job whose receipt arrived after the task gave up on it: cancelled,
        stopped, or (superseded) already declared never accepted."""
        if superseded or task.state in TERMINAL or task.state == "awaiting_approval":
            attempt = next(a for a in self.store.attempts(task.task_id) if a["key"] == key)
            if attempt["status"] == "sent":
                self._stop_job(task.task_id, attempt)
        return task

    def _settle(self, task, state, **changes):
        try:
            return self.store.move(task, state, **changes)
        except Conflict:
            self.store.note(task.task_id, "late_result", {"intended_state": state})
            return self.store.get(task.task_id)

    # -- progress -------------------------------------------------------------

    def advance(self, task_id):
        """Take at most one step. Safe to call again after a restart."""
        task = self.store.get(task_id)
        try:
            if task.state in ("queued", "specified", "prompt_validated"):
                return self._specify(task)
            if task.state == "awaiting_approval":
                return self.dispatch(task_id)
            if task.state == "running":
                return self._collect(task)
            if task.state == "verifying":
                return self._verify(task)
            if task.state == "review":
                return self._review(task)
        except Conflict:
            return self.store.get(task_id)
        return task

    def run(self, task_id, max_steps=20):
        task = self.store.get(task_id)
        for _ in range(max_steps):
            before = task.version
            task = self.advance(task_id)
            if task.version == before or task.state in TERMINAL:
                break
        return task

    def _poll(self, task, attempt):
        """Return (task, report). report is None when the step is already settled."""
        def late():  # read the clock after the adapter answered, not before
            return self.clock() - attempt["started_at"] > task.spec.timeout_seconds

        try:
            report = self.adapters[attempt["agent"]].poll(attempt["job_id"])
        except Exception as error:
            if late():
                return self._block(task, "timeout; job state unknown", state="failed"), None
            self.store.note(task.task_id, "poll_error", {"error": type(error).__name__})
            return task, None
        overdue = late()
        if not _well_formed(report):
            return self._block(task, "malformed adapter report"), None
        # Record what was spent before judging anything else.
        self._record_usage(attempt["key"], report)
        if report.status != "running":  # finished: there is nothing left to cancel
            self.store.set_attempt(attempt["key"], status=report.status)
        if overdue:
            self.store.note(task.task_id, "late_report", {
                "key": attempt["key"], "status": report.status, "turns": report.turns,
                "actual_cents": report.actual_cents, "approved": report.approved,
                "evidence": [redact(e) for e in report.evidence]})
        if report.actual_cents:
            return self._block(task, "spend incident: observed cost exceeds policy"), None
        if overdue:
            return self._block(task, "timeout", state="failed"), None
        if report.status == "cancelled":
            return self.store.move(task, "failed", reason="job was cancelled by the provider"), None
        problem = self._problem(task.spec, attempt, report)
        if problem:
            return self._block(task, problem), None
        if report.status == "running":
            return task, None
        return task, report

    def _record_usage(self, key, report):
        """Store what was observed; unknown (None) never erases an earlier figure."""
        self.store.record_usage(key, actual_cents=report.actual_cents,
                                subscription_units=report.subscription_units, turns=report.turns)

    def _problem(self, spec, attempt, report):
        """Checks on what the adapter reports, also while running. Only known values
        can break a limit. Self-reported, so not a sandbox."""
        succeeded = report.status == "succeeded"
        dispatched = [e["detail"]["selection"] for e in self.store.events(attempt["task_id"])
                      if e["detail"].get("key") == attempt["key"] and "selection" in e["detail"]]
        for name, wanted in (("model_effective", "model_requested"),
                             ("effort_effective", "effort_requested")):
            seen = getattr(report, name)
            if seen is not None and dispatched and seen != dispatched[0][wanted]:
                return f"{name} differs from what was approved"
        # An unfinished or failed job may omit SHA and turns. A review of an exact
        # result (checked below) already names a commit, so it may omit the base.
        exact = attempt["role"] == "review" and report.result_ref is not None
        if ((succeeded and not exact) or report.base_sha) and report.base_sha != spec.base_sha:
            return "result was produced from a different SHA"
        if succeeded and report.turns is None:
            return "turn limit not verifiable"
        if report.turns is not None:
            earlier = self._turns_used(attempt["task_id"], excluding=attempt["key"])
            if earlier is None or earlier + report.turns > spec.max_turns:
                return "turn limit exceeded or not verifiable"
        if attempt["role"] == "review" and succeeded:
            execution = self.store.attempts(attempt["task_id"], "execute")[-1]
            if self._legacy(execution):
                # Keep what the review said, but it proves nothing about which result.
                self.store.note(attempt["task_id"], "unusable_review", {
                    "key": attempt["key"], "approved": report.approved,
                    "result_ref": report.result_ref, "evidence": [redact(e) for e in report.evidence]})
                return _LEGACY
            if report.result_ref != json.loads(execution["report"])["result_ref"]:
                return "review is about a different result"
        if attempt["role"] == "review" or "write" not in spec.permissions:
            return "read-only work reported changes" if report.changed_paths else None
        if not all(_path(p) and _within(p, spec.allowed_paths) and not _within(p, spec.excluded_paths)
                   for p in report.changed_paths):
            return "changes outside the approved scope"
        return None

    def _collect(self, task):
        attempt = self.store.attempts(task.task_id, "execute")[-1]
        task, report = self._poll(task, attempt)
        if report is None:
            return task
        if report.status == "failed":
            return self._repair(task, attempt, report.output, report.feedback)
        kept = replace(report, output=redact(report.output), feedback=redact(report.feedback),
                       evidence=tuple(map(redact, report.evidence)))
        self.store.set_attempt(attempt["key"], report=canonical_json(asdict(kept)))
        return self.store.move(task, "verifying", detail={
            "key": attempt["key"], "result_ref": report.result_ref,
            "model_effective": report.model_effective, "effort_effective": report.effort_effective})

    @staticmethod
    def _legacy(attempt):
        """Reports stored before schema 3 never said which result they describe."""
        return "result_ref" not in json.loads(attempt["report"])

    def _verify(self, task):
        attempt = self.store.attempts(task.task_id, "execute")[-1]
        if self._legacy(attempt):
            return self.store.move(task, "blocked", reason=_LEGACY)
        data = json.loads(attempt["report"])
        report = Report(**{k: tuple(v) if type(v) is list else v for k, v in data.items()})
        try:
            verdict = self._run_verifier(task, attempt, report)
        except TimeoutError:
            return self.store.move(task, "failed", reason="timeout during local verification")
        except Exception as error:
            return self.store.move(task, "blocked", reason=f"verifier error ({type(error).__name__})")
        if type(verdict) is not Verdict or not _strings(verdict.evidence) or type(verdict.feedback) is not str:
            return self.store.move(task, "blocked", reason="malformed verdict")
        detail = {"key": attempt["key"], "passed": verdict.passed,
                  "evidence": [redact(e) for e in verdict.evidence]}
        if verdict.passed is False:
            return self._repair(task, attempt, report.output, verdict.feedback, detail)
        if verdict.passed is not True or not verdict.evidence:
            return self.store.move(task, "blocked", reason="verification is inconclusive", detail=detail)
        state = "review" if task.spec.task_type == "development" else "completed"
        return self.store.move(task, state, detail=detail)

    def _run_verifier(self, task, attempt, report):
        """Bound the verifier by the task's own deadline. A late verdict is discarded.

        Python cannot kill the thread: a verifier that does real work must also run
        in an isolated process that can be killed.
        """
        deadline = attempt["started_at"] + task.spec.timeout_seconds
        left = deadline - self.clock()
        if left < 0:
            raise TimeoutError
        outcome = {}

        def work():
            try:
                outcome["verdict"] = self.verifier.verify(task.spec.verification_commands, report)
            except BaseException as error:
                outcome["error"] = error

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        thread.join(min(left, self.verify_timeout))
        if thread.is_alive() or self.clock() > deadline:
            raise TimeoutError
        if "error" in outcome:
            if isinstance(outcome["error"], TimeoutError):  # its own error, not our deadline
                raise RuntimeError("verifier timeout")
            raise outcome["error"]
        return outcome["verdict"]

    def _review(self, task):
        number = self.store.attempts(task.task_id, "execute")[-1]["number"]
        current = [a for a in self.store.attempts(task.task_id, "review") if a["number"] == number]
        if not current:
            if self._legacy(self.store.attempts(task.task_id, "execute")[-1]):
                return self.store.move(task, "blocked", reason=_LEGACY)
            if not task.approval:
                return task  # expired: the review needs a new approval
            gate, _, blockers = self._gate(task.spec)
            if not blockers and ( task.approval["digest"] != gate["digest"]):
                blockers = ["approval invalidated before review"]
            if blockers:
                return self.store.move(task, "blocked", reason="; ".join(blockers))
            if expired(task.approval, self.clock()):
                return self.store.move(task, "review", approval=None, reason="approval expired")
            used = self._turns_used(task.task_id)
            if used is None or used >= task.spec.max_turns:
                return self.store.move(task, "blocked", reason="turn budget exhausted"
                                       if used is not None else "earlier turn usage is unknown")
            attempt = self._attempt(task.task_id, "review", number, gate["review"].recipient)
            try:
                task = self.store.move(task, "review", attempt=attempt, detail={
                    "key": attempt["key"], "selection": gate["request"]["review_plan"]["selection"]})
            except IncidentOpen:
                return self.store.move(task, "blocked", reason="unacknowledged spend incident")
            except Unaccounted:
                return self._hold(task)
            execution = self.store.attempts(task.task_id, "execute")[-1]
            return self._send(task, attempt, review_spec(task.spec), gate["review"], None,
                              execution["job_id"], turns_left=task.spec.max_turns - used,
                              digest=gate["digest"], selection=gate["request"]["review_plan"]["selection"],
                              result_ref=json.loads(execution["report"])["result_ref"])
        attempt = current[0]
        if not attempt["job_id"]:
            return task  # interrupted while sending: needs recover()
        task, report = self._poll(task, attempt)
        if report is None:
            return task
        execution = self.store.attempts(task.task_id, "execute")[-1]
        detail = {"key": attempt["key"], "approved": report.approved,
                  "evidence": [redact(e) for e in report.evidence]}
        if report.status == "succeeded" and report.approved is True and report.evidence:
            return self.store.move(task, "completed", detail=detail)
        if report.status == "failed" or report.approved is False:
            output = json.loads(execution["report"])["output"]
            return self._repair(task, execution, output, report.feedback, detail)
        return self.store.move(task, "blocked", reason="review is inconclusive", detail=detail)

    def _repair(self, task, attempt, output, feedback, detail=None):
        """Allow another bounded attempt only if the last one changed something."""
        feedback = redact(feedback)
        signature = _digest([redact(output), feedback])
        earlier = [a for a in self.store.attempts(task.task_id, "execute")
                   if a["number"] < attempt["number"] and a["signature"]]
        self.store.set_attempt(attempt["key"], signature=signature, feedback=feedback)
        detail = dict(detail or {}, key=attempt["key"])
        if any(a["signature"] == signature or (feedback and a["feedback"] == feedback) for a in earlier):
            return self.store.move(task, "blocked", reason="no progress: repeated result", detail=detail)
        if attempt["number"] >= min(task.spec.max_iterations, self.limits.max_iterations):
            return self.store.move(task, "failed", reason="iteration limit reached", detail=detail)
        return self.store.move(task, "awaiting_approval", reason="repair pending", detail=detail)

    # -- interruption ---------------------------------------------------------

    def _stop_job(self, task_id, attempt):
        if not attempt["job_id"]:
            self.store.note(task_id, "cancel_unconfirmed",
                            {"key": attempt["key"], "warning": "an activation may still be live"})
            return
        try:
            report = self.adapters[attempt["agent"]].cancel(attempt["job_id"])
            if not _well_formed(report):
                raise TypeError("malformed report")
        except Exception as error:
            self.store.note(task_id, "cancel_unconfirmed",
                            {"key": attempt["key"], "error": type(error).__name__})
            return
        self._record_usage(attempt["key"], report)
        detail = {"key": attempt["key"], "job_id": attempt["job_id"], "status": report.status}
        if report.status == "running":  # no evidence it stopped: keep it pending
            self.store.note(task_id, "cancel_unconfirmed", detail)
            return
        self.store.set_attempt(attempt["key"], status=report.status)
        self.store.note(task_id, "cancel", detail)

    def _stop_pending(self, task_id):
        """Retry cancellations that have not been confirmed."""
        for attempt in self.store.attempts(task_id):
            if attempt["status"] == "sent":
                self._stop_job(task_id, attempt)

    def _block(self, task, reason, *, state="blocked"):
        """Stop the task and ask the provider to stop any job still in flight."""
        task = self.store.move(task, state, reason=reason)
        self._stop_pending(task.task_id)
        return task

    def _settle_block(self, task, reason):
        try:
            return self._block(task, reason)
        except Conflict:
            return self.store.get(task.task_id)

    def cancel(self, task_id, by):
        for _ in range(3):
            task = self.store.get(task_id)
            if task.state in TERMINAL:
                self._stop_pending(task_id)
                return task
            try:
                task = self.store.move(task, "cancelled", reason=f"cancelled by {redact(by)}")
            except Conflict:
                continue
            for attempt in self.store.attempts(task_id):
                if attempt["status"] in ("intent", "unknown", "sent"):
                    self._stop_job(task_id, attempt)
            return task
        raise Conflict(task_id)

    def recover(self, task_id):
        """Call after a restart, when no other process is sending this task."""
        task = self.store.get(task_id)
        if task.state in TERMINAL:
            self._stop_pending(task_id)
        attempts = self.store.attempts(task_id)
        if task.state not in ("dispatched", "review") or not attempts:
            return task
        last = attempts[-1]
        if task.state == "review" and last["role"] != "review":
            return task
        try:
            if last["status"] == "intent":
                self.store.set_attempt(last["key"], status="unknown")
                return self.store.move(task, "dispatch_unknown", reason="interrupted while dispatching")
            if task.state == "dispatched" and last["job_id"]:
                return self.store.move(task, "running", detail={"key": last["key"]})
            if last["status"] == "unknown":
                return self.store.move(task, "dispatch_unknown", reason="ambiguous dispatch")
            if last["status"] == "withheld":
                return self.store.move(task, "blocked", reason="dispatch was withheld")
            if last["status"] == "rejected":
                return self.store.move(task, "failed", reason="adapter rejected the dispatch")
        except Conflict:
            return self.store.get(task_id)
        return task

    def reconcile(self, task_id, by):
        """Ask the provider about an ambiguous activation. Never resends by itself."""
        task = self.store.get(task_id)
        attempts = self.store.attempts(task_id)
        # A stopped task may still have an activation nobody has identified yet.
        orphan = (task.state in TERMINAL and attempts and not attempts[-1]["job_id"]
                  and attempts[-1]["status"] in ("intent", "unknown"))
        if task.state != "dispatch_unknown" and not orphan:
            if task.state in TERMINAL:
                self._stop_pending(task_id)
            return task
        attempt = attempts[-1]
        try:
            receipt = self.adapters[attempt["agent"]].find(attempt["key"])
            if receipt is not None and (type(receipt) is not Receipt or not receipt.job_id):
                raise TypeError("malformed receipt")
        except Exception as error:
            self.store.note(task_id, "reconcile_inconclusive", {"error": type(error).__name__})
            return task
        detail = {"key": attempt["key"], "by": redact(by), "found": receipt is not None}
        try:
            if receipt:
                before = self.store.adopt_receipt(attempt["key"], receipt.job_id, receipt.session_id)
                state = "running" if attempt["role"] == "execute" else "review"
                if not orphan:
                    try:
                        return self.store.move(task, state, detail=detail)
                    except Conflict:
                        pass
                self.store.note(task_id, "late_receipt", dict(detail, job_id=receipt.job_id))
                return self._compensate(self.store.get(task_id), attempt["key"],
                                        superseded=before == "not_found")
            if orphan:  # not found proves nothing while a send may still be in flight
                return task
            self.store.set_attempt(attempt["key"], status="not_found")
            if attempt["role"] == "review":
                return self.store.move(task, "blocked", detail=detail,
                                       reason="review was never accepted; escalate to Dot")
            return self.store.move(task, "awaiting_approval", approval=None, detail=detail,
                                   reason="not accepted by the provider; approve again to retry")
        except Conflict:
            return self.store.get(task_id)

    def confirm_stopped(self, task_id, by, approver_kind, credential=None):
        """A person confirms, at the provider, that a stopped task has no live job.

        Needed where cancellation cannot be automated. It says nothing about cost.
        """
        if self.store.get(task_id).state not in TERMINAL:
            raise Rejected("cancel the task first")
        nonce = self._require_person("confirm_stopped", {"task_id": task_id}, by, approver_kind, credential)
        try:
            return self.store.confirm_stopped(task_id, redact(by), nonce)
        except Replayed as error:
            raise Rejected(str(error)) from None

    def acknowledge_incident(self, incident_id, by, approver_kind, *, actual_cents, credential=None):
        """Accept spend already seen. It authorizes no further spend."""
        nonce = self._require_person("acknowledge_incident", {
            "incident_id": incident_id, "actual_cents": actual_cents}, by, approver_kind, credential)
        try:
            done = self.store.acknowledge(incident_id, redact(by), actual_cents, nonce)
        except Replayed as error:
            raise Rejected(str(error)) from None
        if not done:
            raise Rejected("no open incident with that amount; read it again")

    def _require_person(self, action, payload, by, approver_kind, credential):
        kind, nonce = self._authenticate(action, payload, credential)
        if nonce and (kind, credential.operator) != (approver_kind, by):
            raise Rejected("credential belongs to a different operator")
        if approver_kind != "human" or not by.strip():
            raise Rejected("only a person can do this")
        return nonce
