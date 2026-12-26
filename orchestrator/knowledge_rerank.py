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
from .knowledge_eval import BATTERY, LIMIT
from .knowledge_semantic import decide, load_batteries

CONFIRMATION = BATTERY.with_name("knowledge_battery_4.json")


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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", required=True)
    args = parser.parse_args(argv)
    batteries = load_batteries(CONFIRMATION)
    print(json.dumps(decide(batteries, rank(batteries, local_scorer(args.url))), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
