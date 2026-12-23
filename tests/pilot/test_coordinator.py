import datetime
import json
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from orchestrator import critic, ledger

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".github/pilot"))
import coordinator  # noqa: E402
import prepare  # noqa: E402

NOW = datetime.datetime(2026, 12, 23, tzinfo=datetime.timezone.utc)
TASK = "preflight-cli-1"
MANIFEST = (ledger.TASKS / f"{TASK}.json").read_bytes()
DIGEST = sha256(MANIFEST).hexdigest()


def log(run=7, state="passed"):
    base = json.loads(MANIFEST)["spec"]["base_sha"]
    event = {"pilot_id": TASK, "digest": DIGEST, "run_id": run, "base_sha": base, "comment_id": 1}
    check = {"digest": DIGEST, "run_id": run, "status": state}
    return "".join(f"2026-12-23T00:00:00.0Z {name} {json.dumps(data)}\n"
                   for name, data in (("PILOT_EVENT", event), ("PILOT_VERIFICATION", check)))


def github(state="completed", text=log(), pulls=(), conclusion="success"):
    """A fake of the read-only GitHub API."""
    title = f"orch attempt /dispatch {TASK} {DIGEST} (comment 1)"

    def read(path):
        if "/workflows/" in path:
            return json.dumps({"workflow_runs": [{"id": 7, "status": state, "conclusion": conclusion,
                                                 "display_title": title}]})
        if path.endswith("/jobs?per_page=50"):
            return json.dumps({"jobs": [{"id": 1, "conclusion": "success"}]})
        if "/pulls?" in path:
            return json.dumps(list(pulls))
        return text

    return read


class Status(unittest.TestCase):
    def row(self, records, read):
        with tempfile.TemporaryDirectory() as tasks:
            Path(tasks, f"{TASK}.json").write_bytes(MANIFEST)
            records, rows = coordinator.status(records, tasks, read, NOW)
        return records, rows[0]

    def test_a_finished_run_is_recorded_once(self):
        records, row = self.row([], github())
        self.assertEqual(("verified", 1), (row["state"], len(records)))
        self.assertEqual(records, self.row(records, github(text="unreadable"))[0])

    def test_a_published_pull_request_is_linked(self):
        records, row = self.row([], github(pulls=[{"html_url": "https://x/pull/1"}]))
        self.assertEqual(("published", "https://x/pull/1"), (row["state"], records[0]["pr"]))

    def test_a_run_that_died_without_verdict_can_be_repaired(self):
        accepted_only = log().splitlines()[0] + "\n"
        records, row = self.row([], github(text=accepted_only, conclusion="failure"))
        self.assertEqual("failed", row["state"])
        records = [{**records[0], "state": "accepted"}]  # as an earlier read would have left it
        self.assertEqual("failed", self.row(records, github(text=accepted_only, conclusion="cancelled"))[1]["state"])

    def test_an_attempt_is_never_offered_again(self):
        self.assertEqual("running", self.row([], github("in_progress"))[1]["state"])
        self.assertEqual("unclear", self.row([], github(text="refused at the gate"))[1]["state"])

    def test_without_attempts_the_manifest_is_prepared_or_expired(self):
        empty = lambda path: json.dumps({"workflow_runs": []})
        self.assertIn(self.row([], empty)[1]["state"], ("prepared", "expired"))


