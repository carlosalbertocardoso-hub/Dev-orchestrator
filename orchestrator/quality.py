"""One quality report per target: every available evaluator, judged against the profile of the project.

    python3 -m orchestrator.quality TARGET.json [--markdown]

TARGET.json, with paths relative to it; only `project` and `profile` are compulsory:

    {"project": "demo", "profile": "landing", "task": "t-1", "source": "commit or folder it came from",
     "site": "folder", "page": "index.html", "max_bytes": 500000,
     "address": "https://example.test/", "responses": "responses.json", "private": ["/gracias.html"],
     "form": {"fields": {"#email": "ana@example.test", "#terms": true}, "submit": "#send",
              "success": "#thanks", "event": "generate_lead"},
     "headers": "headers.json", "without": ["www.googletagmanager.com"], "code": "pr-quality.json",
     "human": {"privacy.notice": {"status": "pass", "by": "Name", "date": "2026-12-24"}}}

`address` is where the site will be public and turns on the SEO checks; it is never visited. `responses`
holds saved answers, {"https://example.test/": {"status": 200, "headers": {}}}, and `private` the pages that
must stay out of Google. `form` is filled in with those invented values; inside it, `consent` can name the
button that accepts cookies. `without` names the outside hosts whose scripts the copy of a public page lacks,
such as a visit counter: the page is judged without them, and the report says so. `code` is the saved output of `orchestrator.pr_quality`. Whatever the profile demands and nobody
checked is `unknown`, so it never passes in silence. A failure is never offset by anything else.
Exit code: 0 pass, 1 fail, 3 unknown, 2 refused.
"""

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

from . import accessibility, browser, conversion, html_basics, http_headers, page_speed, quality_gate, quality_report, seo

_CODE = ("code.tests", "code.secrets", "code.diff_read", "code.review")
_WEB = (*_CODE, *accessibility.IDS, "headers.hsts", "headers.nosniff", "headers.csp", "perf.lcp", "perf.cls",
        "seo.indexable", "seo.canonical", "cro.form_works", "analytics.no_personal_data",
        "analytics.consent", "privacy.notice")
_APP = (*_WEB, "a11y.keyboard", "sec.auth", "ops.backups", "ops.errors")
# The least that must pass. What has no evaluator yet stays here: hiding the gap would be a false pass.
PROFILES = {
    "module": _CODE,
    "landing": _WEB,
    "app": _APP,
    "health_landing": (*_WEB, "content.professional_review"),
    "health_app": (*_APP, "content.professional_review"),
}
# Only these accept a person's word. An automatic result can never be replaced by one.
HUMAN = ("a11y.keyboard", "ux.task", "brand.identity", "content.sources", "content.professional_review",
         "privacy.notice", "privacy.consent", "sec.auth", "ops.backups", "ops.errors")
_KEYS = {"project", "profile", "task", "source", "site", "page", "max_bytes", "address", "responses", "private", "form",
         "headers", "without", "code", "human"}


def _no_repeats(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("repeated_key")
    return result


def _json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_no_repeats)


def _text(value):
    return type(value) is str and bool(value.strip())


def validate(target):
    if type(target) is not dict or not {"project", "profile"} <= set(target) <= _KEYS:
        raise ValueError("target_keys")
    if not all(_text(target[k]) for k in _KEYS - {"max_bytes", "human", "private", "form", "without"} if k in target):
        raise ValueError("target_texts")
    if target["profile"] not in PROFILES:
        raise ValueError("unknown_profile")
    if "site" not in target and {"page", "max_bytes", "address", "form", "without"} & set(target):
        raise ValueError("page_without_site")
    if "address" in target:
        seo.address(target["address"])
    elif {"responses", "private"} & set(target):
        raise ValueError("seo_without_address")
    private = target.get("private", [])
    if type(private) is not list or not all(map(_text, private)):
        raise ValueError("private")
    without = target.get("without", [])
    if type(without) is not list or not all(type(h) is str and re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*", h)
                                            for h in without):
        raise ValueError("without")
    size = target.get("max_bytes")
    if "max_bytes" in target and (type(size) is not int or size <= 0):
        raise ValueError("max_bytes")
    if "form" in target:
        conversion.validate(target["form"])
    human = target.get("human", {})
    if type(human) is not dict:
        raise ValueError("human")
    for check, entry in human.items():
        if check not in HUMAN:
            raise ValueError("not_a_human_check")
        if type(entry) is not dict or set(entry) != {"status", "by", "date"} or not _text(entry["by"]) \
                or entry["status"] not in ("pass", "fail"):
            raise ValueError("human_entry")
        datetime.date.fromisoformat(entry["date"])


def _written(site, page):
    """The page as it was written, before any script runs: what a simple crawler reads."""
    if page not in site:
        raise ValueError("page_not_in_site")
    try:
        return html_basics.check(site[page].decode("utf-8"))
    except ValueError:  # another encoding, or too long to read with certainty
        return [{**check, "status": "unknown"} for check in html_basics.check("")]


def _responses(data):
    if type(data) is not dict or not all(
            type(r) is dict and set(r) == {"status", "headers"} and type(r["status"]) is int and type(r["headers"]) is dict
            and all(type(v) is str for v in r["headers"].values()) for r in data.values()):
        raise ValueError("responses")
    return data


