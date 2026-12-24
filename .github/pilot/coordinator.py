"""Single entry point for the coordinator (Dot, or any Claude Code or Codex session with `gh`).

    python3 .github/pilot/coordinator.py plan PLAN.json
    python3 .github/pilot/coordinator.py prepare BRIEF.json --checkout CLONE --out DIR
    python3 .github/pilot/coordinator.py status
    python3 .github/pilot/coordinator.py materialize TASK_ID --checkout CLONE [--log FILE] [--publish]
    python3 .github/pilot/coordinator.py repair TASK_ID --out FILE
    python3 .github/pilot/coordinator.py enqueue MANIFEST.json
    python3 .github/pilot/coordinator.py board [--json]
    python3 .github/pilot/coordinator.py capabilities [--stale-days 30]

`enqueue` leaves a manifest in the queue of the private executor, which runs it alone if it is
within the owner's automatic rules. It never dispatches, arms or merges. `status` reads GitHub and records finished runs
in the ledger; `materialize` commits the verified files locally and only with
`--publish` pushes that new branch and opens a draft PR.
"""

import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT)]
import dispatch  # noqa: E402
import prepare  # noqa: E402
from orchestrator import capabilities, ledger, planner, watchdog  # noqa: E402
from orchestrator.router import load_catalog  # noqa: E402

TASKS = ledger.TASKS
WORKFLOW = "orch-dispatch.yml"
ATTEMPT = "orch attempt "
MAX_REPAIRS = 2


class Stop(ValueError):
    """Nothing was changed."""


def require(condition, reason):
    if not condition:
        raise Stop(reason)


def gh(path):
    """One read-only GET on the GitHub API."""
    reply = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    require(reply.returncode == 0, f"github_unreadable: {path}")
    return reply.stdout


# --- status -----------------------------------------------------------------

def manifests(tasks=TASKS):
    for path in sorted(Path(tasks).glob("*.json")):
        raw = path.read_bytes()
        yield json.loads(raw), sha256(raw).hexdigest()


def attempts(read=gh):
    """Every run that claimed an attempt, oldest first: {(task_id, digest): [run, ...]}."""
    found, page = {}, 1
    while True:
        batch = json.loads(read(f"repos/{ledger.REPOSITORY}/actions/workflows/{WORKFLOW}/runs"
                                f"?per_page=100&page={page}"))["workflow_runs"]
        for run in batch:
            title = run["display_title"]
            words = title.split()
            if title.startswith(ATTEMPT) and len(words) >= 5 and words[2] == "/dispatch":
                found.setdefault((words[3], words[4]), []).append(run)
        if len(batch) < 100:
            return {key: sorted(runs, key=lambda r: r["id"]) for key, runs in found.items()}
        page += 1


def run_log(run_id, read=gh):
    """The plain text logs of every job of one run."""
    jobs = json.loads(read(f"repos/{ledger.REPOSITORY}/actions/runs/{run_id}/jobs?per_page=50"))["jobs"]
    return "\n".join(read(f"repos/{ledger.REPOSITORY}/actions/jobs/{job['id']}/logs")
                     for job in jobs if job["conclusion"] != "skipped")


