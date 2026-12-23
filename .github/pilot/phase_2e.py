"""Phase 2E pilot helper: event gate, agent view, evidence and verification.

Runs only from the workflow's own commit on main. Standard library only.
"""

import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

REPOSITORY = "carlosalbertocardoso-hub/Dev-orchestrator"
OWNER_ID = 266440676
ISSUE = 15
COMMAND = "/pilot phase-2e-v1"
PILOT_ID = "phase-2e-v1"
WORKFLOW = "claude-phase-2e-pilot.yml"
ATTEMPT_TITLE = "phase-2e attempt "
CODE_SHA = "0d85418e12af04f0fa6aa6ff3de685352901c3aa"
TEST_FILE = "tests/orchestrator/test_model_policy.py"
FILES = {
    "orchestrator/model_policy.py": "2bdd8e7a4764d1a3961d7dd07d3e8a4a076ca55b04ce2015060cf333f0c1f755",
    TEST_FILE: "6bf044f6646df8d62f7b71ab7296b9c4ef38170780ed049a171987c073cf071a",
}
ANCHOR = "    def test_traits_are_validated(self):\n"
METHOD = "test_review_stays_with_codex_under_hard_conditions"
TRAITS = ("architecture", "concurrency", "permissions", "persistence", "provider-integration", "security")
RISKS = ("low", "medium", "high", "critical")
EXPECTED_TESTS = "172"
TOOLS = ("Read", "StructuredOutput")


