"""Find the passages of a project's own documents that can answer a question, or abstain.

    python3 -m orchestrator.knowledge "question" FILE...

Lexical (BM25), offline, no model and no cost. It is the retrieval half of an assistant:
whatever writes the answer must quote these passages, and must say it does not know when
there are none. It matches words, not meaning.
"""
import json
import math
import re
import sys
import unicodedata
from collections import Counter

STOPWORDS = frozenset("""a al algo como con cual cuales cuando cuanto cuanta cuantos cuantas de del donde el ella en es esta
este hay la las le lo los me mi no o para pero por que quien se si sin son su sus te tiene tienen un una uno y ya
an and are at be can do does for from how i in is it of on or the to what when where which who with you your""".split())
MIN_COVERAGE = 0.6  # share of the question's words one passage must contain


def singular(word):
    """Crude: "citas" finds "cita" and "cancelaciones" finds "cancelacion"."""
    if len(word) > 3 and word.endswith("s"):
        word = word[:-1]
    return word[:-1] if word.endswith(("one", "dade")) else word


def words(text):
    plain = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
    return [singular(w)
            for w in re.findall(r"[a-z0-9]+", plain) if w not in STOPWORDS]


def passages(documents):
    """Blank lines separate passages. Each keeps its source and number, so it can be cited."""
    for source, text in documents.items():
        blocks = (b.strip() for b in re.split(r"\n\s*\n", text))
        for number, block in enumerate((b for b in blocks if b), 1):
            yield {"source": source, "passage": number, "text": block}


def search(question, documents, limit=3):
    """Best passages first. An empty list means: the documents do not answer this."""
    if not isinstance(question, str) or not isinstance(documents, dict) or limit < 1:
        raise ValueError("question, documents or limit")
    asked = set(words(question))
    found = list(passages(documents))
    counts = [Counter(words(p["text"])) for p in found]
    if not asked or not found:
        return []
    average = sum(sum(c.values()) for c in counts) / len(found) or 1
    rarity = {w: math.log(1 + (len(found) - n + 0.5) / (n + 0.5))
              for w in asked for n in [sum(w in c for c in counts)]}
    scored = []
    for passage, count in zip(found, counts):
        present = asked & set(count)
        if not present or len(present) / len(asked) < MIN_COVERAGE:
            continue
        norm = 1.2 * (0.25 + 0.75 * sum(count.values()) / average)
        score = sum(rarity[w] * count[w] * 2.2 / (count[w] + norm) for w in present)
        scored.append(dict(passage, score=round(score, 3)))
    return sorted(scored, key=lambda p: (-p["score"], p["source"], p["passage"]))[:limit]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        documents = {}
        for path in argv[1:]:
            with open(path, encoding="utf-8") as handle:
                documents[path] = handle.read()
    except (OSError, UnicodeError):
        print("knowledge search refused", file=sys.stderr)
        return 2
    found = search(argv[0], documents)
    print(json.dumps({"answerable": bool(found), "passages": found}, ensure_ascii=False))
    return 0 if found else 3


if __name__ == "__main__":
    sys.exit(main())