def status(records, tasks=TASKS, read=gh, today=None):
    """Return (records, rows). Reconciles finished runs; a task is never offered twice."""
    today = today or datetime.datetime.now(datetime.timezone.utc)
    runs, rows = attempts(read), []
    for manifest, digest in manifests(tasks):
        task = manifest["task_id"]
        mine = runs.get((task, digest), [])
        record = next((r for r in records if r["task_id"] == task and r["digest"] == digest), None)
        note = None
        if record is None or record["state"] == "accepted":
            for run in mine:
                if run["status"] != "completed":
                    continue
                try:
                    parsed = ledger.parse(run_log(run["id"], read))
                    require((parsed["task_id"], parsed["digest"]) == (task, digest), "log_of_another_task")
                    parsed["repository"] = ledger.repository_of(parsed, tasks)
                    # A finished run that died without verdict is over: it can be repaired, not resumed.
                    if parsed["state"] == "accepted" and run.get("conclusion") != "success":
                        parsed["state"] = "failed"
                    records = ledger.merge(records, parsed)
                    record = next(r for r in records if (r["task_id"], r["run_id"]) == (task, parsed["run_id"]))
                except ValueError as error:  # refused at the gate, or the log expired
                    note = str(error)
        if record and record["state"] == "verified" and not record["pr"] and record["repository"]:
            try:
                url = published(record["repository"], task, read)
                if url:
                    records = ledger.merge(records, {**record, "pr": url})
                    record = {**record, "pr": url}
            except Stop as error:
                note = str(error)
        if record:
            state = "published" if record["pr"] else record["state"]
            action = ledger.next_action(record)
        elif any(run["status"] != "completed" for run in mine):
            state, action = "running", "wait for the run; never dispatch again"
        elif mine:
            state, action = "unclear", "read the run by hand; a new attempt needs a new task_id"
        elif dispatch.expiry(manifest) <= today:
            state, action = "expired", "prepare again if still wanted"
        else:
            state, action = "prepared", "owner arms the digest, then /dispatch on issue 19"
        alerts = [alert for run in mine if (alert := watchdog.classify(run, today)) is not None]
        active_run_ids = [run["id"] for run in mine if run["status"] != "completed"]
        if active_run_ids and state == "failed":
            action = "reconcile conflicting active run; never dispatch again"
        if alerts and state == "running":
            action = "reconcile stale run; escalate if unresolved; never dispatch again"
        rows.append({"active_run_ids": active_run_ids, "watchdog_alerts": alerts, "task_id": task, "repository": manifest["spec"]["repository"], "state": state,
                     "digest": digest, "runs": [run["id"] for run in mine],
                     "pr": record["pr"] if record else None, "next_action": action, "note": note})
    return records, rows


def published(repository, task_id, read=gh):
    """The draft PR already opened from orch/TASK_ID, so it is linked and never opened twice."""
    owner = repository.split("/")[0]
    found = json.loads(read(f"repos/{repository}/pulls?state=all&head={owner}:orch/{task_id}"))
    return found[0]["html_url"] if len(found) == 1 else None


# --- materialize ------------------------------------------------------------

def git(checkout, *arguments, env=None):
    reply = subprocess.run(["git", "-C", str(checkout), *arguments], capture_output=True, text=True, env=env)
    require(reply.returncode == 0, f"git_failed: {arguments[0]}")
    return reply.stdout.strip()


def dirty_entries(checkout):
    reply = subprocess.run(["git", "-C", str(checkout), "status", "--porcelain=v1", "-z",
                            "--untracked-files=all", "--no-renames"], capture_output=True, text=True)
    require(reply.returncode == 0, "git_failed: status")
    return [entry for entry in reply.stdout.split("\0") if entry]


