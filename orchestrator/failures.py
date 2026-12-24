"""Why a run failed and what may follow, from the fields our own code wrote in its receipt.

    git show origin/dvs-queue:results/ID.txt | python3 -m orchestrator.failures - [--manifest FILE]

Pure and offline. A cause that is not recognised is `unknown`, and `unknown` never leads to a retry.
No text produced by the model or by a test reaches the diagnosis: only numbers, our own codes, case
names of the manifest and IDs of tests that already existed.
"""

import argparse
import json
import re
import sys
from pathlib import Path

from . import ledger

REPAIR, RECOUNT, STOP, STOP_QUEUE = "repair", "recount", "stop", "stop_queue"
# cause: (what may follow, what it means for the owner)
CAUSES = {
    "quota": (STOP_QUEUE, "la cuota no estaba confirmada o hubo uso extra"),
    "environment": (STOP, "el entorno o la conducta del agente no fue la permitida"),
    "infrastructure": (STOP, "no se pudo aislar o preparar la comprobación"),
    "no_verdict": (STOP, "la ejecución terminó sin veredicto"),
    "unknown": (STOP, "el recibo no explica el fallo"),
    "too_large": (STOP, "el encargo no cabe en sus turnos: hay que dividirlo"),
    "base_broken": (STOP, "las pruebas ya fallaban antes del cambio"),
    "miscounted": (RECOUNT, "el encargo contaba mal las pruebas de partida"),
    "contradictory": (STOP, "el programador dice que el encargo se contradice: hay que leerlo y reescribirlo"),
    "proposal_invalid": (REPAIR, "la respuesta no tenía la forma o el tamaño pedidos"),
    "old_tests_changed": (REPAIR, "el cambio rompe pruebas que ya existían"),
    "new_test_failed": (REPAIR, "fallan las pruebas nuevas"),
    "too_few_tests": (REPAIR, "hay menos pruebas nuevas de las pedidas"),
    "vacuous_tests": (REPAIR, "las pruebas nuevas pasan sin el cambio"),
    "external_case_failed": (REPAIR, "falla un caso externo: puede ser el código o el criterio"),
}
# Causes that judge the answer, not the machine: in a measurement they are a result.
ANSWERED = {"contradictory", *(cause for cause, (action, _) in CAUSES.items() if action == REPAIR)}
QUOTA = {"quota_unconfirmed", "extra_usage"}
ENVIRONMENT = {"trace_invalid", "claude_step_failed", "init_unconfirmed", "no_successful_result", "model_not_exact",
               "permission_mode_unconfirmed", "mcp_unconfirmed", "tools_not_allowed", "read_out_of_scope",
               "reads_unconfirmed", "read_result_invalid", "permission_denied_or_unknown", "auth_unconfirmed",
               "view_changed"}
# What a session cut at its turn limit also reports; anything else beside it is a different problem.
CUT_SHORT = {"turns_unconfirmed", "no_successful_result", "claude_step_failed", "proposal_invalid"}
CODE = re.compile(r"[a-z][a-z_]{0,39}")
CASE = re.compile(r"[A-Za-z0-9_-]{1,60}")
TEST_ID = re.compile(r"test_[A-Za-z0-9_]{1,60}\.[A-Za-z0-9_]{1,60}\.test_[A-Za-z0-9_]{1,80}")
MAX_ITEMS = 10


def reports(text):
    """The last evidence and verification of one receipt, as `ledger.parse` accepts them."""
    ledger.parse(text)  # refuses contradictions and records of another run
    found = {}
    for match in filter(None, map(ledger.LINE.match, text.splitlines())):
        found[match.group(1)] = json.loads(match.group(2))
    return found.get("PILOT_EVIDENCE") or {}, found.get("PILOT_VERIFICATION") or {}


def _number(value):
    return value if type(value) is int else None


def _names(values, form):
    return sorted({v for v in values if type(v) is str and form.fullmatch(v)})[:MAX_ITEMS]


