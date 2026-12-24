import base64
import contextlib
import copy
import io
import json
import unittest
from hashlib import sha256
from unittest import mock

from orchestrator import pr_quality as q

HEAD, OTHER = "a" * 40, "b" * 40
MANIFEST = json.dumps({"spec": {"risk": "low"}, "context_files": {}, "output_files": ["orchestrator/x.py"]})


def file(path="orchestrator/x.py", status="added", patch="+x = 1", **extra):
    return {"path": path, "previous": None, "status": status, "blob": "c" * 40, "changes": 1, "patch": patch, **extra}


def receipt(status="passed", digest=None, task="t-1", needs=True, blob="c" * 40):
    digest = digest or sha256(MANIFEST.encode()).hexdigest()
    event = {"pilot_id": task, "run_id": 7, "digest": digest, "base_sha": OTHER, "executor": "o/e"}
    check = {"status": status, "run_id": "7", "digest": digest, "new_tests_need_module": needs,
             "files": [{"path": "orchestrator/x.py", "blob": blob, "operation": "create"}]}
    stamp = "2026-12-24T10:00:00.0000000Z"
    return f"{stamp} PILOT_EVENT {json.dumps(event)}\n{stamp} PILOT_VERIFICATION {json.dumps(check)}\n"


def codex(**changes):
    return [{"status": "completed", "commit_sha": HEAD, "has_unresolved_findings": False, **changes}]


def ci(conclusion="success", status="completed", name="unit", app="github-actions"):
    return {"name": name, "app": app, "status": status, "conclusion": conclusion}


def facts(**changes):
    base = {"pr": 1, "state": "open", "head": HEAD, "branch": "claude/work", "base": "main", "mergeable": True,
            "changed_files": 1, "files": [file()], "ci": [ci()], "behind": 0, "codex": codex(),
            "changes_requested": False, "diff_read": HEAD, "receipt": None, "manifest": None, "pending": {}}
    return {**base, **changes}


def task_facts(**changes):
    return facts(**{"branch": "orch/t-1", "receipt": receipt(), "manifest": MANIFEST, **changes})


def status(report, check_id):
    return next(c["status"] for c in report["checks"] if c["id"] == check_id)


