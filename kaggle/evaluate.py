"""Run the one synthetic evaluation of this orchestrator on Kaggle Benchmarks, once.

Refuses to start unless the included inference quota can be read and is almost
unused. The task stays private: nothing here publishes it.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

TASK = "orch-subtask-kinds"
SOURCE = Path(__file__).with_name("eval_task_kinds.py")
MODEL = "gemini-3.5-flash-lite"
MAX_DAILY_USED = 2.0  # USD of the 10 included per day


def cli(*arguments, timeout=600):
    """Run the CLI and return its stdout; its own output is shown, never the token."""
    reply = subprocess.run(["kaggle", "benchmarks", *arguments], capture_output=True, text=True, timeout=timeout)
    print(f"$ kaggle benchmarks {' '.join(arguments)} -> exit {reply.returncode}", flush=True)
    print(re.sub(r"KGAT_[0-9A-Fa-f]{32}", "***", reply.stdout + reply.stderr)[:4000], flush=True)
    if reply.returncode:
        raise SystemExit("evaluation stopped: the command failed")
    return reply.stdout


def require_unused():
    """The task on Kaggle is the durable record of the one evaluation: if it exists, stop."""
    reply = subprocess.run(["kaggle", "benchmarks", "tasks", "status", TASK],
                           capture_output=True, text=True, timeout=120)
    if reply.returncode == 0:
        raise SystemExit("evaluation stopped: it already exists; a new one needs a reviewed new task name")
    if f"Task '{TASK}' not found" not in reply.stdout + reply.stderr:
        raise SystemExit("evaluation stopped: cannot tell whether it already ran")


def daily_used(output):
    """Dollars already spent today; anything unreadable stops the evaluation."""
    match = re.search(r"\[.*\]", output, re.S)
    try:
        rows = {str(r["period"]).lower(): float(str(r["used"]).lstrip("$")) for r in json.loads(match.group(0))}
        return rows["daily"]
    except (AttributeError, KeyError, TypeError, ValueError):
        raise SystemExit("evaluation stopped: the quota cannot be read")


def results(directory):
    """The lines and fields that carry the score and the cost; nothing else is echoed."""
    for path in sorted(p for p in Path(directory).rglob("*") if p.is_file()):
        print("FILE", path.relative_to(directory), path.stat().st_size)
        text = path.read_text(encoding="utf-8", errors="replace")
        for line in sorted(set(re.findall(r'EVAL_RESULT \{[^"\\]*(?:\\?"[^"\\]*)*?\}(?=\\n|$|")', text))):
            print(line[:1500])
        if path.name.endswith(".run.json"):
            data = json.loads(text)
            print("RUN", json.dumps({k: data.get(k) for k in ("state", "results", "usage", "modelVersion")})[:1500])


def main():
    require_unused()
    used = daily_used(cli("quota", "--format", "json"))
    if used >= MAX_DAILY_USED:
        raise SystemExit("evaluation stopped: today's quota use is above the budget")
    cli("tasks", "push", TASK, "-f", str(SOURCE), "--wait", "600", "--poll-interval", "10")
    cli("tasks", "run", TASK, "-m", MODEL, "--wait", "600", "--poll-interval", "10", timeout=660)
    cli("tasks", "status", TASK)
    cli("tasks", "download", TASK, "-o", "results")
    results("results")
    print("DAILY_USED_BEFORE", used)
    print("DAILY_USED_AFTER", daily_used(cli("quota", "--format", "json")))


if __name__ == "__main__":
    sys.exit(main())
