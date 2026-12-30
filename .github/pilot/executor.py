"""Steps of the private executor (D1). See docs/d1-ejecutor.md.

Runs only from the workflow in executor/execute.yml, installed by the owner in a separate
private repository. Adds a queue, a gate, a sanitized return package and the delivery of a
draft PR to dispatch.py; the manifest, preflight, evidence, isolation and publication
checks are the existing ones. Nothing here merges.
"""

import base64
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dispatch  # noqa: E402

core, require, Refused = dispatch.core, dispatch.require, dispatch.Refused
EXECUTOR = "carlosalbertocardoso-hub/dvs-executor"
MAX_PACKAGE_BYTES = 256_000
QUEUE = "dvs-queue"  # branch of the control repository: tasks/ID.json in, results/ID.txt out
MAX_QUEUE = 500
CHAIN_SENDER = 41898282  # github-actions[bot]: the executor starting its own next task
DAILY_FAILURES = 2  # different tasks, each with its corrections; no daily cap on tasks: the owner removed it on 2026-12-24
AGAIN = re.compile(r"(-n1|-r[0-9]+)+$")  # the names of a recount and of a repair
OUTPUTS = {"PILOT_EVENT": "event", "PILOT_EVIDENCE": "evidence", "PILOT_VERIFICATION": "verification"}


def check_start(event, env):
    """The owner by hand, his schedule, or the chain after a success. Returns (task, digest), or None for the queue."""
    name = env.get("GITHUB_EVENT_NAME")
    require(name in ("workflow_dispatch", "schedule"), "event")
    require(env.get("GITHUB_REF") == "refs/heads/main", "ref")
    require(env.get("GITHUB_RUN_ATTEMPT") == "1", "rerun")
    require(env.get("GITHUB_REPOSITORY") == EXECUTOR, "repository")
    if name == "schedule":  # the variable is the owner's switch and standing quota declaration
        require(env.get("AUTO_ENABLED") == "true", "auto_disabled")
        return None
    require(core.mapping(event.get("repository")).get("full_name") == EXECUTOR, "repository")
    require(core.mapping(event.get("repository")).get("private") is True, "executor_not_private")
    sender = core.mapping(event.get("sender")).get("id")
    require(sender in (core.OWNER_ID, CHAIN_SENDER), "sender")
    inputs = core.mapping(event.get("inputs"))
    require({"quota_checked"} <= set(inputs) <= {"task_id", "digest", "quota_checked"}, "inputs")
    require(inputs["quota_checked"] in (True, "true"), "quota_unknown")
    task_id, digest = inputs.get("task_id") or "", inputs.get("digest") or ""
    if sender == CHAIN_SENDER:  # under the same switch as the schedule, and only for the queue
        require(env.get("AUTO_ENABLED") == "true", "auto_disabled")
        require(not task_id and not digest, "chain_takes_the_queue")
    if not task_id and not digest:
        return None
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", str(task_id)), "task_id")
    require(re.fullmatch(r"[0-9a-f]{64}", str(digest)), "digest")
    return task_id, digest


def check_task(task_id, digest, tasks, root, now, recorded=(), reserved=()):
    path = os.path.join(tasks, task_id + ".json")
    require(os.path.isfile(path) and not os.path.islink(path), "unknown_task")
    manifest = dispatch.load_manifest(tasks, task_id, digest)
    expires = dispatch.expiry(manifest)
    require(now < expires, "expired")
    require(expires <= now + datetime.timedelta(days=14), "expiry_too_long")
    # Attempts of the old route have no reservation in this repository.
    require(not any(r["task_id"] == task_id or r["digest"] == digest for r in recorded)
            and not {f"refs/tags/attempt/{task_id}", f"refs/tags/digest/{digest}"} & set(reserved),
            "already_attempted")
    spec, compiled = dispatch.preflight(manifest, root)
    profile = dispatch.requested(spec)
    return {"pilot_id": task_id, "digest": digest, "base_sha": spec.base_sha, "comment_id": None,
            "executor": EXECUTOR, "repository": spec.repository, "sender_id": core.OWNER_ID,
            "fingerprint": compiled.fingerprint, "model_requested": profile["model"],
            "effort_requested": profile["effort"], **route_of(spec, root)}, spec, manifest


