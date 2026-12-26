"""One verdict per pull request: receipt, CI and review of its exact head commit.

    python3 -m orchestrator.pr_quality NUMBER                    # read only
    python3 -m orchestrator.pr_quality NUMBER --markdown         # read only, as text for a person
    python3 -m orchestrator.pr_quality NUMBER --publish          # also write it in one comment
    python3 -m orchestrator.pr_quality NUMBER --diff-read SHA    # record that this diff was read, and publish
            --covers all | none | 1,2,5 [--extra "..."]          # and, for a queued task, compare it with its request

`assess` is pure; `collect` reads GitHub with `gh`. It never merges. `verdict` is about quality;
`merge` applies the owner's standing permission of 2026-12-24, which leaves sensitive files to him.
Exit code: 0 pass, 1 fail, 3 unknown, 2 refused.
"""

import argparse
import base64
import json
import re
import subprocess
import sys
import time
from hashlib import sha256

from . import ledger, quality_gate
from .redaction import has_secret

REPOSITORY = ledger.REPOSITORY
OWNER = REPOSITORY.split("/")[0]
QUEUE = "dvs-queue"
CI = "unit"  # the job of tests.yml that runs both suites
REPORT = "verdict"  # the job of tests.yml that runs this file: it cannot wait for itself
CODEX = "chatgpt-codex-connector[bot]"
MARK = "<!-- dvs-quality -->"
_READ = re.compile(r"<!-- dvs-diff-read:([0-9a-f]{40}) -->")
_REQUEST = re.compile(r"<!-- dvs-request:(\{.*?\}) -->")
_CODEX_STATE = re.compile(r"<!-- codex-review-state:v1 (\{.*?\}) -->")
_SHA = re.compile(r"[0-9a-f]{40}")
_TASK = re.compile(r"orch/([a-z0-9][a-z0-9-]{0,39})")
# Permissions, security, workflows, agent rules and the executor's control code: the owner decides. So does he on
# this gate and on the limits of the repair loop and of the refill, which would otherwise loosen themselves, and on
# what runs with the Kaggle credential.
_SENSITIVE = re.compile(
    r"(^|/)\.|^executor/|(^|/)(AGENTS|CLAUDE)\.md$|auth|security|secret|credential|deploy"
    r"|^orchestrator/(policies|selection|model_policy|router|task_spec|task_preflight|prompt_compiler"
    r"|redaction|ledger|critic|planner|pr_quality|quality_gate|loop|refill|board|failures)\.py$|^kaggle/.*\.py$"
    r"|^orchestrator/(projects|catalog)\.json$", re.I)
_TEST = re.compile(r"([+-])\s*(?:async\s+)?def (test\w*)\(")
_SKIP = re.compile(r"\+.*(\bskip(Test|If|Unless)?\(|SkipTest|expectedFailure)")
# What must pass before a merge without asking; the independent review is reported apart.
_FOR_MERGE = ("code.tests", "code.secrets", "code.diff_read", "code.receipt", "code.request")


def _tests(runs):
    """CI of the exact commit. A missing, running or cancelled job is unknown, never a pass."""
    runs = [r for r in runs if (r["name"], r["app"]) != (REPORT, "github-actions")]
    if any(r["conclusion"] in ("failure", "timed_out", "startup_failure", "action_required") for r in runs):
        return "fail"
    ours = [r for r in runs if r["name"] == CI and r["app"] == "github-actions"]
    done = ours and all(r["conclusion"] == "success" for r in ours)
    # Any other job that was cancelled or left unfinished keeps the question open too.
    ended = all(r["status"] == "completed" and r["conclusion"] in ("success", "neutral", "skipped") for r in runs)
    return "pass" if done and ended else "unknown"


