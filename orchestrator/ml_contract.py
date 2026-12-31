"""Contracts for machine learning: which data, which experiment, decided before looking at any result.

    python3 -m orchestrator.ml_contract dataset CARD.json ROWS.json
    python3 -m orchestrator.ml_contract experiment EXPERIMENT.json

Refuses personal data, unknown licences, data that is not the declared one, any cost, and inputs that would
not be known yet when the decision is made. Exit code: 0 accepted, 2 refused.
"""

import argparse
import json
import re
import statistics
import sys
from hashlib import sha256
from pathlib import Path

from .data_contract import (has_personal_data, is_number, is_slug, is_text, parse_moment, read_json, require)
from .redaction import has_secret

ORIGINS = ("generated", "public", "owner")
LICENSES = ("own", "CC0-1.0", "CC-BY-4.0")
COLUMN_TYPES = ("integer", "number")
FAMILIES = ("seasonal_naive", "recent_mean", "train_mean", "linear")
METRICS = ("mae", "rmse", "bias")
CALENDAR = ("trend", "season_sin", "season_cos")  # known in advance for any week
MAX_ROWS, MAX_SECONDS, MAX_MODELS, MAX_LAG = 5000, 600, 6, 520

_CARD = {"dataset_id", "version", "sha256", "project", "origin", "license", "personal_data", "created_at",
         "time_column", "columns", "target", "known_limits"}
_EXPERIMENT = {"experiment_id", "purpose", "project", "dataset", "features", "horizon", "season", "split", "seed",
               "models", "metrics", "promotion", "compute", "max_seconds", "incremental_cost_eur"}
_PROMOTION = {"min_relative_gain", "max_segment_regression", "min_test_observations"}
_LAG = re.compile(r"lag_([1-9][0-9]{0,3})")
_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_SHA = re.compile(r"[0-9a-f]{64}")


def digest(value):
    """Fingerprint of any JSON value, independent of spaces and key order."""
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _positive(value, most):
    return type(value) is int and 0 < value <= most


def _safe(text):
    return is_text(text) and not has_secret(text) and not has_personal_data(text)


def reference(card):
    return f"{card['dataset_id']}@{card['version']}"


def lag_of(feature):
    match = _LAG.fullmatch(feature)
    return int(match.group(1)) if match else None


# --- data -------------------------------------------------------------------

def check_card(card):
    require(type(card) is dict and set(card) == _CARD, "card_keys")
    require(is_slug(card["dataset_id"]) and is_slug(card["project"]), "card_id")
    require(type(card["version"]) is str and re.fullmatch(r"[0-9]{1,6}", card["version"]), "card_version")
    require(type(card["sha256"]) is str and _SHA.fullmatch(card["sha256"]), "card_sha256")
    require(card["origin"] in ORIGINS, "card_origin")
    require(card["license"] in LICENSES, "card_license")
    require(card["personal_data"] is False, "card_personal_data")
    parse_moment(card["created_at"], "card_created_at")
    columns = card["columns"]
    require(type(columns) is dict and columns, "card_columns")
    for name, column in columns.items():
        require(_NAME.fullmatch(name), "card_columns")
        require(type(column) is dict and set(column) == {"type", "definition"} and column["type"] in COLUMN_TYPES
                and _safe(column["definition"]), "card_column_without_definition")
    require(type(card["time_column"]) is str and card["time_column"] in columns
            and columns[card["time_column"]]["type"] == "integer", "card_time_column")
    require(type(card["target"]) is str and card["target"] in columns and card["target"] != card["time_column"],
            "card_target")
    limits = card["known_limits"]
    require(type(limits) is list and all(map(_safe, limits)), "card_limits")
    require(card["origin"] != "generated" or "synthetic" in limits, "card_hides_that_it_is_synthetic")
    return card


def check_rows(card, rows):
    """Check the rows against their card and return a summary of their quality."""
    check_card(card)
    require(type(rows) is list and 0 < len(rows) <= MAX_ROWS, "rows_size")
    time, target = card["time_column"], card["target"]
    for row in rows:
        require(type(row) is dict and set(row) == set(card["columns"]), "rows_columns")
        for name, column in card["columns"].items():
            value = row[name]
            if value is None:
                require(name != time, "rows_time")
                continue
            require(is_number(value) and (column["type"] == "number" or type(value) is int), "rows_type")
    # A gap must be written as an explicit null: otherwise every lag would point to the wrong week.
    require(all(b[time] == a[time] + 1 for a, b in zip(rows, rows[1:])), "rows_time_not_consecutive")
    require(digest(rows) == card["sha256"], "rows_are_not_the_declared_ones")
    known = [row[target] for row in rows if row[target] is not None]
    require(known, "rows_without_target")
    middle = statistics.median(known)
    spread = statistics.median(abs(v - middle) for v in known)
    return {"rows": len(rows), "missing": {name: sum(r[name] is None for r in rows) for name in card["columns"]},
            "target_min": min(known), "target_max": max(known),
            "target_outliers": sum(abs(v - middle) > 6 * spread for v in known) if spread else None}


