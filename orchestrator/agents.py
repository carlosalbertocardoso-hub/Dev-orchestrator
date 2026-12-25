"""The agents of this repository: which group they serve, what they may use and how their exam went.

    python3 -m orchestrator.agents

It reads agents.json and .claude/agents, and starts nothing. A written method stays only if it found more than the
same model without it. An agent without a method is only a role with few permissions: it stays if the plain model found
at least half of the known faults. It also names the jobs that repeat and have no agent. Exit code: 0 consistent, 1 not.
"""

import re
import sys
from pathlib import Path

from .data_contract import parse_date, read_json, require

ROOT = Path(__file__).resolve().parents[1]
GROUPS = ("orchestrator", "projects")
MAX_LINES = 30  # long instructions helped less in the studies quoted in docs/agentes.md
# An agent of a session starts no other agent and reaches no connector: the session does, in sight of the owner.
TOOLS = {"Read", "Grep", "Glob", "Bash", "WebFetch", "WebSearch", "Write"}
REPEATS = 2  # times a job was done by hand before an agent is worth proposing
OUTSIDE = {"executor"}  # it lives in the private repository of the executor
_SHA = re.compile(r"[0-9a-f]{64}")


def verdict(exam):
    """'adopt', 'no_advantage' or 'reject', by the rule written before the first exam."""
    with_it, without = exam["with"], exam["without"]
    require(len(with_it) == len(without) >= 2, "exam_runs")
    require(all(type(run[k]) is int and run[k] >= 0 for run in with_it + without for k in ("found", "false_alarms"))
            and all(run["found"] <= exam["key"] for run in with_it + without), "exam_counts")
    gain, noise = (sum(r[k] for r in with_it) - sum(r[k] for r in without) for k in ("found", "false_alarms"))
    if gain < 0 or noise > 1:
        return "reject"
    return "adopt" if gain else "no_advantage"


def plain(exam):
    """Whether the model alone did the job: half of the key found and at most one false alarm per run."""
    verdict(exam)  # the same checks
    runs = exam["without"]
    return (2 * sum(r["found"] for r in runs) >= exam["key"] * len(runs)
            and sum(r["false_alarms"] for r in runs) <= len(runs))


def missing(register):
    """Jobs that repeat, have no agent and wait for nothing: DVS proposes them, the owner does not have to ask."""
    names = {a["name"] for a in register["agents"]} | OUTSIDE
    for job in register["jobs"]:
        require(set(job) == {"id", "group", "text", "seen", "agent", "wait"} and job["group"] in GROUPS, "job_keys")
        require(job["agent"] is None or (job["agent"] in names and job["wait"] is None), "job_agent")
        require(type(job["seen"]) is list and all(parse_date(day) for day in job["seen"]), "job_dates")
    return [job for job in register["jobs"]
            if job["agent"] is None and job["wait"] is None and len(job["seen"]) >= REPEATS]


def load(root=ROOT):
    return read_json((root / "orchestrator/agents.json").read_text(encoding="utf-8"))


def _definition(path):
    """(tools, number of lines) of one agent file."""
    text = path.read_text(encoding="utf-8")
    header = re.match(r"---\n(.*?)\n---\n", text, re.S)
    require(header, "agent_header")
    name = re.search(r"^name: (\S+)$", header.group(1), re.M)
    tools = re.search(r"^tools: (.+)$", header.group(1), re.M)
    require(name and name.group(1) == path.stem, "agent_name")
    require(tools, "agent_without_tools_gets_all")
    return [tool.strip() for tool in tools.group(1).split(",")], len(text.splitlines())


def review(root=ROOT):
    """[{name, group, state, problems}] for every agent registered or defined."""
    registered = {a["name"]: a for a in load(root)["agents"]}
    files = {path.stem: path for path in (root / ".claude/agents").glob("*.md")}
    rows = []
    for name in sorted(set(registered) | set(files)):
        agent, problems, state = registered.get(name), [], "unregistered"
        if agent is None:
            problems.append("not_registered")
        else:
            if agent["group"] not in GROUPS:
                problems.append("group")
            if agent["exam"] is None:
                state = "unexamined"
                if not agent.get("unexamined_because"):
                    problems.append("exam_needed")
            else:
                try:
                    require(_SHA.fullmatch(agent["exam"]["key_sha256"]), "exam_key")
                    state = (verdict(agent["exam"]) if agent["method"] else
                             "role" if plain(agent["exam"]) else "reject")
                except (KeyError, TypeError, ValueError) as error:
                    state = "invalid_exam"
                    problems.append(str(error) if type(error) is ValueError else "exam_shape")
            usable = state in ("adopt", "role", "unexamined")
            if usable != (name in files):
                problems.append("file_missing" if usable else "in_use_without_passing")
            if usable and state != "role" and not (agent["method"] and (root / agent["method"]).is_file()):
                problems.append("method_missing")
        if name in files:
            try:
                tools, lines = _definition(files[name])
            except ValueError as error:
                problems.append(str(error))
            else:
                if not set(tools) <= TOOLS:
                    problems.append("tool_not_allowed")
                if agent and tools != agent["tools"]:
                    problems.append("tools_differ")
                if lines > MAX_LINES:
                    problems.append("too_long")
        rows.append({"name": name, "group": agent and agent["group"], "state": state, "problems": problems})
    return rows


def main():
    rows = review()
    for row in rows:
        print(f"{row['name']:<26}{row['group'] or '-':<14}{row['state']:<14}{', '.join(row['problems']) or 'ok'}")
    for job in missing(load()):
        print(f"proponer agente: {job['text']} (hecho a mano {len(job['seen'])} veces)")
    return int(any(row["problems"] for row in rows))


if __name__ == "__main__":
    sys.exit(main())
