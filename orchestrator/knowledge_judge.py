"""Search in two steps: a reranker picks the closest passages and a small model reads them and decides.

No threshold: the model says which passages answer the question, or none. Both models run on this machine behind
llama.cpp servers, so nothing leaves it. Start them with `orchestrator.local_models`; without them it searches by
words and says so.

    python3 -m orchestrator.knowledge_judge "¿Abrís en domingo?" FOLDER
"""

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

from . import knowledge
from .data_contract import require
from .knowledge_rerank import local_scorer

CANDIDATES = 5
PRESELECT = 30  # above this, words choose what the reranker reads: it takes about a second per long passage
LONGEST = 1500  # characters of a passage that the models read; what is returned is whole
PROMPT = """Eres el filtro de un buscador. Te doy una pregunta de un cliente y varios párrafos de un negocio.
Devuelve los números de los párrafos que contestan a la pregunta.

- Un párrafo contesta si de él se saca la respuesta, aunque sea «no» y aunque use otras palabras.
- Si la pregunta puede referirse a varias cosas, incluye el párrafo de cada una.
- Si dos párrafos se contradicen, incluye los dos.
- Si ninguno dice lo que se pregunta, devuelve la lista vacía. Hablar del mismo tema no basta."""


def request_body(question, passages):
    listed = "\n\n".join(f"[{n}] {(p['title'] + chr(10) + p['text']).strip()[:LONGEST]}" for n, p in enumerate(passages, 1))
    schema = {"type": "object", "additionalProperties": False, "required": ["responden"],
              "properties": {"responden": {"type": "array", "maxItems": 3,
                                           "items": {"type": "integer", "minimum": 1, "maximum": len(passages)}}}}
    return {"messages": [{"role": "system", "content": PROMPT},
                         {"role": "user", "content": f"{listed}\n\nPregunta: {question}"}],
            "temperature": 0, "seed": 1, "max_tokens": 64,
            "response_format": {"type": "json_schema", "json_schema": {"name": "filtro", "schema": schema}}}


def read_choice(text, count):
    """The chosen numbers, in the order given and once each. Anything else is refused, never guessed."""
    try:
        chosen = json.loads(text)["responden"]
    except (ValueError, KeyError, TypeError):
        raise ValueError("judge_answer") from None
    require(type(chosen) is list and all(type(n) is int and 1 <= n <= count for n in chosen), "judge_answer")
    return list(dict.fromkeys(chosen))


def local_judge(url):
    require(url.startswith("http://127.0.0.1:"), "judge_url")

    def judge(question, passages):
        request = urllib.request.Request(url.rstrip("/") + "/v1/chat/completions",
                                         json.dumps(request_body(question, passages)).encode(),
                                         {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=600) as answer:
            return read_choice(json.load(answer)["choices"][0]["message"]["content"], len(passages))
    return judge


def closest(question, documents, score):
    passages = list(knowledge.passages(documents))
    if len(passages) > PRESELECT:
        passages = [dict(p, title="") for p in knowledge.search(question, documents, PRESELECT, coverage=0)]
        if not passages:
            return []
    values = score(question, [(p["title"] + "\n" + p["text"]).strip()[:LONGEST] for p in passages])
    require(len(values) == len(passages), "rerank_scores")
    order = sorted(range(len(passages)), key=lambda i: (-values[i], passages[i]["source"], passages[i]["passage"]))
    return [passages[i] for i in order[:CANDIDATES]]


def searcher(score, judge):
    def search(question, documents, limit=3):
        candidates = closest(question, documents, score)
        return [candidates[n - 1] for n in judge(question, candidates)][:limit] if candidates else []
    return search


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rerank", default="http://127.0.0.1:8091")
    parser.add_argument("--judge", default="http://127.0.0.1:8092")
    parser.add_argument("question")
    parser.add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    try:
        documents = {path.name: path.read_text(encoding="utf-8") for path in sorted(args.folder.glob("*.md"))}
        require(bool(documents), "no_documents")
        method = "models"
        try:
            found = searcher(local_scorer(args.rerank), local_judge(args.judge))(args.question, documents)
        except urllib.error.URLError:
            method, found = "words", knowledge.search(args.question, documents)
    except (OSError, ValueError) as error:
        print(f"search refused: {error}", file=sys.stderr)
        return 2
    print(json.dumps({"method": method, "answerable": bool(found), "passages": found}, ensure_ascii=False, indent=1))
    return 0 if found else 3


if __name__ == "__main__":
    sys.exit(main())
