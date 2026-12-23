"""Bounded replacements for updates of existing files. Offline."""

import difflib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".github/pilot"))
import dispatch  # noqa: E402

OLD = "a = 1\nb = 2\nc = 3\nb2 = 2\n"
PATH = "orchestrator/thing.py"
# PR #31, verified by run 51280408572: the base it was prepared on and the merged result.
REAL_BASE, REAL_RESULT = "3bfd2e654407a2b4e4f8b6415225c37753418a3c", "88f77afe5fff9fd1ef3d3e5b44b82be3d70a2abe"


def manifest(**changes):
    data = {"output_files": [PATH], "update_files": {PATH: dispatch.sha256(OLD.encode())},
            "edit_format": "replace-v1", "limits": {"max_file_bytes": 16000, "max_total_bytes": 16000},
            "acceptance": {"module": "orchestrator.thing"}}
    data.update(changes)
    return {k: v for k, v in data.items() if v is not None}


def edits(*pairs):
    return {"files": [{"path": PATH, "edits": [{"old": a, "new": b} for a, b in pairs]}]}


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = os.path.realpath(directory.name)
        os.mkdir(os.path.join(self.base, "orchestrator"))
        Path(self.base, PATH).write_text(OLD)

    def expand(self, proposal, data=None):
        return dispatch.expand_edits(proposal, data or manifest(), self.base)

    def refused(self, reason, proposal, data=None):
        with self.assertRaises(dispatch.Refused) as caught:
            self.expand(proposal, data)
        self.assertEqual(str(caught.exception), reason)

    def test_replacements_are_located_in_the_original(self):
        # The second edit's text also appears in the first one's result: order cannot matter.
        result = self.expand(edits(("c = 3\n", "c = 4\n"), ("a = 1\n", "c = 3\n")))
        self.assertEqual(result["files"], [{"path": PATH, "content": "c = 3\nb = 2\nc = 4\nb2 = 2\n"}])
        self.assertEqual(len(dispatch.parse_proposal(result, manifest())), 1)

    def test_anything_unclear_is_refused(self):
        for reason, proposal in (
                ("edit_not_found", edits(("z = 9", "z = 8"))),
                ("edit_ambiguous", edits(("= 2", "= 5"))),
                ("edit_overlap", edits(("a = 1\nb", "x"), ("\nb = 2", "y"))),
                ("edit_overlap", edits(("c = 3", "c = 4"), ("c = 3", "c = 5"))),
                ("edit_without_change", edits(("c = 3", "c = 3"))),
                ("edit_without_change", edits(("", "x"))),
                ("edit_count", edits()),
                ("edit_count", edits(*[("c = 3", "d")] * 21)),
                ("edit_shape", {"files": [{"path": PATH, "edits": [{"old": "c = 3"}]}]}),
                ("edits_not_allowed", {"files": [{"path": "orchestrator/other.py", "edits": []}]}),
                ("update_requires_edits", {"files": [{"path": PATH, "content": "rewritten = True\n"}]}),
                ("update_requires_edits", {"files": [{"path": PATH, "content": "x = 1\n", "edits": []}]})):
            with self.subTest(reason=reason):
                self.refused(reason, proposal)

    def test_the_preimage_is_checked(self):
        Path(self.base, PATH).write_text(OLD + "d = 4\n")
        self.refused("preimage_mismatch", edits(("c = 3", "c = 4")))

    def test_the_result_goes_through_the_same_limits(self):
        for reason, proposal, data in (
                ("not_python", edits(("c = 3", "c = (")), manifest()),
                ("file_too_large", edits(("c = 3", "c = 3" + " " * 90)),
                 manifest(limits={"max_file_bytes": 60, "max_total_bytes": 60})),
                ("secret_shaped_content", edits(("c = 3", "c = 'sk-abcdefghijklmnopqrstuvwx'")), manifest())):
            with self.subTest(reason=reason):
                with self.assertRaises(dispatch.Refused) as caught:
                    dispatch.parse_proposal(self.expand(proposal, data), data)
                self.assertEqual(str(caught.exception), reason)

    def test_a_manifest_without_the_key_keeps_the_old_format(self):
        old = manifest(edit_format=None)
        with self.assertRaises(dispatch.Refused) as caught:
            dispatch.parse_proposal(self.expand(edits(("c = 3", "c = 4")), old), old)
        self.assertEqual(str(caught.exception), "file_shape")
        with self.assertRaises(dispatch.Refused):
            dispatch.check_updates(manifest(update_files=None))


class EvidenceWithEditsTests(unittest.TestCase):
    def test_the_evidence_step_hands_on_whole_files(self):
        with tempfile.TemporaryDirectory() as view:
            view = os.path.realpath(view)
            os.mkdir(os.path.join(view, "orchestrator"))
            path = os.path.join(view, PATH)
            Path(path).write_text(OLD)
            data = manifest(task_id="toy", context_files={PATH: dispatch.sha256(OLD.encode())},
                            spec={"base_sha": "0" * 40, "max_turns": 6})
            model = dispatch.MODEL
            trace = [
                {"type": "system", "subtype": "init", "model": model, "tools": ["Read", "StructuredOutput"],
                 "mcp_servers": [], "permissionMode": "dontAsk", "apiKeySource": "none"},
                {"type": "assistant", "message": {"model": model, "content": [
                    {"type": "tool_use", "id": "1", "name": "Read", "input": {"file_path": path}}]}},
                {"type": "user", "tool_use_result": {"file": {"filePath": path}}, "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "1", "content": "x"}]}},
                {"type": "rate_limit_event", "rate_limit_info": {
                    "status": "allowed", "overageStatus": "rejected", "isUsingOverage": False}},
                {"type": "result", "subtype": "success", "is_error": False, "num_turns": 2,
                 "permission_denials": [], "modelUsage": {model: {}},
                 "structured_output": edits(("c = 3", "c = 4"))}]
            env = {"GITHUB_RUN_ID": "1", "GITHUB_SHA": "f" * 40, "MODEL": model, "EFFORT": "medium",
                   "CLAUDE_OUTCOME": "success"}
            evidence, files = dispatch.inspect(trace, env, view, data)
            self.assertEqual(evidence["failures"], [])
            self.assertEqual(files, {PATH: OLD.replace("c = 3", "c = 4")})
            trace[-1]["structured_output"] = edits(("= 2", "= 5"))
            evidence, files = dispatch.inspect(trace, env, view, data)
            self.assertEqual((evidence["proposal_refused"], files), ("edit_ambiguous", None))


class RecordedChangeTests(unittest.TestCase):
    def test_the_verified_change_of_pr_31_fits_in_a_much_smaller_answer(self):
        def show(commit, path):
            return subprocess.run(["git", "-C", str(ROOT), "show", f"{commit}:{path}"],
                                  capture_output=True, check=True).stdout.decode()

        path = "orchestrator/store.py"
        before, after = show(REAL_BASE, path), show(REAL_RESULT, path)
        old, new = before.splitlines(True), after.splitlines(True)
        groups = difflib.SequenceMatcher(None, old, new, autojunk=False).get_grouped_opcodes(1)
        changes = [{"old": "".join(old[g[0][1]:g[-1][2]]), "new": "".join(new[g[0][3]:g[-1][4]])} for g in groups]
        self.assertEqual(dispatch.replace_exact(before, changes), after)
        whole, partial = (len(json.dumps(x)) for x in (after, changes))
        self.assertLess(partial * 4, whole, (partial, whole))
        print(f"\nstore.py payload: whole {whole} bytes, replacements {partial} bytes")


if __name__ == "__main__":
    unittest.main()
