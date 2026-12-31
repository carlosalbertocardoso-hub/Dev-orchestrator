"""Prepare one real development or review task. Offline; dispatches and approves nothing.

    python3 .github/pilot/prepare.py REQUEST.json --checkout DIR [--out DIR]

The request is written by the coordinator, either in full or as a short brief
(it has "class"; see BRIEF_KEYS) that is expanded here. Its paths and values are checked
against the registry, the catalog and the policy. Exit codes: 0 prepared and
waiting for human approval, 2 blocked, 1 unreadable or inconsistent input.
"""

import argparse
import datetime
import json
import re
import subprocess
import sys
from dataclasses import MISSING, asdict, fields, replace
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT)]
import dispatch  # noqa: E402
import node_verify  # noqa: E402
from orchestrator import critic, ledger  # noqa: E402
from orchestrator.policies import _path  # noqa: E402
from orchestrator.prompt_compiler import compile_prompt  # noqa: E402
from orchestrator.redaction import has_secret  # noqa: E402
from orchestrator.router import load_catalog  # noqa: E402
from orchestrator.selection import select  # noqa: E402
from orchestrator.task_preflight import _build  # noqa: E402
from orchestrator.task_spec import TaskSpec  # noqa: E402

PROJECTS = ROOT / "orchestrator/projects.json"
MAX_LIFETIME = datetime.timedelta(days=14)
MAX_CONTEXT_FILES = 6
REQUEST_KEYS = {"project", "spec", "context_files", "output_files", "acceptance", "limits",
                "expires_at", "quota", "compute", "base_branch", "update_files", "edit_format"}
BRIEF_KEYS = {"project", "task_id", "class", "objective", "context_files", "output_files", "criteria",
              "context", "base_branch", "baseline_tests", "min_new_tests", "subjects", "module",
              "quota", "compute", "update_files", "complexity"}
# Turn and size budgets per class of work. A real test task needed 3 turns, a module with tests 7.
CLASSES = {"tests": {"max_turns": 5, "max_file_bytes": 8_000, "restriction": "Do not change product code"},
           "feature": {"max_turns": 8, "max_file_bytes": 12_000, "restriction": "Add only the listed new files"},
           "maintenance": {"max_turns": 6, "max_file_bytes": 16_000,
                           "restriction": "In existing files change only what the objective needs"}}


class Refused(ValueError):
    """The input is inconsistent; nothing was written."""


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def read_spec(data):
    """A TaskSpec from JSON; only fields that have a default may be omitted."""
    require(type(data) is dict, "spec")
    defaults = json.loads(json.dumps({
        f.name: f.default for f in fields(TaskSpec) if f.default is not MISSING},
        default=asdict))
    try:
        return _build(TaskSpec, {**defaults, **data})
    except ValueError:
        raise Refused("spec")


def git(checkout, *arguments):
    reply = subprocess.run(["git", "-C", str(checkout), *arguments], capture_output=True)
    return reply.stdout if reply.returncode == 0 else None


def _context_size(text):
    """Existing routing thresholds, independent of the archived simulator."""
    return "small" if len(text) <= 4_000 else "medium" if len(text) <= 20_000 else "large"


def read_context(checkout, spec, paths):
    """Hash exactly the selected files at the base commit; return hashes and size class."""
    require(type(paths) is list and len(paths) <= MAX_CONTEXT_FILES and len(set(paths)) == len(paths),
            "context_files")
    hashes, text = {}, spec.context
    for path in paths:
        require(type(path) is str and _path(path), "context_path")
        require(not any((path + "/").startswith(x + "/") for x in spec.excluded_paths), "context_excluded")
        raw = git(checkout, "show", f"{spec.base_sha}:{path}")
        require(raw is not None, "context_missing_at_base")
        content = raw.decode("utf-8", "replace")
        require(not has_secret(content), "secret_shaped_context")
        hashes[path] = sha256(raw).hexdigest()
        text += content
    return hashes, _context_size(text)


