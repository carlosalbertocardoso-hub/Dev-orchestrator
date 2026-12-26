"""Compare the search by words with one by meaning, using vectors that were computed elsewhere.

Everything that decides is here, without a model: the notebook only turns the texts of `texts()` into vectors.
The rule was written before seeing any vector. The threshold comes from the first battery and the decision
from the second one, whose questions never adjusted anything.
"""

import math

from . import knowledge
from .data_contract import is_number, require
from .knowledge_eval import BATTERY, LIMIT, evaluate, load

CONFIRMATION = BATTERY.with_name("knowledge_battery_2.json")
MIN_EXTRA_RIGHT = 4  # of 30: with fewer, a heavier search is not worth it


def load_batteries(confirmation=CONFIRMATION):
    return load(BATTERY), load(confirmation)


def passage_text(passage):
    """E5 models need to know which text is a question and which one a passage."""
    return "passage: " + (passage["title"] + "\n" + passage["text"]).strip()


def query_text(question):
    return "query: " + question


def texts(batteries):
    """Every text that needs a vector, without repetitions and always in the same order."""
    wanted = [passage_text(p) for b in batteries for p in knowledge.passages(b["documents"])]
    wanted += [query_text(q["question"]) for b in batteries for q in b["questions"]]
    return list(dict.fromkeys(wanted))


def read_vectors(wanted, rows):
    """{text: unit vector}. Anything missing, crooked or not normalized is refused."""
    require(type(rows) is list and len(rows) == len(wanted), "vectors_count")
    size = len(rows[0]) if type(rows[0]) is list else 0
    require(size >= 2, "vectors_size")
    for row in rows:
        require(type(row) is list and len(row) == size and all(map(is_number, row)), "vectors_size")
        require(abs(math.sqrt(sum(x * x for x in row)) - 1) < 1e-3, "vectors_not_normalized")
    require(len({tuple(row) for row in rows}) > 1, "vectors_all_equal")
    return dict(zip(wanted, rows))


def rank(batteries, vectors):
    """{question: (what the search by words finds, every passage from the closest in meaning)}."""
    ranks = {}
    for battery in batteries:
        documents = battery["documents"]
        for item in battery["questions"]:
            question = item["question"]
            require(question not in ranks, "repeated_question")
            asked = vectors[query_text(question)]
            scored = [dict(p, score=sum(a * b for a, b in zip(asked, vectors[passage_text(p)])))
                      for p in knowledge.passages(documents)]
            scored.sort(key=lambda p: (-p["score"], p["source"], p["passage"]))
            ranks[question] = knowledge.search(question, documents, LIMIT), scored
    return ranks


def by_meaning(ranks, threshold):
    return lambda question, _, limit=LIMIT: [p for p in ranks[question][1][:limit] if p["score"] >= threshold]


def words_then_meaning(ranks, threshold):
    meaning = by_meaning(ranks, threshold)
    return lambda question, documents, limit=LIMIT: ranks[question][0][:limit] or meaning(question, documents, limit)


METHODS = {"meaning": by_meaning, "words_then_meaning": words_then_meaning}


def calibrate(method, battery, ranks):
    """The threshold with most right answers among those with fewest false ones; on a tie, the strictest."""
    # Only the first LIMIT passages of each question can change a result. The last option answers nothing.
    options = {round(p["score"], 3) for q in battery["questions"] for p in ranks[q["question"]][1][:LIMIT]}
    options.add(round(max(options) + 0.002, 3))

    def quality(threshold):
        summary, _ = evaluate(battery, search=method(ranks, threshold))
        return -summary["false_answers"], summary["right"], threshold
    return max(options, key=quality)


def compare(batteries, vectors):
    return decide(batteries, rank(batteries, vectors))


def decide(batteries, ranks):
    """Apply the rule to the ranking of any model: tune on the first battery, decide on the second."""
    first, second = batteries
    base, _ = evaluate(second)
    report = {"rule": {"min_extra_right": MIN_EXTRA_RIGHT, "false_answers": "never more than the search by words"},
              "words": {"calibration": evaluate(first)[0], "confirmation": base}, "adopt": None}
    passed = []
    for name, method in METHODS.items():
        threshold = calibrate(method, first, ranks)
        search = method(ranks, threshold)
        result, details = evaluate(second, search=search)
        better = (result["right"] >= base["right"] + MIN_EXTRA_RIGHT
                  and result["false_answers"] <= base["false_answers"])
        report[name] = {"threshold": threshold, "calibration": evaluate(first, search=search)[0],
                        "confirmation": result, "passes": better, "wrong": [d["id"] for d in details if not d["right"]]}
        if better:
            passed.append((result["right"], -result["false_answers"], name))
    if passed:
        report["adopt"] = max(passed)[2]
    return report