class AssessTest(unittest.TestCase):
    def test_good_session_and_task_requests_pass(self):
        for case in (facts(), task_facts()):
            with self.subTest(branch=case["branch"]):
                before = copy.deepcopy(case)
                report = q.assess(case)
                self.assertEqual(report["result"]["verdict"], "pass")
                self.assertEqual(report["merge"], {"ready": True, "missing": [], "needs_owner": [],
                                                   "breaks_queue": [], "independent_review": True})
                self.assertEqual(q.assess(case), report)
                self.assertEqual(case, before)

    def test_ci(self):
        cases = [([], "unknown"), ([ci("failure")], "fail"), ([ci(None, "in_progress")], "unknown"),
                 ([ci("cancelled")], "unknown"), ([ci("skipped")], "unknown"),
                 ([ci(name="other")], "unknown"), ([ci(app="someone")], "unknown"),
                 ([ci(), ci("failure", name="other")], "fail"),
                 ([ci(), ci(None, "queued", name="other")], "unknown"),
                 ([ci(), ci("skipped", name="other")], "pass"),
                 ([ci(), ci(None, "in_progress", name=q.REPORT)], "pass"), ([ci(None, "in_progress", name=q.REPORT)], "unknown"),
                 ([ci("failure"), ci(name=q.REPORT)], "fail"), ([ci(), ci("failure", name=q.REPORT, app="x")], "fail")]
        for runs, expected in cases:
            with self.subTest(runs=runs):
                report = q.assess(facts(ci=runs))
                self.assertEqual(status(report, "code.tests"), expected)
                self.assertEqual(report["merge"]["ready"], expected == "pass")

    def test_secrets_only_in_added_lines(self):
        shape = "gh" + "p_" + "A" * 24
        cases = [(file(patch="+k = '" + shape + "'"), "fail"), (file(patch="-k = '" + shape + "'"), "pass"),
                 (file(patch=None), "unknown"), (file(patch=None, status="removed"), "pass"),
                 (file(patch=None, status="renamed", changes=0), "pass")]
        for changed, expected in cases:
            with self.subTest(changed=changed):
                self.assertEqual(status(q.assess(facts(files=[changed])), "code.secrets"), expected)

    def test_incomplete_file_list_is_never_ready(self):
        report = q.assess(facts(changed_files=2))
        self.assertEqual(status(report, "code.secrets"), "unknown")
        self.assertFalse(report["merge"]["ready"])

    def test_receipt_is_bound_to_task_manifest_and_blobs(self):
        cases = [({"receipt": None}, "unknown"), ({"manifest": None}, "unknown"),
                 ({"receipt": receipt("failed")}, "fail"), ({"receipt": receipt(task="t-2")}, "fail"),
                 ({"receipt": receipt(digest="d" * 64)}, "fail"), ({"receipt": receipt(blob="d" * 40)}, "fail"),
                 ({"receipt": "nothing"}, "fail"), ({"files": [file(status="modified")]}, "fail"),
                 ({"files": [file(), file("orchestrator/y.py")], "changed_files": 2}, "fail")]
        for changes, expected in cases:
            with self.subTest(changes=changes):
                report = q.assess(task_facts(**changes))
                self.assertEqual(status(report, "code.receipt"), expected)
                self.assertFalse(report["merge"]["ready"])

    def test_vacuous_new_tests_fail(self):
        report = q.assess(task_facts(receipt=receipt(needs=False)))
        self.assertEqual(report["result"]["verdict"], "fail")
        self.assertFalse(report["merge"]["ready"])

    def test_review_counts_only_on_this_commit(self):
        cases = [([], "unknown"), (codex(commit_sha=OTHER), "unknown"), (codex(status="failed"), "unknown"),
                 (codex(has_unresolved_findings=None), "unknown"), (codex(has_unresolved_findings=True), "fail"),
                 (codex() + codex(has_unresolved_findings=True), "fail")]
        for states, expected in cases:
            with self.subTest(states=states):
                report = q.assess(facts(codex=states))
                self.assertEqual(status(report, "code.review"), expected)
                self.assertEqual(report["result"]["verdict"], expected)
                # The owner accepted merging without it, but not with open findings.
                self.assertEqual(report["merge"]["ready"], expected == "unknown")
                self.assertFalse(report["merge"]["independent_review"])

    def test_low_risk_task_does_not_require_it_but_findings_still_block(self):
        self.assertEqual(q.assess(task_facts(codex=[]))["result"]["verdict"], "pass")
        report = q.assess(task_facts(codex=codex(has_unresolved_findings=True)))
        self.assertEqual(report["merge"]["missing"], ["code.review"])

    def test_a_person_asking_for_changes_blocks(self):
        self.assertFalse(q.assess(facts(changes_requested=True))["merge"]["ready"])

    def test_unread_diff_blocks(self):
        for read in (None, OTHER):
            self.assertEqual(q.assess(facts(diff_read=read))["merge"]["missing"], ["code.diff_read"])

    def test_sensitive_files_are_left_to_the_owner(self):
        for path in (".github/workflows/tests.yml", ".github/pilot/executor.py", "executor/execute.yml", "AGENTS.md",
                     "CLAUDE.md", "orchestrator/redaction.py", "docs/auth.md", "orchestrator/pr_quality.py",
                     "orchestrator/quality_gate.py", "orchestrator/loop.py", "kaggle/run_pilot.py"):
            with self.subTest(path=path):
                report = q.assess(facts(files=[file(path)]))
                self.assertEqual(report["merge"]["needs_owner"], [path])
                self.assertFalse(report["merge"]["ready"])
        for path in ("orchestrator/funnel.py", "docs/plan.md", "tests/orchestrator/test_x.py"):
            self.assertEqual(q.assess(facts(files=[file(path)]))["merge"]["needs_owner"], [])

    def test_removed_or_moved_tests_and_old_names_are_left_to_the_owner(self):
        for changed in (file("tests/a.py", "removed"), file("old.py", "renamed", previous="tests/a.py"),
                        file("plain.py", "renamed", previous="AGENTS.md")):
            with self.subTest(changed=changed):
                self.assertTrue(q.assess(facts(files=[changed]))["merge"]["needs_owner"])

    def test_a_lost_or_skipped_test_is_left_to_the_owner(self):
        path = "tests/orchestrator/test_x.py"

        def owner(patch, status="modified", others=()):
            return q.assess(facts(files=[file(path, status, patch), *others],
                                  changed_files=1 + len(others)))["merge"]["needs_owner"]
        gone = "-    def test_a(self):\n-        self.assertEqual(f(), 1)"
        for patch in (gone, gone + "\n+    def test_b(self):", "+    @unittest.skip('later')",
                      "+        self.skipTest('later')", "+    @unittest.expectedFailure"):
            with self.subTest(patch=patch):
                self.assertEqual(owner(patch), [path])
        for patch in ("+    def test_b(self):", gone + "\n+    def test_a(self):", "-    @unittest.skip('later')",
                      "-        self.assertEqual(f(), 1)\n+        self.assertEqual(f(), 2)"):
            with self.subTest(patch=patch):
                self.assertEqual(owner(patch), [])
        self.assertEqual(owner("+@unittest.skipUnless(browser, 'no browser')", "added"), [])
        moved = file("tests/pilot/test_y.py", patch="+    def test_a(self):")
        self.assertEqual(owner(gone, others=[moved]), [])

    def test_queued_tasks_are_protected(self):
        pending = {"b": ["orchestrator/x.py"], "a": ["orchestrator/old.py"], "c": ["other.py"]}
        report = q.assess(facts(files=[file(status="renamed", previous="orchestrator/old.py")], pending=pending))
        self.assertEqual(report["merge"]["breaks_queue"], ["a", "b"])
        self.assertFalse(report["merge"]["ready"])

    def test_state_of_the_request(self):
        for changes in ({"state": "closed"}, {"mergeable": None}, {"mergeable": False}, {"base": "other"}):
            with self.subTest(changes=changes):
                self.assertFalse(q.assess(facts(**changes))["merge"]["ready"])
        report = q.assess(facts(behind=3))
        self.assertEqual(report["result"]["advisory"], ["code.new_tests_fail_without_change", "code.up_to_date"])
        self.assertTrue(report["merge"]["ready"])


