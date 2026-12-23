"""Controlled updates of existing files, on throwaway repositories. No model or network dispatch."""

import base64
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / ".github/pilot"), str(ROOT)]
import dispatch  # noqa: E402

DOCKER = shutil.which("docker") and subprocess.run(["docker", "info"], capture_output=True).returncode == 0
OLD, NEW = "VALUE = 1\n", "VALUE = 2\n"
MODULE, TEST = "orchestrator/thing.py", "tests/orchestrator/test_thing_value.py"
PY_TEST = """import unittest
from orchestrator import thing
class T(unittest.TestCase):
    def test(self):
        self.assertEqual(thing.VALUE, 2)
"""
BASE = {"orchestrator/__init__.py": "", MODULE: OLD,
        "tests/orchestrator/test_old.py": "import unittest\nclass T(unittest.TestCase):\n    def test(self):\n        pass\n"}


def manifest(**changes):
    data = {"output_files": [MODULE, TEST], "update_files": {MODULE: dispatch.sha256(OLD.encode())},
            "context_files": {MODULE: dispatch.sha256(OLD.encode())},
            "limits": {"max_file_bytes": 1000, "max_total_bytes": 2000, "baseline_tests": 1, "min_new_tests": 1},
            "acceptance": {"module": "orchestrator.thing", "suite": "tests/orchestrator",
                           "sandbox_paths": ["orchestrator", "tests"], "never_echo": [], "cli": []}}
    data.update(changes)
    return data


def repository(directory, files):
    for name, content in files.items():
        os.makedirs(os.path.dirname(os.path.join(directory, name)) or directory, exist_ok=True)
        Path(directory, name).write_text(content)
    for command in (["init", "-q"], ["add", "."], ["commit", "-qm", "base"]):
        git(directory, *command)
    return git(directory, "rev-parse", "HEAD").strip()


def git(directory, *arguments):
    return subprocess.run(["git", "-C", directory, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           *arguments], check=True, capture_output=True, text=True).stdout


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = temporary.name
        self.base = repository(self.repo, BASE)

    def refused(self, reason, call, *args):
        with self.assertRaises(dispatch.Refused) as caught:
            call(*args)
        self.assertEqual(str(caught.exception), reason)


class GateTests(Case):
    def test_an_update_needs_its_own_bound_authorization(self):
        dispatch.check_contract(manifest())
        dispatch.check_base(manifest(), self.repo)
        create_only = manifest()
        del create_only["update_files"]
        self.refused("file_exists", dispatch.check_base, create_only, self.repo)
        other = {MODULE: "0" * 64}
        self.refused("update_preimage_not_in_context", dispatch.check_contract, manifest(update_files=other))
        self.refused("preimage_mismatch", dispatch.check_base,
                     manifest(update_files=other, context_files=other), self.repo)
        self.refused("update_schema", dispatch.check_contract, manifest(update_files={}))
        self.refused("update_schema", dispatch.check_contract, manifest(update_files={"orchestrator/no.py": "0"}))

    def test_tests_configuration_and_infrastructure_are_never_updated(self):
        for path in ("tests/orchestrator/test_old.py", ".github/pilot/dispatch.py", "orchestrator/policies.py",
                     "src/middleware.ts", "src/lib/auth/session.ts", "next.config.ts", "scripts/verify.ts",
                     "src/a.test.ts", "supabase/migrations/x.ts", "setup.py"):
            digest = {path: "0" * 64}
            with self.subTest(path=path):
                self.refused("update_protected_path", dispatch.check_contract,
                             manifest(output_files=[path, "orchestrator/new.py", TEST], update_files=digest, context_files=digest))

    def test_symlinks_and_mode_changes_are_refused(self):
        os.remove(os.path.join(self.repo, MODULE))
        os.symlink("__init__.py", os.path.join(self.repo, MODULE))
        git(self.repo, "add", ".")
        self.refused("update_not_a_regular_file", dispatch.check_base, manifest(), self.repo)

    def test_the_proposal_must_change_the_file(self):
        proposal = {"files": [{"path": MODULE, "content": OLD}, {"path": TEST, "content": PY_TEST}]}
        self.refused("update_without_change", dispatch.parse_proposal, proposal, manifest())