def _web(site, page, max_bytes, search=None, form=None, without=()):
    """Every browser evaluator over one browser; `search` holds the arguments of the SEO checks."""
    if page not in site:
        raise ValueError("page_not_in_site")
    try:
        with browser.Browser(site, without=without) as chrome:
            return (accessibility.examine(chrome, page), page_speed.measure(chrome, page, max_bytes),
                    *([seo.examine(chrome, *search)] if search else []),
                    *([conversion.examine(chrome, page, form)] if form else []))
    except browser.Unavailable as error:
        return (accessibility.unavailable(error), page_speed.unavailable(error, max_bytes),
                *([seo.unavailable(error)] if search else []), *([conversion.unavailable(error)] if form else []))


def gather(target, folder):
    """Run what the target allows: (checks as each evaluator gave them, extra information)."""
    checks, extra = [], {"details": {}}
    if "code" in target:
        code = _json(folder / target["code"])
        quality_gate.verdict(code["checks"])  # refuses a malformed report
        if any(not c["id"].startswith("code.") for c in code["checks"]):
            raise ValueError("code_report")
        checks += code["checks"]
        extra["code"] = {"pr": code["pr"], "head": code["head"]}
    if "headers" in target:
        checks += http_headers.check(_json(folder / target["headers"]))
    if "site" in target:
        site, page = browser.read_site(folder / target["site"]), "/" + target.get("page", "index.html").lstrip("/")
        checks += _written(site, page)
        search = None
        if "address" in target:
            responses = _responses(_json(folder / target["responses"])) if "responses" in target else None
            search = (seo.address(target["address"]), responses, target.get("private", []))
        a11y, speed, *rest = _web(site, page, target.get("max_bytes"), search, target.get("form"),
                                  target.get("without", ()))
        for result in (a11y, speed, *rest):
            checks += result["checks"]
            extra["details"].update(result["details"])
        extra["speed"] = {"loads": speed["loads"], "conditions": speed["conditions"]}
    if target.get("without"):
        extra["without"] = sorted(target["without"])
    if target.get("human"):
        checks += [{"id": i, "required": False, "status": e["status"]} for i, e in target["human"].items()]
        extra["human"] = {i: {"by": e["by"], "date": e["date"]} for i, e in target["human"].items()}
    return checks, extra


def judge(target, checks, extra, now):
    """The profile decides what is compulsory; only the review may be waived, by the risk of the change."""
    wanted = PROFILES[target["profile"]]
    final = [{**c, "required": c["required"] if c["id"] == "code.review" else
              c["id"] in wanted or (c["required"] and c["id"].startswith("code."))} for c in checks]
    present = {c["id"] for c in final}
    absent = [i for i in wanted if i not in present]
    final += [{"id": i, "required": True, "status": "unknown"} for i in absent]
    final.sort(key=lambda c: c["id"])
    record = quality_report.report({"project": target["project"], "task": target.get("task", "quality"),
                                    "source": target.get("source", "not stated"), "checks": final}, now)
    return {**record, "profile": target["profile"], "not_evaluated": sorted(absent), **extra}


def evaluate(path, now=None):
    target = _json(path)
    validate(target)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return judge(target, *gather(target, Path(path).resolve().parent), now)


_WORDS = {"pass": "✅ correcto", "fail": "❌ falla", "unknown": "❔ sin comprobar"}


def markdown(report):
    def plain(text):  # project text and page positions must not become formatting
        return "".join(c if c.isalnum() or c in " .,:>()-_%/" else " " for c in str(text))
    lines = [f"# Calidad de {plain(report['project'])}: {_WORDS[report['result']['verdict']]}", "",
             f"Perfil `{report['profile']}`. Origen: {plain(report['source'])}. "
             f"Fecha: {report['timestamp'][:16]} UTC.", "",
             "| Comprobación | Resultado | Obligatoria | Detalle |", "|---|---|---|---|"]
    for check in sorted(report["checks"], key=lambda c: (not c["required"], ("fail", "unknown", "pass").index(c["status"]))):
        i = check["id"]
        note = "nadie lo ha comprobado" if i in report["not_evaluated"] else "; ".join(report["details"].get(i, [])[:3])
        if i in report.get("human", {}):
            note = f"declarado por {report['human'][i]['by']}, {report['human'][i]['date']}"
        lines.append(f"| `{i}` | {_WORDS[check['status']]} | {'sí' if check['required'] else 'aviso'} | {plain(note)} |")
    if report.get("without"):
        lines += ["", f"Copia sin lo que carga de {plain(', '.join(report['without']))}: su efecto no está medido."]
    if "speed" in report:
        lines += ["", "Velocidad medida en laboratorio, no con visitantes reales."]
    if any(c["id"].startswith("a11y.") and c["status"] != "unknown" for c in report["checks"]):
        lines += ["", "Pasar los controles automáticos de accesibilidad no equivale a cumplir WCAG."]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.quality", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("target")
    parser.add_argument("--markdown", action="store_true", help="a report to read instead of JSON")
    args = parser.parse_args(argv)
    try:
        report = evaluate(args.target)
        text = markdown(report) if args.markdown else json.dumps(report, sort_keys=True) + "\n"
    except (ValueError, KeyError, TypeError, OSError, RecursionError):
        # The input may hold private text: name nothing from it.
        print("quality refused", file=sys.stderr)
        return 2
    print(text, end="")
    return {"pass": 0, "fail": 1, "unknown": 3}[report["result"]["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
