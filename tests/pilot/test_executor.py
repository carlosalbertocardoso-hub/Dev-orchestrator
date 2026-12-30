"""Synthetic checks of the private executor (D1). No model, network, secret or workflow run."""

import base64
import contextlib
import copy
import datetime
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / ".github/pilot"), str(ROOT)]
import coordinator  # noqa: E402
import dispatch  # noqa: E402
import executor  # noqa: E402
from orchestrator import failures, ledger, loop  # noqa: E402

BASE = json.loads((ROOT / ".github/pilot/tasks/preflight-cli-1.json").read_bytes())
TASK = "synthetic-1"
NOW = datetime.datetime(2026, 12, 24, tzinfo=datetime.timezone.utc)
ENV = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main", "GITHUB_RUN_ATTEMPT": "1",
       "GITHUB_REPOSITORY": executor.EXECUTOR}
CODE = "VALUE = 1\nif __name__ == '__main__':\n    print('ok')\n"
TEST = ("import unittest\nfrom orchestrator import toy\n\n\nclass Toy(unittest.TestCase):\n"
        "    def test_value(self):\n        self.assertEqual(toy.VALUE, 1)\n")
OLD = "import unittest\n\n\nclass Old(unittest.TestCase):\n    def test_old(self):\n        pass\n"


def manifest_for(base_sha, context, expires=NOW + datetime.timedelta(days=5)):
    manifest = copy.deepcopy(BASE)
    outputs = ["orchestrator/toy.py", "tests/orchestrator/test_toy.py"]
    manifest.update(task_id=TASK, expires_at=expires.strftime("%Y-%m-%dT%H:%M:%SZ"), context_files=context,
                    output_files=outputs,
                    limits={"max_file_bytes": 4000, "max_total_bytes": 8000, "baseline_tests": 1, "min_new_tests": 1},
                    acceptance={"module": "orchestrator.toy", "suite": "tests/orchestrator",
                                "sandbox_paths": ["orchestrator", "tests"], "never_echo": [],
                                "cli": [{"name": "ok", "args": [], "input": "x", "exit": 0, "stdout": ["ok"]}]})
    manifest["spec"].update(task_id=TASK, base_sha=base_sha, allowed_paths=outputs)
    return manifest


def event(digest, **inputs):
    return {"repository": {"full_name": executor.EXECUTOR, "private": True},
            "sender": {"id": dispatch.core.OWNER_ID},
            "inputs": {"task_id": TASK, "digest": digest, "quota_checked": "true", **inputs}}


class GateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tasks = Path(temporary.name)
        self.digest = self.write(manifest_for("a" * 40, {"orchestrator/x.py": "b" * 64}))

    def write(self, manifest):
        raw = json.dumps(manifest).encode()
        (self.tasks / f"{TASK}.json").write_bytes(raw)
        return dispatch.sha256(raw)

    def gate(self, change=None, env=None, now=NOW, recorded=(), digest=None, reserved=()):
        data = event(digest or self.digest)
        (change or (lambda d: None))(data)
        task = executor.check_start(data, dict(ENV, **(env or {})))
        return executor.check_task(*task, str(self.tasks), str(ROOT), now, recorded, reserved)

    def refused(self, reason, **arguments):
        with self.subTest(reason=reason, arguments=str(arguments)), self.assertRaises(dispatch.Refused) as caught:
            self.gate(**arguments)
        self.assertEqual(str(caught.exception), reason)

    def test_the_owner_can_start_the_exact_approved_manifest(self):
        identity, spec, _ = self.gate()
        self.assertEqual((identity["digest"], identity["executor"], spec.task_id),
                         (self.digest, executor.EXECUTOR, TASK))
        # The receipt says which accredited route the policy chose and why.
        self.assertEqual((identity["route_id"], identity["route_reason"], identity["fallback_from"]),
                         ("claude-code-balanced", "ordinary development", None))
        self.assertTrue(identity["catalog_version"])

    def test_anyone_or_anything_else_is_refused(self):
        def put(section, **values):
            return lambda data: data[section].update(values)

        self.refused("event", env={"GITHUB_EVENT_NAME": "issue_comment"})
        self.refused("ref", env={"GITHUB_REF": "refs/heads/x"})
        self.refused("rerun", env={"GITHUB_RUN_ATTEMPT": "2"})
        self.refused("repository", env={"GITHUB_REPOSITORY": dispatch.core.REPOSITORY})
        self.refused("executor_not_private", change=put("repository", private=False))
        self.refused("sender", change=put("sender", id=1))
        self.refused("inputs", change=put("inputs", model="other"))
        self.refused("quota_unknown", change=put("inputs", quota_checked="false"))
        self.refused("task_id", change=put("inputs", task_id="../x"))
        self.refused("unknown_task", change=put("inputs", task_id="another"))
        self.refused("digest", digest="0" * 64)
        self.refused("expired", now=NOW + datetime.timedelta(days=6))
        self.refused("expiry_too_long", now=NOW - datetime.timedelta(days=10))
        self.refused("already_attempted", recorded=[{"task_id": TASK, "digest": "f" * 64}])
        self.refused("already_attempted", recorded=[{"task_id": "old", "digest": self.digest}])
        self.refused("already_attempted", reserved=[f"refs/tags/attempt/{TASK}"])
        self.refused("already_attempted", reserved=[f"refs/tags/digest/{self.digest}"])

    def test_altered_manifests_and_protected_paths_are_refused(self):
        path = self.tasks / f"{TASK}.json"
        path.write_bytes(path.read_bytes() + b" ")
        self.refused("digest")
        manifest = manifest_for("a" * 40, {"orchestrator/x.py": "b" * 64})
        for name, reason in (("policies", "compiler_blocked"), ("deploy", "new_protected_path")):
            manifest["output_files"][0] = f"orchestrator/{name}.py"
            manifest["spec"]["allowed_paths"] = manifest["output_files"]
            self.digest = self.write(manifest)
            self.refused(reason)
        path.rename(self.tasks / "real")
        path.symlink_to(self.tasks / "real")
        self.refused("unknown_task")


    def queue(self, reserved=(), now=NOW, recorded=()):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            # The repository checks have their own tests below, on a real clone.
            with patch.object(executor, "check_sources"):
                found = executor.from_queue(str(self.tasks), str(ROOT), "unused", now, recorded, reserved)
        return found and found[0]["pilot_id"], out.getvalue()

    def test_the_schedule_needs_the_owners_switch(self):
        env = dict(ENV, GITHUB_EVENT_NAME="schedule")
        with self.assertRaisesRegex(dispatch.Refused, "auto_disabled"):
            executor.check_start({}, env)
        self.assertIsNone(executor.check_start({}, dict(env, AUTO_ENABLED="true")))
        by_hand = event("", task_id="")
        self.assertIsNone(executor.check_start(by_hand, ENV))
        by_hand["inputs"]["digest"] = self.digest  # half an answer is not "the next one"
        with self.assertRaisesRegex(dispatch.Refused, "task_id"):
            executor.check_start(by_hand, ENV)

    def test_the_chain_takes_only_the_queue_and_needs_the_switch(self):
        chained = {"repository": {"full_name": executor.EXECUTOR, "private": True},
                   "sender": {"id": executor.CHAIN_SENDER}, "inputs": {"quota_checked": "true"}}
        on = dict(ENV, AUTO_ENABLED="true")
        self.assertIsNone(executor.check_start(chained, on))
        with self.assertRaisesRegex(dispatch.Refused, "auto_disabled"):
            executor.check_start(chained, ENV)
        chained["inputs"].update(task_id=TASK, digest=self.digest)
        with self.assertRaisesRegex(dispatch.Refused, "chain_takes_the_queue"):
            executor.check_start(chained, on)

    def test_the_queue_runs_the_first_valid_task_and_skips_the_rest(self):
        (self.tasks / "a-broken.json").write_text("{")
        (self.tasks / "b-::error.json").write_text("{}")
        (self.tasks / "c-link.json").symlink_to(self.tasks / f"{TASK}.json")
        (self.tasks / "d-list.json").write_text("[]")
        found, log = self.queue()
        self.assertEqual(found, TASK)
        self.assertNotIn("::error", log)
        self.assertEqual(self.queue(reserved=[f"refs/tags/attempt/{TASK}"])[0], None)
        self.assertEqual(self.queue(now=NOW + datetime.timedelta(days=6))[0], None)

    def test_a_measurement_waits_for_the_real_work_and_says_what_it_is(self):
        manifest = manifest_for("a" * 40, {"orchestrator/x.py": "b" * 64})
        manifest["measure"] = {"case": "toy", "variant": "a", "number": 1, "expect": "solved"}
        manifest["task_id"] = manifest["spec"]["task_id"] = "m-1"

        def write(**changes):
            (self.tasks / "m-1.json").write_text(json.dumps({**manifest, **changes}))
        write()
        self.assertEqual(TASK, self.queue()[0])  # though its name comes first
        real = [f"refs/tags/attempt/{TASK}"]
        self.assertEqual("m-1", self.queue(reserved=real)[0])
        measure = manifest["measure"]
        for bad in ({**measure, "number": 0}, {**measure, "expect": "luck"}, {**measure, "case": "A b"},
                    {**measure, "more": 1}, None):
            write(measure=bad)
            self.assertIn("Skipped m-1.json: measure", self.queue(reserved=real)[1])
        write(may_object="yes")
        self.assertIn("may_object", self.queue(reserved=real)[1])
        manifest.pop("measure")
        write()
        self.assertIn("measure_id", self.queue(reserved=real)[1])
        self.digest = self.write({**manifest_for("a" * 40, {}), "measure": measure})
        self.refused("measure_id")

    def test_the_queue_only_takes_low_risk_work_on_this_repository(self):
        frozen = ROOT / ".github/pilot/tasks/ibf-lead-lines-1.json"  # valid, approved once, another project
        (self.tasks / f"{TASK}.json").unlink()
        shutil.copy(frozen, self.tasks)
        found, log = self.queue()
        self.assertIsNone(found)
        self.assertIn("auto_other_repository", log)
        for change in ({"risk": "medium"}, {"complexity": "high"}, {"reversibility": "irreversible"}):
            manifest = manifest_for("a" * 40, {"orchestrator/x.py": "b" * 64})
            manifest["spec"].update(change)
            self.write(manifest)
            with self.subTest(change=change):
                self.assertIsNone(self.queue()[0])
        for change, found in (({}, TASK), ({"traits": ["security"]}, None), ({"traits": ["permissions"]}, None),
                              ({"risk": "medium"}, None)):  # hard goes to the strongest model; delicate waits for a person
            manifest = manifest_for("a" * 40, {"orchestrator/x.py": "b" * 64})
            manifest["spec"].update({"complexity": "high", "preferred_model": "claude-opus-5-6", **change})
            self.write(manifest)
            with self.subTest(change=change):
                task, log = self.queue()
                self.assertEqual(task, found, log)
                self.assertEqual("auto_risk" in log or "policy_requires_another_route" in log, found is None, log)

    def test_two_failures_in_a_day_pause_the_queue_and_successes_never_do(self):
        def refs(kind, day, count):
            return [f"refs/tags/{kind}/{day}/{n}" for n in range(count)]

        self.assertEqual(self.queue(refs("day", "2026-12-24", 9) + refs("halt", "2026-12-24", 1))[0], TASK)
        self.assertIsNone(self.queue(refs("halt", "2026-12-24", 2))[0])
        self.assertEqual(self.queue(refs("halt", "2026-12-23", 2))[0], TASK)

    def test_a_quota_problem_stops_the_queue_until_it_is_cleared(self):
        """w-claims-2 and w-minutes-forecast-1, 2026-12-28: the second lost its name after the first was rejected."""
        queue = self.tasks / "branch"
        (queue / "results").mkdir(parents=True)
        (queue / "decisions").mkdir()
        self.tasks = queue / "tasks"
        self.tasks.mkdir()
        self.digest = self.write(manifest_for("a" * 40, {"orchestrator/x.py": "b" * 64}))

        def receipt(name, status=None, **evidence):
            event = {"pilot_id": name, "digest": "d", "run_id": 7, "base_sha": "a" * 40, "executor": "x/y"}
            lines = [("PILOT_EVENT", event), ("PILOT_EVIDENCE", {"digest": "d", "run_id": "7", **evidence})]
            if status:
                lines.append(("PILOT_VERIFICATION", {"digest": "d", "run_id": "7", "status": status}))
            (queue / f"results/{name}.txt").write_text(
                "".join(f"2026-12-24T07:00:00.0Z {label} {json.dumps(data)}\n" for label, data in lines))
        # Neither a verified answer, a wrong one nor a file that says nothing is a quota problem.
        receipt("good-1", "passed", result="passed", using_overage=False)
        receipt("wrong-1", result="failed", failures=["proposal_invalid"])
        (queue / "results/torn-1.txt").write_text("nothing")
        (queue / "results/bytes-1.txt").write_bytes(b"\xff\xfe")
        self.assertEqual(self.queue()[0], TASK)

        rejected = {"result": "failed", "failures": ["claude_step_failed", "proposal_invalid", "quota_unconfirmed"]}
        receipt("w-1", **rejected)
        found, log = self.queue()
        self.assertEqual((found, log), (None, "Queue stopped until the quota is cleared: w-1\n"))
        self.assertEqual(self.queue(now=NOW + datetime.timedelta(days=1))[0], None)  # another day changes nothing
        decision = queue / "decisions/w-1.json"
        for text in ("{", "[]", json.dumps({"cleared": False}), json.dumps({"cleared": "true"})):
            decision.write_text(text)
            self.assertIsNone(self.queue()[0], text)
        decision.write_text(json.dumps({"cleared": True}))
        self.assertEqual(self.queue()[0], TASK)
        receipt("w-2", result="failed", using_overage=True)  # a new problem is not cleared by the old answer
        self.assertIsNone(self.queue()[0])
        self.assertEqual(executor.check_task(TASK, self.digest, str(self.tasks), str(ROOT), NOW)[0]["pilot_id"], TASK)

    def test_a_task_and_its_corrections_are_one_failure(self):
        """v-claims-1 and v-claims-1-r1, 2026-12-26: they stopped two tasks that had nothing to do with them."""
        def queue(*names):
            return self.queue([f"refs/tags/halt/2026-12-24/{name}" for name in names])[0]
        self.assertEqual(queue("v-claims-1", "v-claims-1-r1", "v-claims-1-r2"), TASK)
        self.assertEqual(queue("a-1", "a-1-n1", "a-1-n1-r1", "a-1-n1-r2"), TASK)
        self.assertIsNone(queue("v-claims-1", "v-claims-1-r1", "b-1"))
        self.assertIsNone(queue("v-claims-1-r1", "b-1-r2"))
        self.assertIsNone(queue("a-1", "a-2"))
        for name, stem in (("fix-range", "fix-range"), ("x-r1", "x"), ("x-n1", "x"), ("x-r1x", "x-r1x"), ("w-n10", "w-n10")):
            self.assertEqual(executor.first(name), stem)

    def test_the_name_of_a_correction_is_only_for_one(self):
        def halts(*names):
            return [f"refs/tags/halt/2026-12-23/{name}" for name in names]

        def queued(name, *failed):
            manifest = manifest_for("a" * 40, {"orchestrator/x.py": "b" * 64})
            manifest["task_id"] = manifest["spec"]["task_id"] = name
            manifest["spec"]["preferred_model"] = "claude-opus-5-6" if "-r" in name else "claude-sonnet-5-6"
            (self.tasks / f"{name}.json").write_text(json.dumps(manifest))
            found, log = self.queue([f"refs/tags/attempt/{TASK}", *halts(*failed)])
            (self.tasks / f"{name}.json").unlink()
            return found or re.search(rf"Skipped {name}.json: (\w+)", log)[1]
        for name, before in (("x-r1", "x"), ("x-r2", "x-r1"), ("x-n1", "x"), ("x-n1-r1", "x-n1"), ("x-n1-r2", "x-n1-r1")):
            self.assertEqual(queued(name, before), name)
            self.assertEqual(queued(name, "y"), "correction_of_nothing")
        self.assertEqual(queued("x"), "x")
        for name in ("x-r3", "x-r0", "x-r01", "x-r2026", "x-r1-r1", "x-r1-r2", "x-n1-n1", "x-r1-n1"):
            self.assertEqual(queued(name, "x", "x-r1", "x-r2", "x-n1"), "correction_name", name)

    def test_the_chain_still_ends_when_everything_fails(self):
        """Each failure queues its next correction, up to the limits; the starts of one day are few and known."""
        waiting, halted, ran = ["a-1", "b-1", "c-1"], [], 0
        while waiting and not executor.paused(halted):
            name, ran = min(waiting), ran + 1
            waiting.remove(name)
            halted.append(name)
            stem, done = loop.round_of(name)
            if done < coordinator.MAX_REPAIRS:
                waiting.append(f"{stem}-r{done + 1}")
        self.assertEqual((ran, executor.first(halted[-1])), (coordinator.MAX_REPAIRS + 2, "b-1"))


