import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / ".github/pilot")]
import dispatch  # noqa: E402
from orchestrator import pr_quality  # noqa: E402


class SensitivePathsTest(unittest.TestCase):
    def test_the_gate_covers_every_file_the_executor_protects(self):
        files = [str(p.relative_to(ROOT)) for folder in ("orchestrator", "docs", "kaggle", "executor", ".github")
                 for p in (ROOT / folder).rglob("*") if p.is_file() and "__pycache__" not in p.parts]
        protected = [p for p in files if dispatch.PROTECTED_CODE.search(p)]
        self.assertGreater(len(protected), 10)
        self.assertEqual([p for p in protected if not pr_quality._SENSITIVE.search(p)], [])


if __name__ == "__main__":
    unittest.main()
