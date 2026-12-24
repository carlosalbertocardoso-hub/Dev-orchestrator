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
from orchestrator import ledger  # noqa: E402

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

    def gate(self, change=None, env=None, now=NOW, recorded=(), digest=None):
        data = event(digest or self.digest)
        (change or (lambda d: None))(data)
        return executor.check_gate(data, dict(ENV, **(env or {})), str(self.tasks), str(ROOT), now, recorded)

    def refused(self, reason, **arguments):
        with self.subTest(reason=reason, arguments=str(arguments)), self.assertRaises(dispatch.Refused) as caught:
            self.gate(**arguments)
        self.assertEqual(str(caught.exception), reason)

    def test_the_owner_can_start_the_exact_approved_manifest(self):
        identity, spec, _ = self.gate()
        self.assertEqual((identity["digest"], identity["executor"], spec.task_id),
                         (self.digest, executor.EXECUTOR, TASK))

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
        ignore = shutil.ignore_patterns("__pycache__")
        shutil.copytree(ROOT / ".github", self.trusted / ".github", ignore=ignore)
        shutil.copytree(ROOT / "orchestrator", self.trusted / "orchestrator", ignore=ignore)
        context = {"tests/orchestrator/test_old.py": dispatch.sha256(OLD.encode())}
        now = datetime.datetime.now(datetime.timezone.utc)
        self.manifest = manifest_for(self.git("rev-parse", "HEAD"), context, now + datetime.timedelta(days=5))
        raw = json.dumps(self.manifest).encode()
        tasks.mkdir()
        (tasks / f"{TASK}.json").write_bytes(raw)
        self.digest = dispatch.sha256(raw)
        (self.dir / "event.json").write_text(json.dumps(event(self.digest)))
        self.env = dict(ENV, PATH=os.environ["PATH"], RUNNER_TEMP=str(self.dir), GITHUB_RUN_ID="77",
                        GITHUB_SHA="e" * 40, CONTROL_SHA="c" * 40, MODEL=dispatch.MODEL, EFFORT=dispatch.EFFORT,
                        CLAUDE_OUTCOME="success", TASK_ID=TASK, TASK_DIGEST=self.digest,
                        GITHUB_EVENT_PATH=str(self.dir / "event.json"),
                        GITHUB_STEP_SUMMARY=str(self.dir / "summary"))

    def step(self, name, *arguments, code=0, **env):
        """One step in its own process; returns its GITHUB_OUTPUT."""
        output = self.dir / "output"
        output.write_text("")
        reply = subprocess.run([sys.executable, "-I", "-B", str(self.trusted / ".github/pilot/executor.py"), name,
                                *map(str, arguments)], cwd=self.dir, capture_output=True, text=True,
                               env={**self.env, "GITHUB_OUTPUT": str(output), **env})
        self.assertEqual(reply.returncode, code, reply.stdout + reply.stderr)
        return dict(line.split("=", 1) for line in output.read_text().splitlines())

    def trace(self, code=CODE):
        model, path = dispatch.MODEL, str(self.dir / "agent-view/tests/orchestrator/test_old.py")
        files = [{"path": "orchestrator/toy.py", "content": code},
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
        self.event = self.step("gate", "proposed", self.trusted)["event"]
        self.step("prepare", "repo", self.trusted)
        self.trace(code)
        proposal = self.step("evidence", self.trusted)
        records = {"PILOT_EVENT": self.event, "PILOT_EVIDENCE": proposal["evidence"],
                   "PILOT_VERIFICATION": self.verify(proposal), "PROPOSAL": proposal["proposal"]}
        self.step("package", self.trusted, self.dir / "return.txt", **records)
        return (self.dir / "return.txt").read_text(), records

    def test_a_verified_task_returns_to_the_coordinator_unchanged(self):
        text, records = self.run_task()
        record = ledger.parse(text)
        self.assertEqual((record["state"], record["comment_id"], record["executor"]),
                         ("verified", None, executor.EXECUTOR))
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

    def test_a_failed_check_returns_a_receipt_without_code(self):
        text, _ = self.run_task(code="VALUE = 2\n")
        self.assertEqual(ledger.parse(text)["state"], "failed")
        self.assertNotIn("PILOT_PATCH", text)

    def test_a_lost_run_stays_ambiguous_and_is_never_offered_again(self):
        started = self.step("gate", "proposed", self.trusted)["event"]
        self.step("package", self.trusted, self.dir / "return.txt", PILOT_EVENT=started)
        record = ledger.parse((self.dir / "return.txt").read_text())
        self.assertEqual(record["state"], "accepted")
        self.assertIn("never dispatch again", ledger.next_action(record))


class TemplateTests(unittest.TestCase):
    text = (ROOT / "executor/execute.yml").read_text()
    flow = yaml.safe_load(text)
    jobs = flow["jobs"]

    def test_it_is_inactive_here_and_manual_there(self):
        self.assertFalse(any("dvs-executor" in p.read_text() for p in (ROOT / ".github/workflows").iterdir()))
        self.assertEqual(list(self.flow[True]), ["workflow_dispatch"])  # YAML reads "on" as true
        self.assertEqual(self.flow["env"]["CONTROL_SHA"], "0" * 40)
        self.assertIn("github.actor_id == '266440676'", self.jobs["prepare"]["if"])
        for step in re.findall(r"uses: (\S+)", self.text):
            self.assertRegex(step, r"@[0-9a-f]{40}$")

    def test_each_credential_lives_in_one_job(self):
        secrets = {name: set(re.findall(r"secrets\.(\w+)", json.dumps(job))) for name, job in self.jobs.items()}
        self.assertEqual(secrets, {"prepare": {"ORCH_APP_PRIVATE_KEY"}, "reserve": set(),
                                   "propose": {"CLAUDE_CODE_OAUTH_TOKEN"}, "verify": set(), "package": set()})
        self.assertEqual(self.flow["permissions"], {})
        self.assertEqual({n: j["permissions"] for n, j in self.jobs.items() if "permissions" in j},
                         {"reserve": {"contents": "write"}})
        self.assertFalse(any("uses" in step for step in self.jobs["reserve"]["steps"]))
        self.assertNotIn("github.token", json.dumps({n: j for n, j in self.jobs.items() if n != "reserve"}))
        self.assertEqual(re.findall(r"permission-[\w-]+: \w+", self.text), ["permission-contents: read"] * 2)
        self.assertEqual(self.text.count("-X DELETE installation/token"), 2)
        self.assertEqual(self.text.count("persist-credentials: false"), 3)

    def test_nothing_is_spent_before_the_reservation(self):
        self.assertEqual(self.jobs["propose"]["needs"], ["prepare", "reserve"])
        for name in ("reserve", "propose", "verify", "package"):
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

    def test_a_second_reservation_of_a_task_or_digest_stops_the_job(self):
        script = self.jobs["reserve"]["steps"][0]["run"]
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory, "gh")  # like GitHub: creating an existing ref fails
            fake.write_text('#!/bin/bash\nname=$(echo "$4" | tr / _)\nset -o noclobber\n: > "$STORE/$name"\n')
            fake.chmod(0o755)
            store = Path(directory, "refs")
            store.mkdir()

            def reserve(task, digest, attempt="1"):
                return subprocess.run(["bash", "-e", "-c", script], capture_output=True, env={
                    "PATH": f"{directory}:{os.environ['PATH']}", "STORE": str(store), "GITHUB_RUN_ATTEMPT": attempt,
                    "TASK_ID": task, "TASK_DIGEST": digest, "GITHUB_REPOSITORY": "o/r", "GITHUB_SHA": "e"}).returncode

            self.assertNotEqual(reserve("a", "1", attempt="2"), 0)
            self.assertEqual(reserve("a", "1"), 0)
            self.assertNotEqual(reserve("a", "2"), 0)  # same task, new digest
            self.assertNotEqual(reserve("b", "1"), 0)  # same digest, new task
            self.assertEqual(reserve("c", "3"), 0)


if __name__ == "__main__":
    unittest.main()
