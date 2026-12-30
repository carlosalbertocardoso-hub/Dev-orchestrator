import copy
import datetime
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator import board, ledger

ROOT = Path(__file__).resolve().parents[2]

HEAD, OTHER = "a" * 40, "b" * 40
NOW = board.moment("2026-12-24T09:00:00Z")
at = board.moment


def receipt(task="t-1", status="passed", overage=False, digest="d", evidence=()):
    event = {"pilot_id": task, "digest": digest, "run_id": 7, "base_sha": HEAD, "executor": "x/y",
             "control_sha": OTHER}
    lines = [("PILOT_EVENT", event), ("PILOT_EVIDENCE", {"digest": digest, "run_id": "7", "result": "passed",
                                                         "using_overage": overage, **dict(evidence)})]
    if status:
        lines.append(("PILOT_VERIFICATION", {"digest": digest, "run_id": "7", "status": status}))
    return "".join(f"2026-12-24T07:00:00.0Z {name} {json.dumps(data)}\n" for name, data in lines)


def task(problem=None, queued="2026-12-24T07:30:00Z", expires="2027-01-06T00:00:00Z"):
    return {"digest": "d", "manifest": None, "queued_at": at(queued), "expires_at": expires, "problem": problem}


def result(stored="2026-12-24T07:40:00Z", **changes):
    return {"text": receipt(**changes), "stored_at": at(stored)}


def pull(state="open", merged=None, head=HEAD, ref="orch/t-1", repo=ledger.REPOSITORY, number=9):
    return {"number": number, "state": state, "merged_at": merged, "html_url": f"https://x/pull/{number}",
            "head": {"ref": ref, "sha": head, "repo": {"full_name": repo}}}


def check(conclusion="success", status="completed"):
    return {"status": status, "conclusion": conclusion, "completed_at": "2026-12-24T07:50:00Z"}


def comment(body, user=266440676):
    return {"user": {"id": user}, "body": body, "created_at": "2026-12-24T08:00:00Z"}


def codex(sha=HEAD, **changes):
    state = {"commit_sha": sha, "status": "completed", "has_unresolved_findings": False, **changes}
    return comment(f"<!-- codex-review-state:v1 {json.dumps({'code_review': state})} -->", board.CODEX_ID)


def data(**changes):
    return {"now": NOW, "main": HEAD, "tasks": {}, "results": {}, "decisions": {}, "records": [], "pulls": [], "checks": {},
            "comments": {}, "main_checks": [check()], "control_sha": OTHER, "stale_capabilities": [],
            "unknown": [], **changes}


def verified(**changes):
    return data(**{"tasks": {"t-1": task()}, "results": {"t-1": result()}, "pulls": [pull()],
                   "checks": {HEAD: [check()]}, "comments": {9: [comment(f"<!-- dvs-diff-read:{HEAD} -->")]}, **changes})


class Case(unittest.TestCase):
    def row(self, snapshot):
        return board.build(snapshot)["tasks"][0]

    def alerts(self, snapshot):
        return {a["id"]: a for a in board.build(snapshot)["alerts"]}