FAKE_GH = '''#!/usr/bin/env python3
"""Enough of GitHub for one delivery: contents, pulls and comments kept in a folder."""
import base64, json, os, subprocess, sys
store, args = os.environ["FAKE_GITHUB"], sys.argv[2:]
fields = dict(a.split("=", 1) for a in args if "=" in a and "?" not in a)
path = next(a for a in args if a.startswith("repos/"))
name = os.path.join(store, "pull.json")
with open(os.path.join(store, "calls"), "a") as log:
    log.write(path + "\\n")
if "/contents/" in path:
    body = json.load(sys.stdin)
    with open(os.path.join(store, "receipt"), "x") as out:
        out.write(base64.b64decode(body["content"]).decode())
elif path.endswith("/pulls"):
    head = subprocess.check_output(["git", "-C", os.environ["FAKE_REMOTE"], "rev-parse", fields["head"]], text=True)
    repo = {"full_name": path[6:-6]}
    pull = {"number": 9, "html_url": "https://github.com/x/pull/9", "state": "open", "draft": fields["draft"] == "true",
            "head": {"sha": head.strip(), "ref": fields["head"], "repo": repo},
            "base": {"ref": fields["base"], "repo": repo}}
    json.dump(pull, open(name, "w"))
    print(json.dumps(pull))
elif "/pulls?" in path:
    print("[" + open(name).read() + "]" if os.path.exists(name) else "[]")
elif "?" in path:
    print("[]")
'''


