"""Import a manual export of the Search Console performance report (folder or .zip of CSV files).

    python3 -m orchestrator.search_console META.json EXPORT [--previous META.json EXPORT] [--datasets]

META.json: {"project": "demo", "kind": "synthetic", "period_start": "2026-11-01", "period_end": "2026-11-28",
            "collected_at": "2026-12-05T10:00:00+01:00"}

Tables are recognised by their header, in English or Spanish; an unexpected header or number is refused,
not guessed. Totals come only from the daily table: rare queries are missing from the other ones.
Real exports are refused until the owner authorises the connector `gsc-export`.
Exit code: 0 done, 2 refused.
"""

import argparse
import csv
import io
import json
import re
import sys
import zipfile
from pathlib import Path

from . import data_contract as contract
from .data_contract import require

# Search Console counts days in this time zone, whatever the site's.
TIMEZONE = "America/Los_Angeles"
CONNECTOR = "gsc-export"
ROW_LIMIT = 1000  # rows per exported table
SETTLING_DAYS = 3  # the last days may still change
MAX_FILES, MAX_BYTES = 20, 5_000_000
# Proposed thresholds, not a rule of the search engine: the owner may change them.
MIN_IMPRESSIONS = 100
NEAR = (8.0, 20.0)

_TABLES = {"day": ("date", "fecha"), "query": ("top queries", "consultas principales"),
           "page": ("top pages", "páginas principales"), "country": ("country", "país"),
           "device": ("device", "dispositivo")}
_FIRST = {name: table for table, names in _TABLES.items() for name in names}
_METRICS = {("clicks", "impressions", "ctr", "position"), ("clics", "impresiones", "ctr", "posición")}
_FILTERS = {("filter", "value"), ("filtro", "valor"), ("filtrar", "valor")}
_WEB = ("web", "web (basada en texto)")  # what a real export says, besides the plain name
_PERIOD_FILTERS, _TYPE_FILTERS = ("date", "fecha"), ("search type", "tipo de búsqueda")
_META = {"project", "kind", "period_start", "period_end", "collected_at"}
_COUNT = re.compile(r"[0-9]{1,12}")
_DECIMAL = re.compile(r"([0-9]{1,4})(?:[.,]([0-9]{1,2}))?")


def _files(path):
    """The CSV files of a folder or a zip, read in memory: nothing is extracted."""
    path, found = Path(path), []
    if path.is_dir():
        names = sorted(p for p in path.iterdir() if p.suffix.lower() == ".csv")
        require(len(names) <= MAX_FILES, "too_many_files")
        for name in names:
            with open(name, "rb") as handle:
                found.append(handle.read(MAX_BYTES + 1))
    else:
        try:
            with zipfile.ZipFile(path) as archive:
                names = [i for i in archive.infolist() if i.filename.lower().endswith(".csv")]
                require(len(names) <= MAX_FILES, "too_many_files")
                for name in names:
                    with archive.open(name) as handle:
                        found.append(handle.read(MAX_BYTES + 1))
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError):
            raise ValueError("not_a_readable_zip") from None
    require(found, "no_csv_files")
    require(all(len(content) <= MAX_BYTES for content in found), "file_too_large")
    try:
        return [content.decode("utf-8-sig") for content in found]
    except UnicodeDecodeError:
        raise ValueError("not_utf8") from None


def _rows(text):
    try:
        rows = [row for row in csv.reader(io.StringIO(text, newline=""), strict=True) if row]
    except csv.Error:
        raise ValueError("not_csv") from None
    require(rows, "empty_table")
    require(all(len(row) == len(rows[0]) for row in rows), "uneven_rows")
    return tuple(cell.strip().lower() for cell in rows[0]), rows[1:]


def _count(text):
    require(_COUNT.fullmatch(text), "unexpected_count")
    return int(text)


def _decimal(text):
    match = _DECIMAL.fullmatch(text)
    require(match, "unexpected_number")
    return float(f"{match.group(1)}.{match.group(2) or 0}"), len(match.group(2) or "")


def _measures(cells):
    """(clicks, impressions, position) of one row, with its CTR checked against them."""
    clicks, impressions = _count(cells[0]), _count(cells[1])
    require(clicks <= impressions, "more_clicks_than_impressions")
    if not impressions and cells[2:4] == ["", ""]:
        return clicks, impressions, None  # a day nobody saw the site comes with these two cells empty
    require(cells[2].endswith("%"), "unexpected_ctr")
    shown, digits = _decimal(cells[2][:-1].strip())
    real = 100 * clicks / impressions if impressions else 0.0
    # One unit of the last digit shown, whether it was rounded or cut.
    require(abs(shown - real) <= 10 ** -digits + 1e-9, "ctr_does_not_match")
    position, _ = _decimal(cells[3])
    require(not impressions or position >= 1, "unexpected_position")
    return clicks, impressions, position if impressions else None


def read_export(path):
    """{table: [(key, clicks, impressions, position)]}, and the filters or None if there is no such table."""
    tables, filters = {}, None
    for text in _files(path):
        header, rows = _rows(text)
        if header in _FILTERS:
            require(filters is None, "repeated_table")
            filters = [(name.strip().lower(), value.strip().lower()) for name, value in rows]
        elif header[1:] in _METRICS:
            # A table we do not use yet (search appearance) is skipped only if its numbers are the known ones.
            table = _FIRST.get(header[0])
            if table is None:
                continue
            require(table not in tables, "repeated_table")
            tables[table] = [(row[0].strip(), *_measures([cell.strip() for cell in row[1:]])) for row in rows]
        else:
            raise ValueError("unexpected_header")
    return tables, filters


