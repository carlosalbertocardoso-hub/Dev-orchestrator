"""Runs both suites, several files at a time: the same tests in fewer billed minutes.

    python3 -B .github/run_tests.py [--jobs 2]

Two at a time, one per processor: with four the pages that measure speed gave no answer. Every file has its own
process. It fails if a file fails, runs nothing, or if fewer or more tests ran than the two suites contain.
"""

import argparse
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITES = ("tests/orchestrator", "tests/pilot")
# The slow ones start first; the order changes how long it takes and nothing else.
SLOW = ("test_repository.py", "test_conversion.py", "test_page_speed.py", "test_accessibility.py",
        "test_quality_example.py", "test_executor.py", "test_loop.py")
COUNT = "import sys, unittest; print(unittest.defaultTestLoader.discover(sys.argv[1]).countTestCases())"


def python(root, *arguments):
    return subprocess.run([sys.executable, "-B", *arguments], cwd=root, capture_output=True, text=True)


def run_file(root, suite, name):
    start = time.monotonic()
    reply = python(root, "-m", "unittest", "discover", "-s", suite, "-p", name)
    ran = re.findall(r"^Ran (\d+) tests? in ", reply.stderr, re.M)
    skipped = re.findall(r"^OK \(.*?skipped=(\d+)", reply.stderr, re.M)
    return {"file": f"{suite}/{name}", "ok": reply.returncode == 0 and len(ran) == 1 and int(ran[0]) > 0,
            "ran": int(ran[-1]) if ran else 0, "skipped": int(skipped[-1]) if skipped else 0,
            "seconds": time.monotonic() - start, "output": reply.stdout + reply.stderr}


def main(root=ROOT, suites=SUITES, jobs=2):
    files = [(suite, path.name) for suite in suites for path in sorted(Path(root, suite).glob("test*.py"))]
    files.sort(key=lambda f: SLOW.index(f[1]) if f[1] in SLOW else len(SLOW))
    with ThreadPoolExecutor(jobs) as pool:
        counts = [pool.submit(python, root, "-c", COUNT, suite) for suite in suites]
        results = list(pool.map(lambda f: run_file(root, *f), files))
        counts = [c.result().stdout.strip() for c in counts]
    for result in results:
        if not result["ok"]:
            print(f"--- FAILED {result['file']}\n{result['output']}")
        elif result["skipped"] or result["seconds"] > 5:
            print(f"{result['seconds']:4.0f} s  {result['ran']} tests, {result['skipped']} skipped  {result['file']}")
    ran, expected = sum(r["ran"] for r in results), sum(int(c) if c.isdigit() else 0 for c in counts)
    complete = all(c.isdigit() for c in counts) and ran == expected > 0
    print(f"Ran {ran} of {expected} tests in {len(files)} files, {sum(r['skipped'] for r in results)} skipped")
    if not complete:
        print("Not every test ran, or the suites could not be read")
    return 0 if complete and all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--jobs", type=int, default=2)
    sys.exit(main(jobs=parser.parse_args().jobs))