def route_of(spec, root):
    """Which accredited route the policy chose and why, for the receipt. preflight already required one."""
    from orchestrator.router import load_catalog
    from orchestrator.selection import select
    catalog = load_catalog(os.path.join(root, "orchestrator", "catalog.json"))
    chosen = select(spec, catalog)[0]
    return {"route_id": chosen["route_id"], "route_reason": chosen["reason"],
            "fallback_from": chosen["fallback_from"], "catalog_version": catalog["version"]}


def check_automatic(spec):
    """What the owner allows without approving each task: this repository and low risk only."""
    require(spec.repository == core.REPOSITORY, "auto_other_repository")
    from orchestrator.model_policy import CRITICAL_TRAITS
    require(spec.risk == "low" and spec.reversibility == "reversible" and spec.impact in ("low", "local")
            and not CRITICAL_TRAITS.intersection(spec.traits), "auto_risk")  # hard is allowed; delicate is not


def check_in_main(clone, commit):
    """A PR shows everything since its base left main, so the base itself must already be there."""
    known = subprocess.run(["git", "-C", clone, "merge-base", "--is-ancestor", commit, "origin/main"],
                           capture_output=True)
    require(known.returncode == 0, "base_not_in_main")


def check_sources(manifest, clone):
    """Everything the later steps read from the repository, so a chosen task cannot fail on it."""
    base = manifest["spec"]["base_sha"]
    check_in_main(clone, base)
    with tempfile.TemporaryDirectory() as parent:
        tree = os.path.join(os.path.realpath(parent), "base")
        core.git(clone, "worktree", "add", "--quiet", "--detach", tree, base)
        try:
            for name, digest in manifest["context_files"].items():
                path = os.path.join(tree, name)
                require(dispatch.inside(tree, name) and os.path.isfile(path)
                        and core.git(tree, "ls-files", "--stage", "--", name).startswith("100644 ")
                        and core.sha256(path) == digest, "context_mismatch")
            dispatch.check_base(manifest, tree)
            for item in manifest.get(dispatch.DRILL_KEY, ()):  # later it would fail on every start, unreserved
                dispatch.drill(manifest).faulty(tree, item)
        finally:
            core.git(clone, "worktree", "remove", "--force", tree)
    if dispatch.MEASURE_KEY not in manifest:  # a measurement publishes nothing, so main may have moved
        dispatch.check_current(manifest, clone, "origin/main")


def first(task_id):
    """The task that a repair or a recount comes from."""
    return AGAIN.sub("", task_id) or task_id


def check_again(task_id, failed):
    """A name that says "correction" is only for one: the previous attempt failed, and there are few.
    The queue is written by agents, and that name spares the pause of the day and gives a stronger model."""
    import coordinator
    ending = task_id[len(first(task_id)):]
    if not ending:
        return
    found = re.fullmatch(r"(-n1)?(?:-r([1-9]))?", ending)
    require(found and int(found[2] or 0) <= coordinator.MAX_REPAIRS, "correction_name")
    stem = first(task_id) + (found[1] or "")
    number = int(found[2] or 0)
    before = first(task_id) if not number else stem if number == 1 else f"{stem}-r{number - 1}"
    require(before in failed, "correction_of_nothing")


def halted(reserved):
    """The tasks whose failure was counted, on any day."""
    return {ref.split("/", 4)[4] for ref in reserved if ref.startswith("refs/tags/halt/") and ref.count("/") == 4}


def paused(names):
    """Whether these failures of one day stop it. A task and its corrections are one failure: they are few by
    their own limit, and a second different task that fails is what shows a common cause."""
    return len(set(map(first, names))) >= DAILY_FAILURES


def quota_stops(queue):
    """The tasks whose receipt shows a quota problem that nobody has cleared (`orchestrator.loop --clear`).

    Each start burns the name of its task, so with no quota the schedule would spend the whole queue for nothing.
    A receipt that cannot be read stops nothing: only this executor writes them, and the board reports it.
    """
    from orchestrator import failures
    results, found = os.path.join(queue, "results"), []
    for name in sorted(os.listdir(results) if os.path.isdir(results) else ()):
        path, task_id = os.path.join(results, name), name.removesuffix(".txt")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}\.txt", name) or os.path.islink(path):
            continue
        try:
            with open(path, encoding="utf-8") as handle:
                if failures.classify(handle.read())["cause"] != "quota":
                    continue
        except (OSError, ValueError, KeyError, TypeError):  # verified ones are ValueError too
            continue
        try:
            with open(os.path.join(queue, "decisions", task_id + ".json"), encoding="utf-8") as handle:
                cleared = core.mapping(json.load(handle)).get("cleared") is True
        except (OSError, ValueError):
            cleared = False
        if not cleared:
            found.append(task_id)
    return found


