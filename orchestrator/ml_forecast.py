"""Compare a simple rule with candidate models on weeks that none of them has seen.

    python3 -m orchestrator.ml_forecast EXPERIMENT.json CARD.json ROWS.json [--out FOLDER]

Order: tune on validation, refit on everything before the test, evaluate once. Every forecast uses only
what was known `horizon` weeks before. Same inputs, same report. Python only, no libraries.
Exit code: 0 done, 2 refused.
"""

import argparse
import json
import math
import random
import sys
import time
from hashlib import sha256
from pathlib import Path

from . import ml_contract, ml_data
from .data_contract import is_number, read_json, require

SEGMENTS = 4  # consecutive stretches of the test, to see whether the result holds
BLOCK, RESAMPLES = 4, 1000  # neighbouring weeks resemble each other, so they are resampled together
_MODULES = ("data_contract", "ml_contract", "ml_data", "ml_forecast")
_MODEL = {"schema", "name", "family", "features", "horizon", "season", "parameters", "residuals"}
_PARAMETERS = {"seasonal_naive": set(), "recent_mean": set(), "train_mean": {"mean"},
               "linear": {"ridge", "center", "means", "scales", "weights"}}


def code_fingerprint():
    folder = Path(__file__).parent
    return sha256(b"".join((folder / f"{name}.py").read_bytes() for name in _MODULES)).hexdigest()


# --- models -----------------------------------------------------------------

def _solve(matrix, vector):
    """Gaussian elimination with pivoting; the ridge term keeps the matrix invertible."""
    size = len(vector)
    table = [list(row) + [value] for row, value in zip(matrix, vector)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda r: abs(table[r][column]))
        require(abs(table[pivot][column]) > 1e-12, "cannot_fit")
        table[column], table[pivot] = table[pivot], table[column]
        for row in range(column + 1, size):
            factor = table[row][column] / table[column][column]
            for k in range(column, size + 1):
                table[row][k] -= factor * table[column][k]
    result = [0.0] * size
    for row in reversed(range(size)):
        known = sum(table[row][k] * result[k] for k in range(row + 1, size))
        result[row] = (table[row][size] - known) / table[row][row]
    return result


def _inputs(features, season, week, history):
    """Inputs for one week, or None if any of them is unknown. `history` maps week to value."""
    values = []
    for feature in features:
        lag = ml_contract.lag_of(feature)
        if lag is not None:
            values.append(history.get(week - lag))
        elif feature == "trend":
            values.append(week)
        else:
            angle = 2 * math.pi * week / season
            values.append(math.sin(angle) if feature == "season_sin" else math.cos(angle))
    return None if None in values else values


def _fit_linear(features, season, ridge, weeks, history):
    pairs = [(x, history[w]) for w in weeks
             if history.get(w) is not None and (x := _inputs(features, season, w, history)) is not None]
    require(len(pairs) > len(features) + 1, "not_enough_data_to_fit")
    count, width = len(pairs), len(features)
    means = [sum(x[i] for x, _ in pairs) / count for i in range(width)]
    scales = [math.sqrt(sum((x[i] - means[i]) ** 2 for x, _ in pairs) / count) or 1.0 for i in range(width)]
    center = sum(y for _, y in pairs) / count
    scaled = [[(x[i] - means[i]) / scales[i] for i in range(width)] for x, _ in pairs]
    matrix = [[sum(row[i] * row[j] for row in scaled) + (ridge if i == j else 0) for j in range(width)]
              for i in range(width)]
    vector = [sum(row[i] * (y - center) for row, (_, y) in zip(scaled, pairs)) for i in range(width)]
    weights = _solve(matrix, vector)
    # Rounded so that the saved model is the evaluated one.
    return {"ridge": ridge, "center": round(center, 9), "means": [round(v, 9) for v in means],
            "scales": [round(v, 9) for v in scales], "weights": [round(v, 9) for v in weights]}


def fit(experiment, spec, ridge, weeks, history):
    """A model as plain data: it can be saved, compared and loaded without running anything."""
    family = spec["family"]
    if family == "linear":
        parameters = _fit_linear(experiment["features"], experiment["season"], ridge, weeks, history)
    elif family == "train_mean":
        known = [history[w] for w in weeks if history.get(w) is not None]
        require(known, "not_enough_data_to_fit")
        parameters = {"mean": round(sum(known) / len(known), 9)}
    else:
        parameters = {}
    return {"schema": 1, "name": spec["name"], "family": family,
            "features": experiment["features"] if family == "linear" else [],
            "horizon": experiment["horizon"], "season": experiment["season"], "parameters": parameters,
            "residuals": None}


