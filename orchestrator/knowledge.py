"""Find the passages of a project's own documents that can answer a question, or abstain.

    python3 -m orchestrator.knowledge "question" FILE...

Lexical (BM25), offline, no model and no cost. It is the retrieval half of an assistant:
whatever writes the answer must quote these passages, and must say it does not know when
there are none. It matches words, not meaning.

A document may begin with `---`, `status: current` or `superseded`, `date: YYYY-MM-DD` and `---`. What is
superseded is never offered. Measured with orchestrator.knowledge_eval: see docs/buscador.md.
"""
import json
import math
import re
import sys
import unicodedata
from collections import Counter

STOPWORDS = frozenset("""a al algo como con cual cuales cuando cuanto cuanta cuantos cuantas de del donde el ella en es esta
este hay la las le lo los me mi no o para pero por que quien se si sin son su sus te tiene tienen un una uno y ya
an and are at be can do does for from how i in is it of on or the to what when where which who with you your
puedo puede pueden podeis podemos poder teneis tenemos tener haceis hace hacen hacer hacemos pasa ocurre nos os mis tus
he has ha han hemos soy somos son estoy estan estais cada entre sobre desde hasta muy mas menos otro otra ese esa eso
estos estas fue ser sera""".split())
MIN_COVERAGE = 0.5  # share of the question one passage must cover, where rare words weigh more
UNKNOWN_WEIGHT = 2  # extra weight, against answering, of a word that no document contains
# Longest first. What is left must keep three letters or more.
_ENDINGS = tuple(sorted("""aciones acion iciones icion uciones ucion amientos amiento imientos imiento adores ador
adoras adora aremos eremos iremos abamos ariamos aron ieron ando iendo ados adas idos idas ado ada ido ida amos emos
imos arse erse irse ais eis an en ar er ir as es os is a e o s""".split(), key=len, reverse=True))
_FRONT = re.compile(r"\ufeff?---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)", re.S)
_HEADING = re.compile(r"(#{1,6}) +\S")


def root(word):
    """Crude Spanish: "repara", "reparaciones" and "reparadas" are one word; "hipoteca" and "hipotesis", two."""
    if len(word) < 4 or word.isdigit():
        return word
    return next((word[:-len(e)] for e in _ENDINGS if word.endswith(e) and len(word) - len(e) >= 3), word)


def words(text):
    plain = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
    return [root(w) for w in re.findall(r"[a-z0-9]+", plain) if w not in STOPWORDS]


def front_matter(text):
    """(fields, rest of the document)."""
    match = _FRONT.match(text)
    if not match:
        return {}, text
    pairs = (line.split(":", 1) for line in match.group(1).splitlines() if ":" in line)
    return {name.strip().lower(): value.strip() for name, value in pairs}, text[match.end():]


def passages(documents):
    """Blank lines separate passages, and each one carries its heading: a title alone answers nothing.

    Source and number allow citing it; `date` is the one the document declares, or None.
    """
    for source, text in documents.items():
        fields, body = front_matter(text)
        if fields.get("status", "").lower() == "superseded":
            continue
        title = heading = ""
        number = 0
        blocks = [b.strip() for b in re.split(r"\n\s*\n", body) if b.strip()]
        for block in blocks:
            match = _HEADING.match(block)
            if match:
                heading, _, block = block.partition("\n")
                title = heading if len(match.group(1)) == 1 else title
                if not block.strip():
                    continue
            number += 1
            yield {"source": source, "passage": number, "text": f"{heading}\n\n{block.strip()}".strip(),
                   "title": title, "date": fields.get("date")}


def search(question, documents, limit=3, coverage=MIN_COVERAGE):
    """Best passages first. An empty list means: the documents do not answer this."""
    if not isinstance(question, str) or not isinstance(documents, dict) or limit < 1:
        raise ValueError("question, documents or limit")
    asked = set(words(question))
    found = list(passages(documents))
    # The title of the document says what the passage is about, but it is not part of the quote.
    counts = [Counter(words(p["text"] + " " + p.pop("title"))) for p in found]
    if not asked or not found:
        return []
    average = sum(sum(c.values()) for c in counts) / len(found) or 1
    rarity = {w: math.log(1 + (len(found) - n + 0.5) / (n + 0.5))
              for w in asked for n in [sum(w in c for c in counts)]}
    known = {w for count in counts for w in count}
    total, scored = sum(r * (1 if w in known else UNKNOWN_WEIGHT) for w, r in rarity.items()), []
    for passage, count in zip(found, counts):
        present = asked & set(count)
        if not present or sum(rarity[w] for w in present) / total < coverage:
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
