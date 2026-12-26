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
MANIFEST = json.dumps({"spec": {"risk": "low", "acceptance_criteria": ["Adds x", "Refuses `y`"]}, "context_files": {}, "output_files": ["orchestrator/x.py"]})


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
            "changes_requested": False, "diff_read": HEAD, "receipt": None, "manifest": None, "request": None,
            "pending": {}}
    return {**base, **changes}


def task_facts(**changes):
    return facts(**{"branch": "orch/t-1", "receipt": receipt(), "manifest": MANIFEST,
                    "request": q.note_request("all", [], MANIFEST, HEAD), **changes})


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
                 ([ci(), ci("cancelled", name="other")], "unknown"), ([ci(), ci("stale", name="other")], "unknown"),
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

    def test_a_moved_file_that_also_changes_needs_its_patch(self):
        moved = file(patch=None, status="renamed", previous="orchestrator/old.py", changes=3)
        self.assertEqual(status(q.assess(facts(files=[moved])), "code.secrets"), "unknown")

    def test_incomplete_file_list_is_never_ready(self):
        report = q.assess(facts(changed_files=2))
        self.assertEqual(status(report, "code.secrets"), "unknown")
        self.assertIn("files_not_listed", report["merge"]["missing"])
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

    def test_a_run_without_verification_is_unknown_and_other_lines_do_not_matter(self):
        event = receipt().splitlines()[0]
        self.assertEqual(status(q.assess(task_facts(receipt=event)), "code.receipt"), "unknown")
        self.assertEqual(status(q.assess(task_facts(receipt="a line of the log\n" + receipt())), "code.receipt"), "pass")

    def test_vacuous_new_tests_fail(self):
        report = q.assess(task_facts(receipt=receipt(needs=False)))
        self.assertEqual(report["result"]["verdict"], "fail")
        self.assertFalse(report["merge"]["ready"])

    def test_a_task_is_compared_with_what_it_asked(self):
        def noted(covers, extra=(), head=HEAD):
            return q.assess(task_facts(request=q.note_request(covers, extra, MANIFEST, head)))
        whole = noted("1,2", ["A helper"])
        self.assertEqual((status(whole, "code.request"), whole["merge"]["ready"]), ("pass", True))
        self.assertEqual(whole["request"], {"missing": [], "extra": ["A helper"]})
        for covers, missing in (("1", ["2. Refuses `y`"]), ("none", ["1. Adds x", "2. Refuses `y`"])):
            report = noted(covers)
            self.assertEqual((status(report, "code.request"), report["request"]["missing"]), ("fail", missing))
            self.assertEqual((report["merge"]["ready"], report["merge"]["missing"]), (False, ["code.request"]))
        for report in (noted("all", head=OTHER), q.assess(task_facts(request=None))):
            self.assertEqual((status(report, "code.request"), report["request"]), ("unknown", None))
            self.assertEqual(report["merge"]["missing"], ["code.request"])
        self.assertNotIn("code.request", [c["id"] for c in q.assess(facts())["checks"]])

    def test_the_answer_of_the_reader_is_checked(self):
        for covers, extra, manifest in ((None, [], MANIFEST), ("3", [], MANIFEST), ("0", [], MANIFEST), ("most", [], MANIFEST),
                                        ("1,", [], MANIFEST), ("all", [" "], MANIFEST), ("all", ["x -->"], MANIFEST),
                                        ("all", ["a" * 201], MANIFEST), ("all", ["gh" + "p_" + "A" * 24], MANIFEST),
                                        ("all", [], None), ("all", [], "{}")):
            with self.subTest(covers=covers, extra=extra), self.assertRaises(ValueError):
                q.note_request(covers, extra, manifest, HEAD)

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
                     "orchestrator/quality_gate.py", "orchestrator/loop.py", "orchestrator/board.py", "orchestrator/failures.py",
                     "kaggle/run_pilot.py"):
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

    def test_only_test_files_can_lose_tests(self):
        gone = "-    def test_a(self):"
        for changed in (file("orchestrator/x.py", "modified", gone), file("tests/data.bin", "modified", None),
                        file("docs/new.md", "renamed", previous="docs/old.md")):
            with self.subTest(changed=changed):
                self.assertEqual(q.assess(facts(files=[changed]))["merge"]["needs_owner"], [])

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

    measuring = False

    def __init__(self, comments=(), moved=False, thinking=0, reviews=("CHANGES_REQUESTED", "APPROVED"), state="open"):
        self.comments, self.moved, self.pulls, self.writes = list(comments), moved, 0, []
        self.thinking, self.reviews, self.state = thinking, reviews, state

    def __call__(self, path, body=None, method="GET"):
        if method != "GET":
            self.writes.append((method, path, body["body"]))
            return {}
        path = path.replace(f"repos/{q.REPOSITORY}/", "").split("?")[0]
        if path == "pulls/1":
            self.pulls += 1
            head = OTHER if self.moved and self.pulls > 1 else HEAD
            return {"state": self.state, "head": {"sha": head, "ref": "orch/t-1"}, "base": {"ref": "main"},
                    "mergeable": None if self.pulls <= self.thinking else True, "changed_files": 1}
        if path.startswith("contents/"):
            text = {"contents/results/t-1.txt": receipt(), "contents/tasks/t-1.json": MANIFEST,
                    "contents/tasks/t-2.json": json.dumps(
                        {**json.loads(MANIFEST), **({"measure": {}} if self.measuring else {})})}[path]
            return {"content": base64.b64encode(text.encode()).decode()}
        return {
            "issues/1/comments": self.comments,
            "pulls/1/reviews": [{"state": s, "user": {"login": "p"}} for s in self.reviews],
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
        self.assertEqual(json.loads(out)["merge"], {"ready": False, "missing": ["code.diff_read", "code.request"],
                                                    "needs_owner": [],
                                                    "breaks_queue": ["t-2"], "independent_review": False})

    def test_a_queued_measurement_never_blocks_a_change(self):
        github = GitHub()
        github.measuring = True
        self.assertEqual(json.loads(self.run_main(github)[1])["merge"]["breaks_queue"], [])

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

    def test_a_closed_request_is_not_waited_for(self):
        with mock.patch.object(q.time, "sleep") as sleep:
            out = self.run_main(GitHub(thinking=99, state="closed"))[1]
        self.assertEqual(sleep.call_count, 0)
        self.assertIn("not_open", json.loads(out)["merge"]["missing"])

    def test_a_later_comment_does_not_withdraw_a_request_for_changes(self):
        for reviews, expected in ((("CHANGES_REQUESTED", "COMMENTED"), "fail"), (("CHANGES_REQUESTED", "DISMISSED"), "unknown"),
                                  (("APPROVED", "CHANGES_REQUESTED"), "fail")):
            with self.subTest(reviews=reviews):
                report = json.loads(self.run_main(GitHub(reviews=reviews))[1])
                self.assertEqual(status(report, "code.review"), expected)

    def test_one_comment_is_created_and_then_edited(self):
        github = GitHub()
        self.assertEqual(self.run_main(github, "--diff-read", HEAD, "--covers", "all", "--extra", "A } helper")[0], 0)
        (method, path, body), = github.writes
        self.assertIn("nada", body)
        self.assertIn("- `A } helper`", body)
        self.assertEqual((method, path), ("POST", f"repos/{q.REPOSITORY}/issues/1/comments"))
        again = GitHub([comment(body)])
        self.assertEqual(self.run_main(again, "--publish")[0], 0)
        self.assertEqual(again.writes, [("PATCH", f"repos/{q.REPOSITORY}/issues/comments/5", body)])

    def test_what_is_missing_is_shown_as_plain_text(self):
        github = GitHub()
        self.assertEqual(self.run_main(github, "--diff-read", HEAD, "--covers", "1")[0], 1)
        self.assertIn("- `2. Refuses 'y'`", github.writes[0][2])

    def test_reading_without_comparing_leaves_it_open(self):
        self.assertEqual(self.run_main(GitHub(), "--diff-read", HEAD)[0], 3)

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
        started = comment('<!-- codex-review-state:v1 {"code_review": null} -->', q.CODEX)
        self.assertEqual(status(json.loads(self.run_main(GitHub([started]))[1]), "code.review"), "unknown")

    def test_refusals_write_nothing(self):
        for github, arguments in ((GitHub(), ("--diff-read", OTHER)), (GitHub(), ("--diff-read", "x")),
                                  (GitHub(), ("--publish", "--covers", "all")),
                                  (GitHub(), ("--diff-read", HEAD, "--covers", "9")),
                                  (GitHub(), ("--diff-read", HEAD, "--extra", "A helper")),
                                  (GitHub(moved=True), ("--publish",))):
            code, out, err = self.run_main(github, *arguments)
            self.assertEqual((code, out, github.writes), (2, "", []))
            self.assertIn("pr quality refused", err)

    def test_every_page_of_a_list_is_read(self):
        for total in (0, 99, 100, 250):
            asked = []

            def read(path):
                asked.append(path)
                page = int(path.rpartition("=")[2])
                return {"items": list(range(total))[(page - 1) * 100:page * 100]}
            with self.subTest(total=total):
                self.assertEqual(q._pages(read, "x?a=1", "items"), list(range(total)))
                self.assertEqual(len(asked), total // 100 + 1)
                self.assertTrue(asked[0].startswith("x?a=1&per_page=100"))

    def test_the_call_to_github(self):
        done = mock.Mock(returncode=0, stdout='{"a": 1}')
        with mock.patch.object(q.subprocess, "run", return_value=done) as run:
            self.assertEqual(q.gh("x"), {"a": 1})
            self.assertEqual((run.call_args.args[0], run.call_args.kwargs["input"]), (["gh", "api", "-X", "GET", "x"], None))
            q.gh("x", {"body": "b"}, "POST")
            self.assertEqual((run.call_args.args[0][-2:], run.call_args.kwargs["input"]), (["--input", "-"], '{"body": "b"}'))
            done.returncode = 1  # an error page can be valid JSON
            with self.assertRaisesRegex(ValueError, "^github_unreadable: x$"):
                q.gh("x?secret=1")

    def test_comment_says_what_is_compulsory_and_which_tasks_it_would_break(self):
        text = q.render(q.assess(facts(pending={"t-9": ["orchestrator/x.py"]})), HEAD)
        self.assertIn("invalidaría encargos en cola: `t-9`", text)
        self.assertIn("| Pruebas automáticas en este commit | ✅ correcto | obligatoria |", text)
        self.assertIn("| Al día con `main` | ✅ correcto | aviso |", text)

    def test_comment_says_who_decides(self):
        text = q.render(q.assess(facts(files=[file("AGENTS.md")], codex=[])), None)
        self.assertIn("decide Carlos, porque toca `AGENTS.md`", text)
        self.assertNotIn("dvs-diff-read", text)
        self.assertIn("**sin revisión independiente**", q.render(q.assess(facts(codex=[])), HEAD))


if __name__ == "__main__":
    unittest.main()
