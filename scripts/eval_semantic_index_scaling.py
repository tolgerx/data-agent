"""Offline catalog-only retrieval. No database sampling, model or network."""

import argparse
from dataclasses import dataclass
import json
from math import ceil
from pathlib import Path
from statistics import mean, median
import sys
from time import perf_counter_ns

from sqlglot import exp, parse_one
from sqlglot.optimizer.scope import traverse_scope

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.dataagent.catalog import Catalog
from src.dataagent.semantic_index import SemanticIndex

SAAS = ROOT / "configs/enterprise_saas_catalog_v2.json"

# Table, Chinese description, parent, business attribute, Chinese attribute name.
EXTRA = """
departments 部门 business_units cost_center 成本中心
employees 员工 departments hire_date 入职日期
payroll_runs 薪酬批次 departments pay_month 发薪月份
payslips 工资单 employees net_salary 实发工资
benefits 员工福利 employees benefit_type 福利类型
leave_requests 请假申请 employees leave_days 请假天数
warehouses 仓库 regions capacity 库位容量
stock_bins 仓储货位 warehouses aisle 巷道
inventory_moves 库存流水 stock_bins quantity 移动数量
shipments 物流运单 warehouses freight_cost 运输费用
shipment_events 物流轨迹 shipments arrived_at 到达时间
returns 退货记录 shipments reason 退货原因
ledger_accounts 总账科目 business_units account_code 科目编码
journal_entries 记账凭证 ledger_accounts posted_at 过账时间
journal_lines 凭证明细 journal_entries debit_amount 借方金额
tax_returns 税务申报 business_units tax_amount 申报税额
bank_receipts 银行回单 invoices paid_amount 银行实收额
reconciliations 对账记录 bank_receipts variance 对账差额
ad_groups 广告组 campaigns channel 投放渠道
ad_spend 投放开支 ad_groups spend_amount 广告费用
leads 销售线索 campaigns source 来源
touchpoints 营销触点 leads touched_at 触达时间
conversions 营销转化 touchpoints attributed_revenue 归因收入
attribution_weights 归因权重 conversions weight 分配比例
devices 终端设备 employees serial_no 序列号
login_events 登录事件 devices login_at 登录时间
security_alerts 安全告警 devices severity 风险等级
incidents 安全事件 security_alerts downtime_minutes 中断分钟数
access_grants 权限授权 employees role_name 权限角色
audit_logs 审计日志 access_grants action 操作类型
"""

DISTRACTORS = {
    "payslips": "实发工资总额", "shipments": "物流费用总额", "bank_receipts": "银行实收总额",
    "tax_returns": "申报税额合计", "conversions": "营销归因收入", "incidents": "服务中断时长",
}


@dataclass
class MemoryCatalog:
    """Implement the read_text interface used by Catalog.load without writing a file."""
    payload: dict

    def read_text(self, encoding):
        return json.dumps(self.payload, ensure_ascii=False)


def expanded_catalog():
    data = json.loads(SAAS.read_text(encoding="utf-8"))
    tables = data["tables"]
    for row in EXTRA.strip().splitlines():
        table, label, parent, field, meaning = row.split()
        key = table + "_id"
        fk, = tables[parent]["primary_key"]
        numeric = table in DISTRACTORS or field in {
            "leave_days", "capacity", "quantity", "debit_amount", "variance", "spend_amount", "weight"
        }
        dtype = "REAL" if numeric else "TEXT"
        tables[table] = dict(
            description=f"{label} / {table.replace('_', ' ')}",
            primary_key=[key], grain=[key],
            columns={key: f"INTEGER，{label}主键 / record ID",
                     fk: f"INTEGER，关联 {parent} / parent ID",
                     field: f"{dtype}，{meaning} / {field.replace('_', ' ')}"},
        )
        edge = f"{parent}.{fk} = {table}.{fk}"
        data["joins"].append(dict(left=parent, right=table, on=[edge], cardinality="1:N"))
        data["relationships"].append(f"{edge}（1:N）")
        if table in DISTRACTORS:
            name = DISTRACTORS[table]
            ref = f"{table}.{field}"
            data["metrics"].append(dict(
                name=name, aliases=[name, meaning], definition=f"按{label}记录累计{meaning}。",
                measure_table=table, measure_columns=[ref], entity_key=[f"{table}.{key}"],
                formula=f"SUM({ref})", aggregation_semantics="additive_detail_sum",
                required_filters=[], disallow_sum_distinct=True,
            ))
    return Catalog.load(MemoryCatalog(data))


def physical_tables(sql, catalog):
    return {source.name.lower() for scope in traverse_scope(parse_one(sql, read="sqlite"))
            for source in scope.sources.values()
            if isinstance(source, exp.Table) and source.name.lower() in catalog.tables}


def cases(catalog, olist=False):
    folder = ROOT / "experiments" / ("benchmark_v1" if olist else "benchmark_cross_domain_v2")

    def records(name):
        return map(json.loads, (folder / f"{name}.jsonl").read_text(encoding="utf-8").splitlines())

    refs = {r["id"]: r for r in records("references")}
    for q in records("questions"):
        if olist and (q["split"], q["category"]) != ("test", "answerable"):
            continue
        ref = refs[q["id"]]
        tables = physical_tables(ref["reference_sql"], catalog)
        if not tables or (not olist and tables != set(ref["gold_tables"])):
            raise ValueError(q["id"])
        metrics = set(ref["required_metrics" if olist else "gold_metrics"])
        yield q, ref, tables, metrics


def evaluate(catalog, inputs):
    index = SemanticIndex(catalog)
    latencies, sizes, bridges, tables, metrics = [], [], [], [], []
    warnings = 0
    for q, _, gold_tables, gold_metrics in inputs:
        start = perf_counter_ns()
        evidence = index.retrieve(q["question"])["evidence"]
        latencies.append((perf_counter_ns() - start) / 1e6)
        sizes.append(evidence["context_chars"])
        bridges.append(len(evidence["bridge_tables"]))
        warnings += bool(evidence["ambiguity_hints"])
        tables.append(len(gold_tables.intersection(evidence["selected_tables"])) / len(gold_tables))
        if gold_metrics:
            found = {m["name"] for m in evidence["matched_metrics"]}
            metrics.append(len(gold_metrics & found) / len(gold_metrics))
    full = evidence["full_context_chars"]
    return dict(scale=len(catalog.tables), full=full, size=mean(sizes), retention=mean(sizes)/full,
                tables=mean(tables), metrics=mean(metrics), bridges=mean(bridges), warnings=warnings,
                p50=median(latencies), p95=sorted(latencies)[ceil(.95*len(latencies))-1],
                questions=len(sizes), labeled=len(metrics))


def run():
    small = Catalog.load(ROOT / "configs/olist_catalog_v2.json")
    medium = Catalog.load(SAAS)
    shared = list(cases(medium))
    return [evaluate(small, list(cases(small, True))), evaluate(medium, shared),
            evaluate(expanded_catalog(), shared)]


def markdown(rows):
    lines = [
        "| 规模 | 完整字符 | 平均裁剪后字符 | Retention | 表宏召回 | 指标宏召回 | 平均 BFS 桥接表 | 歧义误报题数 | p50 ms | p95 ms |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(("| {scale} | {full} | {size:.1f} | {retention:.2%} | {tables:.2%} | "
                      "{metrics:.2%} | {bridges:.2f} | {warnings} | {p50:.3f} | {p95:.3f} |").format(**row))
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = markdown(run())
    if args.out:
        args.out.write_text(report, encoding="utf-8")
    else:
        print(report, end="")
