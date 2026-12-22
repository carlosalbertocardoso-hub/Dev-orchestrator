"""Adapter and verifier boundaries, with in-memory fakes. No real provider exists."""

from dataclasses import dataclass, field
from typing import Protocol


class DispatchRejected(Exception):
    """The provider definitely did not accept the job. Any other error is ambiguous."""


@dataclass(frozen=True)
class Request:
    """What an adapter is asked to do. The sandbox fields are requirements for a
    future real adapter; nothing in this package enforces them."""

    key: str  # idempotency key, unique per activation
    agent: str
    role: str
    prompt: str
    fingerprint: str
    repository: str
    branch: str
    base_sha: str
    max_turns: int
    timeout_seconds: int
    writable_paths: tuple[str, ...]
    excluded_paths: tuple[str, ...]
    verification_commands: tuple[str, ...]  # untrusted data, never run here
    feedback: str | None = None  # untrusted data from the previous attempt
    review_of: str | None = None  # job_id whose result a review must inspect
    result_ref: str | None = None  # exact result a review must inspect
    task_id: str | None = None
    digest: str | None = None  # what was approved
    model: str | None = None
    effort: str | None = None
    sandbox: str = "read-only"
    network: bool = False
    secrets: bool = False


@dataclass(frozen=True)
class Receipt:
    job_id: str
    session_id: str | None = None
    url: str | None = None


@dataclass(frozen=True)
class Report:
    status: str  # running | succeeded | failed | cancelled
    base_sha: str | None = None
    turns: int | None = None
    output: str = ""
    changed_paths: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()
    approved: bool | None = None  # reviews only
    feedback: str = ""
    actual_cents: int | None = None  # observed money; None = unknown
    subscription_units: int | None = None  # observed consumption; not money
    result_ref: str | None = None  # immutable pointer to what was produced or reviewed
    model_effective: str | None = None  # None = not observable
    effort_effective: str | None = None


@dataclass(frozen=True)
class Verdict:
    passed: bool | None
    evidence: tuple[str, ...] = ()
    feedback: str = ""


class AgentAdapter(Protocol):
    agent: str

    def available(self) -> bool: ...
    def head_sha(self, repository: str, branch: str) -> str: ...
    def dispatch(self, request: Request) -> Receipt: ...
    def poll(self, job_id: str) -> Report: ...
    def find(self, key: str) -> Receipt | None:
        """None only if the provider confirms the job does not exist; raise if unsure."""
    def cancel(self, job_id: str) -> Report: ...


class Verifier(Protocol):
    def verify(self, request_commands: tuple[str, ...], report: Report) -> Verdict: ...


@dataclass
class FakeAgent:
    """Stands in for a remote provider; it outlives the engine, like a real one.

    ``reports`` are consumed one per job, the last one repeating. ``dispatch_errors``
    are raised in order, "lost" ones after the job was accepted.
    """

    simulated = True  # anything without this is treated as a real provider
    agent: str
    head: str
    reports: list = field(default_factory=list)
    dispatch_errors: list = field(default_factory=list)  # (accepted, exception)
    up: bool = True
    find_error: Exception | None = None
    requests: list = field(default_factory=list)
    jobs: dict = field(default_factory=dict)
    cancelled: list = field(default_factory=list)

    def available(self):
        return self.up

    def head_sha(self, repository, branch):
        return self.head

    def dispatch(self, request):
        self.requests.append(request)
        accepted, error = self.dispatch_errors.pop(0) if self.dispatch_errors else (True, None)
        if accepted:
            report = self.reports.pop(0) if len(self.reports) > 1 else self.reports[0]
            self.jobs[f"job-{self.agent}-{len(self.jobs) + 1}"] = (request.key, report)
        if error:
            raise error
        job_id = list(self.jobs)[-1]
        return Receipt(job_id, "session-" + job_id)

    def poll(self, job_id):
        return self.jobs[job_id][1]

    def find(self, key):
        if self.find_error:
            raise self.find_error
        for job_id, (stored, _) in self.jobs.items():
            if stored == key:
                return Receipt(job_id, "session-" + job_id)
        return None

    def cancel(self, job_id):
        self.cancelled.append(job_id)
        return Report("cancelled", actual_cents=self.jobs[job_id][1].actual_cents)


@dataclass
class FakeVerifier:
    """Returns scripted verdicts and records the commands without running them."""

    verdicts: list = field(default_factory=lambda: [Verdict(True, ("simulated check passed",))])
    seen: list = field(default_factory=list)

    def verify(self, request_commands, report):
        self.seen.append(request_commands)
        return self.verdicts.pop(0) if len(self.verdicts) > 1 else self.verdicts[0]