class States(Case):
    def test_waiting_tasks(self):
        for problem, state in ((None, "PENDIENTE"), ("expired", "CADUCADA"), ("context_mismatch", "BLOQUEADA")):
            with self.subTest(state=state):
                row = self.row(data(tasks={"t-1": task(problem)}))
                self.assertEqual((state, problem), (row["state"], row["reason"]))

    def test_only_valid_tasks_take_a_turn(self):
        rows = board.build(data(tasks={"a": task(), "b": task("expired"), "c": task()}))["tasks"]
        self.assertEqual(["2026-12-24T07:47:00Z", None, "2026-12-24T08:07:00Z"],
                         [r.get("expected_at") for r in rows])

    def test_failed_and_unfinished_receipts(self):
        for evidence, status, reason, owner in (
                ({}, "blocked_no_isolation", "infrastructure", "claude"), ({}, "failed", "unknown", "claude"),
                ({}, None, "no_verdict", "claude"),
                ({"failures": ["proposal_invalid"]}, None, "proposal_invalid", "claude"),
                ({"failures": ["quota_unconfirmed"]}, None, "quota", "carlos")):
            with self.subTest(reason=reason):
                row = self.row(data(tasks={"t-1": task()}, results={"t-1": result(status=status, evidence=evidence)}))
                self.assertEqual(("FALLIDA", reason, owner), (row["state"], row["reason"], row["owner"]))

    def test_a_decision_says_where_a_failure_continues(self):
        failed = data(tasks={"t-1": task()}, results={"t-1": result(status="failed")})
        row = self.row({**failed, "decisions": {"t-1": {"next_task": "t-1-r1"}}})
        self.assertEqual(("FALLIDA", "continues in t-1-r1", None), (row["state"], row["next_action"], row["owner"]))

    def test_a_receipt_that_cannot_be_trusted_is_unknown(self):
        for bad, reason in (({"text": "nothing", "stored_at": NOW}, "receipt_unreadable"),
                            (result(digest="other"), "receipt_of_another_task"),
                            (result(task="t-2"), "receipt_of_another_task")):
            row = self.row(data(tasks={"t-1": task()}, results={"t-1": bad}))
            self.assertEqual(("DESCONOCIDO", reason), (row["state"], row["reason"]))

    def test_delivery(self):
        for change, state in (
                ({}, "LISTA"),
                ({"comments": {9: [codex()]}}, "LISTA"),
                ({"pulls": []}, "VERIFICADA_SIN_PR"),
                ({"pulls": [pull("closed", "2026-12-24T08:00:00Z")]}, "FUSIONADA"),
                ({"pulls": [pull("closed")]}, "DESCARTADA"),
                ({"pulls": [pull("closed"), pull(number=10)]}, "EN_REVISION"),
                ({"pulls": [pull(repo="fork/x")]}, "VERIFICADA_SIN_PR"),
                ({"pulls": [pull(ref="orch/t-2")]}, "VERIFICADA_SIN_PR"),
                ({"pulls": [{**pull(), "head": {**pull()["head"], "repo": None}}]}, "VERIFICADA_SIN_PR"),
                ({"comments": {9: [comment(None), codex()]}}, "LISTA"),
                ({"pulls": None}, "DESCONOCIDO"),
                ({"checks": {HEAD: [check("failure")]}}, "EN_REVISION"),
                ({"checks": {HEAD: [check(None, "in_progress")]}}, "EN_REVISION"),
                ({"checks": {HEAD: [check("cancelled")]}}, "EN_REVISION"),
                ({"checks": {HEAD: []}}, "EN_REVISION"),
                ({"checks": {HEAD: None}}, "EN_REVISION"),
                ({"comments": {9: None}}, "EN_REVISION"),
                ({"checks": {HEAD: [check("skipped")]}}, "EN_REVISION"),
                ({"checks": {HEAD: [check("skipped"), check()]}}, "LISTA")):
            with self.subTest(change=change):
                self.assertEqual(state, self.row(verified(**change))["state"])

    def test_a_review_counts_only_from_a_known_author_on_the_exact_commit(self):
        for body in (comment(f"<!-- dvs-diff-read:{OTHER} -->"), comment(f"<!-- dvs-diff-read:{HEAD} -->", user=1),
                     comment(f"I read {HEAD}"), codex(OTHER), codex(status="failed"),
                     codex(has_unresolved_findings=True), codex(has_unresolved_findings=None),
                     comment("<!-- codex-review-state:v1 {bad} -->", board.CODEX_ID)):
            with self.subTest(body=body["body"]):
                self.assertEqual("EN_REVISION", self.row(verified(comments={9: [body]}))["state"])

    def test_open_findings_of_codex_outweigh_a_diff_read(self):
        read, found = comment(f"<!-- dvs-diff-read:{HEAD} -->"), codex(has_unresolved_findings=True)
        for comments, state in (([read, found], "EN_REVISION"), ([found, read], "EN_REVISION"),
                                ([codex(), found, read], "EN_REVISION"), ([found, codex()], "LISTA"),
                                ([read, codex(OTHER, has_unresolved_findings=True)], "LISTA")):
            with self.subTest(comments=[c["body"] for c in comments]):
                self.assertEqual(state, self.row(verified(comments={9: comments}))["state"])

    def test_an_unrecorded_receipt_is_flagged(self):
        self.assertEqual(["SIN_ANOTAR"], self.row(verified())["flags"])
        recorded = [{"task_id": "t-1", "run_id": 7}]
        self.assertEqual([], self.row(verified(records=recorded))["flags"])
        merged = verified(pulls=[pull("closed", "2026-12-24T08:00:00Z")])
        self.assertEqual(("record the receipt in the ledger", "claude"),
                         tuple(self.row(merged)[k] for k in ("next_action", "owner")))
        self.assertIsNone(self.row({**merged, "records": recorded})["next_action"])