def _secrets(files):
    """Added lines only. A file without a readable patch leaves the question open."""
    status = "pass"
    for file in files:
        patch = file["patch"]
        if patch is None:
            if file["status"] != "removed" and not (file["status"] == "renamed" and not file["changes"]):
                status = "unknown"
        elif any(line.startswith("+") and has_secret(line[1:]) for line in patch.splitlines()):
            return "fail"
    return status


def _receipt(receipt, manifest, task, files):
    """(receipt, new tests) of the executor, bound to the manifest and to the published blobs."""
    if receipt is None or manifest is None:
        return "unknown", "unknown"
    try:
        record = ledger.parse(receipt)
        checks = [json.loads(m.group(2)) for m in map(ledger.LINE.match, receipt.splitlines())
                  if m and m.group(1) == "PILOT_VERIFICATION"]
        same = (record["task_id"], record["digest"]) == (task, sha256(manifest.encode()).hexdigest())
        if not same or record["state"] == "failed":
            return "fail", "unknown"
        if record["state"] != "verified":
            return "unknown", "unknown"
        verified = {f["path"]: (f["blob"], {"create": "added", "update": "modified"}[f["operation"]])
                    for f in checks[0]["files"]}
        needs = checks[0].get("new_tests_need_module")
    except (ValueError, KeyError, TypeError, IndexError):
        return "fail", "unknown"
    published = {f["path"]: (f["blob"], f["status"]) for f in files}
    return ("pass" if published == verified else "fail",
            {True: "pass", False: "fail"}.get(needs, "unknown"))


def _criteria(manifest):
    try:
        return list(json.loads(manifest)["spec"]["acceptance_criteria"])
    except (ValueError, KeyError, TypeError):
        return []


def _request(noted, manifest, head):
    """({missing, extra} by whoever read this diff against each criterion, status). Not noted is unknown."""
    criteria = _criteria(manifest)
    if not criteria or not noted or noted.get("head") != head:
        return None, "unknown"
    missing = [f"{n}. {text}" for n, text in enumerate(criteria, 1) if n not in noted["covers"]]
    # Something extra is shown and does not block: the published files must stay as they were verified.
    return {"missing": missing, "extra": noted["extra"]}, "fail" if missing else "pass"


def note_request(covers, extra, manifest, head):
    """What the reader answered, checked: one answer for the whole list of criteria, never a default."""
    total = len(_criteria(manifest))
    if not total or covers is None:
        raise ValueError("no_request_to_compare" if not total else "covers_needed")
    known = {"all": range(1, total + 1), "none": ()}
    if covers not in known and not re.fullmatch(r"\d{1,3}(,\d{1,3})*", covers):
        raise ValueError("covers")
    numbers = sorted(set(known[covers] if covers in known else map(int, covers.split(","))))
    if any(not 1 <= n <= total for n in numbers):
        raise ValueError("no_such_criterion")
    if any(not e.strip() or len(e) > 200 or not e.isprintable() or re.search("[<>]|--", e) or has_secret(e) for e in extra):
        raise ValueError("extra")
    return {"head": head, "covers": numbers, "extra": list(extra)}


def _review(states, requested_changes, head):
    """The independent review, only when it finished on this commit."""
    if requested_changes:
        return "fail"
    state = states[-1] if states else {}
    if state.get("status") != "completed" or state.get("commit_sha") != head:
        return "unknown"
    if state.get("has_unresolved_findings") is False:
        return "pass"
    return "fail" if state.get("has_unresolved_findings") is True else "unknown"


def _weakened(files):
    """Test files that lose a test, or where an existing one may now be skipped. A new name reads as a loss."""
    lost, kept, found = {}, set(), set()
    for file in files:
        if not file["path"].startswith("tests/"):
            continue
        for line in (file["patch"] or "").splitlines():
            if match := _TEST.match(line):
                if match.group(1) == "+":
                    kept.add(match.group(2))
                else:
                    lost.setdefault(match.group(2), set()).add(file["path"])
            if file["status"] != "added" and _SKIP.match(line):
                found.add(file["path"])
    return found.union(*(paths for name, paths in lost.items() if name not in kept))