class Repair(unittest.TestCase):
    def records(self, task=TASK, state="failed"):
        return [{"task_id": task, "state": state, "verification": {"status": "tests_failed"}}]

    def test_a_repair_is_a_new_task_that_prepare_accepts(self):
        manifest = json.loads(MANIFEST)
        manifest["spec"]["excluded_paths"] = [".env.example", ".github"]  # as prepare.py writes them
        with tempfile.TemporaryDirectory() as tasks:
            Path(tasks, f"{TASK}.json").write_text(json.dumps(manifest))
            request = coordinator.repair(TASK, self.records(), tasks, NOW)
        self.assertEqual(f"{TASK}-r1", request["spec"]["task_id"])
        with tempfile.TemporaryDirectory() as directory:
            clone = Path(directory, "clone")
            subprocess.run(["git", "clone", "-q", str(ROOT), str(clone)], check=True)
            subprocess.run(["git", "-C", str(clone), "remote", "set-url", "origin",
                            "https://github.com/carlosalbertocardoso-hub/Dev-orchestrator"], check=True)
            if subprocess.run(["git", "-C", str(clone), "cat-file", "-e", request["spec"]["base_sha"]],
                              capture_output=True).returncode:
                self.skipTest("shallow checkout without the task's base commit")
            plan, manifest = prepare.prepare(request, clone, now=NOW, records=[])
        self.assertEqual("awaiting_human_approval", plan["status"], plan["blockers"])
        self.assertNotEqual(DIGEST, sha256(manifest).hexdigest())

    def test_a_retried_update_asks_for_whole_files(self):
        manifest = dict(json.loads(MANIFEST), update_files={"orchestrator/task_preflight.py": "0" * 64},
                        edit_format="replace-v1")
        with tempfile.TemporaryDirectory() as tasks:
            Path(tasks, f"{TASK}.json").write_text(json.dumps(manifest))
            self.assertEqual("full", coordinator.repair(TASK, self.records(), tasks, NOW)["edit_format"])

    def test_only_failures_are_repaired_and_the_rounds_are_bounded(self):
        with self.assertRaises(coordinator.Stop):
            coordinator.repair(TASK, self.records(state="verified"), now=NOW)
        with self.assertRaises(coordinator.Stop):
            coordinator.repair(TASK, [], now=NOW)
        with tempfile.TemporaryDirectory() as tasks:
            Path(tasks, f"{TASK}-r2.json").write_bytes(MANIFEST)
            with self.assertRaisesRegex(coordinator.Stop, "budget"):
                coordinator.repair(f"{TASK}-r2", self.records(f"{TASK}-r2"), tasks, NOW)


class Materialize(unittest.TestCase):
    def test_an_unverified_log_changes_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(["git", "init", "-q", directory], check=True)
            with self.assertRaises(Exception):
                coordinator.materialize(TASK, directory, log(state="failed"), "HEAD")
            self.assertEqual("", subprocess.run(["git", "-C", directory, "status", "--porcelain"],
                                                capture_output=True, text=True).stdout)


    def test_materialize_resumes_branch_partial_files_and_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            checkout, tasks = Path(directory, "clone"), Path(directory, "tasks")
            checkout.mkdir()
            tasks.mkdir()
            def git(*args):
                return coordinator.git(checkout, *args)
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (checkout / "old.py").write_text("VALUE = 0\n")
            git("add", "old.py")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            git("branch", "target", base)
            manifest = {"spec": {"base_sha": base}, "output_files": ["old.py", "new.py"],
                        "update_files": {"old.py": sha256(b"VALUE = 0\n").hexdigest()},
                        "limits": {"max_file_bytes": 100}}
            (tasks / f"{TASK}.json").write_text(json.dumps(manifest))
            proposal = {"old.py": "VALUE = 1\n", "new.py": "NEW = 1\n"}
            git("checkout", "-qb", f"orch/{TASK}", base)
            # Failure after writing and staging one of the files.
            (checkout / "old.py").write_text(proposal["old.py"])
            git("add", "old.py")
            with patch.object(coordinator.dispatch, "passed_patch", return_value=proposal):
                first = coordinator.materialize(TASK, checkout, "verified", "target", tasks)
                second = coordinator.materialize(TASK, checkout, "verified", "target", tasks)
                self.assertEqual(first, second)
                self.assertEqual(git("rev-list", "--count", base + "..HEAD"), "1")
                self.assertEqual(git("status", "--porcelain"), "")
                # A second checkout has partial files but the remote already has the verified commit.
                remote, other = Path(directory, "remote.git"), Path(directory, "other")
                subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
                git("remote", "add", "origin", str(remote))
                git("push", "-q", "origin", "target", f"orch/{TASK}")
                subprocess.run(["git", "clone", "-q", "--branch", "target", str(remote), str(other)], check=True)
                coordinator.git(other, "checkout", "-qb", f"orch/{TASK}", base)
                (other / "old.py").write_text(proposal["old.py"])
                coordinator.git(other, "add", "old.py")
                resumed = coordinator.materialize(TASK, other, "verified", "target", tasks, resume_remote=True)
                self.assertEqual(resumed, first)
                self.assertEqual(coordinator.git(other, "status", "--porcelain"), "")
                (checkout / "unrelated.py").write_text("unrelated")
                with self.assertRaises(coordinator.Stop):
                    coordinator.materialize(TASK, checkout, "verified", "target", tasks)
                self.assertEqual((checkout / "unrelated.py").read_text(), "unrelated")


