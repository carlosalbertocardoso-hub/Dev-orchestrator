"""A brake on copied code: the copies that exist are listed, and no new one gets in."""
import glob
import unittest
from pathlib import Path

from orchestrator import duplicates

ROOT = Path(__file__).resolve().parents[2]
# Copies that already existed on 2027-01-01. This list only gets shorter.
KNOWN = (
    {
        "claims:_unique_object",
        "http_headers:_unique_object",
        "quality_gate:_unique_object",
        "task_preflight:_unique_object",
    },
    {
        "experience:_unique_object",
        "funnel:_unique_object",
        "ledger_experience:_unique_object",
        "priority:_unique_object",
        "queue_times:_unique",
        "unit_economics:_unique_object",
    },
    {
        "improve:save",
        "modelscope:save",
        "novelties:save",
        "radar:save",
    },
)


class RepeatedCodeTests(unittest.TestCase):
    def test_no_new_copy_of_a_function(self):
        sources = {
            Path(path).stem: Path(path).read_text(encoding="utf-8")
            for path in glob.glob(str(ROOT / "orchestrator" / "*.py"))
        }
        new = [
            group for group in duplicates.find(sources)["groups"]
            if not any(set(group) <= known for known in KNOWN)
        ]
        self.assertEqual(new, [], "import the existing function instead of copying it")


if __name__ == "__main__":
    unittest.main()