class PublicationTests(Case):
    def setUp(self):
        super().setUp()
        self.manifest = manifest(spec={"base_sha": self.base})
        files = {MODULE: NEW, TEST: PY_TEST}
        raw = dispatch.canonical(files)
        record = {"status": "passed", "digest": "d", "proposal_sha256": dispatch.sha256(raw)}
        self.log = (f"2026-12-23T00:00:00Z PILOT_VERIFICATION {json.dumps(record)}\n"
                    f"2026-12-23T00:00:00Z PILOT_PATCH passed {base64.b64encode(raw).decode()}\n")

    def test_the_command_line_runs_from_anywhere(self):
        raw = json.dumps(self.manifest).encode()
        log = self.log.replace('"digest": "d"', f'"digest": "{dispatch.sha256(raw)}"')
        with tempfile.TemporaryDirectory() as out:
            Path(out, "m.json").write_bytes(raw)
            Path(out, "run.log").write_text(log)
            git(self.repo, "branch", "current")
            reply = subprocess.run([sys.executable, "-B", str(ROOT / ".github/pilot/dispatch.py"), "apply",
                                    self.repo, str(Path(out, "m.json")), str(Path(out, "run.log")), "current"],
                                   capture_output=True, text=True, cwd=out)
        self.assertEqual(reply.returncode, 0, reply.stderr)

    def test_only_the_verified_diff_is_accepted(self):
        git(self.repo, "branch", "current")
        self.assertEqual(dispatch.apply_patch(self.repo, self.manifest, "d", self.log, "current"), [MODULE, TEST])
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "change")
        self.assertEqual(dispatch.check_published(self.repo, self.manifest, "d", self.log, "HEAD"), [MODULE, TEST])
        self.refused("verification_mismatch", dispatch.check_published, self.repo, self.manifest, "e", self.log, "HEAD")
        for reason, path, mode in (("unexpected_change", "orchestrator/__init__.py", None),
                                   ("unexpected_change", MODULE, 0o755), ("blob_mismatch", MODULE, None)):
            with self.subTest(reason=reason, path=path):
                target = Path(self.repo, path)
                if mode:
                    target.chmod(mode)
                else:
                    target.write_text("VALUE = 3\n")
                git(self.repo, "commit", "-qam", "tampered")
                self.refused(reason, dispatch.check_published, self.repo, self.manifest, "d", self.log, "HEAD")
                git(self.repo, "reset", "-q", "--hard", "HEAD~1")

    def test_a_moved_preimage_blocks_publication(self):
        git(self.repo, "checkout", "-qb", "moved")
        Path(self.repo, MODULE).write_text("VALUE = 9\n")
        git(self.repo, "commit", "-qam", "moved")
        git(self.repo, "checkout", "-q", self.base)
        self.refused("preimage_moved", dispatch.apply_patch, self.repo, self.manifest, "d", self.log, "moved")
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")


@unittest.skipUnless(DOCKER, "needs a Docker daemon")
class PythonSandboxTests(Case):
    def test_the_change_is_verified_against_base_and_result(self):
        data = dispatch.verify_files(self.repo, manifest(), {MODULE: NEW, TEST: PY_TEST})
        self.assertEqual(data["status"], "passed", data)
        self.assertEqual(data["base_tests"], {"exit_code": 0, "ran": 1, "ids": ["test_old.T.test"]})
        self.assertEqual(data["existing_tests"], data["base_tests"])
        # A test that also passes on the original proves nothing about the change.
        weak = PY_TEST.replace("assertEqual(thing.VALUE, 2)", "assertTrue(thing.VALUE)")
        data = dispatch.verify_files(self.repo, manifest(), {MODULE: NEW, TEST: weak})
        self.assertEqual(data["status"], "failed", data)


SOURCE = "export const double = (n: number): number => n * 3\n"
FIXED = "export const double = (n: number): number => n * 2\n"
NODE_TEST = """import test from 'node:test'
import assert from 'node:assert/strict'
import { double } from '../src/double.ts'

test('double', () => assert.equal(double(2), 4))
"""


@unittest.skipUnless(DOCKER, "needs a Docker daemon")
class NodeSandboxTests(unittest.TestCase):
    def test_a_fix_passes_only_with_a_test_that_fails_on_the_base(self):
        package = {"name": "toy", "version": "1.0.0", "type": "module",
                   "scripts": {"test": "node --test tests/**/*.test.ts"}}
        lock = {"name": "toy", "version": "1.0.0", "lockfileVersion": 3, "packages": {"": {"name": "toy"}}}
        data = {"update_files": {"src/double.ts": "x"}, "limits": {"baseline_tests": 1, "min_new_tests": 1},
                "acceptance": {"harness": "node-test", "subjects": ["src/double.ts"], "criteria": ["fixed"]}}
        with tempfile.TemporaryDirectory() as repo:
            repository(repo, {"package.json": json.dumps(package), "package-lock.json": json.dumps(lock),
                              "src/double.ts": SOURCE,
                              "tests/old.test.ts": "import test from 'node:test'\ntest('old', () => {})\n"})
            files = {"src/double.ts": FIXED, "tests/double.test.ts": NODE_TEST}
            result = dispatch.verify_files(repo, data, files)
            self.assertEqual(result["status"], "passed", result)
            weak = dict(files, **{"tests/double.test.ts": NODE_TEST.replace(", 4)", ", 4 || 6)").replace(
                "assert.equal(double(2), 4 || 6)", "assert.ok(double(2))")})
            self.assertEqual(dispatch.verify_files(repo, data, weak)["status"], "failed")
            broken = dict(files, **{"src/double.ts": "export const double = (n: number): number => n * 5\n"})
            self.assertEqual(dispatch.verify_files(repo, data, broken)["status"], "failed")


if __name__ == "__main__":
    unittest.main()
