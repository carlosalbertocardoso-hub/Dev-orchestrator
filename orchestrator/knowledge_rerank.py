"""Third try of the internal search: a model that reads the question and each passage together.

The rule is the one of `knowledge_semantic`: the threshold comes from the first battery and the decision from
questions that never adjusted anything. The model runs apart, behind a llama.cpp server with `--reranking`
on this machine only; nothing leaves it.

    python3 -m orchestrator.knowledge_rerank --url http://127.0.0.1:8091
"""

import argparse
import json
import urllib.request

from . import knowledge
from .data_contract import is_number, require
from .knowledge_eval import BATTERY, LIMIT, evaluate, load
from .knowledge_semantic import METHODS, MIN_EXTRA_RIGHT, decide, load_batteries

CONFIRMATION = BATTERY.with_name("knowledge_battery_4.json")
# Fourth try: the three batteries already used now only adjust, and new questions decide.
TUNING = [BATTERY, BATTERY.with_name("knowledge_battery_2.json"), CONFIRMATION]
NEW_CONFIRMATION = BATTERY.with_name("knowledge_battery_5.json")


def local_scorer(url):
    require(url.startswith("http://127.0.0.1:"), "rerank_url")  # only a server on this machine

    def score(question, documents):
        body = json.dumps({"query": question, "documents": documents}).encode()
        request = urllib.request.Request(url.rstrip("/") + "/v1/rerank", body,
                                         {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=600) as answer:
            results = json.load(answer)["results"]
        require(sorted(r["index"] for r in results) == list(range(len(documents))), "rerank_count")
        return [r["relevance_score"] for r in sorted(results, key=lambda r: r["index"])]
    return score


def rank(batteries, score):
    """The same shape as `knowledge_semantic.rank`, with the scores of `score(question, texts)`."""
    ranks = {}
    for battery in batteries:
        documents = battery["documents"]
        passages = list(knowledge.passages(documents))
        texts = [(p["title"] + "\n" + p["text"]).strip() for p in passages]
        for item in battery["questions"]:
            question = item["question"]
            require(question not in ranks, "repeated_question")
            values = score(question, texts)
            require(len(values) == len(texts) and all(map(is_number, values)), "rerank_scores")
            scored = [dict(p, score=value) for p, value in zip(passages, values)]
            scored.sort(key=lambda p: (-p["score"], p["source"], p["passage"]))
            ranks[question] = knowledge.search(question, documents, LIMIT), scored
    return ranks


def calibrate_many(method, batteries, ranks):
    """A threshold that may answer wrong now and then: a false answer costs one right one on top of itself.

    The rule of the third try asked for no false answer at all on the tuning questions, and a model that did
    that stayed silent almost always. Fixed on 2026-12-26, before writing the questions that decide.
    """
    options = {round(p["score"], 3) for b in batteries for q in b["questions"] for p in ranks[q["question"]][1][:LIMIT]}

    def quality(threshold):
        summaries = [evaluate(b, search=method(ranks, threshold))[0] for b in batteries]
        return sum(s["right"] - s["false_answers"] for s in summaries), threshold
    return max(options, key=quality)


def decide_many(tuning, confirmation, ranks):
    """The same bar to adopt as before; only the way of choosing the threshold changes."""
    base, _ = evaluate(confirmation)
    report = {"words": base, "adopt": None}
    passed = []
    for name, method in METHODS.items():
        threshold = calibrate_many(method, tuning, ranks)
        result, details = evaluate(confirmation, search=method(ranks, threshold))
        better = (result["right"] >= base["right"] + MIN_EXTRA_RIGHT
                  and result["false_answers"] <= base["false_answers"])
        report[name] = {"threshold": threshold, "confirmation": result, "passes": better,
                        "wrong": [d["id"] for d in details if not d["right"]]}
        if better:
            passed.append((result["right"], -result["false_answers"], name))
    if passed:
        report["adopt"] = max(passed)[2]
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", required=True)
    args = parser.parse_args(argv)
    tuning = [load(path) for path in TUNING]
    confirmation = load(NEW_CONFIRMATION)
    ranks = rank(tuning + [confirmation], local_scorer(args.url))
    print(json.dumps(decide_many(tuning, confirmation, ranks), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