def from_queue(tasks, root, clone, now, recorded, reserved):
    """The first valid task. A bad entry is reported and skipped, so it cannot block the others."""
    stops = quota_stops(os.path.dirname(os.path.abspath(tasks)))
    if stops:
        print(f"Queue stopped until the quota is cleared: {', '.join(stops)}")
        return None
    halts = f"refs/tags/halt/{now:%Y-%m-%d}/"
    if paused(ref.removeprefix(halts) for ref in reserved if ref.startswith(halts)):
        print(f"Queue paused until tomorrow: {DAILY_FAILURES} different tasks failed today")
        return None
    names = sorted((n for n in (os.listdir(tasks) if os.path.isdir(tasks) else ()) if n.endswith(".json")),
                   key=lambda n: (dispatch.measured(n), n))  # real work first
    require(len(names) <= MAX_QUEUE, "queue_too_long")
    for name in names:
        try:
            path = os.path.join(tasks, name)
            require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}\.json", name) and os.path.isfile(path)
                    and not os.path.islink(path), "file")
            with open(path, "rb") as handle:
                digest = dispatch.sha256(handle.read())
            check_again(name[:-5], halted(reserved))
            found = check_task(name[:-5], digest, tasks, root, now, recorded, reserved)
            check_automatic(found[1])
            check_sources(found[2], clone)
            return found
        except Exception as error:  # data written by agents: whatever is wrong, it is only skipped
            reason = str(error) if isinstance(error, Refused) else type(error).__name__
            print(f"Skipped {name if re.fullmatch(r'[a-z0-9.-]+', name) else 'an entry'}: {reason}")
    return None


def gate(tasks, root, clone, refs):
    """Validate before any quota is spent, and keep the chosen manifest with the trusted code."""
    sys.path.insert(0, root)
    from orchestrator import ledger
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
        event = json.load(handle)
    with open(refs, encoding="utf-8") as handle:
        reserved = handle.read().split()
    now, recorded = datetime.datetime.now(datetime.timezone.utc), ledger.load()
    asked = check_start(event, os.environ)
    found = (check_task(*asked, tasks, root, now, recorded, reserved) if asked
             else from_queue(tasks, root, clone, now, recorded, reserved))
    if found is None:
        print("Nothing to run")
        return
    identity, spec, manifest = found
    if asked:
        check_again(manifest["task_id"], halted(reserved))
    if asked and spec.repository == core.REPOSITORY:
        check_sources(manifest, clone)
    with open(os.path.join(tasks, manifest["task_id"] + ".json"), "rb") as handle:
        raw = handle.read()
    require(dispatch.sha256(raw) == identity["digest"], "digest")
    with open(os.path.join(HERE, "tasks", manifest["task_id"] + ".json"), "wb") as handle:
        handle.write(raw)
    for name, value in (("task_id", manifest["task_id"]), ("digest", identity["digest"]),
                        ("base_sha", spec.base_sha), ("max_turns", spec.max_turns),
                        ("repository", spec.repository), ("repo_name", spec.repository.split("/")[1]),
                        ("model", identity["model_requested"]), ("effort", identity["effort_requested"])):
        core.output(name, value)
    core.report("PILOT_EVENT", dict(identity, run_id=int(os.environ["GITHUB_RUN_ID"]),
                                    control_sha=os.environ["CONTROL_SHA"], accepted=True))


def keep_reports():
    """Also hand each report to the job that builds the return package."""
    show = core.report

    def report(label, data):
        show(label, data)
        core.output(OUTPUTS[label], json.dumps(data, sort_keys=True))
    core.report = report


def build_package(manifest, digest, reports, proposal, now):
    """The four record types that ledger and materialize already read, and nothing else."""
    from orchestrator import ledger
    from orchestrator.redaction import has_secret
    require(reports.get("PILOT_EVENT"), "no_event")
    stamp = now.strftime("%Y-%m-%dT%H:%M:%S.0000000Z")
    lines = []
    for label in OUTPUTS:
        if reports.get(label):
            text = json.dumps(json.loads(reports[label]), sort_keys=True)
            require(not has_secret(text), "secret_shaped_content")
            lines.append(f"{stamp} {label} {text}")
    status = json.loads(reports.get("PILOT_VERIFICATION") or "{}").get("status")
    if status == "passed":  # code is returned only when it was verified
        raw = base64.b64decode(proposal, validate=True)
        lines.append(f"{stamp} PILOT_PATCH passed {base64.b64encode(raw).decode()}")
    text = "\n".join(lines) + "\n"
    require(len(text.encode()) <= MAX_PACKAGE_BYTES, "package_too_large")
    record = ledger.parse(text)
    require((record["task_id"], record["digest"]) == (manifest["task_id"], digest), "another_task")
    if status == "passed":
        dispatch.passed_patch(text, manifest, digest)
    return text, record["state"]


