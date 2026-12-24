"""Laboratory speed of one local page: several loads on a simulated modest phone.

    python3 -m orchestrator.page_speed FOLDER [--page index.html] [--max-bytes N] [--runs 3]

It is a laboratory: served from this machine with a fixed slow connection and processor, never real
visitors. A threshold passes or fails only when every load agrees; otherwise it is `unknown`. The
response to a click (INP) needs real use, so it is always `unknown`.
"""

import argparse
import json
import sys

from . import browser

# The usual "good" limits; the owner may set others per project.
LCP_MS, CLS = 2500, 0.1
# A modest phone on a slow 4G connection.
SLOW = {"cpu": 4, "latency_ms": 150, "bytes_per_second": 200_000}
RUNS, MAX_RUNS, QUIET = 3, 9, 1.0
# `hadRecentInput` is ignored on purpose. Nobody touches this page, but setting the phone's screen size makes
# Chrome mark every shift of the first half second as caused by the visitor, and those are the usual ones.
_WATCH = """(() => {
  const seen = window.__dvsSpeed = {lcp: null, shifts: []};
  new PerformanceObserver(l => { for (const e of l.getEntries()) seen.lcp = e.startTime; })
    .observe({type: 'largest-contentful-paint', buffered: true});
  new PerformanceObserver(l => { for (const e of l.getEntries()) seen.shifts.push([e.startTime, e.value]); })
    .observe({type: 'layout-shift', buffered: true});
})()"""


def shift_score(shifts):
    """CLS: the worst burst of shifts, at most 1 s apart and 5 s long."""
    worst = total = 0.0
    start = last = None
    for when, value in sorted(shifts):
        if start is None or when - last >= 1000 or when - start >= 5000:
            start, total = when, 0.0
        last, total = when, total + value
        worst = max(worst, total)
    return worst


def judge(values, limit):
    if not values or None in values or limit is None:
        return "unknown"
    good = [value <= limit for value in values]
    return "pass" if all(good) else "unknown" if any(good) else "fail"


def _load(chrome, page):
    view = chrome.open(page, browser.MOBILE, _WATCH, SLOW)
    view.settle(QUIET)
    missing = view.incomplete()
    if missing:
        raise browser.Unavailable(f"{missing} resources outside the folder or missing")
    if view.moved():
        raise browser.Unavailable("the page went elsewhere")
    seen = view.evaluate("window.__dvsSpeed")
    size = int(sum(request["bytes"] for request in view.http()))
    view.close()
    return {"lcp_ms": None if seen["lcp"] is None else round(seen["lcp"]),
            "cls": round(shift_score(seen["shifts"]), 4), "bytes": size}


def measure(chrome, page, max_bytes=None, runs=RUNS):
    """{"checks", "loads", "conditions", "details"}; one bad load makes the whole measure unknown."""
    loads = []
    try:
        loads = [_load(chrome, page) for _ in range(runs)]
    except browser.Unavailable as error:
        return unavailable(error, max_bytes)
    return _report(loads, max_bytes)


def _report(loads, max_bytes, problem=None):
    column = {key: [load[key] for load in loads] for key in ("lcp_ms", "cls", "bytes")}
    checks = [
        {"id": "perf.lcp", "required": True, "status": judge(column["lcp_ms"], LCP_MS)},
        {"id": "perf.cls", "required": True, "status": judge(column["cls"], CLS)},
        {"id": "perf.weight", "required": False, "status": judge(column["bytes"], max_bytes)},
        {"id": "perf.inp", "required": False, "status": "unknown"},
    ]
    details = {"perf.inp": ["needs real use"]}
    if problem:
        details.update({check["id"]: [problem] for check in checks[:3]})
    elif max_bytes is None:
        details["perf.weight"] = ["no limit given"]
    return {"checks": checks, "loads": loads, "details": details,
            "conditions": {"kind": "laboratory", "screen": [browser.MOBILE["width"], browser.MOBILE["height"]],
                           "limits": {"lcp_ms": LCP_MS, "cls": CLS, "bytes": max_bytes}, **SLOW}}


def unavailable(error, max_bytes=None):
    return _report([], max_bytes, str(error))


def audit(site, page="/index.html", max_bytes=None, runs=RUNS):
    if page not in site:
        raise ValueError("page_not_in_site")
    if type(runs) is not int or not 1 < runs <= MAX_RUNS:
        raise ValueError("runs")  # a single load says nothing about how stable the number is
    if max_bytes is not None and (type(max_bytes) is not int or max_bytes <= 0):
        raise ValueError("max_bytes")
    try:
        with browser.Browser(site) as chrome:
            return measure(chrome, page, max_bytes, runs)
    except browser.Unavailable as error:
        return unavailable(error, max_bytes)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.page_speed", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("--page", default="index.html")
    parser.add_argument("--max-bytes", type=int)
    parser.add_argument("--runs", type=int, default=RUNS)
    args = parser.parse_args(argv)
    try:
        result = audit(browser.read_site(args.folder), "/" + args.page.lstrip("/"), args.max_bytes, args.runs)
    except (ValueError, OSError):
        print("page speed refused", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
