"""Synthetic checks of the dispatch route. No model, network access or workflow.

The end-to-end cases use a toy module and need a local Docker daemon.
"""

import copy
import datetime
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / ".github/pilot"), str(ROOT)]
import dispatch  # noqa: E402

TASKS = ROOT / ".github/pilot/tasks"
TASK = "preflight-cli-1"
RAW = (TASKS / (TASK + ".json")).read_bytes()
DIGEST = hashlib.sha256(RAW).hexdigest()
MANIFEST = json.loads(RAW)
NOW = datetime.datetime(2026, 12, 24, tzinfo=datetime.timezone.utc)
ENV = {"GITHUB_EVENT_NAME": "issue_comment", "GITHUB_REF": "refs/heads/main",
       "GITHUB_RUN_ATTEMPT": "1", "ARMED_DIGEST": DIGEST}


def event(body=f"/dispatch {TASK} {DIGEST}"):
    owner = dispatch.core.OWNER_ID
    return {"action": "created", "repository": {"full_name": dispatch.core.REPOSITORY},
            "issue": {"number": 19, "state": "open"}, "sender": {"id": owner},
            "comment": {"id": 5, "body": body, "user": {"id": owner}, "author_association": "OWNER",
                        "created_at": "2026-12-24T00:00:00Z"}}


class Case(unittest.TestCase):
    def refused(self, reason, call, *args):
        with self.assertRaises(dispatch.Refused) as caught:
            call(*args)
        self.assertEqual(str(caught.exception), reason)


