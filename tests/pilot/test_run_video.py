"""The video on a GPU against a simulated Kaggle: no network, no account and no render."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kaggle"))
import run_video  # noqa: E402

base = run_video.base
DENIED = (1, "Cannot access kernel 'me/x' (Permission 'kernels.get' was denied).")
COMPLETE = (0, 'me/x has status "KernelWorkerStatus.COMPLETE"')
RESULT = {"schema": 1, "error": None, "gpu": "Tesla T4", "chrome_gpu": "ok", "seconds": {"with_gpu": 9.0}}


class Kaggle:
    def __init__(self, status, result=RESULT, video=b"\0\0\0\x18ftypisom"):
        self.status, self.result, self.video = list(status), result, video
        self.calls, self.meta, self.push = [], None, ()

    def __call__(self, *arguments):
        self.calls.append(arguments[1])
        if arguments[1] == "view":
            return 0, "- username: me\n"
        if arguments[1] == "status":
            return self.status.pop(0)
        if arguments[1] == "list":
            return 0, "Not found\n"
        folder = Path(arguments[arguments.index("-p") + 1])
        if arguments[1] == "push":
            self.meta, self.push = json.loads((folder / "kernel-metadata.json").read_text()), arguments
            return 0, "Kernel version 1 successfully pushed."
        if "video" in arguments[-1]:
            (folder / "video.mp4").write_bytes(self.video)
        else:
            (folder / "experiment.json").write_text(json.dumps(self.result))
        return 0, ""


def run(kaggle):
    with tempfile.TemporaryDirectory() as folder:
        summary = run_video.execute(Path(folder), kaggle, sleep=lambda _: None, clock=lambda: 0)
        return summary, sorted(p.name for p in Path(folder).iterdir())


class Video(unittest.TestCase):
    def test_it_launches_once_private_with_a_gpu_and_brings_the_video(self):
        kaggle = Kaggle([DENIED, COMPLETE])
        summary, files = run(kaggle)
        self.assertEqual((kaggle.calls.count("push"), summary["gpu"], files),
                         (1, "Tesla T4", ["experiment.json", "video.mp4"]))
        self.assertEqual((kaggle.meta["is_private"], kaggle.meta["enable_gpu"], kaggle.meta["enable_internet"]),
                         (True, True, True))
        self.assertIn("NvidiaTeslaT4", kaggle.push)
        again = Kaggle([COMPLETE, COMPLETE])
        self.assertFalse(run(again)[0]["launched"])
        self.assertNotIn("push", again.calls)

    def test_a_failed_render_or_something_else_than_a_video_is_refused(self):
        for kaggle, code in ((Kaggle([COMPLETE, COMPLETE], {**RESULT, "error": "x"}), "the_render_failed"),
                             (Kaggle([COMPLETE, COMPLETE], video=b"<html></html>"), "not_a_video")):
            with self.assertRaisesRegex(base.ExperimentFailed, code):
                run(kaggle)

    def test_the_notebook_carries_locked_packages_and_no_credential(self):
        text, name = run_video.prepare()
        compile(text, "notebook", "exec")
        self.assertTrue(name.startswith("dvs-video-001-") and len(name) <= 50)
        self.assertIn(run_video.NODE[1], text)
        self.assertNotRegex(text, r"KGAT_|KAGGLE_API_TOKEN")
        self.assertIn("lockfileVersion", text)


if __name__ == "__main__":
    unittest.main()