class Alerts(Case):
    def test_the_silent_schedule_of_2026_12_24(self):
        """Tasks queued from 07:05 to 07:46 UTC, last receipt at 07:28: no start came at 07:47 or later."""
        real = data(tasks={"q-gate-1": task(queued="2026-12-24T07:04:59Z"),
                           "q-headers-1": task(queued="2026-12-24T07:46:39Z"),
                           "q-html-1": task(queued="2026-12-24T07:05:02Z")},
                    results={"q-gate-1": result("2026-12-24T07:28:43Z", task="q-gate-1")})
        self.assertNotIn("schedule_silent", self.alerts({**real, "now": at("2026-12-24T11:46:00Z")}))
        seen = board.build({**real, "now": at("2026-12-24T11:47:00Z")})
        alert = next(a for a in seen["alerts"] if a["id"] == "schedule_silent")
        self.assertEqual(("high", "carlos", "2026-12-24T07:47:00Z"),
                         (alert["severity"], alert["owner"], alert["since"]))
        self.assertEqual(["VERIFICADA_SIN_PR", "SIN_RESPUESTA", "PENDIENTE"],
                         [r["state"] for r in seen["tasks"]])
        self.assertEqual(["look at the scheduled runs of dvs-executor"], seen["needs_owner"])

    def test_a_start_82_minutes_late_is_not_silence(self):
        late = data(tasks={"a": task(queued="2026-12-24T10:21:00Z")}, now=at("2026-12-24T14:22:00Z"))
        self.assertEqual("PENDIENTE", self.row(late)["state"])

    def test_two_failures_pause_the_day_and_explain_the_silence(self):
        failed = {"a": result("2026-12-24T07:00:00Z", task="a", status="failed"),
                  "b": result("2026-12-24T07:10:00Z", task="b", status="failed")}
        paused = data(tasks={"c": task(queued="2026-12-24T06:00:00Z")}, results=failed, now=at("2026-12-24T20:00:00Z"))
        self.assertIn("executor_paused", self.alerts(paused))
        self.assertNotIn("schedule_silent", self.alerts(paused))
        self.assertEqual("2026-12-25T00:07:00Z", board.build(paused)["tasks"][2]["expected_at"])
        self.assertNotIn("executor_paused", self.alerts({**paused, "now": at("2026-12-25T00:01:00Z")}))

    def test_a_task_and_its_correction_do_not_pause_it(self):
        failed = {name: result(f"2026-12-24T07:{n}0:00Z", task=name, status="failed")
                  for n, name in enumerate(("a", "a-r1", "b"))}
        one = data(tasks={"c": task()}, results={k: failed[k] for k in ("a", "a-r1")})
        self.assertNotIn("executor_paused", self.alerts(one))
        both = board.build(data(tasks={"c": task()}, results=failed))
        self.assertEqual(["2026-12-24T07:20:00Z"], [a["since"] for a in both["alerts"] if a["id"] == "executor_paused"])

    def test_the_other_alerts(self):
        for name, snapshot in (
                ("quota:t-1", data(tasks={"t-1": task()}, results={"t-1": result(status=None, overage=True)})),
                ("main_ci_red", data(main_checks=[check("failure")])),
                ("expires_soon:t-1", data(tasks={"t-1": task(expires="2026-12-26T00:00:00Z")})),
                ("ready_waiting:t-1", verified(now=at("2026-12-25T08:01:00Z"))),
                ("queue_empty", data()),
                ("stale_capabilities", data(stale_capabilities=["kaggle"]))):
            with self.subTest(name=name):
                self.assertIn(name, self.alerts(snapshot))
        calm = verified(tasks={"t-1": task(), "t-2": task()})
        self.assertEqual({}, self.alerts(calm))

    def test_a_cleared_quota_no_longer_calls_the_owner(self):
        snapshot = data(tasks={"t-1": task()}, results={"t-1": result(status=None, overage=True)})
        self.assertEqual(["stop the queue and check the quota",
                          "stop the queue: a run had extra usage or an unconfirmed quota"],
                         board.build(snapshot)["needs_owner"])
        self.assertIn("quota:t-1", self.alerts({**snapshot, "decisions": {"t-1": {"cleared": False}}}))
        self.assertNotIn("quota:t-1", self.alerts({**snapshot, "decisions": {"t-1": {"cleared": True}}}))

    def test_an_open_quota_problem_explains_the_silence_of_the_executor(self):
        stopped = data(tasks={"t-1": task(), "t-2": task()}, results={"t-1": result(status=None, overage=True)},
                       now=at("2026-12-25T20:00:00Z"))
        self.assertIn("quota:t-1", self.alerts(stopped))
        self.assertNotIn("schedule_silent", self.alerts(stopped))
        self.assertNotIn("queue_empty", self.alerts(stopped))
        self.assertEqual("PENDIENTE", board.build(stopped)["tasks"][1]["state"])
        # Its turns count from the moment it was cleared, not from the receipt.
        cleared = {**stopped, "decisions": {"t-1": {"cleared": True, "cleared_at": "2026-12-25T19:50:00Z"}}}
        self.assertNotIn("schedule_silent", self.alerts(cleared))
        self.assertEqual("2026-12-25T20:07:00Z", board.build(cleared)["tasks"][1]["expected_at"])
        self.assertIn("schedule_silent", self.alerts({**cleared, "now": at("2026-12-26T12:00:00Z")}))

    def test_only_the_failures_of_the_day_pause_it(self):
        def paused(*stored):
            results = {f"f-{n}": result(when, task=f"f-{n}", status="failed") for n, when in enumerate(stored)}
            return "executor_paused" in self.alerts(data(results=results))
        self.assertTrue(paused("2026-12-24T00:00:00Z", "2026-12-24T09:00:00Z"))
        self.assertFalse(paused("2026-12-23T23:59:59Z", "2026-12-24T07:00:00Z"))

    def test_problems_of_other_owners_are_not_his(self):
        self.assertEqual([], board.build(data(main_checks=[check("failure")]))["needs_owner"])

    def test_the_worst_alert_comes_first(self):
        seen = board.build(data(main_checks=[check("failure")], stale_capabilities=["x"]))["alerts"]
        self.assertEqual(["critical", "medium", "low"], [a["severity"] for a in seen])

    def test_the_watcher_says_nothing_about_the_code_of_main(self):
        for state in (("failure",), (None, "in_progress"), ("cancelled",)):
            watcher = {**check(*state), "name": board.WATCHER}
            self.assertEqual("green", board.build(data(main_checks=[check(), watcher]))["main_ci"])
            self.assertEqual("red", board.build(data(main_checks=[check("failure"), watcher]))["main_ci"])
        self.assertEqual("unknown", board.build(data(main_checks=[{**check(), "name": board.WATCHER}]))["main_ci"])

    def test_unread_ci_of_main_is_unknown_not_green(self):
        self.assertEqual("unknown", board.build(data(main_checks=None))["main_ci"])

    def test_a_run_that_has_not_finished_is_not_a_broken_main(self):
        self.assertEqual("running", board.build(data(main_checks=[check(), check(None, "in_progress")]))["main_ci"])

    def test_a_task_queued_at_the_minute_of_a_start_waits_for_the_next(self):
        row = self.row(data(tasks={"a": task(queued="2026-12-24T08:27:00Z")}))
        self.assertEqual("2026-12-24T08:47:00Z", row["expected_at"])

    def test_a_cancelled_run_is_neither_green_nor_a_broken_main(self):
        self.assertEqual("unknown", board.build(data(main_checks=[check(), check("cancelled")]))["main_ci"])
        self.assertEqual("red", board.build(data(main_checks=[check("failure"), check("cancelled")]))["main_ci"])


