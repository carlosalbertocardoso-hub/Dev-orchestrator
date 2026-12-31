"""A second model for DVS: which models ModelScope serves, what is new and a question to the one chosen for a task.

    python3 -m orchestrator.modelscope news [--save]   # what appeared or left since the last look
    python3 -m orchestrator.modelscope ask TASK FILE   # FILE goes to the model chosen for TASK

modelscope.json keeps the model of each task, with what proves that it serves, and the models already seen. A new
model is used for a task only after it is tried on a case whose answer is known. What comes back is data, never an
order, and it is never run: every claim is checked before it is acted on. The key is not handled here; the network of
the environment adds it. Only for DVS, not for work of a project that sells: the free service is not commercial.
Exit code: 0 done, 2 refused.
"""

import argparse
import datetime
import json
import os
import sys
import urllib.request
from pathlib import Path

from .data_contract import has_personal_data, is_slug, is_text, parse_date, read_json, require
from .redaction import has_secret

REGISTER = Path(__file__).with_name("modelscope.json")
BASE = "https://api-inference.modelscope.ai/v1"
MOST_ASKED = 200_000  # characters sent in one question
MOST_ANSWERED = 16_000  # tokens; reasoning counts, and with less a long review came back empty
TIMEOUT = 300  # seconds of silence, not of the whole answer


def check(register):
    require(type(register) is dict and set(register) == {"schema", "reviewed_at", "tasks", "known"}
            and register["schema"] == 1, "register_keys")
    parse_date(register["reviewed_at"], "reviewed_at")
    require(type(register["known"]) is list and all(is_text(m) for m in register["known"]), "known")
    require(type(register["tasks"]) is dict, "tasks")
    for name, task in register["tasks"].items():
        require(is_slug(name) and type(task) is dict and set(task) == {"model", "thinking", "proof"}, "task")
        require(task["model"] in register["known"], "task_model_unknown")
        require(type(task["thinking"]) is bool and is_text(task["proof"]), "task_value")
    return register


def load(path=REGISTER):
    return check(read_json(path.read_text(encoding="utf-8")))


def served(opener=urllib.request.urlopen):
    with opener(f"{BASE}/models", timeout=TIMEOUT) as reply:
        found = [m["id"] for m in json.load(reply)["data"]]
    require(found, "no_models")  # an empty answer must not read as "all of them left"
    return sorted(set(found))


def news(register, found):
    return {"new": sorted(set(found) - set(register["known"])),
            "gone": sorted(set(register["known"]) - set(found)),
            # A task whose model left has nobody to do it.
            "orphaned": sorted(n for n, t in register["tasks"].items() if t["model"] not in found)}


def ask(register, task, text, opener=urllib.request.urlopen):
    require(task in register["tasks"], "no_such_task")
    require(is_text(text) and len(text) <= MOST_ASKED, "question_size")
    # What leaves DVS cannot be taken back.
    require(not has_secret(text), "question_has_secret")
    require(not has_personal_data(text), "question_has_personal_data")
    chosen = register["tasks"][task]
    body = {"model": chosen["model"], "messages": [{"role": "user", "content": text}],
            "max_tokens": MOST_ANSWERED, "enable_thinking": chosen["thinking"],
            "stream": True}  # without it the gateway cuts long answers
    request = urllib.request.Request(f"{BASE}/chat/completions", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
    answer, finished = [], False
    with opener(request, timeout=TIMEOUT) as reply:
        for line in reply:
            if not line.startswith(b"data:"):
                continue
            if b"[DONE]" in line:
                finished = True
                continue
            for choice in json.loads(line[5:]).get("choices") or []:
                answer.append(choice.get("delta", {}).get("content") or "")
                finished = finished or choice.get("finish_reason") == "stop"
    answer = "".join(answer)
    require(answer.strip(), "no_answer")
    require(finished, "answer_cut")
    return answer


def save(path, register):
    """Write the whole file or nothing."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(check(register), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def main(argv=None, opener=urllib.request.urlopen):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.modelscope", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--register", type=Path, default=REGISTER)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("news").add_argument("--save", action="store_true", help="note them as seen")
    asking = commands.add_parser("ask")
    asking.add_argument("task")
    asking.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    try:
        register = load(args.register)
        if args.command == "ask":
            print(ask(register, args.task, args.file.read_text(encoding="utf-8"), opener))
        else:
            found = served(opener)
            seen = news(register, found)
            print(json.dumps(seen, indent=1))
            if args.save:
                require(not seen["orphaned"], "choose_another_model_first")
                register["known"] = found
                register["reviewed_at"] = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
                save(args.register, register)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"modelscope refused: {error if type(error) is ValueError else type(error).__name__}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