class Refused(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def word(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,48}", value) else None


def names(values):
    return sorted({word(v) or "unrecognized" for v in values})


def number(value):
    return value if type(value) in (int, float) else None


def mapping(value):
    return value if isinstance(value, dict) else {}


def output(name, value):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
        handle.write(f"{name}={value}\n")


def report(label, data):
    print(f"{label} " + json.dumps(data, sort_keys=True))
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
        handle.write(f"{label}\n\n```json\n" + json.dumps(data, indent=2, sort_keys=True) + "\n```\n")


# --- gate -------------------------------------------------------------------

def check_event(event, env):
    """Accept only the fixed command, from the owner, on the control issue."""
    issue, comment = mapping(event.get("issue")), mapping(event.get("comment"))
    require(env.get("GITHUB_EVENT_NAME") == "issue_comment" and event.get("action") == "created", "event")
    require(env.get("GITHUB_REF") == "refs/heads/main", "ref")
    require(env.get("GITHUB_RUN_ATTEMPT") == "1", "rerun")
    require(mapping(event.get("repository")).get("full_name") == REPOSITORY, "repository")
    require(issue.get("number") == ISSUE and "pull_request" not in issue, "issue")
    require(issue.get("state") == "open", "issue_closed")
    require(mapping(comment.get("user")).get("id") == OWNER_ID, "author")
    require(mapping(event.get("sender")).get("id") == OWNER_ID, "sender")
    require(comment.get("author_association") == "OWNER", "association")
    require(comment.get("body") == COMMAND, "command")
    require(type(comment.get("id")) is int, "comment_id")
    app = comment.get("performed_via_github_app")
    return {"pilot_id": PILOT_ID, "issue": ISSUE, "comment_id": comment["id"], "sender_id": OWNER_ID,
            "via_app": word(mapping(app).get("slug")) if app else None}


def check_single_run(runs, run_id):
    """Refuse if any earlier run was an attempt, or if the history is unclear."""
    require(all(isinstance(r, dict) and type(r.get("id")) is int
                and isinstance(r.get("display_title"), str) for r in runs), "history_unclear")
    mine = [r for r in runs if r["id"] == run_id]
    require(len(mine) == 1, "history_unclear")
    # Without its own marker, an earlier attempt would not be recognisable either.
    require(mine[0]["display_title"].startswith(ATTEMPT_TITLE), "marker_missing")
    require(not any(r["id"] < run_id and r["display_title"].startswith(ATTEMPT_TITLE) for r in runs),
            "already_attempted")


def list_runs():
    runs = []
    for page in range(1, 51):
        reply = subprocess.run(
            ["gh", "api", f"repos/{REPOSITORY}/actions/workflows/{WORKFLOW}/runs?per_page=100&page={page}"],
            capture_output=True, text=True, check=True)
        batch = json.loads(reply.stdout)["workflow_runs"]
        runs += batch
        if len(batch) < 100:
            return runs
    raise Refused("history_unclear")


def gate():
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
        event = json.load(handle)
    identity = check_event(event, os.environ)
    run_id = int(os.environ["GITHUB_RUN_ID"])
    check_single_run(list_runs(), run_id)
    output("comment_id", identity["comment_id"])
    report("PILOT_EVENT", dict(identity, run_id=run_id))


# --- agent view -------------------------------------------------------------

def view_path():
    return os.path.realpath(os.path.join(os.environ["RUNNER_TEMP"], "agent-view"))


def sha256(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def git(repo, *arguments):
    return subprocess.run(["git", "-C", repo, *arguments], capture_output=True, text=True, check=True).stdout


def prepare(repo):
    """Copy the only files the agent may read, after checking what they are."""
    require(git(repo, "rev-parse", "HEAD").strip() == CODE_SHA, "code_sha")
    root, view = os.path.realpath(repo), view_path()
    os.mkdir(view)
    for name, digest in FILES.items():
        source = os.path.join(root, name)
        require(os.path.realpath(source) == source and os.path.isfile(source), "file_type")
        require(git(repo, "ls-files", "--stage", "--", name).startswith("100644 "), "file_mode")
        require(sha256(source) == digest, "file_content")
        os.makedirs(os.path.dirname(os.path.join(view, name)), exist_ok=True)
        shutil.copyfile(source, os.path.join(view, name))


def view_intact(view):
    try:
        found = set()
        for folder, folders, files in os.walk(view):
            found |= {os.path.relpath(os.path.join(folder, n), view) for n in files + folders
                      if n in files or os.path.islink(os.path.join(folder, n))}
        return found == set(FILES) and all(
            not os.path.islink(os.path.join(view, n)) and sha256(os.path.join(view, n)) == digest
            for n, digest in FILES.items())
    except OSError:
        return False


# --- proposal ---------------------------------------------------------------

def parse_cases(proposal):
    """Validate the agent's data and return it in canonical order."""
    require(isinstance(proposal, dict) and set(proposal) == {"cases"}, "shape")
    cases = proposal["cases"]
    require(isinstance(cases, list) and 1 <= len(cases) <= 6, "case_count")
    clean = []
    for case in cases:
        require(isinstance(case, dict) and set(case) == {"traits", "risk", "xhigh"}, "case_shape")
        traits = case["traits"]
        require(isinstance(traits, list) and all(isinstance(t, str) and t in TRAITS for t in traits), "trait")
        require(len(set(traits)) == len(traits), "trait_repeated")
        require(isinstance(case["risk"], str) and case["risk"] in RISKS, "risk")
        require(type(case["xhigh"]) is bool, "xhigh")
        clean.append({"traits": sorted(traits), "risk": case["risk"], "xhigh": case["xhigh"]})
    clean.sort(key=lambda c: (c["traits"], RISKS.index(c["risk"]), c["xhigh"]))
    require(all(a != b for a, b in zip(clean, clean[1:])), "case_repeated")
    require(any(c["xhigh"] and "security" in c["traits"] for c in clean), "no_security_xhigh")
    require(any(c["xhigh"] and c["risk"] == "critical" for c in clean), "no_critical_xhigh")
    return clean


# --- evidence ---------------------------------------------------------------

def inspect(messages, env, view):
    """Return the evidence and the validated cases, or None. Absent data fails."""
    trace_ok = isinstance(messages, list) and all(isinstance(m, dict) for m in messages)
    messages = messages if trace_ok else []
    inits = [m for m in messages if m.get("type") == "system" and m.get("subtype") == "init"]
    results = [m for m in messages if m.get("type") == "result"]
    limits = [mapping(m.get("rate_limit_info")) for m in messages if m.get("type") == "rate_limit_event"]
    init = inits[0] if len(inits) == 1 else {}
    result = results[0] if len(results) == 1 else {}

    def resolve(path):
        return os.path.realpath(os.path.join(view, path)) if isinstance(path, str) else None

    # Replies are only accepted after the call they answer, matched by ID.
    calls, spoken, replies, issued, orphan = [], [], {}, set(), False
    for entry in messages:
        kind = entry.get("type")
        message = mapping(entry.get("message"))
        content = message.get("content")
        blocks = [mapping(b) for b in content] if isinstance(content, list) else []
        if kind == "assistant":
            spoken.append(message.get("model"))
            for block in blocks:
                if str(block.get("type")).endswith("tool_use"):
                    calls.append(block)
                    issued.add(str(block.get("id")))
        elif kind == "user":
            for block in blocks:
                if block.get("type") == "tool_result":
                    ref = block.get("tool_use_id")
                    if isinstance(ref, str) and ref in issued:
                        replies.setdefault(ref, []).append((block, entry.get("tool_use_result")))
                    else:
                        orphan = True
    ids = [c.get("id") for c in calls]
    ids_ok = all(isinstance(i, str) and i for i in ids) and len(set(map(str, ids))) == len(ids)

    allowed = {os.path.join(view, name) for name in FILES}
    reads = [c for c in calls if c.get("name") == "Read"]
    targets = [resolve(mapping(c.get("input")).get("file_path")) for c in reads]
    confirmed = []
    for call, target in zip(reads, targets):
        got = replies.get(str(call.get("id")), [])
        if len(got) != 1:
            continue
        block, detail = got[0]
        if (block.get("is_error", False) is False and block.get("content")
                and resolve(mapping(mapping(detail).get("file")).get("filePath")) == target):
            confirmed.append(target)

    try:
        cases = parse_cases(result.get("structured_output"))
        refusal = None
    except Refused as error:
        cases, refusal = None, str(error)

    usage = mapping(result.get("usage"))
    tools = init.get("tools") if isinstance(init.get("tools"), list) else None
    served = mapping(result.get("modelUsage"))
    denials = result.get("permission_denials")
    servers = init.get("mcp_servers")
    turns = result.get("num_turns")
    overage = [v.get("isUsingOverage") for v in limits]
    intact = view_intact(view)
    seen = trace_ok and bool(messages)
    model = env["MODEL"]

    evidence = {
        "pilot_id": PILOT_ID,
        "run_id": env["GITHUB_RUN_ID"],
        "comment_id": word(env.get("COMMENT_ID")),
        "workflow_sha": env["GITHUB_SHA"],
        "code_sha": CODE_SHA,
        "model_requested": model,
        "models_served": names(served) if served else None,
        "effort_requested": env["EFFORT"],
        "effort_effective": None,
        "claude_code_version": word(init.get("claude_code_version")),
        "api_key_source": word(init.get("apiKeySource")),
        "permission_mode": word(init.get("permissionMode")),
        "tools": None if tools is None else names(tools),
        "mcp_servers": len(servers) if isinstance(servers, list) else None,
        "permission_denials": len(denials) if isinstance(denials, list) else None,
        "reads_observed": len(targets) if seen else None,
        "reads_out_of_scope": sum(t not in allowed for t in targets) if seen else None,
        "reads_confirmed": len(confirmed) if seen else None,
        "num_turns": number(turns),
        "duration_ms": number(result.get("duration_ms")),
        "input_tokens": number(usage.get("input_tokens")),
        "output_tokens": number(usage.get("output_tokens")),
        "cache_read_tokens": number(usage.get("cache_read_input_tokens")),
        "cache_write_tokens": number(usage.get("cache_creation_input_tokens")),
        "cost_usd_estimate": number(result.get("total_cost_usd")),
        "rate_limit_events": len(limits),
        "quota_status": names(v.get("status") for v in limits) if limits else None,
        "overage_status": names(v.get("overageStatus") for v in limits) if limits else None,
        "using_overage": True if True in overage else
                         False if overage and all(v is False for v in overage) else None,
        "view_intact": intact,
        "proposal_refused": refusal,
    }
    checks = {
        "trace_invalid": not trace_ok,
        "claude_step_failed": env.get("CLAUDE_OUTCOME") != "success",
        "init_unconfirmed": len(inits) != 1,
        "no_successful_result": result.get("subtype") != "success" or result.get("is_error") is not False,
        "proposal_invalid": cases is None,
        "model_not_exact": set(served) != {model} or init.get("model") != model
                           or any(m != model for m in spoken),
        "permission_mode_unconfirmed": init.get("permissionMode") != "dontAsk",
        "mcp_unconfirmed": servers != [],
        "tools_not_allowed": tools is None or "Read" not in tools
                             or any(t not in TOOLS for t in tools)
                             or any(c.get("name") not in TOOLS for c in calls),
        "read_out_of_scope": any(t not in allowed for t in targets),
        "reads_unconfirmed": not allowed <= set(confirmed),
        "read_result_invalid": not ids_ok or orphan or len(confirmed) != len(reads),
        "permission_denied_or_unknown": denials != [],
        "turns_unconfirmed": not (type(turns) is int and 1 <= turns <= 5),
        "auth_unconfirmed": init.get("apiKeySource") != "none",
        "quota_unconfirmed": not limits or any(
            v.get("status") not in ("allowed", "allowed_warning")
            or v.get("isUsingOverage") is not False or v.get("overageStatus") != "rejected"
            for v in limits),
        "extra_usage": any(v.get("isUsingOverage") is True
                           or str(v.get("overageStatus")).startswith("allowed") for v in limits),
        "view_changed": not intact,
    }
    evidence["failures"] = sorted(name for name, failed in checks.items() if failed)
    evidence["result"] = "failed" if evidence["failures"] else "passed"
    return evidence, None if evidence["failures"] else cases


def evidence():
    try:
        with open(os.path.join(os.environ["RUNNER_TEMP"], "claude-execution-output.json"),
                  encoding="utf-8") as handle:
            messages = json.load(handle)
    except (OSError, ValueError):
        messages = None
    data, cases = inspect(messages, os.environ, view_path())
    report("PILOT_EVIDENCE", data)
    require(cases is not None, "evidence_failed")
    output("cases", json.dumps({"cases": cases}, separators=(",", ":")))


# --- verification -----------------------------------------------------------

def render(cases):
    """Fixed code around validated enum values: no agent text becomes code."""
    lines = [f"    def {METHOD}(self):", "        cases = ("]
    for case in cases:
        traits = ", ".join(json.dumps(t) for t in case["traits"]) + ("," if len(case["traits"]) == 1 else "")
        parts = [f"traits=({traits})", f"risk={json.dumps(case['risk'])}"]
        if case["xhigh"]:
            parts.append('xhigh_justification="Key rotation"')
        lines.append(f"            dict({', '.join(parts)}),")
    lines += [
        "        )",
        "        for changes in cases:",
        '            options = candidates(task(task_type="review", **changes), failures=2)',
        "            self.assertEqual([(o.agent, o.family, o.effort_requested) for o in options],",
        '                             [("codex", None, None)], changes)',
    ]
    return "\n".join(lines) + "\n\n"


def run_tests(repo):
    environment = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/"),
                   "PYTHONDONTWRITEBYTECODE": "1"}
    process = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests/orchestrator"],
                             cwd=repo, env=environment, capture_output=True, text=True, timeout=120)
    print(process.stdout + process.stderr)
    ran = re.search(r"^Ran (\d+) tests?", process.stderr, re.M)
    return ran.group(1) if ran else None, process.returncode