def _values(clicks, impressions, position, **by):
    return [contract.value("clicks", clicks, **by), contract.value("impressions", impressions, **by),
            contract.value("ctr", clicks / impressions if impressions else None, **by),
            contract.value("position", position, **by)]


def _total(rows):
    clicks, impressions = sum(r[1] for r in rows), sum(r[2] for r in rows)
    weighted = sum(r[2] * r[3] for r in rows if r[2])
    return _values(clicks, impressions, weighted / impressions if impressions else None)


def _shared_limits(filters, meta):
    limits = []
    if filters is None:
        limits.append("filters_unknown")
    else:
        kinds = [value for name, value in filters if name in _TYPE_FILTERS]
        require(all(kind in _WEB for kind in kinds), "only_web_search")
        if any(name not in _PERIOD_FILTERS + _TYPE_FILTERS for name, _ in filters):
            limits.append("filtered_export")
    end = contract.parse_date(meta["period_end"], "meta_period")
    if (contract.parse_moment(meta["collected_at"], "meta_collected_at").date() - end).days < SETTLING_DAYS:
        limits.append("last_days_may_change")
    return limits


def _daily(rows, meta):
    """The daily table. A missing day makes the totals unknown instead of low."""
    start, end = (contract.parse_date(meta[k], "meta_period") for k in ("period_start", "period_end"))
    require(start <= end, "meta_period")
    days = [contract.parse_date(row[0], "unexpected_date") for row in rows]
    require(len(set(days)) == len(days), "repeated_day")
    require(all(start <= day <= end for day in days), "day_outside_the_period")
    values = [v for row in rows for v in _values(*row[1:], day=row[0])]
    if len(days) == (end - start).days + 1:
        return _total(rows) + values, []
    return _values(None, None, None)[:2] + values, ["days_missing"]


def build(meta, path, connectors=None):
    """Validated datasets by table: `total` (with its days), `query`, `page`, `country` and `device`."""
    require(type(meta) is dict and set(meta) == _META, "meta_keys")
    require(meta["kind"] in ("real", "synthetic"), "meta_kind")
    if meta["kind"] == "real":
        connectors = contract.load_connectors() if connectors is None else connectors
        require(connectors[CONNECTOR]["authorization"] is not None, "real_data_not_authorized")
    tables, filters = read_export(path)
    shared, result = _shared_limits(filters, meta), {}
    for table, rows in tables.items():
        limits = list(shared)
        if table == "day":
            values, extra = _daily(rows, meta)
            limits += extra
        else:
            safe = [r for r in rows if not (contract.has_secret(r[0]) or contract.has_personal_data(r[0]))]
            values = [v for row in safe for v in _values(*row[1:], **{table: row[0]})]
            if len(safe) < len(rows):
                limits.append(f"rows_removed_for_privacy: {len(rows) - len(safe)}")
            if len(rows) >= ROW_LIMIT:
                limits.append("row_limit_reached")
            if table == "query":
                limits.append("rare_queries_omitted")
            elif table == "page":
                limits.append("counted_by_page_not_by_site")
        if not values:
            continue  # an empty table proves nothing
        data = {"source": CONNECTOR, "surface": "file", "timezone": TIMEZONE, **meta,
                "complete": not limits, "limits": limits, "values": values}
        result["total" if table == "day" else table] = contract.check_dataset(data)
    require(result, "no_usable_table")
    return result


def _by(data, table):
    rows = {}
    for item in data["values"]:
        rows.setdefault(item["by"][table], {})[item["metric"]] = item["value"]
    return rows


def report(current, previous=None):
    """What can be said, and what cannot. Opportunities are hypotheses to check, not promised results."""
    total = current.get("total")
    result = {"kind": next(iter(current.values()))["kind"], "project": next(iter(current.values()))["project"],
              "totals": contract.totals(total) if total else None,
              "limits": {name: data["limits"] for name, data in current.items()},
              "clicks_with_known_query": None, "near_first_page": None, "queries_with_too_little_data": None,
              "change": None}
    if "query" in current:
        queries = _by(current["query"], "query")
        clicks = (result["totals"] or {}).get("clicks")
        listed = sum(q["clicks"] for q in queries.values())
        # Tables may be counted differently: more than everything means that they do not match.
        result["clicks_with_known_query"] = listed / clicks if clicks and listed <= clicks else None
        enough = {name: q for name, q in queries.items() if q["impressions"] >= MIN_IMPRESSIONS}
        result["queries_with_too_little_data"] = len(queries) - len(enough)
        near = [{"query": name, **q} for name, q in enough.items() if NEAR[0] <= q["position"] <= NEAR[1]]
        result["near_first_page"] = sorted(near, key=lambda q: (-q["impressions"], q["query"]))
    if previous is not None:
        require(total and "total" in previous, "no_daily_table_to_compare")
        result["change"] = contract.compare(previous["total"], total)
        result["limits"]["previous"] = previous["total"]["limits"]
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.search_console", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("meta")
    parser.add_argument("export")
    parser.add_argument("--previous", nargs=2, metavar=("META", "EXPORT"))
    parser.add_argument("--datasets", action="store_true", help="print the validated datasets instead of the report")
    args = parser.parse_args(argv)
    try:
        def load(meta, export):
            return build(contract.read_json(Path(meta).read_text(encoding="utf-8")), export)
        current = load(args.meta, args.export)
        previous = load(*args.previous) if args.previous else None
        result = current if args.datasets else report(current, previous)
    except (OSError, ValueError) as error:
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"search console refused: {reason}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
