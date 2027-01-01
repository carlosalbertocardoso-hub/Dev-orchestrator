"""A brake on copied code: the copies that exist are listed, and no new one gets in."""
import glob
import unittest
from pathlib import Path

from orchestrator import duplicates

ROOT = Path(__file__).resolve().parents[2]
# Copies that already existed on 2027-01-01. This list only gets shorter.
KNOWN = (
    {"claims", "http_headers", "quality_gate", "task_preflight"},
    {"experience", "funnel", "ledger_experience", "priority", "queue_times", "unit_economics"},
    {"improve", "modelscope", "novelties", "radar"},
)


class RepeatedCodeTests(unittest.TestCase):
    def test_no_new_copy_of_a_function(self):
        sources = {
            Path(path).stem: Path(path).read_text(encoding="utf-8")
            for path in glob.glob(str(ROOT / "orchestrator" / "*.py"))
        }
        new = [
            group for group in duplicates.find(sources)["groups"]
            if not any({item.split(":")[0] for item in group} <= known for known in KNOWN)
        ]
        self.assertEqual(new, [], "import the existing function instead of copying it")


if __name__ == "__main__":
    unittest.main()