def _before_verification(evidence, max_turns):
    """Causes in the agent's session, or [] when it ended well."""
    failures = set(evidence.get("failures") or ())
    if evidence.get("using_overage") is True or failures & QUOTA:
        return ["quota"]
    if not failures:
        return [] if evidence.get("result") == "passed" else ["no_verdict"]
    turns = _number(evidence.get("num_turns"))
    if "turns_unconfirmed" in failures and failures <= CUT_SHORT and turns and max_turns and turns >= max_turns:
        return ["too_large"]
    if failures == {"proposal_invalid"}:
        return ["contradictory" if evidence.get("proposal_refused") == "contradiction_claimed" else "proposal_invalid"]
    return ["environment"] if failures & ENVIRONMENT else ["unknown"]


def _in_verification(check, limits):
    """Every cause that the checks show, the most basic first."""
    status = check.get("status")
    if type(status) is str and status.startswith("blocked_"):
        return ["infrastructure"]
    if status != "failed" or "base_tests" not in check:
        return ["unknown"]
    base, new = check["base_tests"], check.get("new_tests") or []
    if base.get("exit_code") != 0 or base.get("ran") is None:
        return ["base_broken"]
    if limits.get("baseline_tests") not in (None, base["ran"]):
        return ["miscounted"]
    causes = []
    if check.get("existing_tests") != base:
        causes.append("old_tests_changed")
    if any(t.get("exit_code") != 0 for t in new):
        causes.append("new_test_failed")
    elif any((t.get("ran") or 0) < limits.get("min_new_tests", 0) for t in new):
        causes.append("too_few_tests")
    if check.get("new_tests_need_module") is False:
        causes.append("vacuous_tests")
    if any(c.get("ok") is not True for c in check.get("cli") or []):
        causes.append("external_case_failed")
    return causes or ["unknown"]


def classify(text, manifest=None):
    """The diagnosis of one failed receipt; ValueError if it is verified or cannot be read."""
    if ledger.parse(text)["state"] == "verified":
        raise ValueError("the receipt is verified")
    evidence, check = reports(text)
    try:
        limits, spec = (manifest or {}).get("limits") or {}, (manifest or {}).get("spec") or {}
        causes = _before_verification(evidence, spec.get("max_turns"))
        if not causes:
            causes = _in_verification(check, limits) if check else ["no_verdict"]
        base, existing = check.get("base_tests") or {}, check.get("existing_tests") or {}
        new, cases = check.get("new_tests") or [], check.get("cli") or []
        first = next((t for t in new if t.get("exit_code") != 0), new[0] if new else {})
        refused = evidence.get("proposal_refused")
        facts = {
            "proposal_refused": refused if type(refused) is str and CODE.fullmatch(refused) else None,
            "num_turns": _number(evidence.get("num_turns")),
            "base_tests": _number(base.get("ran")), "tests_run": _number(first.get("ran")),
            "exit_code": _number(first.get("exit_code")),
            "failed_cli_cases": [{"name": c["name"], "expected_exit": _number(c.get("expected")),
                                  "exit_code": _number(c.get("exit_code"))} for c in cases
                                 if c.get("ok") is not True and CASE.fullmatch(str(c.get("name")))][:MAX_ITEMS],
            # Tests of the untouched base that did not finish with the change in place.
            "missing_test_ids": _names(set(base.get("ids") or ()) - set(existing.get("ids") or ()), TEST_ID)
            if check else [],
        }
    except (AttributeError, KeyError, TypeError):  # a receipt with another shape proves nothing
        causes, facts = ["unknown"], {}
    return {"cause": causes[0], "causes": causes, "action": CAUSES[causes[0]][0],
            "facts": {k: v for k, v in facts.items() if v not in (None, [])}}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.failures", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("receipt", help="file, or - for stdin")
    parser.add_argument("--manifest", help="the task, to tell a bad count or a turn limit apart")
    args = parser.parse_args(argv)
    try:
        text = sys.stdin.read() if args.receipt == "-" else Path(args.receipt).read_text(encoding="utf-8")
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8")) if args.manifest else None
        print(json.dumps(classify(text, manifest), indent=2))
    except (OSError, ValueError, KeyError) as error:
        print(f"diagnosis refused: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