class GitHub:
    """A small copy of the replies that `collect` reads, and the writes it receives."""

    def __init__(self, comments=(), moved=False, thinking=0):
        self.comments, self.moved, self.pulls, self.writes = list(comments), moved, 0, []
        self.thinking = thinking

    def __call__(self, path, body=None, method="GET"):
        if method != "GET":
            self.writes.append((method, path, body["body"]))
            return {}
        path = path.replace(f"repos/{q.REPOSITORY}/", "").split("?")[0]
        if path == "pulls/1":
            self.pulls += 1
            head = OTHER if self.moved and self.pulls > 1 else HEAD
            return {"state": "open", "head": {"sha": head, "ref": "orch/t-1"}, "base": {"ref": "main"},
                    "mergeable": None if self.pulls <= self.thinking else True, "changed_files": 1}
        if path.startswith("contents/"):
            text = {"contents/results/t-1.txt": receipt(), "contents/tasks/t-1.json": MANIFEST,
                    "contents/tasks/t-2.json": MANIFEST}[path]
            return {"content": base64.b64encode(text.encode()).decode()}
        return {
            "issues/1/comments": self.comments,
            "pulls/1/reviews": [{"state": s, "user": {"login": "p"}} for s in ("CHANGES_REQUESTED", "APPROVED")],
            "pulls/1/files": [{"filename": "orchestrator/x.py", "status": "added", "sha": "c" * 40,
                               "changes": 1, "patch": "+x = 1"}],
            f"commits/{HEAD}/check-runs": {"check_runs": [{"name": "unit", "app": {"slug": "github-actions"},
                                                           "status": "completed", "conclusion": "success"}]},
            f"compare/main...{HEAD}": {"behind_by": 0},
            "git/trees/dvs-queue": {"tree": [{"path": p, "type": "blob"} for p in (
                "README.md", "tasks/t-1.json", "tasks/t-2.json", "results/t-1.txt")]},
        }[path]