def expand(brief, checkout, *, now, projects=None, records=None):
    """A short brief becomes a full request. It still goes through every check of prepare()."""
    projects = projects or load_catalog(PROJECTS)
    records = ledger.load() if records is None else records
    required = {"project", "task_id", "class", "objective", "context_files", "output_files", "criteria"}
    require(type(brief) is dict and required <= set(brief) <= BRIEF_KEYS, "brief_keys")
    project = next((p for p in projects["projects"] if p["alias"] == brief["project"]), None)
    require(project is not None, "unknown_project")
    require(brief["class"] in CLASSES, "class")
    require(brief.get("complexity", "low") in ("low", "medium", "high"), "complexity")
    budget = CLASSES[brief["class"]]
    require(not (project.get("explicit_base_branch") and "base_branch" not in brief), "base_branch_required")
    branch = brief.get("base_branch", project["default_branch"])
    require(type(branch) is str and _path(branch), "base_branch")
    # The remote-tracking ref: fetch first, a stale local branch is not the base.
    head = (git(checkout, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}^{{commit}}")
            or git(checkout, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}"))
    require(head is not None, "base_branch_not_found")
    base = head.decode().strip()
    baseline = brief.get("baseline_tests")
    if baseline is None:  # reuse only a count measured on this exact commit
        baseline = next((r["verification"]["baseline_tests"] for r in records
                         if r["repository"] == project["repository"] and r["base_sha"] == base
                         and r["verification"]["baseline_tests"]), None)
    require(type(baseline) is int and baseline > 0, "baseline_tests_unknown_for_this_commit")
    node = project["harness"] == "node-test"
    context, outputs, criteria = brief["context_files"], brief["output_files"], brief["criteria"]
    changed = brief.get("update_files", [])
    require((brief["class"] == "maintenance") == bool(changed) and type(changed) is list, "update_files")
    for value in (context, outputs, criteria):
        require(type(value) is list and value and all(type(v) is str and v for v in value), "brief_lists")
    context = list(dict.fromkeys(context + changed))  # the agent reads what it rewrites
    if node:
        acceptance = {"harness": "node-test", "subjects": brief.get("subjects", changed or context),
                      "criteria": criteria}
    else:
        require(brief["class"] != "tests", "tests_only_unsupported_for_python")
        require(brief.get("module"), "module_required")
        acceptance = {"module": brief["module"], "suite": "tests/orchestrator",
                      "sandbox_paths": ["orchestrator", "tests"], "never_echo": [], "cli": []}
    spec = {
        "task_id": brief["task_id"], "objective": brief["objective"],
        "context": brief.get("context", "Use only the listed files."), "task_type": "development",
        "complexity": brief.get("complexity", "low"), "risk": "low", "impact": "low", "repository": project["repository"],
        "branch": f"orch/{brief['task_id']}", "base_sha": base,
        "allowed_paths": list(dict.fromkeys(outputs + context)),
        "excluded_paths": [".env.example", ".github"],
        "restrictions": [budget["restriction"], "Do not change dependencies", "No network access",
                         "Every file ends with a newline and holds only printable characters, newlines and tabs; "
                         "write any other character, also in tests and patterns, as an escape such as \\u00a0",
                         "No file may hold anything shaped like a password, key or token, not even an invented one in "
                         "a test: a name such as password, secret or token followed by = or : and a value is refused"],
        "required_capabilities": ["code", "tests"], "acceptance_criteria": criteria,
        "verification_commands": ["npm test", "tsc --noEmit"] if node else
                                 ["python3 -m unittest discover -s tests/orchestrator"],
        "max_turns": budget["max_turns"], "timeout_seconds": 480,
        "stop_conditions": ["The source differs from the context", "A change outside the outputs is needed"],
        "expected_result": "Only these files: " + ", ".join(outputs), "reversibility": "reversible",
        "max_iterations": 1, "permissions": ["read", "write"],
    }
    expires = now + MAX_LIFETIME - datetime.timedelta(days=1)
    request = {"project": brief["project"], "spec": spec, "context_files": context, "output_files": outputs,
               "base_branch": branch, "expires_at": expires.strftime("%Y-%m-%dT00:00:00Z"),
               "acceptance": acceptance,
               "limits": {"max_file_bytes": budget["max_file_bytes"],
                          "max_total_bytes": budget["max_file_bytes"] * len(outputs),
                          "baseline_tests": baseline, "min_new_tests": brief.get("min_new_tests", 1)}}
    request.update({k: brief[k] for k in ("quota", "compute", "update_files") if k in brief})
    return request


def check_duplicate(spec, outputs, records):
    """Refuse work that already spent quota, before preparing it again."""
    require(all(r["task_id"] != spec.task_id for r in records), "task_id_already_attempted")
    require(not any(r["state"] == "verified" and r["repository"] == spec.repository
                    and r["base_sha"] == spec.base_sha and set(r["verification"]["files"] or ()) & set(outputs or ())
                    for r in records), "already_delivered: publish the recorded result instead")


def check_identity(checkout, spec):
    origin = (git(checkout, "remote", "get-url", "origin") or b"").decode().strip()
    name = re.sub(r"\.git$", "", origin.rstrip("/")).lower()
    require(name.endswith("/" + spec.repository.lower()) or name.endswith(":" + spec.repository.lower()),
            "checkout_is_another_repository")
    require(git(checkout, "cat-file", "-e", spec.base_sha + "^{commit}") is not None, "base_sha_not_found")


def check_node(checkout, spec, manifest):
    package, lock = (git(checkout, "show", f"{spec.base_sha}:{name}")
                     for name in ("package.json", "package-lock.json"))
    node_verify.check_package(package, lock)
    for subject in manifest["acceptance"]["subjects"]:
        require(_path(subject) and (subject in manifest["output_files"]
                or git(checkout, "cat-file", "-e", f"{spec.base_sha}:{subject}") is not None), "subject")


def compute_profile(catalog, name):
    """Optional compute is reported beside the task and never blocks it."""
    if name is None:
        return None
    found = next((c for c in catalog.get("compute", []) if c["id"] == name), None)
    require(found is not None, "unknown_compute")
    return {"id": name, "status": found["status"], "usable": found["status"] == "verified",
            "reason": found["reason"]}


def prepare(request, checkout, *, now, catalog=None, projects=None, records=None):
    """Return (plan, manifest bytes or None). Writes and dispatches nothing."""
    catalog = catalog or load_catalog()
    projects = projects or load_catalog(PROJECTS)
    require(type(request) is dict and {"project", "spec"} <= set(request) <= REQUEST_KEYS, "request_keys")
    project = next((p for p in projects["projects"] if p["alias"] == request["project"]), None)
    require(project is not None, "unknown_project")
    spec = read_spec(request["spec"])
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", spec.task_id), "task_id")
    require(spec.repository == project["repository"], "repository_not_registered_for_project")
    quota = request.get("quota")
    require(quota in (None, "available", "unknown", "exhausted"), "quota")

    compiled = compile_prompt(spec, claude_available=True)  # approval attests availability
    require(not (project.get("explicit_base_branch") and "base_branch" not in request),
            "base_branch_required")
    base_branch = request.get("base_branch", project["default_branch"])
    require(type(base_branch) is str and _path(base_branch), "base_branch")
    plan = {
        "task_id": spec.task_id, "project": project["alias"], "repository": spec.repository,
        "base_branch": base_branch, "base_sha": spec.base_sha, "status": "blocked", "dispatched": False, "approved": False,
        "blockers": [], "selection": None, "rejected": [], "prompt_fingerprint": compiled.fingerprint,
        "manifest_sha256": None, "publication": None,
        "compute": compute_profile(catalog, request.get("compute")),
        "metrics": dict.fromkeys(("duration_s", "turns", "tokens", "quota_before", "quota_after")),
    }
    blockers = plan["blockers"]
    if compiled.prompt is None:
        blockers += list(compiled.incidents)
        return plan, None
    contradictions, plan["advice"] = critic.review(spec, request.get("output_files"))
    blockers += contradictions
    check_identity(checkout, spec)
    check_duplicate(spec, request.get("output_files"), ledger.load() if records is None else records)

    development = spec.task_type == "development"
    context, size = read_context(checkout, spec, request.get("context_files", []))
    plan["selection"], plan["rejected"] = select(spec, catalog, size, quota)
    if not project["confirmed"]:
        blockers.append("project_not_confirmed: the owner has not allowlisted this repository")
    if plan["selection"] is None:
        blockers.append("no_authorized_profile: escalate to Dot")
        return plan, None

    if not development:
        require(not request.get("output_files"), "review_has_no_outputs")
        plan["publication"] = {"action": "comment '@codex review' on the pull request at the exact SHA",
                               "sha": spec.base_sha, "merge": "human"}
        plan["status"] = "blocked" if blockers else "awaiting_human_approval"
        return plan, None

    outputs = request.get("output_files", [])
    require(type(outputs) is list and 1 <= len(outputs) <= 2 and len(set(outputs)) == len(outputs), "outputs")
    for path in outputs:
        require(type(path) is str and _path(path)
                and any((path + "/").startswith(a + "/") for a in spec.allowed_paths)
                and not any((path + "/").startswith(x + "/") for x in spec.excluded_paths), "output_path")
    changed = request.get("update_files", [])
    require(type(changed) is list and len(set(changed)) == len(changed) and set(changed) <= set(outputs),
            "update_files")
    for path in outputs:
        entry = git(checkout, "ls-tree", spec.base_sha, "--", path)
        if path in changed:
            require(path in context, "update_not_in_context")
            require(entry.startswith(b"100644 blob "), "update_not_a_regular_file")
        else:
            require(not entry, "output_already_exists")
    require(context, "context_files")
    expires = datetime.datetime.strptime(str(request.get("expires_at")), "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=datetime.timezone.utc)
    require(now < expires <= now + MAX_LIFETIME, "expiry")

    model = plan["selection"]["requested"]["model"]
    spec = replace(spec, preferred_model=model)  # the prompt the dispatcher will compile
    plan["prompt_fingerprint"] = compile_prompt(spec, claude_available=True).fingerprint
    manifest = {
        "manifest_version": 1, "task_id": spec.task_id, "expires_at": request["expires_at"],
        "route_evidence_run": plan["selection"]["evidence_run"], "context_files": context,
        "output_files": outputs, "limits": request.get("limits"),
        "acceptance": request.get("acceptance"),
        "spec": json.loads(spec.serialize()),
    }
    require(type(manifest["acceptance"]) is dict, "acceptance_schema")
    if changed:  # absent otherwise, so a create-only manifest keeps its format
        manifest["update_files"] = {path: context[path] for path in changed}
    # Updates answer with replacements unless the request asks for whole files.
    form = request.get("edit_format", dispatch.EDIT_FORMAT if changed else "full")
    require(form in ("full", dispatch.EDIT_FORMAT) and (changed or form == "full"), "edit_format")
    if form == dispatch.EDIT_FORMAT:
        manifest["edit_format"] = form
    raw = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    require(not has_secret(raw.decode("utf-8")), "secret_shaped_manifest")

    try:  # everything the dispatcher will consume, before anything is offered for approval
        dispatch.check_contract(manifest)
        plan["advice"] += critic.review_cases(spec.acceptance_criteria, manifest["acceptance"].get("cli", []))
        for path in changed:  # what the dispatcher would refuse after approval
            original = git(checkout, "show", f"{spec.base_sha}:{path}")
            require(len(original) <= manifest["limits"]["max_file_bytes"], "update_too_large")
            require(dispatch.text_ok(original.decode("utf-8", "replace")), "update_unsupported_characters")
        if project["harness"] == "node-test" == dispatch.harness(manifest):
            check_node(checkout, spec, manifest)
        if project["harness"] != dispatch.harness(manifest):
            blockers.append("no_verification_harness: none matches this project")
        if not blockers:
            dispatch.preflight(manifest, str(ROOT), projects["projects"])
    except (dispatch.Refused, node_verify.Unsupported) as error:
        raise Refused(f"dispatch_gate: {error}")
    plan.update(
        status="blocked" if blockers else "awaiting_human_approval",
        manifest_sha256=sha256(raw).hexdigest(),
        approval={"human": "arm the digest after checking quota and that extra usage is off",
                  "requires": (["GitHub App installed on this repository (docs/dispatch.md)"]
                               if project["access"] == "github-app" else []),
                  "command": f"/dispatch {spec.task_id} {sha256(raw).hexdigest()}"},
        publication={"branch": f"orch/{spec.task_id}", "base_branch": base_branch,
                     "base_sha": spec.base_sha, "draft": True,
                     "files": outputs, "updates": sorted(changed), "review": "@codex review on the exact head SHA",
                     "merge": "human"},
    )
    if blockers:
        del plan["approval"]["command"]
    return plan, raw


def write(out, plan, manifest):
    """One package per task ID: a different one is never overwritten."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    files = {plan["task_id"] + ".plan.json": (json.dumps(plan, indent=2, sort_keys=True) + "\n").encode()}
    if manifest:
        files[plan["task_id"] + ".json"] = manifest
    for name, data in files.items():
        require(not (out / name).exists() or (out / name).read_bytes() == data, "task_id_already_prepared")
    for name, data in files.items():
        (out / name).write_bytes(data)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="prepare.py", description=__doc__)
    parser.add_argument("request")
    parser.add_argument("--checkout", required=True, help="local clone of the task's repository")
    parser.add_argument("--out", help="directory for the plan and manifest")
    args = parser.parse_args(argv)
    try:
        request, now = load_catalog(args.request), datetime.datetime.now(datetime.timezone.utc)
        if type(request) is dict and "class" in request:
            request = expand(request, args.checkout, now=now)
        plan, manifest = prepare(request, args.checkout, now=now)
        if args.out:
            write(args.out, plan, manifest)
    except (OSError, ValueError) as error:
        print(f"preparation refused: {error}", file=sys.stderr)
        return 1
    print(json.dumps(plan, indent=2, sort_keys=True))
    return 0 if plan["status"] == "awaiting_human_approval" else 2


if __name__ == "__main__":
    sys.exit(main())
