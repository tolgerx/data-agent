"""Replay frozen first passes and Gemini repairs against the read-only real database."""

import argparse
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.dataagent.catalog import Catalog
from src.dataagent.eval import (
    DEFAULT_QUERY_TIMEOUT, database_hash, expected_result, file_hash, load_snapshot, read_references, score_sql,
)
from src.dataagent.eval_repair import _load_repair_snapshot, _sql
from src.dataagent.repair_guard_v2 import select_effective_attempt
from src.dataagent.semantic_diagnostics import diagnose_sql
from src.dataagent.sqlite_query import SQLiteQuery

BASE = ROOT / "workspace/eval"
DB = ROOT / "data/olist.sqlite"
REF = ROOT / "experiments/benchmark_v1/references.jsonl"
GEMINI = "gemini_35_flash_lite"


def snapshots():
    first, repairs = [], []
    digest = database_hash(DB)
    for path in sorted(BASE.glob("benchmark_v1_test_*/run0*/first-pass.jsonl")):
        model = path.parent.parent.name.removeprefix("benchmark_v1_test_")
        run = path.parent.name
        manifest, rows = load_snapshot(path)
        if manifest["database_sha256"] != digest:
            raise ValueError(f"Database mismatch for {path}")
        for row in rows:
            if row["group"] in ("C", "C_no_metrics"):
                first.append((model, run, row["group"], row["id"], manifest["questions"][row["id"]], _sql(row)))
        if model == GEMINI:
            for repair in sorted(path.parent.glob("repair-*.jsonl")):
                header, records, _ = _load_repair_snapshot(
                    repair, manifest, rows, {"first_pass_sha256": file_hash(path), "database_sha256": digest}
                )
                for row in records:
                    repairs.append((run, header["source_group"], row["mode"], row["id"], row["attempts"]))
    return first, repairs


def replay(first, repairs, catalog):
    queries = {(key, sql) for _, _, _, key, _, sql in first}
    for _, _, _, key, attempts in repairs:
        for attempt in (attempts[0], attempts[-1], select_effective_attempt(attempts)[0]):
            queries.add((key, _sql(attempt)))
    refs = read_references(REF, sorted({key for key, _ in queries}))
    executor = SQLiteQuery(DB, catalog, timeout_seconds=DEFAULT_QUERY_TIMEOUT)
    expected = {key: expected_result(executor, key, ref) for key, ref in refs.items()}

    def score(pair):
        key, sql = pair
        if not sql:
            return "model_error"
        result = score_sql(executor, sql, expected[key], refs[key])
        if result["outcome"] == "execution_error" and "超时" in result["error"]:
            return "timeout"
        return result["outcome"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = dict(zip(queries, pool.map(score, queries), strict=True))
    # Retry timeouts in isolation with the same evaluation deadline.
    for pair, outcome in outcomes.items():
        if outcome == "timeout":
            retried = score(pair)
            outcomes[pair] = "execution_error" if retried == "timeout" else retried
    return outcomes


def report():
    first, repairs = snapshots()
    if not first:
        return "未找到首次 SQL 快照。"
    old = Catalog.load(ROOT / "configs/olist_catalog.json")
    new = Catalog.load(ROOT / "configs/olist_catalog_v2.json")
    outcomes = replay(first, repairs, old)
    from src.dataagent.semantic_diagnostics_v2 import diagnose_sql_v2

    totals = defaultdict(Counter)
    changes = defaultdict(list)
    for model, run, group, key, question, sql in first:
        correct = outcomes[key, sql] == "correct"
        statuses = []
        for version, check, catalog in (("v1", diagnose_sql, old), ("v2", diagnose_sql_v2, new)):
            status = check(sql, catalog, question=question).status if sql else "no_sql"
            statuses.append(status)
            counts = totals[model, group, version]
            counts["n"] += 1
            counts["correct"] += correct
            if status == "violation":
                counts["fp" if correct else "tp"] += 1
            elif status == "ok":
                counts["missed"] += not correct
            else:
                counts[status] += 1
        if correct and statuses[0] != statuses[1] and "violation" in statuses:
            changes[model, group, " → ".join(statuses)].append(f"{run}/{key}")
    lines = ["|模型|组|版本|N|正确|TP|FP|undecidable|missed|无 SQL|",
             "|---|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for labels, counts in sorted(totals.items()):
        values = [str(counts[k]) for k in "n correct tp fp undecidable missed no_sql".split()]
        lines.append("|" + "|".join([*labels, *values]) + "|")
    lines += ["", "### 误拦变化", ""]
    for labels, ids in sorted(changes.items()):
        lines.append("- " + " / ".join(labels) + " · " + ", ".join(ids))
    if not changes:
        lines.append("无")
    lines += ["", "### Gemini", "", "|组|模式|N|回滚|原 regressed|保护后 regressed|原回退明细|",
              "|---|---|---:|---:|---:|---:|---|"]
    stats = defaultdict(Counter)
    details = defaultdict(list)
    for run, group, mode, key, attempts in repairs:
        counts = stats[group, mode]
        effective, rolled, _ = select_effective_attempt(attempts)
        counts["n"] += 1
        counts["rolled"] += rolled
        if outcomes[key, _sql(attempts[0])] == "correct":
            if outcomes[key, _sql(attempts[-1])] != "correct":
                counts["before"] += 1
                details[group, mode].append(f"{run}/{key} ({attempts[-1]['execution_status']})")
            counts["after"] += outcomes[key, _sql(effective)] != "correct"
    for (group, mode), c in sorted(stats.items()):
        lines.append(f"|{group}|{mode}|{c['n']}|{c['rolled']}|{c['before']}|{c['after']}|"
                     + ", ".join(details[group, mode]) + "|")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.out:
        if args.out.resolve().is_relative_to(BASE.resolve()):
            parser.error("禁止写入冻结评测目录")
        result = report()
        with args.out.open("x", encoding="utf-8") as output:
            print(result, file=output)
    else:
        print(report())