def package(root, target):
    sys.path.insert(0, root)
    manifest = dispatch.current_manifest()
    reports = {label: os.environ.get(label) for label in OUTPUTS}
    text, state = build_package(manifest, os.environ["TASK_DIGEST"], reports, os.environ.get("PROPOSAL", ""),
                                datetime.datetime.now(datetime.timezone.utc))
    with open(target, "x", encoding="utf-8") as handle:
        handle.write(text)
    core.output("return_sha256", dispatch.sha256(text.encode()))
    print(f"Return package: state={state} sha256={dispatch.sha256(text.encode())}")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
        handle.write(f"Return package: `{state}`, SHA-256 `{dispatch.sha256(text.encode())}`\n")


def store(task_id, text):
    """Leave the receipt in the queue branch. An existing one is never replaced."""
    body = json.dumps({"message": f"Result of {task_id}", "branch": QUEUE,
                       "content": base64.b64encode(text.encode()).decode()})
    reply = subprocess.run(["gh", "api", "-X", "PUT", f"repos/{core.REPOSITORY}/contents/results/{task_id}.txt",
                            "--input", "-", "--silent"], input=body, capture_output=True, text=True)
    require(reply.returncode == 0, "result_not_stored")


def correct(task_id, clone, wait=5):
    """After a failure, one pass of the repair loop: queue a bounded repair or note why it stops.

    It starts nothing: the queue, its rules and the pause after two failures decide when a repair runs.
    The receipt is already stored, so whatever goes wrong here is only reported.
    """
    try:
        from orchestrator import board, loop
        for attempt in range(4):  # the receipt was stored through the API a moment ago
            data = board.gather(clone)
            if task_id in data["results"]:
                break
            time.sleep(wait)
        for decision in loop.treat(data, clone, apply=True)["decisions"]:
            print(f"Failure of {decision['task_id']}: {decision['action']} ({decision['cause']})"
                  + (f", continues in {decision['next_task']}" if decision["next_task"] else ""))
    except Exception as error:  # the next pass, or a session, finds the same failure untreated
        print(f"::warning::Failure not treated: {type(error).__name__}")


def deliver(root, clone, returned):
    """Store the receipt; for verified files, push orch/ID and open its draft PR. Never merges."""
    sys.path.insert(0, root)
    import coordinator
    from orchestrator import ledger
    manifest = dispatch.current_manifest()
    task_id, repository = manifest["task_id"], manifest["spec"]["repository"]
    with open(returned, encoding="utf-8") as handle:
        text = handle.read()
    require(dispatch.sha256(text.encode()) == os.environ["RETURN_SHA256"], "return_digest")
    record = ledger.parse(text)
    require((record["task_id"], record["digest"]) == (task_id, os.environ["TASK_DIGEST"]), "another_task")
    store(task_id, text)
    if dispatch.MEASURE_KEY in manifest:
        print(f"Measurement stored, no PR and no repair: state={record['state']}")
        return
    if record["state"] != "verified" or repository != core.REPOSITORY:
        print(f"Receipt stored, no PR: state={record['state']}")
        if record["state"] != "verified" and repository == core.REPOSITORY:
            correct(task_id, clone)
        return
    check_in_main(clone, manifest["spec"]["base_sha"])
    result = coordinator.materialize(task_id, clone, text, "origin/main", tasks=os.path.join(HERE, "tasks"),
                                     resume_remote=True)
    result = coordinator.publish(result, task_id, clone, manifest, "main", coordinator.run_command)
    print(f"Draft PR: {result['pr']}")


if __name__ == "__main__":
    keep_reports()
    try:
        {"gate": gate, "prepare": dispatch.prepare, "evidence": dispatch.evidence, "verify": dispatch.verify,
         "package": package, "deliver": deliver}[sys.argv[1]](*sys.argv[2:])
    except (Refused, ValueError) as error:
        print(f"::error::Executor refused: {error}")
        sys.exit(1)
