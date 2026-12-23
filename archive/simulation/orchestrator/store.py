"""Durable task state in SQLite. One short transaction per change."""

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass

from .task_spec import Budget, ProviderCost, TaskSpec, canonical_json

SCHEMA_VERSION = 3  # 2 added attempts.turns, 3 added nonces
TERMINAL = frozenset({"completed", "blocked", "failed", "cancelled"})
_STOP = {"blocked", "failed", "cancelled"}
TRANSITIONS = {
    "queued": {"specified"},
    "specified": {"prompt_validated"},
    "prompt_validated": {"awaiting_approval"},
    # "specified" is a revision; it discards the approval.
    "awaiting_approval": {"specified", "dispatched"},
    "dispatched": {"running", "dispatch_unknown"},
    "running": {"verifying", "awaiting_approval"},
    "verifying": {"review", "completed", "awaiting_approval"},
    "review": {"completed", "awaiting_approval", "dispatch_unknown"},
    "dispatch_unknown": {"running", "review", "awaiting_approval"},
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY, spec TEXT NOT NULL, state TEXT NOT NULL,
    version INTEGER NOT NULL, approval TEXT, reason TEXT,
    created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS attempts (
    key TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(task_id),
    role TEXT NOT NULL, number INTEGER NOT NULL, agent TEXT NOT NULL,
    status TEXT NOT NULL, job_id TEXT, session_id TEXT, report TEXT,
    signature TEXT, feedback TEXT, actual_cents INTEGER, subscription_units INTEGER,
    turns INTEGER,
    started_at REAL NOT NULL, UNIQUE (task_id, role, number));
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, at REAL NOT NULL,
    kind TEXT NOT NULL, state TEXT NOT NULL, version INTEGER NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY, attempt_key TEXT NOT NULL UNIQUE, actual_cents INTEGER NOT NULL,
    acknowledged_by TEXT);