def _sensitive(files):
    found = _weakened(files)
    for file in files:
        paths = [file["path"]] + ([file["previous"]] if file["previous"] else [])
        # Deleting or moving a test can hide a failure, so it is not routine either.
        gone = file["status"] in ("removed", "renamed") and paths[-1].startswith("tests/")
        found.update(p for p in paths if gone or _SENSITIVE.search(p))
    return sorted(found)


def _breaks(files, pending):
    """Queued tasks that this change would make invalid: they are tied to these files."""
    touched = {p for f in files for p in (f["path"], f["previous"]) if p}
    return sorted(task for task, paths in pending.items() if touched & set(paths))


def assess(facts):
    """Same facts, same answer. Nothing here reads the network or the clock."""
    head, files = facts["head"], facts["files"]
    listed = len(files) == facts["changed_files"]
    match = _TASK.fullmatch(facts["branch"])
    risk = compared = None
    statuses = {
        "code.tests": (True, _tests(facts["ci"])),
        "code.secrets": (True, _secrets(files) if listed else "unknown"),
        "code.diff_read": (True, "pass" if facts["diff_read"] == head else "unknown"),
    }
    if match:
        receipt, new_tests = _receipt(facts["receipt"], facts["manifest"], match.group(1), files)
        statuses["code.receipt"] = (True, receipt if listed else "unknown")
        statuses["code.new_tests_fail_without_change"] = (True, new_tests)
        compared, status = _request(facts["request"], facts["manifest"], head)
        statuses["code.request"] = (True, status)
        if receipt == "pass":
            risk = json.loads(facts["manifest"])["spec"].get("risk")
    else:
        # A session does not produce that evidence; saying so is not a failure.
        statuses["code.new_tests_fail_without_change"] = (False, "unknown")
    statuses["code.review"] = (risk != "low", _review(facts["codex"], facts["changes_requested"], head))
    statuses["code.up_to_date"] = (False, {0: "pass", None: "unknown"}.get(facts["behind"], "fail"))
    checks = [{"id": i, "required": r, "status": s} for i, (r, s) in statuses.items()]
    result = quality_gate.verdict(checks)
    review = statuses["code.review"][1]
    missing = [i for i in _FOR_MERGE if i in statuses and statuses[i][1] != "pass"]
    missing += [i for i in result["failed"] if i not in missing]
    if review == "fail" and "code.review" not in missing:
        missing.append("code.review")
    if not listed:
        missing.append("files_not_listed")
    if facts["state"] != "open":
        missing.append("not_open")
    if facts["mergeable"] is not True:
        missing.append("conflicts" if facts["mergeable"] is False else "mergeable_unknown")
    if facts["base"] != "main":
        missing.append("base_is_not_main")
    owner, broken = _sensitive(files), _breaks(files, facts["pending"])
    return {"pr": facts["pr"], "head": head, "checks": checks, "result": result, "request": compared,
            "merge": {"ready": not (missing or owner or broken), "missing": missing, "needs_owner": owner,
                      "breaks_queue": broken, "independent_review": review == "pass"}}


# --- GitHub -----------------------------------------------------------------

def gh(path, body=None, method="GET"):
    command = ["gh", "api", "-X", method, path] + (["--input", "-"] if body is not None else [])
    reply = subprocess.run(command, input=None if body is None else json.dumps(body),
                           capture_output=True, text=True, timeout=60)
    if reply.returncode != 0:
        raise ValueError(f"github_unreadable: {path.split('?')[0]}")
    return json.loads(reply.stdout)