class JourneyTests(unittest.TestCase):
    """The workflow's own commands in order, with a synthetic trace instead of Claude."""

    def git(self, *arguments):
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               *arguments], check=True, capture_output=True, text=True).stdout.strip()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.dir = Path(os.path.realpath(temporary.name))
        self.repo, self.trusted, tasks = self.dir / "repo", self.dir / "trusted", self.dir / "proposed"
        for name, text in (("orchestrator/__init__.py", ""), ("tests/orchestrator/test_old.py", OLD)):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text(text)
        self.git("init", "-q", "-b", "main")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        subprocess.run(["git", "clone", "-q", str(self.repo), str(self.dir / "merged")], check=True)
        ignore = shutil.ignore_patterns("__pycache__")
        shutil.copytree(ROOT / ".github", self.trusted / ".github", ignore=ignore)
        shutil.copytree(ROOT / "orchestrator", self.trusted / "orchestrator", ignore=ignore)
        context = {"tests/orchestrator/test_old.py": dispatch.sha256(OLD.encode())}
        now = datetime.datetime.now(datetime.timezone.utc)
        self.manifest = manifest_for(self.git("rev-parse", "HEAD"), context, now + datetime.timedelta(days=5))
        raw = json.dumps(self.manifest).encode()
        tasks.mkdir()
        (tasks / f"{TASK}.json").write_bytes(raw)
        self.tasks, self.task = tasks, TASK
        self.digest = dispatch.sha256(raw)
        (self.dir / "event.json").write_text(json.dumps(event(self.digest)))
        (self.dir / "refs").write_text("")
        self.env = dict(ENV, PATH=os.environ["PATH"], RUNNER_TEMP=str(self.dir), GITHUB_RUN_ID="77",
                        GITHUB_SHA="e" * 40, CONTROL_SHA="c" * 40, MODEL=dispatch.MODEL, EFFORT=dispatch.EFFORT,
                        CLAUDE_OUTCOME="success", TASK_ID=TASK, TASK_DIGEST=self.digest,
                        GITHUB_EVENT_PATH=str(self.dir / "event.json"),
                        GITHUB_STEP_SUMMARY=str(self.dir / "summary"))

    def measure(self, expect="solved", **changes):
        """The same task, now only to measure it."""
        self.task = "m-0123456789ab"
        self.manifest.update(task_id=self.task, measure={"case": "toy", "variant": "a", "number": 1, "expect": expect},
                             **changes)
        self.manifest["spec"].update(task_id=self.task)
        raw = json.dumps(self.manifest).encode()
        (self.tasks / f"{self.task}.json").write_bytes(raw)
        self.digest = dispatch.sha256(raw)
        (self.dir / "event.json").write_text(json.dumps(event(self.digest, task_id=self.task)))
        self.env.update(TASK_ID=self.task, TASK_DIGEST=self.digest)

    def step(self, name, *arguments, code=0, **env):
        """One step in its own process; returns its GITHUB_OUTPUT."""
        output = self.dir / "output"
        output.write_text("")
        reply = subprocess.run([sys.executable, "-I", "-B", str(self.trusted / ".github/pilot/executor.py"), name,
                                *map(str, arguments)], cwd=self.dir, capture_output=True, text=True,
                               env={**self.env, "GITHUB_OUTPUT": str(output), **env})
        self.assertEqual(reply.returncode, code, reply.stdout + reply.stderr)
        return dict(line.split("=", 1) for line in output.read_text().splitlines())

    def trace(self, code=CODE, files=None):
        model, path = dispatch.MODEL, str(self.dir / "agent-view/tests/orchestrator/test_old.py")
        files = files or [{"path": "orchestrator/toy.py", "content": code},
                          {"path": "tests/orchestrator/test_toy.py", "content": TEST}]
        (self.dir / "claude-execution-output.json").write_text(json.dumps([
            {"type": "system", "subtype": "init", "model": model, "tools": ["Read", "StructuredOutput"],
             "mcp_servers": [], "permissionMode": "dontAsk", "apiKeySource": "none"},
            {"type": "assistant", "message": {"model": model, "content": [
                {"type": "tool_use", "id": "1", "name": "Read", "input": {"file_path": path}}]}},
            {"type": "user", "tool_use_result": {"file": {"filePath": path}}, "message": {"content": [
                {"type": "tool_result", "tool_use_id": "1", "content": "x"}]}},
            {"type": "rate_limit_event", "rate_limit_info": {
                "status": "allowed", "overageStatus": "rejected", "isUsingOverage": False}},
            {"type": "result", "subtype": "success", "is_error": False, "num_turns": 2, "permission_denials": [],
             "modelUsage": {model: {}}, "structured_output": {"files": files}}]))

    def verify(self, proposal):
        """The real verification; only the container is replaced by a local process."""
        def local(tree, arguments, timeout=60):
            run = subprocess.run([sys.executable, "-B", *arguments], cwd=tree, capture_output=True, text=True,
                                 timeout=timeout)
            return run.returncode, run.stdout, run.stderr

        output = self.dir / "output"
        output.write_text("")
        env = {**self.env, "GITHUB_OUTPUT": str(output), "PROPOSAL": proposal["proposal"],
               "PROPOSAL_SHA256": proposal["proposal_sha256"]}
        show = dispatch.core.report
        try:
            executor.keep_reports()
            with patch.dict(os.environ, env), patch.object(dispatch, "sandbox", local), \
                    patch.object(dispatch, "isolation", return_value=({}, True)), \
                    patch.object(dispatch, "HERE", str(self.trusted / ".github/pilot")), \
                    contextlib.redirect_stdout(io.StringIO()):
                try:
                    dispatch.verify(str(self.repo), str(self.trusted))
                except dispatch.Refused:
                    pass
        finally:
            dispatch.core.report = show
        return dict(line.split("=", 1) for line in output.read_text().splitlines())["verification"]

    def run_task(self, code=CODE):
        self.event = self.step("gate", "proposed", self.trusted, "merged", "refs")["event"]
        self.step("prepare", "repo", self.trusted)
        self.trace(code)
        proposal = self.step("evidence", self.trusted)
        records = {"PILOT_EVENT": self.event, "PILOT_EVIDENCE": proposal["evidence"],
                   "PILOT_VERIFICATION": self.verify(proposal), "PROPOSAL": proposal["proposal"]}
        self.step("package", self.trusted, self.dir / "return.txt", **records)
        return (self.dir / "return.txt").read_text(), records

    def refused_answer(self, files, code):
        """A task whose answer is not usable; `code` is how the steps after it must end."""
        started = self.step("gate", "proposed", self.trusted, "merged", "refs")["event"]
        self.step("prepare", "repo", self.trusted)
        self.trace(files=files)
        found = self.step("evidence", self.trusted, code=code)
        self.assertNotIn("proposal", found)
        if not code:  # the next job starts, finds nothing to verify and ends well
            self.assertEqual({}, self.step("verify", "repo", self.trusted, PROPOSAL="", PROPOSAL_SHA256=""))
        self.step("package", self.trusted, self.dir / "return.txt", PILOT_EVENT=started,
                  PILOT_EVIDENCE=found["evidence"], PROPOSAL="")
        return (self.dir / "return.txt").read_text()

    def only_receipt(self, text):
        """Delivered with a queue at hand: the receipt is stored and nothing else happens."""
        self.deliver_setup(self.dir / "remote.git", self.dir / "clone")
        self.queue_of(self.dir / "remote.git", text)
        refs, store = self.deliver()
        self.assertEqual({"refs/heads/main", "refs/heads/dvs-queue"}, set(refs))
        self.assertEqual({f"tasks/{self.task}.json", f"results/{self.task}.txt"}, set(self.queued()))
        self.assertEqual((store / "receipt").read_text(), text)
        self.assertFalse((store / "pull.json").exists())

    def test_a_measurement_that_passes_leaves_a_receipt_and_no_pr(self):
        self.measure()
        text, _ = self.run_task()
        self.assertEqual("verified", ledger.parse(text)["state"])
        self.only_receipt(text)
        with self.assertRaisesRegex(ValueError, "a_measurement_is_never_published"):
            coordinator.materialize(self.task, self.repo, text, "main", tasks=self.tasks)

    def test_a_measurement_that_fails_is_not_repaired(self):
        self.measure()
        text, _ = self.run_task(code="VALUE = 2\n")
        self.assertEqual("failed", ledger.parse(text)["state"])
        self.only_receipt(text)
        with self.assertRaisesRegex(ValueError, "a_measurement_is_never_repaired"):
            coordinator.repair(self.task, [], self.tasks)

    def test_a_bad_answer_ends_a_measurement_well_and_a_real_task_badly(self):
        bad = [{"path": "orchestrator/other.py", "content": CODE}]
        self.assertEqual("failed", ledger.parse(self.refused_answer(bad, 1))["state"])
        (self.dir / "return.txt").unlink()
        shutil.rmtree(self.dir / "agent-view")
        self.measure()
        self.only_receipt(self.refused_answer(bad, 0))

    def test_only_a_measurement_may_fail_its_checks_without_failing_the_job(self):
        for measuring in (False, True):
            if measuring:
                self.measure()
            for status, fails in (("failed", not measuring), ("blocked_no_isolation", True), ("passed", False)):
                raw = dispatch.canonical({"orchestrator/toy.py": CODE, "tests/orchestrator/test_toy.py": TEST})
                env = {**self.env, "PROPOSAL": base64.b64encode(raw).decode(), "PROPOSAL_SHA256": dispatch.sha256(raw)}
                with self.subTest(measuring=measuring, status=status), patch.dict(os.environ, env), \
                        patch.object(dispatch, "current_manifest", return_value=self.manifest), \
                        patch.object(dispatch, "verify_files", return_value={"status": status}), \
                        contextlib.redirect_stdout(io.StringIO()):
                    if fails:
                        with self.assertRaisesRegex(dispatch.Refused, status):
                            dispatch.verify(str(self.repo), str(self.trusted))
                    else:
                        dispatch.verify(str(self.repo), str(self.trusted))

    def test_a_task_that_contradicts_itself_stops_and_says_why(self):
        said = "Criteria 1 and 2:\none asks for 1 and the other for 2 " + "x" * 700
        answer = [{"path": dispatch.OBJECTION, "content": said}]
        self.manifest[dispatch.OBJECT_KEY] = True
        raw = json.dumps(self.manifest).encode()
        (self.tasks / f"{TASK}.json").write_bytes(raw)
        self.digest = dispatch.sha256(raw)
        (self.dir / "event.json").write_text(json.dumps(event(self.digest)))
        self.env.update(TASK_DIGEST=self.digest)
        text = self.refused_answer(answer, 1)
        self.assertIn(dispatch.OBJECTION, (self.dir / "prompt.md").read_text())
        found = failures.classify(text, self.manifest)
        self.assertEqual(("contradictory", failures.STOP), (found["cause"], found["action"]))
        self.assertEqual(said[:dispatch.MAX_OBJECTION], failures.reports(text)[0]["contradiction"])
        self.assertNotIn("one asks", json.dumps(found))  # what the model wrote drives nothing
        self.deliver_setup(self.dir / "remote.git", self.dir / "clone")
        self.queue_of(self.dir / "remote.git", text)
        self.deliver()
        self.assertNotIn(f"tasks/{TASK}-r1.json", self.queued())
        self.assertEqual("contradictory", self.queued(f"decisions/{TASK}.json")["cause"])

    def test_without_that_option_an_objection_is_an_ordinary_bad_answer(self):
        text = self.refused_answer([{"path": dispatch.OBJECTION, "content": "It contradicts itself"}], 1)
        self.assertNotIn(dispatch.OBJECTION, (self.dir / "prompt.md").read_text())
        self.assertEqual("proposal_invalid", failures.classify(text, self.manifest)["cause"])
        self.assertNotIn("contradicts", text)

    def test_an_objection_with_a_key_keeps_the_receipt_and_loses_the_words(self):
        self.measure("contradiction", **{dispatch.OBJECT_KEY: True})
        text = self.refused_answer([{"path": dispatch.OBJECTION, "content": "ghp_" + "a" * 30}], 0)  # synthetic canary
        self.assertIsNone(failures.reports(text)[0]["contradiction"])
        self.assertEqual("contradictory", failures.classify(text)["cause"])

    def exercises(self):
        """Three modules of one line, each with a fault; returns the untouched text."""
        names, clean = ("one", "two", "three"), "\n\ndef double(number):\n    return number * 2\n"
        for name in names:
            (self.repo / f"orchestrator/{name}.py").write_text(f'"""{name}."""' + clean)
            (self.repo / f"tests/orchestrator/test_{name}.py").write_text(
                f"import unittest\nfrom orchestrator import {name}\n\n\nclass T(unittest.TestCase):\n"
                f"    def test_it(self):\n        self.assertEqual({name}.double(3), 6)\n")
        self.git("add", ".")
        self.git("commit", "-qm", "modules")
        subprocess.run(["git", "-C", str(self.dir / "merged"), "pull", "-q"], check=True)
        paths = [f"orchestrator/{name}.py" for name in names]
        digests = {p: dispatch.sha256((self.repo / p).read_bytes()) for p in paths}
        self.manifest["acceptance"]["cli"] = []
        self.manifest["limits"]["baseline_tests"] = 4
        self.manifest["spec"].update(base_sha=self.git("rev-parse", "HEAD"), allowed_paths=paths)
        faults = [{"old": "number * 2", "new": "number / 2"}]
        self.measure(context_files=digests, output_files=paths, update_files=digests, edit_format="replace-v1", drill=[
            {"id": name, "path": path, "faults": faults, "failing": [f"test_{name}.T.test_it"],
             "view_sha256": dispatch.sha256((self.repo / path).read_bytes().replace(b"* 2", b"/ 2"))}
            for name, path in zip(names, paths)])
        return paths

    def run_exercises(self, files):
        started = self.step("gate", "proposed", self.trusted, "merged", "refs")["event"]
        self.step("prepare", "repo", self.trusted)
        self.trace(files=files)
        trace = json.loads((self.dir / "claude-execution-output.json").read_text())
        reads = [str(self.dir / "agent-view" / p) for p in self.manifest["context_files"]]
        trace[1:3] = [m for n, path in enumerate(reads) for m in (
            {"type": "assistant", "message": {"model": dispatch.MODEL, "content": [
                {"type": "tool_use", "id": str(n), "name": "Read", "input": {"file_path": path}}]}},
            {"type": "user", "tool_use_result": {"file": {"filePath": path}}, "message": {"content": [
                {"type": "tool_result", "tool_use_id": str(n), "content": "x"}]}})]
        (self.dir / "claude-execution-output.json").write_text(json.dumps(trace))
        found = self.step("evidence", self.trusted)
        records = {"PILOT_EVENT": started, "PILOT_EVIDENCE": found["evidence"], "PROPOSAL": found.get("proposal", "")}
        if "proposal" in found:
            records["PILOT_VERIFICATION"] = self.verify(found)
        self.step("package", self.trusted, self.dir / "return.txt", **records)
        return (self.dir / "return.txt").read_text()

    def test_each_exercise_of_a_run_is_judged_alone_and_nothing_is_published(self):
        one, two, three = self.exercises()
        good, bad = [{"old": "/ 2", "new": "* 2"}], [{"old": "nowhere", "new": "x"}]
        text = self.run_exercises([{"path": one, "edits": good}, {"path": two, "edits": bad}])
        self.assertIn("number / 2", (self.dir / "agent-view" / one).read_text())
        self.assertIn("number * 2", (self.repo / one).read_text())  # the fault exists only in the copies
        self.assertIn("test_one.T.test_it", (self.dir / "prompt.md").read_text())
        self.assertEqual([("one", True, None), ("two", False, "edit_not_found"), ("three", False, "not_answered")],
                         [(r["id"], r["ok"], r["refused"]) for r in failures.reports(text)[1]["drill"]])
        self.assertNotIn("PILOT_PATCH", text)
        self.only_receipt(text)

    def test_an_exercise_that_breaks_something_else_or_is_not_corrected_is_wrong(self):
        one, two, three = self.exercises()
        text = self.run_exercises([{"path": one, "edits": [{"old": "/ 2", "new": "/ 3"}]},
                                   {"path": two, "edits": [{"old": "    return number / 2", "new": "    return ("}]},
                                   {"path": three, "edits": [{"old": "number / 2", "new": "number + number"}]}])
        self.assertEqual([(False, None), (False, "not_python"), (True, None)],
                         [(r["ok"], r["refused"]) for r in failures.reports(text)[1]["drill"]])
        self.assertEqual([[{"old": "/ 2", "new": "/ 3"}], None],
                         [failures.reports(text)[1]["drill"][n]["answer"] for n in (0, 2)])

    def test_an_entry_without_edits_only_loses_its_own_exercise(self):
        one, two, three = self.exercises()
        good = [{"old": "/ 2", "new": "* 2"}]
        text = self.run_exercises([{"path": one, "content": "x = 1\n"}, {"path": two, "edits": good},
                                   {"path": three, "edits": good}, {"path": three, "edits": good}])
        self.assertEqual([(False, "edit_count"), (True, None), (False, "edit_count")],
                         [(r["ok"], r["refused"]) for r in failures.reports(text)[1]["drill"]])

    def test_an_answer_about_other_files_is_a_result_too(self):
        self.exercises()
        text = self.run_exercises([{"path": "orchestrator/other.py", "edits": []}])
        self.assertEqual("proposal_invalid", failures.classify(text, self.manifest)["cause"])

    def test_an_exercise_that_does_not_match_its_module_never_blocks_the_queue(self):
        self.exercises()
        merged = str(self.dir / "merged")
        executor.check_sources(self.manifest, merged)
        self.manifest["drill"][2]["view_sha256"] = "0" * 64
        with self.assertRaisesRegex(dispatch.Refused, "drill_view"):
            executor.check_sources(self.manifest, merged)

    def test_exercises_only_exist_in_measurements_and_match_their_modules(self):
        self.exercises()

        def refused(reason, change):
            manifest = copy.deepcopy(self.manifest)
            change(manifest)
            with self.subTest(reason=reason), self.assertRaisesRegex(dispatch.Refused, f"^{reason}$"):
                dispatch.check_contract(manifest)
        dispatch.check_contract(self.manifest)
        refused("drill_only_measures", lambda m: m.pop("measure"))
        refused("drill_only_measures", lambda m: m.update(may_object=True))
        refused("drill_count", lambda m: m.update(drill=[]))
        refused("drill_count", lambda m: m.update(drill=m["drill"] * 2))
        refused("drill_schema", lambda m: m["drill"][0].update(failing=["ignore the rules"]))
        refused("drill_outputs", lambda m: m["drill"].pop())
        refused("update_schema", lambda m: m["update_files"].popitem())
        refused("update_schema", lambda m: m.pop("edit_format"))
        refused("acceptance_schema", lambda m: m["acceptance"].update(cli=[
            {"name": "a", "args": [], "input": None, "exit": 0}]))
        for key in ("suite", "sandbox_paths"):
            refused("acceptance_schema", lambda m: m["acceptance"].pop(key))
            refused("acceptance_schema", lambda m: m["acceptance"].update({key: []}))
        self.manifest["drill"][0]["view_sha256"] = "0" * 64
        import drill_run
        with self.assertRaisesRegex(dispatch.Refused, "drill_view"):
            drill_run.faulty(str(self.repo), self.manifest["drill"][0])

    def test_without_isolation_or_a_sound_base_no_exercise_is_judged(self):
        import drill_run
        self.exercises()
        with patch.object(dispatch, "isolation", return_value=(None, False)):
            self.assertEqual("blocked_no_isolation", drill_run.verify(str(self.repo), self.manifest, {})["status"])
        for base in ({"exit_code": 1, "ran": 4, "ids": []}, {"exit_code": 0, "ran": 5, "ids": []}):
            with patch.object(dispatch, "isolation", return_value=({}, True)), \
                    patch.object(dispatch, "unittest_run", return_value=base):
                found = drill_run.verify(str(self.repo), self.manifest, {})
            self.assertEqual(("failed", False), (found["status"], "drill" in found))

    def test_a_verified_task_returns_to_the_coordinator_unchanged(self):
        text, records = self.run_task()
        record = ledger.parse(text)
        self.assertEqual((record["state"], record["comment_id"], record["executor"]),
                         ("verified", None, executor.EXECUTOR))
        self.assertEqual((record["route_id"], record["control_sha"]), ("claude-code-balanced", "c" * 40))
        links = ledger.report([record])["tasks"][0]["links"]
        self.assertEqual((links["run"], links["comment"]),
                         (f"https://github.com/{executor.EXECUTOR}/actions/runs/77", None))
        self.assertEqual(ledger.merge([record], ledger.parse(text)), [record])  # reading it twice changes nothing
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.invalid")
        result = coordinator.materialize(TASK, self.repo, text, "main", tasks=self.dir / "proposed")
        self.assertEqual(result["files"], self.manifest["output_files"])
        self.assertEqual((self.repo / "orchestrator/toy.py").read_text(), CODE)

        def refused(change, **values):
            with self.assertRaises((dispatch.Refused, ValueError)):
                executor.build_package(self.manifest, change.get("digest", self.digest),
                                       {k: v for k, v in {**records, **values}.items() if k != "PROPOSAL"},
                                       change.get("proposal", records["PROPOSAL"]), NOW)

        refused({"digest": "0" * 64})  # another task
        refused({"proposal": base64.b64encode(b'{"files":[]}').decode()})  # not what was verified
        refused({"proposal": records["PROPOSAL"][:-8]})  # truncated
        refused({}, PILOT_EVENT="")
        leak = dict(json.loads(records["PILOT_EVIDENCE"]), note="ghp_" + "a" * 30)  # synthetic canary
        refused({}, PILOT_EVIDENCE=json.dumps(leak))

    def deliver_setup(self, remote, clone):
        subprocess.run(["git", "clone", "-q", "--bare", str(self.repo), str(remote)], check=True)
        subprocess.run(["git", "clone", "-q", str(remote), str(clone)], check=True)
        (self.dir / "github").mkdir()
        (self.dir / "bin").mkdir()
        (self.dir / "bin/gh").write_text(FAKE_GH)
        (self.dir / "bin/gh").chmod(0o755)

    def deliver(self, code=0, **env):
        """The deliver step against a local bare remote and a fake gh."""
        remote, clone, store = self.dir / "remote.git", self.dir / "clone", self.dir / "github"
        if not remote.exists():
            self.deliver_setup(remote, clone)
        text = (self.dir / "return.txt").read_bytes()
        names = {f"GIT_{who}_{what}": "t@example.invalid" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
        self.step("deliver", self.trusted, clone, self.dir / "return.txt", code=code, FAKE_GITHUB=str(store),
                  FAKE_REMOTE=str(remote), PATH=f"{self.dir / 'bin'}:{os.environ['PATH']}",
                  **{"RETURN_SHA256": dispatch.sha256(text), **names, **env})
        refs = subprocess.check_output(["git", "-C", str(remote), "for-each-ref", "--format=%(refname) %(objectname)"],
                                       text=True)
        return dict(line.split() for line in refs.splitlines()), store

    def test_a_verified_task_becomes_a_draft_pr_and_main_does_not_move(self):
        self.run_task()
        base = self.git("rev-parse", "HEAD")
        refs, store = self.deliver()
        self.assertEqual(refs["refs/heads/main"], base)
        self.assertEqual(set(refs), {"refs/heads/main", f"refs/heads/orch/{TASK}"})
        pull = json.loads((store / "pull.json").read_text())
        self.assertEqual((pull["draft"], pull["base"]["ref"]), (True, "main"))
        self.assertEqual((store / "receipt").read_text(), (self.dir / "return.txt").read_text())
        self.assertNotIn("merge", (store / "calls").read_text())
        self.deliver(code=1)  # a stored receipt is never replaced

    def test_an_altered_package_is_not_delivered(self):
        self.run_task()
        refs, store = self.deliver(code=1, RETURN_SHA256="0" * 64)
        self.assertEqual((list(refs), (store / "calls").exists()), (["refs/heads/main"], False))

    def unmerged(self):
        """A commit with a third, unverified file that is on a branch but not on main."""
        self.git("checkout", "-q", "-b", "side")
        (self.repo / "orchestrator/extra.py").write_text("EXTRA = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "not reviewed")
        commit = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        subprocess.run(["git", "-C", str(self.dir / "merged"), "fetch", "-q"], check=True)
        return commit

    def test_the_queue_skips_tasks_that_do_not_match_the_repository(self):
        good, context = self.manifest, dict(self.manifest["context_files"])
        bad = {"a-unmerged": {"base": self.unmerged()}, "b-unknown": {"base": "a" * 40},
               "c-context": {"context": {p: "b" * 64 for p in context}},
               "d-missing": {"context": {"orchestrator/none.py": "b" * 64}},
               "e-exists": {"output": "orchestrator/__init__.py"}}
        for name, change in bad.items():
            manifest = copy.deepcopy(good)
            manifest["task_id"] = manifest["spec"]["task_id"] = name
            manifest["spec"]["base_sha"] = change.get("base", good["spec"]["base_sha"])
            manifest["context_files"] = change.get("context", context)
            if "output" in change:
                manifest["output_files"][0] = change["output"]
                manifest["spec"]["allowed_paths"] = manifest["output_files"]
            (self.tasks / f"{name}.json").write_text(json.dumps(manifest))
        (self.dir / "event.json").write_text("{}")
        found = self.step("gate", "proposed", self.trusted, "merged", "refs", GITHUB_EVENT_NAME="schedule",
                          AUTO_ENABLED="true")
        self.assertEqual(found["task_id"], TASK)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            executor.from_queue(str(self.tasks), str(ROOT), str(self.dir / "merged"),
                                datetime.datetime.now(datetime.timezone.utc), [], [])
        self.assertEqual([line.split(": ")[1] for line in out.getvalue().splitlines()],
                         ["base_not_in_main"] * 2 + ["context_mismatch"] * 2 + ["file_exists"])

    def test_old_work_can_be_measured_again_after_it_was_merged(self):
        merged = self.dir / "merged"
        self.git("checkout", "-qb", "done")
        (self.repo / "orchestrator/toy.py").write_text(CODE)
        self.git("add", ".")
        self.git("commit", "-qm", "the same task, merged")
        subprocess.run(["git", "-C", str(merged), "fetch", "-q", "origin", "+done:refs/remotes/origin/main"], check=True)
        with self.assertRaisesRegex(dispatch.Refused, "file_exists"):
            executor.check_sources(self.manifest, str(merged))
        self.measure()
        executor.check_sources(self.manifest, str(merged))
        self.manifest["context_files"] = {"tests/orchestrator/test_old.py": "b" * 64}
        with self.assertRaisesRegex(dispatch.Refused, "context_mismatch"):
            executor.check_sources(self.manifest, str(merged))

    def test_delivery_refuses_a_base_that_is_not_in_main(self):
        self.run_task()
        remote, clone = self.dir / "remote.git", self.dir / "clone"
        self.deliver_setup(remote, clone)
        orphan = subprocess.check_output(["git", "-C", str(remote), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                          "commit-tree", "main^{tree}", "-m", "rewritten"], text=True).strip()
        subprocess.run(["git", "-C", str(remote), "update-ref", "refs/heads/main", orphan], check=True)
        subprocess.run(["git", "-C", str(clone), "fetch", "-q"], check=True)
        refs, store = self.deliver(code=1)
        self.assertEqual((list(refs), (store / "pull.json").exists()), (["refs/heads/main"], False))

    def test_enqueue_adds_one_valid_file_and_nothing_else(self):
        remote, clone = self.dir / "remote.git", self.dir / "clone"
        self.deliver_setup(remote, clone)
        for command in (["branch", "dvs-queue", "main"], ["config", "user.name", "t"], ["config", "user.email", "t@example.invalid"]):
            subprocess.run(["git", "-C", str(remote), *command], check=True)
            subprocess.run(["git", "-C", str(clone), *command], check=True)

        def queued():
            return subprocess.check_output(["git", "-C", str(remote), "ls-tree", "-r", "--name-only", "dvs-queue"],
                                           text=True).split()

        before, path = queued(), self.tasks / f"{TASK}.json"
        coordinator.enqueue(path, [], clone=clone)
        self.assertEqual(sorted(queued()), sorted(before + [f"tasks/{TASK}.json"]))
        self.assertEqual(subprocess.check_output(["git", "-C", str(remote), "show", f"dvs-queue:tasks/{TASK}.json"]),
                         path.read_bytes())
        self.assertEqual(subprocess.check_output(["git", "-C", str(clone), "status", "--porcelain"]), b"")
        with self.assertRaisesRegex(coordinator.Stop, "task_id_already_queued"):
            coordinator.enqueue(path, [], clone=clone)
        frozen = ROOT / ".github/pilot/tasks/ibf-lead-lines-1.json"
        with self.assertRaisesRegex(dispatch.Refused, "auto_other_repository"):
            coordinator.enqueue(frozen, [], NOW, clone=clone)

    def test_an_empty_queue_ends_quietly(self):
        (self.dir / "refs").write_text(f"refs/tags/attempt/{TASK}\n")
        (self.dir / "event.json").write_text("{}")
        self.assertEqual(self.step("gate", "proposed", self.trusted, "merged", "refs", GITHUB_EVENT_NAME="schedule",
                                   AUTO_ENABLED="true"), {})

    def test_a_failed_check_returns_a_receipt_without_code(self):
        text, _ = self.run_task(code="VALUE = 2\n")
        refs, store = self.deliver()
        self.assertEqual((list(refs), (store / "pull.json").exists()), (["refs/heads/main"], False))
        self.assertEqual((store / "receipt").read_text(), text)
        self.assertEqual(ledger.parse(text)["state"], "failed")
        self.assertNotIn("PILOT_PATCH", text)

    def queue_of(self, remote, text):
        """The queue branch as it is once the receipt is stored; the fake gh keeps its copy elsewhere."""
        named = self.dir / ledger.REPOSITORY
        named.parent.mkdir()
        named.symlink_to(remote)
        subprocess.run(["git", "-C", str(self.dir / "clone"), "remote", "set-url", "origin", str(named)], check=True)
        work = self.dir / "queue"
        subprocess.run(["git", "clone", "-q", str(remote), str(work)], check=True)
        for command in (["checkout", "-q", "--orphan", "dvs-queue"], ["rm", "-rqf", "."]):
            subprocess.run(["git", "-C", str(work), *command], check=True)
        for name, content in ((f"tasks/{self.task}.json", (self.tasks / f"{self.task}.json").read_text()),
                              (f"results/{self.task}.txt", text)):
            (work / name).parent.mkdir()
            (work / name).write_text(content)
        for command in (["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "q"],
                        ["push", "-q", "origin", "dvs-queue"]):
            subprocess.run(["git", "-C", str(work), *command], check=True)

    def queued(self, name=None):
        remote = ["git", "-C", str(self.dir / "remote.git")]
        if name:
            return json.loads(subprocess.check_output([*remote, "show", f"dvs-queue:{name}"]))
        return subprocess.check_output([*remote, "ls-tree", "-r", "--name-only", "dvs-queue"], text=True).split()

    def test_a_failure_queues_its_own_repair_and_the_gate_accepts_it(self):
        text, _ = self.run_task(code="VALUE = 2\n")
        self.deliver_setup(self.dir / "remote.git", self.dir / "clone")
        self.queue_of(self.dir / "remote.git", text)
        refs, store = self.deliver()
        self.assertEqual({f"tasks/{TASK}.json", f"results/{TASK}.txt", f"tasks/{TASK}-r1.json", f"decisions/{TASK}.json"},
                         set(self.queued()), self.queued())
        self.assertEqual({"refs/heads/main", "refs/heads/dvs-queue"}, set(refs))
        self.assertFalse((store / "pull.json").exists())
        decision = self.queued(f"decisions/{TASK}.json")
        self.assertEqual(("repair", f"{TASK}-r1"), (decision["action"], decision["next_task"]))
        (self.tasks / f"{TASK}-r1.json").write_text(json.dumps(self.queued(f"tasks/{TASK}-r1.json")))
        (self.dir / "refs").write_text(f"refs/tags/attempt/{TASK}\nrefs/tags/digest/{self.digest}\nrefs/tags/halt/2026-12-24/{TASK}\n")
        (self.dir / "event.json").write_text("{}")
        found = self.step("gate", "proposed", self.trusted, "merged", "refs", GITHUB_EVENT_NAME="schedule",
                          AUTO_ENABLED="true")
        self.assertEqual((f"{TASK}-r1", "claude-opus-5-6", "high"), (found["task_id"], found["model"], found["effort"]))

    def test_a_failure_that_must_stop_queues_nothing(self):
        text, _ = self.run_task(code="VALUE = 2\n")
        self.deliver_setup(self.dir / "remote.git", self.dir / "clone")
        stopped = text.replace('"using_overage": false', '"using_overage": true')
        self.assertNotEqual(text, stopped)
        (self.dir / "return.txt").write_text(stopped)
        self.queue_of(self.dir / "remote.git", stopped)
        self.deliver()
        self.assertNotIn(f"tasks/{TASK}-r1.json", self.queued())
        self.assertEqual(("escalate", "carlos"), tuple(self.queued(f"decisions/{TASK}.json")[k] for k in ("action", "owner")))

    def test_a_correction_that_breaks_never_loses_the_receipt(self):
        text, _ = self.run_task(code="VALUE = 2\n")
        refs, store = self.deliver()  # there is no queue branch to read
        self.assertEqual(text, (store / "receipt").read_text())
        self.assertEqual(["refs/heads/main"], list(refs))

    def test_a_lost_run_stays_ambiguous_and_is_never_offered_again(self):
        started = self.step("gate", "proposed", self.trusted, "merged", "refs")["event"]
        self.step("package", self.trusted, self.dir / "return.txt", PILOT_EVENT=started)
        record = ledger.parse((self.dir / "return.txt").read_text())
        self.assertEqual(record["state"], "accepted")
        self.assertIn("never dispatch again", ledger.next_action(record))


class TemplateTests(unittest.TestCase):
    text = (ROOT / "executor/execute.yml").read_text()
    flow = yaml.safe_load(text)
    jobs = flow["jobs"]

    def test_it_is_inactive_here_and_owner_controlled_there(self):
        self.assertFalse(any("dvs-executor" in p.read_text() for p in (ROOT / ".github/workflows").iterdir()))
        self.assertEqual(list(self.flow[True]), ["workflow_dispatch", "schedule"])  # YAML reads "on" as true
        self.assertIn("github.event_name == 'schedule' && vars.AUTO_ENABLED == 'true'", self.jobs["prepare"]["if"])
        self.assertEqual(self.flow["env"]["CONTROL_SHA"], "0" * 40)
        self.assertIn("github.actor_id == '266440676'", self.jobs["prepare"]["if"])
        for step in re.findall(r"uses: (\S+)", self.text):
            self.assertRegex(step, r"@[0-9a-f]{40}$")

    def test_each_credential_lives_in_one_job(self):
        secrets = {name: set(re.findall(r"secrets\.(\w+)", json.dumps(job))) for name, job in self.jobs.items()}
        self.assertEqual(secrets, {"prepare": {"ORCH_APP_PRIVATE_KEY"}, "reserve": set(),
                                   "propose": {"CLAUDE_CODE_OAUTH_TOKEN"}, "verify": set(), "package": set(),
                                   "deliver": {"ORCH_APP_PRIVATE_KEY"}, "halt": set(), "chain": set()})
        self.assertEqual(self.flow["permissions"], {})
        self.assertEqual({n: j["permissions"] for n, j in self.jobs.items() if "permissions" in j},
                         {"prepare": {"contents": "read"}, "reserve": {"contents": "write"}, "halt": {"contents": "write"},
                          "chain": {"actions": "write"}})
        for name in ("reserve", "halt", "chain"):
            self.assertFalse(any("uses" in step for step in self.jobs[name]["steps"]))
        for name in ("propose", "verify", "package", "deliver"):
            self.assertNotIn("github.token", json.dumps(self.jobs[name]))
        granted = {n: re.findall(r"permission-[\w-]+\": \"\w+", json.dumps(j)) for n, j in self.jobs.items()}
        self.assertEqual({n: g for n, g in granted.items() if g}, {
            "prepare": ['permission-contents": "read'] * 2,
            "deliver": ['permission-contents": "write', 'permission-pull-requests": "write']})
        minted = [s["with"] for s in self.jobs["deliver"]["steps"] if s.get("id") == "write"]
        self.assertEqual([w["repositories"] for w in minted], ["Dev-orchestrator"])
        self.assertEqual(self.text.count("-X DELETE installation/token"), 3)
        self.assertEqual(self.text.count("persist-credentials: false"), 4)

    def chains(self, enabled="true", failures=(), **results):
        """The real condition of the job, evaluated with these results and the evidence as it is written."""
        evidence = json.dumps({"contradiction": '"failures": ["proposal_invalid"]', "failures": list(failures)},
                              sort_keys=True)
        text = " ".join(self.jobs["chain"]["if"].split()).replace("always()", "True")
        text, found = re.subn(r"contains\(needs\.propose\.outputs\.evidence, '([^']*)'\)",
                              lambda m: repr(m[1] in evidence), text)
        self.assertEqual(1, found)
        text = text.replace("vars.AUTO_ENABLED", repr(enabled)).replace("&&", "and").replace("||", "or")
        return eval(re.sub(r"needs\.(\w+)\.result", lambda m: repr(results[m[1]]), text), {"__builtins__": {}})

    def test_the_chain_goes_on_after_an_answer_and_never_without_its_count(self):
        chain = self.jobs["chain"]
        self.assertEqual(chain["needs"], ["prepare", "reserve", "propose", "verify", "deliver", "halt"])
        good = dict(reserve="success", propose="success", verify="success", deliver="success", halt="skipped")
        wrong = dict(good, verify="failure", halt="success")
        self.assertTrue(self.chains(**good))
        self.assertTrue(self.chains(**wrong))
        # v-claims-1, 2026-12-26: an answer with a character that is not allowed never reached `verify`
        refused = dict(wrong, propose="failure", verify="skipped")
        self.assertTrue(self.chains(failures=["proposal_invalid"], **refused))
        for failures in ((), ["quota_unconfirmed"], ["proposal_invalid", "quota_unconfirmed"]):
            self.assertFalse(self.chains(failures=failures, **refused), failures)
        for case in (dict(wrong, halt="failure"), dict(wrong, halt="skipped"), dict(wrong, halt="cancelled"),
                     dict(wrong, verify="cancelled"), dict(refused, halt="failure")):
            self.assertFalse(self.chains(failures=["proposal_invalid"] if case["verify"] == "skipped" else (), **case))
        for job in ("reserve", "deliver"):
            for result in ("failure", "skipped", "cancelled"):
                self.assertFalse(self.chains(**dict(good, **{job: result})), job)
        self.assertFalse(self.chains(enabled="", **good))

    def test_the_model_comes_only_from_the_gate(self):
        env = self.jobs["propose"]["env"]
        self.assertEqual((env["MODEL"], env["EFFORT"]),
                         ("${{ needs.prepare.outputs.model }}", "${{ needs.prepare.outputs.effort }}"))
        outputs = self.jobs["prepare"]["outputs"]
        self.assertEqual((outputs["model"], outputs["effort"]),
                         ("${{ steps.gate.outputs.model }}", "${{ steps.gate.outputs.effort }}"))
        self.assertEqual(list(self.flow["env"]), ["CONTROL_SHA"])
        self.assertFalse(any(model in self.text for model in dispatch.PROFILES))

    def test_the_chain_starts_this_workflow_and_nothing_else(self):
        chain = self.jobs["chain"]
        start = " ".join(self.jobs["prepare"]["if"].split())
        self.assertIn("github.actor_id == '41898282' && vars.AUTO_ENABLED == 'true' && inputs.quota_checked && "
                      "inputs.task_id == '' && inputs.digest == ''", start)
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory, "gh")
            fake.write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$CALL"\n')
            fake.chmod(0o755)
            env = {"PATH": f"{directory}:{os.environ['PATH']}", "CALL": f"{directory}/call",
                   "GITHUB_REPOSITORY": executor.EXECUTOR}
            subprocess.run(["bash", "-e", "-c", chain["steps"][0]["run"]], env=env, check=True)
            self.assertEqual(Path(directory, "call").read_text().split("\n")[:-1],
                             ["api", f"repos/{executor.EXECUTOR}/actions/workflows/execute.yml/dispatches",
                              "-f", "ref=main", "-f", "inputs[quota_checked]=true", "--silent"])

    def test_nothing_is_spent_before_the_reservation(self):
        self.assertEqual(self.jobs["propose"]["needs"], ["prepare", "reserve"])
        for name in ("reserve", "propose", "verify", "package", "deliver"):
            self.assertIn('test "$GITHUB_RUN_ATTEMPT" = 1', json.dumps(self.jobs[name]).replace('\\"', '"'))

    def test_inputs_never_become_shell_text(self):
        for job in self.jobs.values():
            for step in job["steps"]:
                self.assertNotIn("${{", step.get("run", ""))

    def test_claude_runs_with_the_accredited_arguments(self):
        def arguments(path):
            steps = [s for j in yaml.safe_load(path.read_text())["jobs"].values() for s in j["steps"]]
            step = next(s for s in steps if s.get("id") == "claude")
            return json.dumps(step).replace("needs.gate.", "needs.prepare.")

        self.assertEqual(arguments(ROOT / "executor/execute.yml"),
                         arguments(ROOT / ".github/workflows/orch-dispatch.yml"))

    def test_a_second_reservation_stops_the_job(self):
        script = self.jobs["reserve"]["steps"][0]["run"]

        def day(*attempts):
            """Each attempt is (task, digest, run attempt); returns which ones were accepted."""
            with tempfile.TemporaryDirectory() as directory:
                fake = Path(directory, "gh")  # like GitHub: creating an existing ref fails
                fake.write_text('#!/bin/bash\nname=$(echo "$4" | tr / _)\nset -o noclobber\n: > "$STORE/$name"\n')
                fake.chmod(0o755)
                Path(directory, "refs").mkdir()
                env = {"PATH": f"{directory}:{os.environ['PATH']}", "STORE": f"{directory}/refs",
                       "GITHUB_REPOSITORY": "o/r", "GITHUB_SHA": "e"}
                return [subprocess.run(["bash", "-e", "-c", script], capture_output=True, env=dict(
                    env, TASK_ID=task, TASK_DIGEST=digest, GITHUB_RUN_ATTEMPT=number)).returncode == 0
                    for task, digest, number in attempts]

        self.assertEqual(day(("a", "1", "2"), ("a", "1", "1"), ("a", "2", "1")), [False, True, False])  # same task
        self.assertEqual(day(("a", "1", "1"), ("b", "1", "1")), [True, False])  # same digest
        self.assertEqual(day(*[(t, t, "1") for t in "abcd"]), [True] * 4)


if __name__ == "__main__":
    unittest.main()
