import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]
from orchestrator import toolbox  # noqa: E402


class CopiedMethodsTest(unittest.TestCase):
    """Here and not in tests/orchestrator: the executor's sandbox does not copy docs/."""

    def test_every_method_we_copied_exists_and_ships_its_licence(self):
        copied = [ROOT / e["source"] for e in toolbox.load() if e["source"].startswith("docs/")]
        self.assertEqual({p.name for p in (ROOT / "docs/metodos").glob("*.md")}, {p.name for p in copied})
        for path in copied:
            licences = re.findall(r"\]\((licencias/[^)]+)\)", path.read_text(encoding="utf-8"))
            self.assertTrue(licences, path)
            for name in licences:
                self.assertIn("Copyright", (path.parent / name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
