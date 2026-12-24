"""Steps of the private executor (D1). See docs/d1-ejecutor.md.

Runs only from the workflow in executor/execute.yml, installed by the owner in a separate
private repository. Adds a manual gate and a sanitized return package to dispatch.py; the
manifest, preflight, evidence, isolation and publication checks are the existing ones.
"""

import base64
import datetime
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dispatch  # noqa: E402

core, require, Refused = dispatch.core, dispatch.require, dispatch.Refused
EXECUTOR = "carlosalbertocardoso-hub/dvs-executor"
MAX_PACKAGE_BYTES = 256_000
OUTPUTS = {"PILOT_EVENT": "event", "PILOT_EVIDENCE": "evidence", "PILOT_VERIFICATION": "verification"}


def check_start(event, env):
    """Only the owner, by hand, on main, first attempt, with the quota declared as checked."""
    require(env.get("GITHUB_EVENT_NAME") == "workflow_dispatch", "event")
    require(env.get("GITHUB_REF") == "refs/heads/main", "ref")
    require(env.get("GITHUB_RUN_ATTEMPT") == "1", "rerun")
    require(env.get("GITHUB_REPOSITORY") == EXECUTOR
            and core.mapping(event.get("repository")).get("full_name") == EXECUTOR, "repository")
    require(core.mapping(event.get("repository")).get("private") is True, "executor_not_private")
    require(core.mapping(event.get("sender")).get("id") == core.OWNER_ID, "sender")
    inputs = core.mapping(event.get("inputs"))
    require(set(inputs) == {"task_id", "digest", "quota_checked"}, "inputs")
    require(inputs["quota_checked"] in (True, "true"), "quota_unknown")
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", str(inputs["task_id"])), "task_id")
    require(re.fullmatch(r"[0-9a-f]{64}", str(inputs["digest"])), "digest")
    return inputs["task_id"], inputs["digest"]


def check_gate(event, env, tasks, root, now, recorded=()):
    task_id, digest = check_start(event, env)
    require(not os.path.islink(os.path.join(tasks, task_id + ".json")), "unknown_task")
    manifest = dispatch.load_manifest(tasks, task_id, digest)
    expires = dispatch.expiry(manifest)
    require(now < expires, "expired")
    require(expires <= now + datetime.timedelta(days=14), "expiry_too_long")
    # Attempts of the old route have no reservation in this repository.
    require(not any(r["task_id"] == task_id or r["digest"] == digest for r in recorded), "already_attempted")
    spec, compiled = dispatch.preflight(manifest, root)
    return {"pilot_id": task_id, "digest": digest, "base_sha": spec.base_sha, "comment_id": None,
            "executor": EXECUTOR, "sender_id": core.OWNER_ID, "fingerprint": compiled.fingerprint,
            "model_requested": dispatch.MODEL, "effort_requested": dispatch.EFFORT}, spec, manifest


def gate(tasks, root):
    """Validate before any quota is spent, and keep the approved manifest with the trusted code."""
    sys.path.insert(0, root)
    from orchestrator import ledger
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
        event = json.load(handle)
    now = datetime.datetime.now(datetime.timezone.utc)
    identity, spec, manifest = check_gate(event, os.environ, tasks, root, now, ledger.load())
    with open(os.path.join(tasks, manifest["task_id"] + ".json"), "rb") as handle:
        raw = handle.read()
    require(dispatch.sha256(raw) == identity["digest"], "digest")
    with open(os.path.join(HERE, "tasks", manifest["task_id"] + ".json"), "wb") as handle:
        handle.write(raw)
    for name, value in (("base_sha", spec.base_sha), ("max_turns", spec.max_turns),
                        ("repository", spec.repository), ("repo_name", spec.repository.split("/")[1])):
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
    # Not a PILOT_ record: the owner compares this hash after downloading the file.
    print(f"Return package: state={state} sha256={dispatch.sha256(text.encode())}")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
        handle.write(f"Return package: `{state}`, SHA-256 `{dispatch.sha256(text.encode())}`\n")


if __name__ == "__main__":
    keep_reports()
    try:
        {"gate": gate, "prepare": dispatch.prepare, "evidence": dispatch.evidence, "verify": dispatch.verify,
         "package": package}[sys.argv[1]](*sys.argv[2:])
    except (Refused, ValueError) as error:
        print(f"::error::Executor refused: {error}")
        sys.exit(1)