# --- experiments ------------------------------------------------------------

def _check_models(models):
    require(type(models) is list and 2 <= len(models) <= MAX_MODELS, "experiment_models")
    names = set()
    for model in models:
        require(type(model) is dict and set(model) == {"name", "family", "role", "params"}, "experiment_model")
        # "champion" is reserved for the model in use, which the comparison adds by itself.
        require(type(model["name"]) is str and _NAME.fullmatch(model["name"])
                and model["name"] not in names | {"champion"}, "experiment_model_name")
        names.add(model["name"])
        require(model["family"] in FAMILIES, "experiment_family")
        require(model["role"] in ("baseline", "candidate"), "experiment_role")
        params = model["params"]
        if model["family"] == "linear":
            require(type(params) is dict and set(params) == {"ridge"}, "experiment_params")
            options = params["ridge"]
            require(type(options) is list and 0 < len(options) <= 10
                    and all(is_number(o) and 0 < o <= 1e6 for o in options) and len(set(options)) == len(options),
                    "experiment_params")
        else:
            require(params == {}, "experiment_params")
    require(sum(m["role"] == "baseline" for m in models) == 1, "experiment_needs_one_baseline")
    require(all(m["family"] != "linear" for m in models if m["role"] == "baseline"), "experiment_baseline_not_simple")


def check_experiment(experiment, card=None):
    """Raise ValueError unless the experiment is complete, free and cannot see the future."""
    require(type(experiment) is dict and set(experiment) == _EXPERIMENT, "experiment_keys")
    require(is_slug(experiment["experiment_id"]) and is_slug(experiment["project"]), "experiment_id")
    require(_safe(experiment["purpose"]), "experiment_purpose")
    require(type(experiment["dataset"]) is str and re.fullmatch(r"[a-z0-9-]+@[0-9]+", experiment["dataset"]),
            "experiment_dataset")
    horizon, season = experiment["horizon"], experiment["season"]
    require(_positive(season, MAX_LAG) and season > 1, "experiment_season")
    require(_positive(horizon, season), "experiment_horizon")
    features = experiment["features"]
    require(type(features) is list and features and all(type(f) is str for f in features)
            and len(set(features)) == len(features), "experiment_features")
    for feature in features:
        lag = lag_of(feature)
        require(feature in CALENDAR or (lag is not None and lag <= MAX_LAG), "experiment_unknown_feature")
        # The value of last week does not exist yet when deciding four weeks ahead.
        require(lag is None or lag >= horizon, "experiment_feature_from_the_future")
    split = experiment["split"]
    require(type(split) is dict and set(split) == {"kind", "train_end", "validation_end", "test_end"}
            and split["kind"] == "temporal", "experiment_split_not_temporal")
    ends = [split[k] for k in ("train_end", "validation_end", "test_end")]
    require(all(_positive(e, MAX_ROWS) for e in ends) and ends[0] < ends[1] < ends[2], "experiment_split")
    require(type(experiment["seed"]) is int and experiment["seed"] >= 0, "experiment_seed")
    _check_models(experiment["models"])
    metrics = experiment["metrics"]
    require(type(metrics) is dict and set(metrics) == {"primary", "secondary"} and metrics["primary"] in ("mae", "rmse")
            and type(metrics["secondary"]) is list and all(m in METRICS for m in metrics["secondary"]),
            "experiment_metrics")
    promotion = experiment["promotion"]
    require(type(promotion) is dict and set(promotion) == _PROMOTION, "experiment_promotion")
    require(all(is_number(promotion[k]) and 0 < promotion[k] < 1 for k in ("min_relative_gain", "max_segment_regression"))
            and _positive(promotion["min_test_observations"], MAX_ROWS), "experiment_promotion")
    require(experiment["compute"] == "cpu", "experiment_compute")
    require(_positive(experiment["max_seconds"], MAX_SECONDS), "experiment_max_seconds")
    cost = experiment["incremental_cost_eur"]
    require(is_number(cost) and cost == 0, "experiment_cost_not_authorized")
    if card is not None:
        check_card(card)
        require(experiment["dataset"] == reference(card), "experiment_other_dataset")
        require(experiment["project"] == card["project"], "experiment_other_project")
    return experiment


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.ml_contract", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    data = commands.add_parser("dataset")
    data.add_argument("card")
    data.add_argument("rows")
    commands.add_parser("experiment").add_argument("file")
    args = parser.parse_args(argv)
    try:
        def load(path):
            return read_json(Path(path).read_text(encoding="utf-8"))
        if args.command == "dataset":
            card = load(args.card)
            result = {"accepted": reference(check_card(card)), "quality": check_rows(card, load(args.rows))}
        else:
            result = {"accepted": check_experiment(load(args.file))["experiment_id"]}
    except (OSError, ValueError) as error:
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"ml contract refused: {reason}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