def _pages(read, path, key=None):
    found, page = [], 1
    while True:
        batch = read(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        batch = batch[key] if key else batch
        found += batch
        if len(batch) < 100:
            return found
        page += 1


def _text(read, path):
    return base64.b64decode(read(f"repos/{REPOSITORY}/contents/{path}?ref={QUEUE}")["content"]).decode()


def ours(comments):
    """Our single comment. Another account cannot speak for the owner."""
    return next((c for c in comments if c["user"]["login"] == OWNER and c["body"].startswith(MARK)), None)


def collect(number, read=gh):
    root = f"repos/{REPOSITORY}"
    pull = read(f"{root}/pulls/{number}")
    for _ in range(5):  # GitHub works out the conflicts only when asked, and answers null meanwhile
        if pull["mergeable"] is not None or pull["state"] != "open":
            break
        time.sleep(2)
        pull = read(f"{root}/pulls/{number}")
    head, branch = pull["head"]["sha"], pull["head"]["ref"]
    comments = _pages(read, f"{root}/issues/{number}/comments")
    latest = {}
    for review in _pages(read, f"{root}/pulls/{number}/reviews"):
        if review["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[review["user"]["login"]] = review["state"]
    states = [json.loads(m.group(1)).get("code_review") or {} for c in comments
              if c["user"]["login"] == CODEX and (m := _CODEX_STATE.search(c["body"]))]
    names = {e["path"] for e in read(f"{root}/git/trees/{QUEUE}?recursive=1")["tree"] if e["type"] == "blob"}
    pending = {}
    for name in sorted(n for n in names if re.fullmatch(r"tasks/[a-z0-9-]+\.json", n)):
        task = name[len("tasks/"):-len(".json")]
        if f"results/{task}.txt" not in names:
            manifest = json.loads(_text(read, name))
            if "measure" in manifest:
                continue  # it reads an old commit and publishes nothing, so no change can break it
            pending[task] = sorted({*manifest["context_files"], *manifest["output_files"]})
    match = _TASK.fullmatch(branch)
    receipt, manifest = (f"results/{match.group(1)}.txt", f"tasks/{match.group(1)}.json") if match else ("", "")
    comment = ours(comments)
    recorded, noted = ((_READ.search(comment["body"]), _REQUEST.search(comment["body"])) if comment
                       else (None, None))
    facts = {
        "pr": number, "state": pull["state"], "head": head, "branch": branch, "base": pull["base"]["ref"],
        "mergeable": pull["mergeable"], "changed_files": pull["changed_files"],
        "files": [{"path": f["filename"], "previous": f.get("previous_filename"), "status": f["status"],
                   "blob": f["sha"], "changes": f["changes"], "patch": f.get("patch")}
                  for f in _pages(read, f"{root}/pulls/{number}/files")],
        "ci": [{"name": r["name"], "app": r["app"]["slug"], "status": r["status"], "conclusion": r["conclusion"]}
               for r in _pages(read, f"{root}/commits/{head}/check-runs", "check_runs")],
        "behind": read(f"{root}/compare/{pull['base']['ref']}...{head}")["behind_by"],
        "codex": states, "changes_requested": "CHANGES_REQUESTED" in latest.values(),
        "diff_read": recorded.group(1) if recorded else None,
        "request": json.loads(noted.group(1)) if noted else None,
        "receipt": _text(read, receipt) if receipt in names else None,
        "manifest": _text(read, manifest) if manifest in names else None,
        "pending": pending,
    }
    # The facts must be of one commit: a push in the middle would mix two.
    if read(f"{root}/pulls/{number}")["head"]["sha"] != head:
        raise ValueError("head_moved")
    return facts, comment["id"] if comment else None


# --- the comment ------------------------------------------------------------

_WORDS = {"pass": "✅ correcto", "fail": "❌ falla", "unknown": "❔ sin comprobar"}
_NAMES = {
    "code.tests": "Pruebas automáticas en este commit", "code.secrets": "Sin claves a la vista en lo añadido",
    "code.diff_read": "Cambios leídos por Claude", "code.receipt": "Coincide con lo que verificó el ejecutor",
    "code.request": "Hace todo lo que pedía el encargo",
    "code.new_tests_fail_without_change": "Las pruebas nuevas detectan el cambio",
    "code.review": "Revisión independiente (Codex)", "code.up_to_date": "Al día con `main`",
}


def _plain(text):
    """Text of the task or of the reader inside our comment: no markup, no mention, no hidden mark."""
    return "`" + text.replace("`", "'").replace("<!--", "").replace("\n", " ") + "`"


def render(report, diff_read, request=None):
    merge = report["merge"]
    if merge["ready"]:
        action = "se puede fusionar" + ("" if merge["independent_review"] else ", **sin revisión independiente**")
    else:
        reasons = [f"falta {', '.join(f'`{m}`' for m in merge['missing'])}"] if merge["missing"] else []
        if merge["needs_owner"]:
            reasons.append("decide Carlos, porque toca " + ", ".join(f"`{p}`" for p in merge["needs_owner"]))
        if merge["breaks_queue"]:
            reasons.append("invalidaría encargos en cola: " + ", ".join(f"`{t}`" for t in merge["breaks_queue"]))
        action = "no fusionar todavía: " + "; ".join(reasons)
    lines = [MARK, f"**Calidad: {_WORDS[report['result']['verdict']]}** · {action}", "",
             "| Comprobación | Resultado | |", "|---|---|---|"]
    lines += [f"| {_NAMES[c['id']]} | {_WORDS[c['status']]} | {'obligatoria' if c['required'] else 'aviso'} |"
              for c in report["checks"]]
    if compared := report["request"]:
        lines += ["", "**Falta de lo pedido:** " + ("nada" if not compared["missing"] else "")]
        lines += [f"- {_plain(text)}" for text in compared["missing"]]
        lines += ["", "**Sobra (no se pidió):** " + ("nada" if not compared["extra"] else "")]
        lines += [f"- {_plain(text)}" for text in compared["extra"]]
    lines += ["", f"Commit `{report['head']}`. Un commit nuevo invalida este resultado."]
    if diff_read == report["head"]:
        lines.append(f"<!-- dvs-diff-read:{diff_read} -->")
    if request and request["head"] == report["head"]:
        lines.append(f"<!-- dvs-request:{json.dumps(request)} -->")
    return "\n".join(lines + ["", "---", "_Generated by [Claude Code](https://claude.ai/code)_"])


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.pr_quality", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("number", type=int)
    parser.add_argument("--markdown", action="store_true")
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--diff-read", metavar="SHA")
    parser.add_argument("--covers", help="criteria of the request that the diff meets: all, none or their numbers")
    parser.add_argument("--extra", action="append", default=[], help="something in the diff that nobody asked for")
    args = parser.parse_args(argv)
    try:
        facts, comment = collect(args.number)
        if args.diff_read:
            if not _SHA.fullmatch(args.diff_read) or args.diff_read != facts["head"]:
                raise ValueError("diff_read_is_not_the_head")
            facts["diff_read"] = args.diff_read
        if args.covers or args.extra:
            if not args.diff_read:
                raise ValueError("covers_needs_diff_read")
            facts["request"] = note_request(args.covers, args.extra, facts["manifest"], facts["head"])
        report = assess(facts)
        if args.publish or args.diff_read:
            body = {"body": render(report, facts["diff_read"], facts["request"])}
            issues = f"repos/{REPOSITORY}/issues"
            if comment:
                gh(f"{issues}/comments/{comment}", body, "PATCH")
            else:
                gh(f"{issues}/{args.number}/comments", body, "POST")
    except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired) as error:
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"pr quality refused: {reason}", file=sys.stderr)
        return 2
    print(render(report, facts["diff_read"], facts["request"]) if args.markdown else json.dumps(report, indent=2))
    return {"pass": 0, "fail": 1, "unknown": 3}[report["result"]["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