def comment(body, login=q.OWNER, number=5):
    return {"id": number, "user": {"login": login}, "body": body}


class CommandTest(unittest.TestCase):
    def run_main(self, github, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(q, "gh", github), mock.patch.object(q.collect, "__defaults__", (github,)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return q.main(["1", *arguments]), out.getvalue(), err.getvalue()

    def test_reading_writes_nothing(self):
        github = GitHub()
        code, out, _ = self.run_main(github)
        self.assertEqual((code, github.writes), (3, []))
        self.assertEqual(json.loads(out)["merge"], {"ready": False, "missing": ["code.diff_read"], "needs_owner": [],
                                                    "breaks_queue": ["t-2"], "independent_review": False})

    def test_text_for_a_person(self):
        github = GitHub()
        code, out, _ = self.run_main(github, "--markdown")
        self.assertEqual((code, github.writes), (3, []))
        self.assertTrue(out.startswith(q.MARK))
        self.assertIn("falta `code.diff_read`", out)

    def test_waits_for_github_to_look_for_conflicts(self):
        for thinking, waits, missing in ((0, 0, False), (2, 2, False), (99, 5, True)):
            with self.subTest(thinking=thinking), mock.patch.object(q.time, "sleep") as sleep:
                out = self.run_main(GitHub(thinking=thinking))[1]
                self.assertEqual(sleep.call_count, waits)
                self.assertEqual("mergeable_unknown" in json.loads(out)["merge"]["missing"], missing)

    def test_one_comment_is_created_and_then_edited(self):
        github = GitHub()
        self.assertEqual(self.run_main(github, "--diff-read", HEAD)[0], 0)
        (method, path, body), = github.writes
        self.assertEqual((method, path), ("POST", f"repos/{q.REPOSITORY}/issues/1/comments"))
        again = GitHub([comment(body)])
        self.assertEqual(self.run_main(again, "--publish")[0], 0)
        self.assertEqual(again.writes, [("PATCH", f"repos/{q.REPOSITORY}/issues/comments/5", body)])

    def test_another_account_cannot_say_that_the_diff_was_read(self):
        body = f"{q.MARK}\n<!-- dvs-diff-read:{HEAD} -->"
        for forged in (comment(body, "stranger"), comment("quoted " + body)):
            github = GitHub([forged])
            self.assertEqual(self.run_main(github, "--publish")[0], 3)
            self.assertEqual(github.writes[0][0], "POST")

    def test_codex_state_only_from_codex(self):
        body = "<!-- codex-review-state:v1 " + json.dumps({"code_review": codex()[0]}) + " -->"
        for login, expected in ((q.CODEX, "pass"), ("stranger", "unknown")):
            report = json.loads(self.run_main(GitHub([comment(body, login)]))[1])
            self.assertEqual(status(report, "code.review"), expected)

    def test_refusals_write_nothing(self):
        for github, arguments in ((GitHub(), ("--diff-read", OTHER)), (GitHub(), ("--diff-read", "x")),
                                  (GitHub(moved=True), ("--publish",))):
            code, out, err = self.run_main(github, *arguments)
            self.assertEqual((code, out, github.writes), (2, "", []))
            self.assertIn("pr quality refused", err)

    def test_comment_says_who_decides(self):
        text = q.render(q.assess(facts(files=[file("AGENTS.md")], codex=[])), None)
        self.assertIn("decide Carlos, porque toca `AGENTS.md`", text)
        self.assertNotIn("dvs-diff-read", text)
        self.assertIn("**sin revisión independiente**", q.render(q.assess(facts(codex=[])), HEAD))


if __name__ == "__main__":
    unittest.main()