CREATE TABLE IF NOT EXISTS nonces (nonce TEXT PRIMARY KEY, action TEXT NOT NULL, at REAL NOT NULL);
"""


class Conflict(Exception):
    """Somebody else changed the task first."""


class IncidentOpen(Exception):
    """An unacknowledged spend incident forbids reserving a new activation."""


class Unaccounted(Exception):
    """A stopped task may still have a live job, so nothing new may start."""


class Replayed(Exception):
    """This operator credential was already used."""


_LIVE = ("intent", "unknown", "sent")


def expired(approval, now):
    """Signed approvals carry an expiry; simulated ones do not."""
    expires_at = (approval or {}).get("expires_at")
    return expires_at is not None and now >= expires_at


def _refuse_activation(db, task_id):
    """What forbids any new activation, both when reserving and right before sending."""
    if db.execute("SELECT 1 FROM incidents WHERE acknowledged_by IS NULL LIMIT 1").fetchone():
        raise IncidentOpen(task_id)
    if db.execute("SELECT 1 FROM attempts a JOIN tasks t ON t.task_id=a.task_id WHERE "
                  "t.state IN ('completed','blocked','failed','cancelled') AND "
                  "a.status IN ('intent','unknown','sent') LIMIT 1").fetchone():
        raise Unaccounted(task_id)


@dataclass(frozen=True)
class Task:
    task_id: str
    spec: TaskSpec
    state: str
    version: int
    approval: dict | None
    reason: str | None


def load_spec(text):
    data = json.loads(text)
    data["budget"] = Budget(**data["budget"])
    data["provider_costs"] = tuple(ProviderCost(**item) for item in data["provider_costs"])
    return TaskSpec(**{k: tuple(v) if type(v) is list else v for k, v in data.items()})


class Store:
    """Opens a connection per transaction, so it is safe across threads and processes."""

    def __init__(self, path, clock):
        if str(path) == ":memory:":
            raise ValueError("a database file is required for durability")
        self.path, self.clock = str(path), clock
        db = sqlite3.connect(self.path, timeout=10)
        try:
            found = db.execute("PRAGMA user_version").fetchone()[0]
            if found not in (0, 1, 2, SCHEMA_VERSION):
                raise ValueError("unsupported database schema version")
            if found == 1:
                db.execute("ALTER TABLE attempts ADD COLUMN turns INTEGER")
            db.executescript(_SCHEMA + f"PRAGMA user_version = {SCHEMA_VERSION};")
        finally:
            db.close()

    @contextmanager
    def tx(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        finally:
            db.close()

    def _event(self, db, task_id, kind, state, version, detail):
        db.execute(
            "INSERT INTO events (task_id, at, kind, state, version, detail) VALUES (?,?,?,?,?,?)",
            (task_id, self.clock(), kind, state, version, canonical_json(detail)),
        )

    def create(self, spec):
        """Insert a queued task. Returns False if the task_id already exists."""
        now = self.clock()
        with self.tx() as db:
            done = db.execute(
                "INSERT OR IGNORE INTO tasks VALUES (?,?,'queued',1,NULL,NULL,?,?)",
                (spec.task_id, spec.serialize(), now, now),
            ).rowcount
            if done:
                self._event(db, spec.task_id, "transition", "queued", 1, {})
        return bool(done)

    def get(self, task_id):
        with self.tx() as db:
            row = db.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise KeyError("unknown task")
        approval = json.loads(row["approval"]) if row["approval"] else None
        return Task(task_id, load_spec(row["spec"]), row["state"], row["version"],
                    approval, row["reason"])

    def move(self, task, state, *, detail=None, reason=None, approval=..., spec=None, attempt=None,
             nonce=None):
        """Compare-and-swap on the version. A new attempt is inserted atomically."""
        allowed = TRANSITIONS.get(task.state, set()) | (_STOP | {task.state})
        if task.state in TERMINAL or state not in allowed:
            raise ValueError(f"illegal transition {task.state} -> {state}")
        approval = task.approval if approval is ... else approval
        spec = spec or task.spec
        version = task.version + 1
        with self.tx() as db:
            # Same transaction as the intent, so no incident can slip in between.
            if attempt:
                _refuse_activation(db, task.task_id)
            self._consume(db, nonce, state)
            changed = db.execute(
                "UPDATE tasks SET spec=?, state=?, version=?, approval=?, reason=?, updated_at=? "
                "WHERE task_id=? AND version=?",
                (spec.serialize(), state, version,
                 canonical_json(approval) if approval else None, reason, self.clock(),
                 task.task_id, task.version),
            ).rowcount
            if not changed:
                raise Conflict(task.task_id)
            if attempt:
                db.execute(
                    "INSERT INTO attempts (key, task_id, role, number, agent, status, started_at) "
                    "VALUES (?,?,?,?,?,'intent',?)",
                    (attempt["key"], task.task_id, attempt["role"], attempt["number"],
                     attempt["agent"], self.clock()),
                )
            kind = "transition" if state != task.state else "update"
            info = dict(detail or {}, reason=reason) if reason else dict(detail or {})
            self._event(db, task.task_id, kind, state, version, info)
        return Task(task.task_id, spec, state, version, approval, reason)

    def _consume(self, db, nonce, action):
        if nonce is None:
            return
        try:
            db.execute("INSERT INTO nonces VALUES (?,?,?)", (nonce, action, self.clock()))
        except sqlite3.IntegrityError:
            raise Replayed("credential already used") from None

    def begin_send(self, key):
        """Last check before calling a provider. Returns why not to send, or None.

        Catches whatever was committed after the intent: an incident, a cancellation
        (of this task or an unconfirmed one of another), a recovery, or an approval
        that expired. What happens after this check can no longer stop the send.
        """
        with self.tx() as db:
            row = db.execute("SELECT a.status, a.role, t.task_id, t.state, t.approval FROM attempts a "
                             "JOIN tasks t ON t.task_id=a.task_id WHERE a.key=?", (key,)).fetchone()
            if row["status"] != "intent":
                return "superseded"  # recovered elsewhere; leave that record alone
            problem = None
            if row["state"] != ("dispatched" if row["role"] == "execute" else "review"):
                problem = "task was stopped before sending"
            elif expired(json.loads(row["approval"]) if row["approval"] else None, self.clock()):
                problem = "approval expired before sending"
            else:
                try:
                    _refuse_activation(db, row["task_id"])
                except IncidentOpen:
                    problem = "unacknowledged spend incident"
                except Unaccounted:
                    problem = "a stopped task may still have a live job"
            if problem:
                db.execute("UPDATE attempts SET status='withheld' WHERE key=?", (key,))
        return problem

    def confirm_stopped(self, task_id, by, nonce=None):
        """A person checked the provider: close what this package cannot observe."""
        with self.tx() as db:
            self._consume(db, nonce, "confirm_stopped")
            keys = [r["key"] for r in db.execute(
                "SELECT * FROM attempts WHERE task_id=? ORDER BY rowid", (task_id,))
                if r["status"] in _LIVE]
            for key in keys:
                db.execute("UPDATE attempts SET status='operator_stopped' WHERE key=?", (key,))
                self._attempt_event(db, key, "operator_stopped", {"key": key, "by": by})
        return keys

    def note(self, task_id, kind, detail):
        with self.tx() as db:
            row = db.execute("SELECT state, version FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            self._event(db, task_id, kind, row["state"], row["version"], detail)

    def attempts(self, task_id, role=None):
        with self.tx() as db:
            rows = db.execute("SELECT * FROM attempts WHERE task_id=? ORDER BY rowid", (task_id,))
            return [dict(r) for r in rows if role in (None, r["role"])]

    def set_attempt(self, key, **values):
        columns = ", ".join(f"{name}=?" for name in values)  # names come from this package
        with self.tx() as db:
            db.execute(f"UPDATE attempts SET {columns} WHERE key=?", (*values.values(), key))

    def record_usage(self, key, *, actual_cents, subscription_units, turns):
        """One transaction: a positive cost is never stored without its incident.

        None is unknown and erases nothing; turns and cost never decrease.
        """
        with self.tx() as db:
            db.execute(
                "UPDATE attempts SET actual_cents=MAX(COALESCE(actual_cents, :actual_cents), "
                "COALESCE(:actual_cents, actual_cents)), "
                "turns=MAX(COALESCE(turns, :turns), COALESCE(:turns, turns)), "
                "subscription_units=COALESCE(:subscription_units, subscription_units) WHERE key=:key",
                {"actual_cents": actual_cents, "turns": turns,
                 "subscription_units": subscription_units, "key": key})
            if actual_cents:
                self._raise_incident(db, key)

    def _raise_incident(self, db, key):
        """Open the incident, or reopen it if the recorded spend grew past it."""
        total = db.execute("SELECT actual_cents FROM attempts WHERE key=?", (key,)).fetchone()[0]
        row = db.execute("SELECT actual_cents, acknowledged_by FROM incidents WHERE attempt_key=?",
                         (key,)).fetchone()
        if row and total <= row["actual_cents"]:
            return
        db.execute(
            "INSERT INTO incidents (attempt_key, actual_cents) VALUES (?,?) ON CONFLICT(attempt_key) "
            "DO UPDATE SET actual_cents=excluded.actual_cents, acknowledged_by=NULL", (key, total))
        self._attempt_event(db, key, "incident_increased" if row else "incident_opened", {
            "key": key, "actual_cents": total,
            **({"previous_cents": row["actual_cents"],
                "previously_acknowledged_by": row["acknowledged_by"]} if row else {})})

    def _attempt_event(self, db, key, kind, detail):
        task = db.execute("SELECT t.task_id, t.state, t.version FROM tasks t "
                          "JOIN attempts a ON a.task_id=t.task_id WHERE a.key=?", (key,)).fetchone()
        self._event(db, task["task_id"], kind, task["state"], task["version"], detail)

    def adopt_receipt(self, key, job_id, session_id):
        """Keep a job id however late it arrives. Returns the status it replaced;
        a finished status is never overwritten."""
        with self.tx() as db:
            before = db.execute("SELECT status FROM attempts WHERE key=?", (key,)).fetchone()[0]
            after = "sent" if before in _LIVE + ("not_found", "operator_stopped") else before
            db.execute("UPDATE attempts SET status=?, job_id=?, session_id=? WHERE key=?",
                       (after, job_id, session_id, key))
        return before

    def open_incidents(self):
        with self.tx() as db:
            rows = db.execute("SELECT * FROM incidents WHERE acknowledged_by IS NULL ORDER BY id")
            return [dict(r) for r in rows]

    def acknowledge(self, incident_id, by, actual_cents, nonce=None):
        """Acknowledge exactly the amount the person saw. False if it no longer matches."""
        with self.tx() as db:
            row = db.execute("SELECT attempt_key FROM incidents WHERE id=? AND actual_cents=? "
                             "AND acknowledged_by IS NULL", (incident_id, actual_cents)).fetchone()
            if not row:
                return False
            self._consume(db, nonce, "acknowledge_incident")
            db.execute("UPDATE incidents SET acknowledged_by=? WHERE id=?", (by, incident_id))
            self._attempt_event(db, row["attempt_key"], "incident_acknowledged", {
                "key": row["attempt_key"], "actual_cents": actual_cents, "by": by})
        return True

    def events(self, task_id):
        with self.tx() as db:
            rows = db.execute("SELECT * FROM events WHERE task_id=? ORDER BY id", (task_id,))
            return [dict(r, detail=json.loads(r["detail"])) for r in rows]