def check_model(model):
    """A saved model is data from outside: check it before using it."""
    require(type(model) is dict and set(model) == _MODEL and model["schema"] == 1, "model_keys")
    require(type(model["family"]) is str and model["family"] in _PARAMETERS, "model_family")
    features, parameters = model["features"], model["parameters"]
    require(type(parameters) is dict and set(parameters) == _PARAMETERS[model["family"]], "model_parameters")
    require(all(type(model[k]) is int and model[k] > 0 for k in ("horizon", "season"))
            and model["horizon"] <= model["season"], "model_horizon")
    require(type(features) is list and all(type(f) is str for f in features), "model_features")
    for feature in features:
        lag = ml_contract.lag_of(feature)
        require(feature in ml_contract.CALENDAR or (lag is not None and lag >= model["horizon"]), "model_features")
    for name, value in parameters.items():
        many = name in ("means", "scales", "weights")
        values = value if many else [value]
        require(type(values) is list and all(map(is_number, values)) and (not many or len(values) == len(features)),
                "model_parameters")
        require(name != "scales" or all(v > 0 for v in values), "model_parameters")
    width = model["residuals"]
    require(width is None or (is_number(width) and width >= 0), "model_residuals")
    return model


def raw_forecast(model, week, history):
    """The number the model gives for a week, or None if an input is unknown."""
    if model["family"] == "seasonal_naive":
        return history.get(week - model["season"])
    if model["family"] == "recent_mean":  # the last whole season already known when deciding
        last = [history.get(week - model["horizon"] - n) for n in range(model["season"])]
        return None if None in last else sum(last) / len(last)
    if model["family"] == "train_mean":
        return model["parameters"]["mean"]
    inputs, p = _inputs(model["features"], model["season"], week, history), model["parameters"]
    if inputs is None:
        return None
    return p["center"] + sum(w * (x - m) / s for w, x, m, s in zip(p["weights"], inputs, p["means"], p["scales"]))


def predict(model, week, history):
    """Forecast for use: falls back to the same week of last year, and says so.

    `history` maps week to value and may hold nothing later than `horizon` weeks before `week`.
    """
    check_model(model)
    require(type(week) is int and type(history) is dict and len(history) <= ml_contract.MAX_ROWS, "predict_input")
    require(all(type(w) is int and (v is None or is_number(v)) for w, v in history.items()), "predict_input")
    require(all(w <= week - model["horizon"] for w in history), "predict_uses_the_future")
    value, source = raw_forecast(model, week, history), model["name"]
    if value is None or not math.isfinite(value):
        value, source = history.get(week - model["season"]), "fallback_same_week_last_year"
    width = model["residuals"] if source == model["name"] else None
    return {"week": week, "value": value, "source": source if value is not None else None,
            "range": [value - width, value + width] if value is not None and width is not None else None}


# --- evaluation -------------------------------------------------------------

def _errors(model, weeks, history):
    """{week: forecast - reality}, only where both are known."""
    found = {}
    for week in weeks:
        value = raw_forecast(model, week, history)
        if value is not None and history.get(week) is not None:
            found[week] = value - history[week]
    return found


def measure(errors):
    if not errors:
        return {"mae": None, "rmse": None, "bias": None}
    count = len(errors)
    return {"mae": sum(map(abs, errors)) / count, "rmse": math.sqrt(sum(e * e for e in errors) / count),
            "bias": sum(errors) / count}


def _gain(ours, theirs):
    """Share of the reference's error that disappears; None when there is nothing to improve."""
    return None if ours is None or not theirs else 1 - ours / theirs


def _interval(ours, theirs, metric, seed):
    """Range of the gain (90 %) when resampling blocks of neighbouring weeks."""
    count, source, gains = len(ours), random.Random(seed), []
    if count < 2 * BLOCK:
        return None
    for _ in range(RESAMPLES):
        picks = []
        while len(picks) < count:
            start = source.randrange(count - BLOCK + 1)
            picks += range(start, start + BLOCK)
        picks = picks[:count]
        gain = _gain(measure([ours[i] for i in picks])[metric], measure([theirs[i] for i in picks])[metric])
        if gain is not None:
            gains.append(gain)
    if len(gains) < RESAMPLES:
        return None
    gains.sort()
    return [gains[int(0.05 * RESAMPLES)], gains[int(0.95 * RESAMPLES) - 1]]


def _rounded(value):
    if type(value) is float:
        return round(value, 6)
    if type(value) is dict:
        return {k: _rounded(v) for k, v in value.items()}
    return [_rounded(v) for v in value] if type(value) is list else value