def resume_partial(checkout, manifest, proposal, entries):
    """Resume only exact verified bytes; never discard unrelated or ambiguous edits."""
    touched = set()
    for entry in entries:
        state, path = entry[:2], entry[3:]
        require(path in proposal and state in (" M", "M ", "MM", "A ", "AM", "??"),
                "unexpected_pending_change")
        target = Path(checkout, path)
        require(dispatch.inside(str(checkout), path) and target.is_file()
                and not (target.stat().st_mode & 0o111)
                and target.read_bytes() == proposal[path].encode(), "pending_content_mismatch")
        if state[0] != " " and state != "??":
            staged = git(checkout, "ls-files", "--stage", "--", path)
            require(staged == f"100644 {dispatch.blob(proposal[path].encode())} 0\t{path}",
                    "pending_index_mismatch")
        touched.add(path)
    remaining = [path for path in manifest["output_files"] if path not in touched]
    dispatch.check_base({**manifest, "output_files": remaining}, str(checkout))
    for path in remaining:
        require(dispatch.inside(str(checkout), path), "symlinked_path")
        target = Path(checkout, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(proposal[path].encode())


def materialize(task_id, checkout, log, base_ref, tasks=TASKS, resume_remote=False):
    """Resume the exact verified branch/commit; never force-push or overwrite unknown edits."""
    path = Path(tasks) / f"{task_id}.json"
    require(path.is_file(), "unknown_task")
    raw = path.read_bytes()
    manifest, digest = json.loads(raw), sha256(raw).hexdigest()
    base, branch = manifest["spec"]["base_sha"], f"orch/{task_id}"
    proposal = dispatch.passed_patch(log, manifest, digest)  # refuse before touching the checkout
    git(checkout, "rev-parse", "--verify", base_ref + "^{commit}")
    dispatch.check_current(manifest, str(checkout), base_ref)
    entries = dirty_entries(checkout)
    local = subprocess.run(["git", "-C", str(checkout), "show-ref", "--verify", "--quiet",
                            "refs/heads/" + branch], capture_output=True)
    require(local.returncode in (0, 1), "git_failed: show-ref")
    exists = local.returncode == 0
    remote_commit = None
    if resume_remote:
        remote = git(checkout, "ls-remote", "--heads", "origin", "refs/heads/" + branch)
        if remote:
            # Fetch without changing a local branch; validate the actual remote commit.
            git(checkout, "fetch", "--no-tags", "origin", f"refs/heads/{branch}")
            remote_commit = git(checkout, "rev-parse", "FETCH_HEAD")
            require(git(checkout, "rev-list", "--parents", "-n", "1", remote_commit).split()
                    == [remote_commit, base], "unexpected_remote_history")
            dispatch.check_published(str(checkout), manifest, digest, log, remote_commit)
    if not exists:
        require(not entries, "dirty_checkout")
    if entries:
        require(git(checkout, "rev-parse", "--abbrev-ref", "HEAD") == branch
                and git(checkout, "rev-parse", "HEAD") == base, "dirty_checkout")
    elif exists:
        git(checkout, "checkout", "--quiet", branch)
    else:
        git(checkout, "checkout", "--quiet", "-b", branch, remote_commit or base)
    commit = git(checkout, "rev-parse", "HEAD")
    if commit == base:
        if entries:
            resume_partial(checkout, manifest, proposal, entries)
        else:
            dispatch.apply_patch(str(checkout), manifest, digest, log, base_ref)
        git(checkout, "add", "--", *sorted(proposal))
        if remote_commit:
            require(git(checkout, "write-tree") == git(checkout, "rev-parse", remote_commit + "^{tree}"),
                    "remote_tree_mismatch")
            # All pending paths and index bytes have been validated; move only the local ref.
            git(checkout, "reset", "--soft", remote_commit)
        else:
            git(checkout, "commit", "--quiet", "-m", f"{task_id}: verified files of manifest {digest[:16]}")
        commit = git(checkout, "rev-parse", "HEAD")
    require(git(checkout, "rev-list", "--parents", "-n", "1", commit).split() == [commit, base],
            "unexpected_branch_history")
    files = dispatch.check_published(str(checkout), manifest, digest, log, commit)
    if remote_commit and commit != remote_commit:
        require(not dirty_entries(checkout) and
                git(checkout, "rev-parse", commit + "^{tree}") == git(checkout, "rev-parse", remote_commit + "^{tree}"),
                "remote_tree_mismatch")
        git(checkout, "reset", "--soft", remote_commit)
        commit = remote_commit
    require(not dirty_entries(checkout), "dirty_checkout")
    return {"branch": branch, "commit": commit, "files": files,
            "next": ["push the branch and open a draft PR (human merge)",
                     f"comment '@codex review {commit}'",
                     f"python3 -m orchestrator.ledger link {task_id} RUN_ID PR_URL"]}


def target_branch(base_ref):
    """The branch of the ref whose preimages were checked; only that one can receive the PR."""
    require(base_ref.startswith("origin/") and len(base_ref) > 7, "publish_needs_an_origin_branch_as_base_ref")
    return base_ref[len("origin/"):]


def publish(result, task_id, checkout, manifest, base, send):
    """Reconcile remote state before each mutation; never force or open a second PR."""
    repository, branch = manifest["spec"]["repository"], result["branch"]
    owner = repository.split("/")[0]
    endpoint = f"repos/{repository}/pulls?state=all&head={owner}:{branch}&per_page=100"

    def existing():
        found = json.loads(send(["gh", "api", endpoint]))
        require(isinstance(found, list) and len(found) <= 1, "ambiguous_existing_pr")
        return found[0] if found else None

    pull = existing()
    if pull is None:
        send(["git", "-C", str(checkout), "push", "--quiet", "origin", f"{branch}:{branch}"])
        pull = existing()
        if pull is None:
            reply = send(["gh", "api", f"repos/{repository}/pulls", "-f", f"title={task_id}: verified change",
                          "-f", f"head={branch}", "-f", f"base={base}", "-F", "draft=true",
                          "-f", f"body=Files verified in an isolated run for task `{task_id}`. Merge is manual."])
            pull = json.loads(reply)
    require(pull["state"] == "open" and pull["draft"] is True
            and pull["head"]["sha"] == result["commit"] and pull["head"]["ref"] == branch
            and pull["head"]["repo"]["full_name"] == repository
            and pull["base"]["ref"] == base and pull["base"]["repo"]["full_name"] == repository,
            "existing_pr_mismatch")
    number = int(pull["number"])
    review = f"@codex review {result['commit']}"
    comments = f"repos/{repository}/issues/{number}/comments"
    for page in range(1, 101):
        batch = json.loads(send(["gh", "api", f"{comments}?per_page=100&page={page}"]))
        require(isinstance(batch, list), "review_history_unreadable")
        if any(c.get("body") == review for c in batch):
            break
        if len(batch) < 100:
            send(["gh", "api", comments, "-f", f"body={review}"])
            break
    else:
        raise Stop("review_history_unclear")
    return dict(result, pr=pull["html_url"], next=["read the Codex review on that SHA", "merge is human"])


def run_command(command):
    reply = subprocess.run(command, capture_output=True, text=True)
    require(reply.returncode == 0, f"{command[0]} failed: {reply.stderr.strip()[:300]}")
    return reply.stdout


# --- repair -----------------------------------------------------------------

def repair(task_id, records, tasks=TASKS, now=None, projects=None):
    """A new request for a failed task: new task_id, so it needs its own approval."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    path = Path(tasks) / f"{task_id}.json"
    require(path.is_file(), "unknown_task")
    manifest = json.loads(path.read_bytes())
    mine = [r for r in records if r["task_id"] == task_id]
    require(mine and all(r["state"] == "failed" for r in mine), "only a recorded, failed task can be repaired")
    stem, _, round_ = task_id.rpartition("-r")
    stem, done = (stem, int(round_)) if stem and round_.isdigit() else (task_id, 0)
    require(done < MAX_REPAIRS, "repair_budget_exhausted: escalate to the owner")
    new_id = f"{stem}-r{done + 1}"
    require(len(new_id) <= 40, "task_id_too_long")
    spec = dict(manifest["spec"])
    projects = projects or load_catalog(prepare.PROJECTS)
    project = next((p for p in projects["projects"] if p["repository"] == spec["repository"]), None)
    require(project is not None, "unknown_project")
    # Only our own status word goes into the new prompt, never text from the log.
    result = mine[-1]["verification"]["status"] or "no verified proposal"
    spec.update(task_id=new_id, branch=f"orch/{new_id}", preferred_model=None,
                restrictions=list(spec["restrictions"]) + [f"A previous attempt ended with: {result}"])
    expires = now + prepare.MAX_LIFETIME - datetime.timedelta(days=1)
    request = {"project": project["alias"], "spec": spec, "context_files": list(manifest["context_files"]),
               "output_files": manifest["output_files"], "limits": manifest["limits"],
               "acceptance": manifest["acceptance"], "expires_at": expires.strftime("%Y-%m-%dT00:00:00Z")}
    if project.get("explicit_base_branch"):
        request["base_branch"] = project["default_branch"]
    if dispatch.updates(manifest):
        request["update_files"] = sorted(dispatch.updates(manifest))
        request["edit_format"] = "full"  # recovery: a retry returns whole files, whatever failed
    return request


def recover_failed(records, rows, directory):
    """Prepare bounded recovery requests; never dispatch or overwrite a request."""
    actions = []
    for row in rows:
        task = row["task_id"]
        if row["state"] != "failed" or row.get("watchdog_alerts") or row.get("active_run_ids"):
            continue
        try:
            request = repair(task, records)
            new_id = request["spec"]["task_id"]
            if any(r["task_id"] == new_id for r in rows):
                continue
            path = directory / (new_id + ".json")
            try:
                with path.open("x", encoding="utf-8") as stream:
                    json.dump(request, stream, indent=2, sort_keys=True)
            except FileExistsError:
                continue
            actions.append({"task_id": task, "request": str(path), "action": "prepare_and_approve"})
        except (ValueError, KeyError) as error:
            actions.append({"task_id": task, "action": "escalate", "reason": str(error)})
    return {"recovery": actions}


# --- queue ------------------------------------------------------------------

def enqueue(path, records, now=None, clone=ROOT):
    """Check what the executor will check, then add one new file to the queue branch with git."""
    import executor
    now, path, queue = now or datetime.datetime.now(datetime.timezone.utc), Path(path), executor.QUEUE
    raw = path.read_bytes()
    _, spec, manifest = executor.check_task(path.stem, sha256(raw).hexdigest(), str(path.parent), str(ROOT),
                                            now, records)
    executor.check_automatic(spec)
    git(clone, "fetch", "--quiet", "--no-tags", "origin", "+refs/heads/main:refs/remotes/origin/main",
        f"+refs/heads/{queue}:refs/remotes/origin/{queue}")
    executor.check_sources(manifest, str(clone))
    parent, name = git(clone, "rev-parse", f"refs/remotes/origin/{queue}"), f"tasks/{spec.task_id}.json"
    used = git(clone, "ls-tree", "-r", "--name-only", parent).splitlines()
    require(name not in used and f"results/{spec.task_id}.txt" not in used, "task_id_already_queued")
    # Built beside the working tree: neither its files nor its index change. The push is never forced.
    with tempfile.TemporaryDirectory() as directory:
        index = {**os.environ, "GIT_INDEX_FILE": str(Path(directory, "index"))}
        blob = git(clone, "hash-object", "-w", "--no-filters", str(path.resolve()))
        git(clone, "read-tree", parent, env=index)
        git(clone, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}", env=index)
        tree = git(clone, "write-tree", env=index)
    commit = git(clone, "commit-tree", tree, "-p", parent, "-m", f"Queue {spec.task_id}")
    git(clone, "push", "--quiet", "origin", f"{commit}:refs/heads/{queue}")
    return {"task_id": spec.task_id, "digest": sha256(raw).hexdigest(), "files": manifest["output_files"],
            "next": f"result in {queue}:results/{spec.task_id}.txt; verified files in a draft PR"}


# --- command line -----------------------------------------------------------

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    passthrough = {"plan": planner.main, "prepare": prepare.main, "capabilities": capabilities.main}
    if argv and argv[0] in passthrough:
        return passthrough[argv[0]](argv[1:]) or 0
    if argv and argv[0] == "board":
        import board  # not needed by the executor, which imports this module
        return board.main(argv[1:])
    parser = argparse.ArgumentParser(prog="python3 .github/pilot/coordinator.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ledger", default=ledger.LEDGER)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    recover = commands.add_parser("recover")
    recover.add_argument("--out", required=True)
    apply = commands.add_parser("materialize")
    apply.add_argument("task_id")
    apply.add_argument("--checkout", required=True)
    apply.add_argument("--log", help="saved run log; read from GitHub when omitted")
    apply.add_argument("--base-ref", help="ref the draft PR will target; default origin/<default branch>")
    apply.add_argument("--publish", action="store_true",
                       help="also push the branch, open a draft PR and request the Codex review")
    again = commands.add_parser("repair")
    again.add_argument("task_id")
    again.add_argument("--out", required=True)
    commands.add_parser("enqueue").add_argument("manifest")
    args = parser.parse_args(argv)
    try:
        records = ledger.load(args.ledger)
        if args.command == "status":
            updated, rows = status(records)
            if updated != records:
                Path(args.ledger).write_text(json.dumps(updated, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            result = {"tasks": rows, "ledger_changed": updated != records,
                      "totals": ledger.report(updated)["totals"]}
        elif args.command == "recover":
            updated, rows = status(records)
            if updated != records:
                Path(args.ledger).write_text(json.dumps(updated, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            directory = Path(args.out)
            directory.mkdir(parents=True, exist_ok=True)
            result = recover_failed(updated, rows, directory)
        elif args.command == "enqueue":
            result = enqueue(args.manifest, records)
        elif args.command == "materialize":
            record = next((r for r in records if r["task_id"] == args.task_id and r["state"] == "verified"), None)
            require(args.log or record, "no verified run recorded: run status first")
            log = Path(args.log).read_text(encoding="utf-8") if args.log else run_log(record["run_id"])
            base_ref = args.base_ref
            if not base_ref:
                repository = json.loads((TASKS / f"{args.task_id}.json").read_bytes())["spec"]["repository"]
                branch = next(p["default_branch"] for p in load_catalog(prepare.PROJECTS)["projects"]
                              if p["repository"] == repository)
                base_ref = f"origin/{branch}"
            target = target_branch(base_ref) if args.publish else None  # refuse before committing
            result = materialize(args.task_id, args.checkout, log, base_ref, resume_remote=args.publish)
            if args.publish:
                manifest = json.loads((TASKS / f"{args.task_id}.json").read_bytes())
                result = publish(result, args.task_id, args.checkout, manifest, target, run_command)
        else:
            out = Path(args.out)
            require(not out.exists(), "output_exists")
            out.write_text(json.dumps(repair(args.task_id, records), indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
            result = {"request": str(out), "next": "prepare it, then the owner approves the new digest"}
    except (OSError, ValueError, KeyError, StopIteration, dispatch.Refused) as error:
        print(f"coordinator refused: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