class Contract(Case):
    def test_same_input_same_output_and_the_input_is_kept(self):
        snapshot = verified(tasks={"t-1": task(), "t-2": task()})
        before = copy.deepcopy(snapshot)
        self.assertEqual(board.build(snapshot), board.build(snapshot))
        self.assertEqual(before, snapshot)
        text = board.table(board.build(snapshot))
        self.assertRegex(text, r"LISTA +t-1 +https://x/pull/9, CI green, SIN_ANOTAR +\w")
        self.assertRegex(text, r"PENDIENTE +t-2 +turno 1: 12-24T07:47 ")
        self.assertIn("Sin avisos", text)
        self.assertEqual({"LISTA": 1, "PENDIENTE": 1}, board.build(snapshot)["counts"])

    def test_the_table_shows_the_alerts(self):
        text = board.table(board.build(data(main_checks=[check("failure")])))
        self.assertIn("AVISOS\n  [critical] main_ci_red (claude): ", text)
        self.assertNotIn("Sin avisos", text)

    def test_the_slots_are_those_of_the_executor(self):
        cron = re.search(r'cron: "([\d,]+) \* \* \* \*"', (ROOT / "executor/execute.yml").read_text())
        self.assertEqual(board.SLOT_MINUTES, tuple(map(int, cron[1].split(","))))