def run(experiment, card, rows, champion=None, clock=time.monotonic):
    """(report, models). Nothing in the report says which model to use: that is the registry's decision.

    `champion` is the model in use. It competes as it is, without training, and becomes the reference of
    every gain; without it the reference is the simple rule. If it was trained with weeks of this test it
    plays with advantage, which only makes it harder to replace.
    """
    started = clock()

    def in_time():
        require(clock() - started <= experiment["max_seconds"], "time_limit")
    ml_contract.check_experiment(experiment, card)
    quality = ml_contract.check_rows(card, rows)
    parts, metric = ml_data.split(experiment, rows), experiment["metrics"]["primary"]
    column, target = card["time_column"], card["target"]
    weeks = {name: [row[column] for row in part] for name, part in parts.items()}
    # Rows after the test do not even enter the calculation.
    history = {row[column]: row[target] for part in parts.values() for row in part}
    before_test = {w: v for w, v in history.items() if w < weeks["test"][0]}
    before_validation = {w: v for w, v in before_test.items() if w < weeks["validation"][0]}

    models, tuning = {}, {}
    for spec in experiment["models"]:
        options = []
        for ridge in spec["params"].get("ridge", [None]):
            in_time()
            trial = fit(experiment, spec, ridge, weeks["train"], before_validation)
            errors = list(_errors(trial, weeks["validation"], before_test).values())
            require(errors, "nothing_to_validate")
            options.append((measure(errors)[metric], ridge, sorted(map(abs, errors))))
        # On a tie, the more cautious model: the one with more ridge.
        score, ridge, spread = min(options, key=lambda o: (o[0], -(o[1] or 0)))
        model = fit(experiment, spec, ridge, weeks["train"] + weeks["validation"], before_test)
        model["residuals"] = round(spread[math.ceil(0.8 * len(spread)) - 1], 6)
        models[spec["name"]] = check_model(model)
        tuning[spec["name"]] = [{"ridge": o[1], metric: o[0]} for o in options]

    base = next(m["name"] for m in experiment["models"] if m["role"] == "baseline")
    roles, reference = {m["name"]: m["role"] for m in experiment["models"]}, base
    if champion is not None:
        require(check_model(champion)["horizon"] == experiment["horizon"], "champion_with_other_horizon")
        models["champion"], roles["champion"], tuning["champion"], reference = champion, "champion", [], "champion"

    in_time()
    errors = {name: _errors(model, weeks["test"], history) for name, model in models.items()}
    # Every model is judged on the same weeks, or the comparison would be unfair.
    common = sorted(set.intersection(*(set(e) for e in errors.values())))
    require(common, "nothing_to_evaluate")
    size = math.ceil(len(common) / SEGMENTS)
    stretches = [common[i:i + size] for i in range(0, len(common), size)]
    results = {}
    simple = measure([errors[base][w] for w in common])[metric]
    for name, role in roles.items():
        in_time()
        ours, theirs = [errors[name][w] for w in common], [errors[reference][w] for w in common]
        scores = measure(ours)
        result = {"role": role, "model_sha256": ml_contract.digest(models[name]), "tuning": tuning[name],
                  "test": {k: scores[k] for k in dict.fromkeys([metric, *experiment["metrics"]["secondary"]])},
                  "segments": [{"from": s[0], "to": s[-1], "observations": len(s),
                                metric: measure([errors[name][w] for w in s])[metric]} for s in stretches]}
        if role == "candidate":
            result["gain_over_simple_rule"] = _gain(scores[metric], simple)
            result["gain"] = _gain(scores[metric], measure(theirs)[metric])
            result["gain_90"] = _interval(ours, theirs, metric, experiment["seed"])
        results[name] = result
    in_time()
    report = {"schema": 1, "experiment_sha256": ml_contract.digest(experiment),
              "dataset": {"reference": ml_contract.reference(card), "sha256": card["sha256"],
                          "origin": card["origin"], "license": card["license"], "known_limits": card["known_limits"]},
              "code_sha256": code_fingerprint(), "quality": quality, "baseline": base, "reference": reference,
              "test_observations": len(common), "test_weeks_without_result": len(weeks["test"]) - len(common),
              "results": results, "incremental_cost_eur": 0}
    # The contract is copied untouched: rounding it would change its fingerprint.
    return {**_rounded(report), "experiment": experiment}, models


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.ml_forecast", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("experiment", "card", "rows"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--out", type=Path, help="also write report.json and models.json here")
    args = parser.parse_args(argv)
    try:
        inputs = [read_json(p.read_text(encoding="utf-8")) for p in (args.experiment, args.card, args.rows)]
        report, models = run(*inputs)
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            for name, value in (("report.json", report), ("models.json", models)):
                (args.out / name).write_text(json.dumps(value, indent=1) + "\n", encoding="utf-8")
    except (OSError, ValueError, OverflowError) as error:
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"ml forecast refused: {reason}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