def apply_and_test(repo, cases):
    require(git(repo, "rev-parse", "HEAD").strip() == CODE_SHA, "code_sha")
    require(git(repo, "status", "--porcelain", "--untracked-files=all") == "", "dirty_checkout")
    path = os.path.join(repo, TEST_FILE)
    require(sha256(path) == FILES[TEST_FILE], "file_content")
    with open(path, encoding="utf-8", newline="") as handle:
        before = handle.read()
    require(before.count(ANCHOR) == 1 and METHOD not in before, "anchor")
    method = render(cases)
    after = before.replace(ANCHOR, method + ANCHOR)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(after)

    def in_scope():
        added = str(method.count("\n"))
        return (git(repo, "status", "--porcelain", "--untracked-files=all") == f" M {TEST_FILE}\n"
                and git(repo, "diff", "--numstat") == f"{added}\t0\t{TEST_FILE}\n")

    require(in_scope(), "scope")
    ran, code = run_tests(repo)
    require(in_scope() and sha256(path) == hashlib.sha256(after.encode()).hexdigest(), "scope_after_tests")
    patch = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                         "a/" + TEST_FILE, "b/" + TEST_FILE))
    return {
        "base_blob": git(repo, "rev-parse", f"HEAD:{TEST_FILE}").strip(),
        "result_blob": git(repo, "hash-object", TEST_FILE).strip(),
        "result_sha256": sha256(path),
        "added_lines": method.count("\n"),
        "tests": {"ran": ran, "exit_code": code, "python": sys.version.split()[0]},
        "result": "passed" if ran == EXPECTED_TESTS and code == 0 and sys.version_info[:2] == (3, 11)
                  else "failed",
    }, patch


def verify(repo):
    cases = parse_cases(json.loads(os.environ["CASES"]))
    data, patch = apply_and_test(repo, cases)
    data.update(pilot_id=PILOT_ID, run_id=os.environ["GITHUB_RUN_ID"], code_sha=CODE_SHA,
                comment_id=word(os.environ.get("COMMENT_ID")), workflow_sha=os.environ["GITHUB_SHA"],
                cases=cases)
    report("PILOT_VERIFICATION", data)
    require(data["result"] == "passed", "tests")
    print("PILOT_PATCH " + json.dumps(patch))


if __name__ == "__main__":
    try:
        {"gate": gate, "prepare": prepare, "evidence": evidence, "verify": verify}[sys.argv[1]](*sys.argv[2:])
    except Refused as error:
        print(f"::error::Pilot refused: {error}")
        sys.exit(1)