class Gather(unittest.TestCase):
    """A local clone with a queue; GitHub is a fake that only answers GETs."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.clone = Path(self.directory.name, "clone")
        self.clone.mkdir()
        git = self.git
        git("init", "-q", "-b", "main")
        git("config", "user.name", "test")
        git("config", "user.email", "test@example.invalid")
        (self.clone / "a.py").write_text("A = 1\n")
        git("add", ".")
        git("commit", "-qm", "base")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        git("checkout", "-q", "--orphan", "queue")
        git("rm", "-rqf", ".")
        for name, text in (("tasks/broken.json", "{"), ("tasks/t-1.json", '{"expires_at": "2027-01-06T00:00:00Z"}'),
                           ("results/t-1.txt", receipt()), ("tasks/notes.md", "x"), ("tasks/old/t-3.json", "{}"),
                           ("other/t-4.json", "{}"), ("results/t-5.json", "{}"), ("decisions/t-1.md", "x"),
                           ("decisions/t-1.json", '{"next_task": "t-1-r1"}'), ("decisions/t-6.json", "{")):
            (self.clone / name).parent.mkdir(parents=True, exist_ok=True)
            (self.clone / name).write_text(text)
        git("add", ".")
        git("commit", "-qm", "queue")
        git("update-ref", "refs/remotes/origin/dvs-queue", "HEAD")
        git("checkout", "-q", "main")

    def git(self, *arguments):
        return subprocess.run(["git", "-C", str(self.clone), *arguments], check=True, capture_output=True,
                              text=True).stdout

    def test_reads_the_queue_without_changing_the_clone(self):
        asked = []

        def read(path):
            asked.append(path)
            if "/pulls?" in path:
                return json.dumps([pull()])
            return json.dumps({"check_runs": [check()]} if "check-runs" in path else [codex()])

        before = self.git("for-each-ref"), self.git("status", "--porcelain")
        seen = board.gather(self.clone, read, NOW, fetch=False, records=[])
        self.assertEqual(before, (self.git("for-each-ref"), self.git("status", "--porcelain")))
        self.assertEqual(({"broken", "t-1"}, {"t-1"}), (set(seen["tasks"]), set(seen["results"])))
        self.assertEqual({"t-1": {"next_task": "t-1-r1"}}, seen["decisions"])
        self.assertIsNotNone(seen["tasks"]["broken"]["problem"])
        self.assertEqual("file", board.problem("Bad Name", "d", self.clone, self.clone, NOW, []))
        self.assertEqual((["decision on t-6"], OTHER), (seen["unknown"], seen["control_sha"]))
        self.assertTrue(all(path.startswith(f"repos/{ledger.REPOSITORY}/") for path in asked))
        self.assertEqual({"broken": "BLOQUEADA", "t-1": "DESCONOCIDO"},  # its digest is not the queued one
                         {r["task_id"]: r["state"] for r in board.build(seen)["tasks"]})

    def test_a_merged_request_is_not_asked_about_again(self):
        asked = []

        def read(path):
            asked.append(path)
            return json.dumps([pull("closed", "2026-12-24T08:00:00Z")] if "/pulls?" in path else {"check_runs": []})
        board.gather(self.clone, read, NOW, fetch=False, records=[])
        self.assertEqual(2, len(asked))  # the list, and the CI of main

    def test_a_failed_read_is_never_an_answer(self):
        with self.assertRaisesRegex(ValueError, "^git_failed: rev-parse$"):
            board.git(self.clone, "rev-parse", "nothing")
        failed = mock.Mock(returncode=1, stdout="[]")
        with mock.patch.object(board.subprocess, "run", return_value=failed), \
                self.assertRaisesRegex(ValueError, "^github_unreadable$"):
            board.gh("x")

    def test_every_page_of_a_list_is_read(self):
        for total in (99, 100, 250):
            def read(path):
                page = int(path.rpartition("=")[2])
                return json.dumps(list(range(total))[(page - 1) * 100:page * 100])
            with self.subTest(total=total):
                self.assertEqual(list(range(total)), board.pages(read, "x"))

    def test_without_github_everything_it_would_say_is_unknown(self):
        def read(path):
            raise ValueError("github_unreadable")

        seen = board.gather(self.clone, read, NOW, fetch=False, records=[])
        self.assertEqual(["decision on t-6", "pull requests", "CI of main"], seen["unknown"])
        self.assertEqual("unknown", board.build(seen)["main_ci"])


if __name__ == "__main__":
    unittest.main()
