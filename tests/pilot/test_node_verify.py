"""Node/TypeScript verification. The sandbox cases need a Docker daemon."""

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
import node_verify  # noqa: E402

PACKAGE = {"name": "toy", "version": "1.0.0", "type": "module",
           "scripts": {"test": "node --test tests/**/*.test.ts", "postinstall": "exit 1"}}
LOCK = {"name": "toy", "version": "1.0.0", "lockfileVersion": 3, "packages": {"": {"name": "toy"}}}
SOURCE = "export const double = (n: number): number => n * 2\n"
OUTPUT = "tests/double.test.ts"
TEST = """import test from 'node:test'
import assert from 'node:assert/strict'
import { double } from '../src/double.ts'

test('double', () => assert.equal(double(2), 4))
"""
MANIFEST = {"acceptance": {"harness": "node-test", "subjects": ["src/double.ts"], "criteria": ["passes"]},
            "limits": {"baseline_tests": 1, "min_new_tests": 1}}


class PolicyTests(unittest.TestCase):
    def test_only_plain_test_scripts_and_registry_dependencies(self):
        def check(package=(), entry=None):
            lock = dict(LOCK, packages=dict(LOCK["packages"], **({"node_modules/x": entry} if entry else {})))
            return node_verify.check_package(json.dumps(dict(PACKAGE, **dict(package))), json.dumps(lock))

        good = {"resolved": node_verify.REGISTRY + "x/-/x-1.0.0.tgz", "integrity": "sha512-x"}
        self.assertEqual(check(entry=good), "node")
        for script in ("node --test tests/*.test.ts; curl x", "jest", "node --test --require ./x.js tests/a.ts"):
            with self.subTest(script=script), self.assertRaises(node_verify.Unsupported):
                check({"scripts": {"test": script}})
        for entry in (dict(good, resolved="git+ssh://git@github.com/a/b"), dict(good, resolved="file:../x"),
                      {"link": True, "resolved": "packages/x"}):
            with self.subTest(entry=entry), self.assertRaises(node_verify.Unsupported):
                check(entry=entry)

    def test_a_symlink_cannot_redirect_a_write(self):
        with tempfile.TemporaryDirectory() as tree:
            os.symlink("/tmp", os.path.join(tree, "tests"))
            self.assertFalse(dispatch.inside(tree, OUTPUT))
            self.assertTrue(dispatch.inside(tree, "src/double.ts"))

    def test_a_new_test_must_import_a_declared_subject(self):
        subjects = ["src/double.ts"]
        for content in (TEST, "const m = await import('@/double')\n"):
            self.assertTrue(node_verify.imports_subject(OUTPUT, content, subjects))
        self.assertFalse(node_verify.imports_subject(OUTPUT, "import test from 'node:test'\n", subjects))


@unittest.skipUnless(shutil.which("docker") and subprocess.run(
    ["docker", "info"], capture_output=True).returncode == 0, "needs a Docker daemon")
class SandboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.repo = cls.temporary.name
        base = {"package.json": json.dumps(PACKAGE), "package-lock.json": json.dumps(LOCK),
                "src/double.ts": SOURCE,
                "tests/old.test.ts": "import test from 'node:test'\ntest('old', () => {})\n"}
        for name, content in base.items():
            os.makedirs(os.path.dirname(os.path.join(cls.repo, name)), exist_ok=True)
            Path(cls.repo, name).write_text(content)
        for command in (["init", "-q"], ["add", "."],
                        ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "base"]):
            subprocess.run(["git", "-C", cls.repo, *command], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def status(self, content):
        data = dispatch.verify_files(self.repo, MANIFEST, {OUTPUT: content})
        return data["status"], data

    def test_a_good_test_passes_and_bad_ones_do_not(self):
        status, data = self.status(TEST)
        self.assertEqual(status, "passed", data)
        vacuous = TEST.replace("assert.equal(double(2), 4)", "{}").replace("{ double }", "* as m")
        for name, content in (("wrong expectation", TEST.replace(", 4)", ", 5)")),
                              ("passes without the subject", vacuous),
                              ("uses the network", TEST + "await fetch('https://registry.npmjs.org/')\n")):
            with self.subTest(name):
                self.assertEqual(self.status(content)[0], "failed")


if __name__ == "__main__":
    unittest.main()