class Publish(unittest.TestCase):
    def test_a_draft_pull_request_is_opened_and_reviewed_without_force(self):
        sent, pulls, comments = [], [], []
        result = {"branch": f"orch/{TASK}", "commit": "a" * 40}
        manifest = json.loads(MANIFEST)
        repository = manifest["spec"]["repository"]
        failed = True

        def send(command):
            nonlocal failed
            sent.append(command)
            if command[0] == "git":
                return ""
            endpoint = command[2]
            if "/pulls?" in endpoint:
                return json.dumps(pulls)
            if endpoint.endswith("/pulls"):
                pulls.append({"number": 9, "html_url": "https://x/pull/9", "state": "open", "draft": True,
                              "head": {"ref": result["branch"], "sha": result["commit"],
                                       "repo": {"full_name": repository}},
                              "base": {"ref": "release", "repo": {"full_name": repository}}})
                return json.dumps(pulls[0])
            if "comments?" in endpoint:
                return json.dumps(comments)
            comments.append({"body": command[-1].removeprefix("body=")})
            if failed:
                failed = False
                raise coordinator.Stop("simulated lost response after comment")
            return ""

        def publish():
            return coordinator.publish(result, TASK, "clone", manifest,
                                       coordinator.target_branch("origin/release"), send)

        with self.assertRaisesRegex(coordinator.Stop, "lost response"):
            publish()
        self.assertEqual("https://x/pull/9", publish()["pr"])
        self.assertEqual("https://x/pull/9", publish()["pr"])
        self.assertEqual(len(pulls), 1)
        self.assertEqual(len(comments), 1)
        push = next(c for c in sent if c[0] == "git")
        pull = next(c for c in sent if c[2].endswith("/pulls"))
        self.assertEqual(push[-2:], ["origin", f"orch/{TASK}:orch/{TASK}"])
        self.assertFalse(any("force" in part or part.startswith("+") for part in push))
        self.assertIn("draft=true", pull)
        self.assertIn("base=release", pull)
        self.assertEqual(comments[0]["body"], f"@codex review {'a' * 40}")
        for ref in ("HEAD", "release", "origin/"):
            with self.subTest(ref=ref), self.assertRaises(coordinator.Stop):
                coordinator.target_branch(ref)
        pulls[0]["state"] = "closed"
        with self.assertRaisesRegex(coordinator.Stop, "existing_pr_mismatch"):
            publish()
        self.assertEqual(len(pulls), 1)


class Critic(unittest.TestCase):
    def spec(self, **change):
        data = {"objective": "Add a strict reader for one task file", "allowed_paths": ("src",),
                "excluded_paths": (".github",), "acceptance_criteria": ("exit 2 on unknown keys",),
                "stop_conditions": ("the source differs",)}
        return type("Spec", (), {**data, **change})

    def test_checkable_work_passes(self):
        self.assertEqual(([], []), critic.review(self.spec(), ["src/a.py"]))

    def test_contradictions_block_and_vague_words_warn(self):
        blocking, advice = critic.review(self.spec(
            allowed_paths=("src/private",), excluded_paths=("src",),
            acceptance_criteria=("it works properly",)))
        self.assertEqual(1, len(blocking))
        self.assertIn("properly", advice[0])


if __name__ == "__main__":
    unittest.main()