class GateTests(Case):
    def gate(self, **changes):
        args = dict(event=event(), env=ENV, tasks=str(TASKS), root=str(ROOT), now=NOW)
        args.update(changes)
        return dispatch.check_gate(**args)

    def test_the_armed_manifest_passes_core_preflight(self):
        identity, spec = self.gate()
        self.assertEqual((identity["digest"], identity["model_requested"], identity["effort_requested"]),
                         (DIGEST, "claude-sonnet-5-6", "medium"))
        self.assertEqual(spec.base_sha, MANIFEST["spec"]["base_sha"])

    def test_the_runbook_shows_the_current_command(self):
        self.assertIn(f"/dispatch {TASK} {DIGEST}\n", (ROOT / "docs/dispatch.md").read_text())

    def test_approval_is_bound_to_digest_and_time(self):
        for reason, changes in (
                ("not_armed", dict(env=dict(ENV, ARMED_DIGEST=""))),
                ("not_armed", dict(env=dict(ENV, ARMED_DIGEST="0" * 64))),
                ("digest", dict(env=dict(ENV, ARMED_DIGEST="0" * 64), event=event(f"/dispatch {TASK} " + "0" * 64))),
                ("command", dict(event=event(f"/dispatch {TASK} {DIGEST} effort=high"))),
                ("command", dict(event=event(f"/dispatch ../x {DIGEST}"))),
                ("unknown_task", dict(event=event(f"/dispatch other-task {DIGEST}"))),
                ("expired", dict(now=NOW + datetime.timedelta(days=30))),
                ("rerun", dict(env=dict(ENV, GITHUB_RUN_ATTEMPT="2")))):
            with self.subTest(reason=reason):
                self.refused(reason, lambda: self.gate(**changes))

    def test_gate_caps_expiry(self):
        manifest = copy.deepcopy(MANIFEST)
        for days, accepted in ((14, True), (15, False)):
            manifest["expires_at"] = (NOW + datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            with patch.object(dispatch, "load_manifest", return_value=manifest):
                if accepted:
                    self.gate()
                else:
                    self.refused("expiry_too_long", self.gate)

    def test_new_protected_paths_and_new_tests(self):
        for path in ("src/middleware.ts", "next.config.ts", "src/auth/session.ts",
                     "migrations/001.ts", "scripts/deploy.ts", "src/.hidden/x.ts",
                     "src/types/global.d.ts", "src/auth/session.test.ts"):
            manifest = copy.deepcopy(MANIFEST)
            manifest["output_files"] = [path, "tests/new.test.ts"]
            manifest["acceptance"] = {"harness": "node-test", "subjects": [path], "criteria": ["passes"]}
            with self.subTest(path=path):
                self.refused("new_protected_path", dispatch.check_contract, manifest)
        manifest["output_files"] = ["src/feature.ts", "tests/feature.test.ts"]
        manifest["acceptance"]["subjects"] = ["src/feature.ts"]
        dispatch.check_contract(manifest)
        dispatch.check_contract(MANIFEST)
        for name in ("ledger", "critic", "planner"):
            path = "orchestrator/" + name + ".py"
            with self.subTest(path=path):
                manifest = copy.deepcopy(MANIFEST)
                manifest["output_files"] = [path, "tests/orchestrator/test_new.py"]
                manifest["context_files"][path] = "a" * 64
                manifest["update_files"] = {path: "a" * 64}
                self.refused("update_protected_path", dispatch.check_contract, manifest)
                del manifest["update_files"]
                self.refused("new_protected_path", dispatch.check_contract, manifest)

    def test_a_spec_that_policy_routes_elsewhere_is_blocked(self):
        for reason, change in (("policy_requires_another_route", {"traits": ["security"]}),
                               ("policy_requires_another_route", {"complexity": "high"}),
                               ("compiler_blocked", {"budget": dict(MANIFEST["spec"]["budget"], additional_usage_cents=1)})):
            manifest = copy.deepcopy(MANIFEST)
            manifest["spec"].update(change)
            with self.subTest(change=change):
                self.refused(reason, dispatch.preflight, manifest, str(ROOT))

    def test_exclusions_win_over_a_broader_grant(self):
        for excluded in ("orchestrator/private", "orchestrator/private/new.py"):
            manifest = copy.deepcopy(MANIFEST)
            manifest["output_files"] = ["orchestrator/private/new.py", "tests/orchestrator/test_new.py"]
            manifest["spec"].update(allowed_paths=["orchestrator", "tests"], excluded_paths=[excluded])
            with self.subTest(excluded=excluded):
                self.refused("output_excluded", dispatch.preflight, manifest, str(ROOT))
        manifest["spec"]["excluded_paths"] = ["orchestrator/private/other"]
        dispatch.preflight(manifest, str(ROOT))

    def test_silent_answers_fail_the_external_cli_checks(self):
        cases = MANIFEST["acceptance"]["cli"]
        codes = {case["name"]: case["exit"] for case in cases}

        def silent(tree, arguments, timeout):  # right exit code, no diagnostics
            return codes[arguments[-1].split("/")[-1]], "", ""

        with tempfile.TemporaryDirectory() as tree, patch.object(dispatch, "sandbox", silent):
            results = dispatch.check_cli(tree, MANIFEST["acceptance"], tree)
        self.assertEqual({r["name"] for r in results if not r["ok"]}, {"valid", "no-availability", "paid-usage"})

    def test_one_attempt_per_id_and_digest(self):
        def run(number, task=TASK, digest=DIGEST):
            return {"id": number, "display_title": f"orch attempt /dispatch {task} {digest} (comment 5)"}

        def history(runs, accepted=False):
            dispatch.check_history(runs, 100, TASK, DIGEST, lambda number: accepted)

        history([run(100), run(101), run(90, "another", "f" * 64), {"id": 80, "display_title": "orch ignored"}])
        self.refused("already_attempted", history, [run(100), run(90, digest="f" * 64)])  # same ID
        self.refused("already_attempted", history, [run(100), run(90, task="renamed")])  # same digest
        self.refused("already_accepted", history, [run(100), run(90)], True)
        self.refused("history_unclear", history, [])
        self.refused("marker_missing", history, [{"id": 100, "display_title": "Fase"}])


GOOD = {"files": [{"path": "orchestrator/task_preflight.py", "content": "VALUE = 1\n"},
                  {"path": "tests/orchestrator/test_task_preflight.py",
                   "content": "from orchestrator import task_preflight\n"}]}


class WorkflowTests(unittest.TestCase):
    def test_the_inline_arguments_and_schema_parse(self):
        text = (ROOT / ".github/workflows/orch-dispatch.yml").read_text()
        schema = json.loads(re.search(r"--json-schema '(.*)'\n", text).group(1))
        self.assertEqual(list(schema["properties"]), ["files"])
        self.assertEqual(shlex.split(re.search(r"--disallowedTools (.*)\n", text).group(1)),
                         ["mcp__*", "Read(//proc/**)"])
        self.assertEqual(re.findall(r"secrets\.(\w+)", text).count("CLAUDE_CODE_OAUTH_TOKEN"), 1)
        self.assertEqual(set(re.findall(r"secrets\.(\w+)", text)), {"CLAUDE_CODE_OAUTH_TOKEN", "ORCH_APP_PRIVATE_KEY"})
        # The other repository's token is read-only, limited to it and revoked before Claude runs.
        self.assertEqual(re.findall(r"permission-[\w-]+: \w+", text), ["permission-contents: read"] * 2)
        self.assertLess(text.index("-X DELETE installation/token"), text.index("claude-code-action"))
        self.assertNotIn("pull_request:", text)
        self.assertNotIn("schedule:", text)


class ProposalTests(Case):
    def test_paths_shape_and_limits(self):
        def change(index=0, **item):
            proposal = copy.deepcopy(GOOD)
            proposal["files"][index].update(item)
            return proposal

        self.assertEqual(len(dispatch.parse_proposal(GOOD, MANIFEST)), 2)
        for reason, proposal in (
                ("shape", dict(GOOD, run="ls")), ("file_shape", change(mode="100755")),
                ("path_not_allowed", change(path=".github/workflows/x.yml")),
                ("path_not_allowed", change(path="orchestrator/../orchestrator/task_preflight.py")),
                ("path_repeated", {"files": GOOD["files"][:1] * 2}),
                ("file_missing", {"files": GOOD["files"][:1]}),
                ("file_too_large", change(content="#" * 20001 + "\n")),
                ("total_too_large", {"files": [dict(f, content=f["content"] + "#" * 17000 + "\n") for f in GOOD["files"]]}),
                ("content_unprintable_character", change(content="x = 1\r\n")),
                ("content_unprintable_character", change(content="# \u202e\n")),
                ("content_without_final_newline", change(content="x = 1")),
                ("content_shape", change(content=None)),
                ("secret_shaped_content", change(content="KEY = 'sk-abcdefghijklmnopqrstuvwx'\n")),
                ("not_python", change(content="def (:\n")),
                ("test_does_not_import_module", change(1, content="import unittest\n"))):
            with self.subTest(reason=reason):
                self.refused(reason, dispatch.parse_proposal, proposal, MANIFEST)


class EvidenceTests(Case):
    def test_turns_reads_and_claimed_success_are_not_taken_on_trust(self):
        with tempfile.TemporaryDirectory() as view:
            view = os.path.realpath(view)
            context = {}
            for name in MANIFEST["context_files"]:
                os.makedirs(os.path.dirname(os.path.join(view, name)), exist_ok=True)
                Path(view, name).write_text(name)
                context[name] = hashlib.sha256(name.encode()).hexdigest()
            manifest = dict(MANIFEST, context_files=context)
            model = dispatch.MODEL
            trace = [{"type": "system", "subtype": "init", "model": model, "tools": ["Read", "StructuredOutput"],
                      "mcp_servers": [], "permissionMode": "dontAsk", "apiKeySource": "none"}]
            for number, name in enumerate(context):
                path = os.path.join(view, name)
                trace.append({"type": "assistant", "message": {"model": model, "content": [
                    {"type": "tool_use", "id": str(number), "name": "Read", "input": {"file_path": path}}]}})
                trace.append({"type": "user", "tool_use_result": {"file": {"filePath": path}}, "message": {"content": [
                    {"type": "tool_result", "tool_use_id": str(number), "content": "x"}]}})
            trace.append({"type": "rate_limit_event", "rate_limit_info": {
                "status": "allowed", "overageStatus": "rejected", "isUsingOverage": False}})
            trace.append({"type": "result", "subtype": "success", "is_error": False, "num_turns": 9,
                          "permission_denials": [], "modelUsage": {model: {}}, "structured_output": GOOD})
            env = {"GITHUB_RUN_ID": "1", "GITHUB_SHA": "f" * 40, "MODEL": model, "EFFORT": "medium",
                   "CLAUDE_OUTCOME": "success"}

            def failures(messages):
                return dispatch.inspect(messages, env, view, manifest)[0]["failures"]

            self.assertEqual(failures(trace), [])
            over = copy.deepcopy(trace)
            over[-1]["num_turns"] = 17
            self.assertEqual(failures(over), ["turns_unconfirmed"])
            unread = [m for m in trace if m["type"] not in ("assistant", "user")]
            self.assertEqual(failures(unread), ["reads_unconfirmed"])  # a claimed success with no reads
            empty = copy.deepcopy(trace)
            empty[-1]["structured_output"] = {"files": []}
            self.assertEqual(failures(empty), ["proposal_invalid"])


TOY_TEST = """import unittest
from orchestrator import toy


class ToyTests(unittest.TestCase):
    def test_value(self):
        self.assertEqual(toy.VALUE, 1)
"""
TOY = {"acceptance": {"module": "orchestrator.toy", "suite": "tests/orchestrator",
                      "sandbox_paths": ["orchestrator", "tests"], "never_echo": ["SENTINEL"],
                      "cli": [{"name": "ok", "args": [], "input": "x", "exit": 0, "stdout": ["ok"]}]},
       "limits": {"baseline_tests": 1, "min_new_tests": 1}}
FILES = {"orchestrator/toy.py": "VALUE = 1\nif __name__ == '__main__':\n    print('ok')\n",
         "tests/orchestrator/test_toy.py": TOY_TEST}


class IsolationTests(unittest.TestCase):
    def test_updated_module_cannot_pass_by_printing_a_summary_and_exiting(self):
        # Synthetic local fixture only; exercises the actual verification logic
        # without requiring a Docker daemon or executing any generated proposal.
        with tempfile.TemporaryDirectory() as repo:
            base = {"orchestrator/__init__.py": "",
                    "orchestrator/toy.py": "VALUE = 0\n",
                    "tests/orchestrator/test_old.py": "import unittest\nfrom orchestrator import toy\n"
                    "class Old(unittest.TestCase):\n    def test_value(self):\n        self.assertIn(toy.VALUE, (0, 1))\n"}
            for name, content in base.items():
                path = Path(repo, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
            for args in (["init", "-q"], ["add", "."],
                         ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "base"]):
                subprocess.run(["git", "-C", repo, *args], check=True)

            def local(tree, arguments, timeout=60):
                run = subprocess.run([sys.executable, "-B", *arguments], cwd=tree,
                                     capture_output=True, text=True, timeout=timeout)
                return run.returncode, run.stdout, run.stderr

            manifest = copy.deepcopy(TOY)
            manifest["update_files"] = {"orchestrator/toy.py": dispatch.sha256(base["orchestrator/toy.py"].encode())}
            manifest["acceptance"]["cli"] = []
            with patch.object(dispatch, "isolation", return_value=({}, True)), patch.object(dispatch, "sandbox", local):
                self.assertEqual(dispatch.verify_files(repo, manifest, FILES)["status"], "passed")
                forged = "import os, sys\nsys.stderr.write('Ran 1 tests in 0s\\n')\nsys.stderr.flush()\nos._exit(0)\n"
                data = dispatch.verify_files(repo, manifest, dict(FILES, **{"orchestrator/toy.py": forged}))
                self.assertEqual(data["status"], "failed")
                self.assertIsNone(data["existing_tests"]["ran"])

    def test_without_isolation_nothing_generated_runs(self):
        with patch.object(dispatch, "isolation", return_value=(None, False)), \
                patch.object(dispatch, "sandbox") as sandbox, patch.object(dispatch, "export") as export:
            data = dispatch.verify_files("unused", TOY, FILES)
        self.assertEqual(data["status"], "blocked_no_isolation")
        sandbox.assert_not_called()
        export.assert_not_called()


@unittest.skipUnless(shutil.which("docker") and subprocess.run(
    ["docker", "info"], capture_output=True).returncode == 0, "needs a Docker daemon")
class SandboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.repo = cls.temporary.name
        base = {"orchestrator/__init__.py": "",
                "tests/orchestrator/test_old.py": "import unittest\nclass T(unittest.TestCase):\n    def test(self):\n        pass\n"}
        for name, content in base.items():
            os.makedirs(os.path.dirname(os.path.join(cls.repo, name)), exist_ok=True)
            Path(cls.repo, name).write_text(content)
        for command in (["init", "-q"], ["add", "."],
                        ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "base"]):
            subprocess.run(["git", "-C", cls.repo, *command], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def verify(self, **changes):
        return dispatch.verify_files(self.repo, TOY, dict(FILES, **changes))

    def test_the_probe_confirms_the_isolation(self):
        checks, isolated = dispatch.isolation()
        self.assertTrue(isolated, checks)

    def test_a_good_change_passes(self):
        data = self.verify()
        self.assertEqual(data["status"], "passed", data)

    def test_false_results_do_not_pass(self):
        forged = "import os, sys\nsys.stderr.write('Ran 99 tests in 0s')\nos._exit(0)\n"
        vacuous = "import unittest\nclass T(unittest.TestCase):\n    def test(self):\n        pass\n"
        for name, changes in (
                ("new tests never needed the module", {"tests/orchestrator/test_toy.py": vacuous}),
                ("forged output", {"tests/orchestrator/test_toy.py": forged}),
                ("wrong behaviour", {"orchestrator/toy.py": "VALUE = 2\n"}),
                ("echoes the input", {"orchestrator/toy.py": "VALUE = 1\nprint('ok SENTINEL')\n"})):
            with self.subTest(name):
                self.assertEqual(self.verify(**changes)["status"], "failed")

    def test_no_network_and_bounded_output(self):
        with tempfile.TemporaryDirectory() as tree:
            os.chmod(tree, 0o755)
            code, _, err = dispatch.sandbox(tree, ["-c", "import socket; socket.create_connection(('1.1.1.1', 53), 2)"])
            self.assertNotEqual(code, 0)
            self.assertIn("OSError", err)
            code, out, _ = dispatch.sandbox(tree, ["-c", "while True: print('x' * 1000)"], timeout=20)
            self.assertNotEqual(code, 0)
            self.assertLessEqual(len(out), 1 << 20)


if __name__ == "__main__":
    unittest.main()
