"""mda_clean -- 清洗与异常处理引擎。

规则优先级（P0 最高，永远先执行；同优先级内按列名排序，保证可复跑）：

  P0  类型强制转换     非法文本 -> 缺失（只登记，不丢行）      rule: type_coercion
  P1  整行重复         保留首次出现，其余丢弃                   rule: duplicate_exact_row
  P2  主键重复         保留首次出现，其余丢弃                   rule: duplicate_key
  P3  目标列缺失       丢弃该行（无法参与分析）                 rule: missing_target
  P4  分组列缺失       丢弃该行（无法归组）                     rule: missing_group
  P5  常量列           整列丢弃（不可分析）                     rule: constant_column
  P6  整列缺失过多     >50% 缺失则整列丢弃                      rule: excess_missing_column
  P7  数值列缺失       中位数填补（只补，不丢）                 rule: impute_median
  P8  异常值           IQR 围栏 + MAD 双判定，默认只标记        rule: outlier_flag
  P9  取值域违规       负数质量/非正龄期等域约束                rule: domain_violation

所有"丢行"必须经由 RowLedger.drop() 记账，丢行原因、计数、示例列都要落在
rules 表与 ledger 里；"丢列"与"标记"单独登记，不算行数变化。
静默丢数据 = 直接改 rows 而不记账，会被 mda_audit 的守恒检查抓出。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from mda_audit import RowLedger, distribution_snapshot


def _median(values: Sequence[float]) -> float:
    s = sorted(values)
    n = len(s)
    if n == 0:
        return 0.0
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def _quantile(values: Sequence[float], q: float) -> float:
    """线性插值分位数（与 numpy 默认 linear 方法一致）。"""
    s = sorted(values)
    if not s:
        return 0.0
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    frac = pos - lo
    return s[lo] * (1 - frac) + s[hi] * frac


DEFAULT_CONFIG = {
    # duplicate_policy: flag | keep_first | drop_all
    # 默认 flag（只登记不删除）：完全重复也可能是合法的重复实验记录，
    # 静默删除会改变样本量与经典参考值；需要去重时在 case 约束里显式要求。
    "duplicate_policy": "flag",
    "missing_target": "drop_row",          # drop_row | keep
    "missing_group": "drop_row",           # drop_row | keep
    "max_missing_column_rate": 0.5,        # 超过则丢整列
    "numeric_impute": "median",            # median | mean | none
    "outlier_action": "flag",              # flag | winsorize | drop
    "outlier_iqr_k": 1.5,
    "outlier_mad_z": 3.5,
    "domain_rules": {},                    # {"age": {"min": 0, "exclusive_min": true}}
}


class Cleaner:
    def __init__(self, config: Optional[dict] = None, target: Optional[str] = None,
                 groups: Optional[Sequence[str]] = None,
                 key_columns: Optional[Sequence[str]] = None):
        cfg = dict(DEFAULT_CONFIG)
        cfg.update(config or {})
        self.cfg = cfg
        self.target = target
        self.groups = list(groups or [])
        self.key_columns = list(key_columns or [])
        self.rules: List[dict] = []

    # -- 规则记录 -------------------------------------------------------- #
    def _rule(self, rule_id: str, priority: str, column: Optional[str], action: str,
              params: dict, rows_affected: int, rationale: str,
              evidence: Optional[dict] = None) -> dict:
        rec = {
            "rule_id": rule_id,
            "priority": priority,
            "column": column,
            "action": action,
            "params": params,
            "rows_affected": rows_affected,
            "rationale": rationale,
            "evidence": evidence or {},
        }
        self.rules.append(rec)
        return rec

    # -- 主流程 ---------------------------------------------------------- #
    def run(self, table, ledger: RowLedger) -> dict:
        """执行清洗。返回 {rows, columns, rules, columns_dropped, flags, anomalies}。"""
        rows = [dict(r) for r in table.rows]
        columns = list(table.columns)
        anomalies: List[dict] = []
        columns_dropped: List[dict] = []
        flags: List[dict] = []

        numeric_cols = [c.name for c in columns if c.kind == "numeric"]

        # ---- P0 类型转换（只登记） ------------------------------------- #
        for c in columns:
            # 只有"本应是数字"的列（numeric，含容忍少量失败）才登记类型转换规则；
            # 纯文本列里出现"无法解析为数字"是正常现象，不是缺陷。
            if c.n_coerce_fail and c.kind == "numeric":
                self._rule("type_coercion", "P0", c.name, "coerce_to_missing",
                           {"tolerance": 0.15},
                           c.n_coerce_fail,
                           "非空值无法解析为数字，按缺失处理而不是猜测；失败计数进入证据",
                           {"bad_rate": round(c.coerce_fail_rate, 4),
                            "examples": c.examples[:3]})

        # ---- P1 整行重复 ---------------------------------------------- #
        ledger.begin("clean:dedup_exact", len(rows),
                     "整行完全重复的记录合并",
                     distribution_snapshot(rows, numeric_cols))
        seen = set()
        kept: List[dict] = []
        dup_rows: List[dict] = []
        drop_n = 0
        policy = self.cfg["duplicate_policy"]
        for r in rows:
            sig = tuple(sorted((k, ("" if v is None else str(v))) for k, v in r.items()))
            if sig in seen:
                drop_n += 1
                if len(dup_rows) < 3:
                    dup_rows.append({k: r.get(k) for k in list(r)[:4]})
                if policy == "flag":
                    kept.append(r)
                continue
            seen.add(sig)
            kept.append(r)
        rows = kept
        if drop_n and policy == "flag":
            self._rule("duplicate_exact_row", "P1", None, "flag",
                       {"compare": "all_columns", "policy": "flag"}, drop_n,
                       "完全重复的行已被识别并计数，但默认保留：重复观测可能是合法的重复实验，"
                       "删除会改变样本量。需要去重时在 case 约束里设 duplicate_policy=drop_all",
                       {"examples": dup_rows})
            flags.append({"column": None, "flag": "duplicate_rows_kept", "n": drop_n,
                          "examples": dup_rows})
        elif drop_n:
            ledger.drop("duplicate_exact_row", drop_n, dup_rows,
                        columns_affected=list(table.names()),
                        rule_id="duplicate_exact_row")
            self._rule("duplicate_exact_row", "P1", None, policy,
                       {"compare": "all_columns"}, drop_n,
                       "完全相同的重复记录会重复计入统计，保留首次出现",
                       {"examples": dup_rows})
        ledger.end(len(rows), distribution_snapshot(rows, numeric_cols))

        # ---- P2 主键重复 ---------------------------------------------- #
        for key in self.key_columns:
            if not any(c.name == key for c in columns):
                continue
            ledger.begin(f"clean:dedup_key:{key}", len(rows),
                         f"主键 {key} 重复检查",
                         distribution_snapshot(rows, numeric_cols))
            seen_keys = set()
            kept = []
            dup_n = 0
            dup_ex = []
            for r in rows:
                kv = r.get(key)
                if kv is None:
                    kept.append(r)
                    continue
                if kv in seen_keys:
                    dup_n += 1
                    if len(dup_ex) < 3:
                        dup_ex.append({key: kv})
                    continue
                seen_keys.add(kv)
                kept.append(r)
            rows = kept
            if dup_n:
                ledger.drop(f"duplicate_key:{key}", dup_n, dup_ex,
                            columns_affected=[key], rule_id="duplicate_key")
                self._rule("duplicate_key", "P2", key, "keep_first",
                           {"key": key}, dup_n,
                           "同一主键多条记录会使按主键的计数与连接失真，保留首次出现",
                           {"examples": dup_ex})
            ledger.end(len(rows), distribution_snapshot(rows, numeric_cols))

        # ---- P3 目标列缺失 -------------------------------------------- #
        if self.target and self.cfg["missing_target"] == "drop_row" and \
                any(c.name == self.target for c in columns):
            ledger.begin("clean:missing_target", len(rows),
                         f"目标列 {self.target} 缺失行",
                         distribution_snapshot(rows, numeric_cols))
            before = len(rows)
            dropped = []
            rows = [r for r in rows if r.get(self.target) is not None]
            n = before - len(rows)
            if n:
                ledger.drop(f"missing_target:{self.target}", n,
                            [{"target": self.target}],
                            columns_affected=[self.target], rule_id="missing_target")
                self._rule("missing_target", "P3", self.target, "drop_row",
                           {"policy": "drop_row"}, n,
                           "目标列缺失的行无法参与任何以该列为因变量的分析；"
                           "丢弃而不是填补，避免制造虚假观测",
                           {"dropped": n})
            ledger.end(len(rows), distribution_snapshot(rows, numeric_cols))

        # ---- P4 分组列缺失 -------------------------------------------- #
        for g in self.groups:
            if self.cfg["missing_group"] != "drop_row":
                continue
            if not any(c.name == g for c in columns):
                continue
            ledger.begin(f"clean:missing_group:{g}", len(rows),
                         f"分组列 {g} 缺失行",
                         distribution_snapshot(rows, numeric_cols))
            before = len(rows)
            rows = [r for r in rows if r.get(g) is not None]
            n = before - len(rows)
            if n:
                ledger.drop(f"missing_group:{g}", n, [{"group": g}],
                            columns_affected=[g], rule_id="missing_group")
                self._rule("missing_group", "P4", g, "drop_row", {"policy": "drop_row"},
                           n, "分组标签缺失的行无法归组，丢弃并记账",
                           {"dropped": n})
            ledger.end(len(rows), distribution_snapshot(rows, numeric_cols))

        # ---- P5/P6 丢整列 --------------------------------------------- #
        keep_cols = []
        for c in columns:
            if c.n_distinct <= 1 and len(rows) > 0:
                _detail = ("整列为空" if c.n_distinct == 0
                           else f"仅 {c.n_distinct} 个取值")
                columns_dropped.append({"column": c.name, "reason": "constant_column",
                                        "detail": _detail})
                self._rule("constant_column", "P5", c.name, "drop_column",
                           {"n_distinct": c.n_distinct}, 0,
                           "常量列对分组/相关/比较没有任何信息量", {})
                continue
            miss_rate = sum(1 for r in rows if r.get(c.name) is None) / max(1, len(rows))
            if miss_rate > self.cfg["max_missing_column_rate"]:
                columns_dropped.append({"column": c.name,
                                        "reason": "excess_missing_column",
                                        "detail": f"缺失率 {miss_rate:.1%}"})
                self._rule("excess_missing_column", "P6", c.name, "drop_column",
                           {"max_rate": self.cfg["max_missing_column_rate"]},
                           int(round(miss_rate * len(rows))),
                           "缺失率超过阈值，任何填补都会主导该列的分布", 
                           {"missing_rate": round(miss_rate, 4)})
                continue
            keep_cols.append(c)
        dropped_names = {d["column"] for d in columns_dropped}
        columns = keep_cols
        numeric_cols = [c.name for c in columns if c.kind == "numeric"]
        if dropped_names:
            # 同步从行字典移除已丢弃列的键：否则后续选图/渲染还能读到残留值，与清洗表口径不一致
            for r in rows:
                for nm in dropped_names:
                    r.pop(nm, None)

        # ---- P7 缺失填补 ---------------------------------------------- #
        impute_stats = {}
        if self.cfg["numeric_impute"] != "none":
            ledger.begin("clean:impute_missing", len(rows),
                         "数值列中位数填补（不改变行数）",
                         distribution_snapshot(rows, numeric_cols))
            for cname in numeric_cols:
                vals = [r.get(cname) for r in rows if isinstance(r.get(cname), (int, float))]
                miss_idx = [i for i, r in enumerate(rows) if r.get(cname) is None]
                if not miss_idx:
                    continue
                if not vals:
                    anomalies.append({
                        "type": "impute_impossible", "column": cname,
                        "message": f"{cname} 全部缺失，无法填补，保持缺失",
                    })
                    continue
                fill = _median(vals) if self.cfg["numeric_impute"] == "median" \
                    else sum(vals) / len(vals)
                for i in miss_idx:
                    rows[i][cname] = fill
                impute_stats[cname] = {"n_imputed": len(miss_idx), "fill": round(fill, 6)}
                self._rule("impute_median", "P7", cname, "fill", 
                           {"method": self.cfg["numeric_impute"],
                            "value": round(fill, 6)}, len(miss_idx),
                           "中位数对异常值稳健；填补后该列标记 imputed，报告与图表都会注明",
                           {"n_imputed": len(miss_idx), "fill": round(fill, 6)})
                flags.append({"column": cname, "flag": "imputed",
                              "n": len(miss_idx), "fill": round(fill, 6)})
            ledger.end(len(rows), distribution_snapshot(rows, numeric_cols))

        # ---- P8 异常值 ------------------------------------------------ #
        outlier_summary = {}
        del_outlier_total = 0
        for cname in numeric_cols:
            vals = [r.get(cname) for r in rows if isinstance(r.get(cname), (int, float))]
            if len(vals) < 8:
                continue
            q1 = _quantile(vals, 0.25)
            q3 = _quantile(vals, 0.75)
            iqr = q3 - q1
            k = float(self.cfg["outlier_iqr_k"])
            lo, hi = q1 - k * iqr, q3 + k * iqr
            med = _median(vals)
            mad = _median([abs(v - med) for v in vals]) or 0.0
            iqr_flags = [i for i, r in enumerate(rows)
                         if isinstance(r.get(cname), (int, float))
                         and (r[cname] < lo or r[cname] > hi)]
            mad_flags = []
            if mad > 0:
                thr = float(self.cfg["outlier_mad_z"]) * 1.4826 * mad
                mad_flags = [i for i, r in enumerate(rows)
                             if isinstance(r.get(cname), (int, float))
                             and abs(r[cname] - med) > thr]
            both = sorted(set(iqr_flags) & set(mad_flags))
            outlier_summary[cname] = {
                "fence_iqr": [round(lo, 6), round(hi, 6)],
                "n_iqr": len(iqr_flags),
                "n_mad": len(mad_flags),
                "n_both": len(both),
                "n": len(vals),
            }
            if iqr_flags or mad_flags:
                self._rule("outlier_flag", "P8", cname, self.cfg["outlier_action"],
                           {"iqr_k": k, "mad_z": self.cfg["outlier_mad_z"],
                            "fence": [round(lo, 6), round(hi, 6)]},
                           len(set(iqr_flags) | set(mad_flags)),
                           "IQR 围栏与 MAD 双判定同时命中才视为强异常；默认只标记不删除，"
                           "避免以「清理」之名改变分布",
                           {"n_iqr": len(iqr_flags), "n_mad": len(mad_flags),
                            "n_both": len(both)})
            if self.cfg["outlier_action"] == "drop" and both:
                ledger.begin(f"clean:drop_outlier:{cname}", len(rows),
                             f"{cname} 强异常行丢弃", {})
                drop_set = set(both)
                ex = [{"value": rows[i].get(cname)} for i in both[:3]]
                rows = [r for i, r in enumerate(rows) if i not in drop_set]
                del_outlier_total += len(both)
                ledger.drop(f"outlier_drop:{cname}", len(both), ex,
                            columns_affected=[cname], rule_id="outlier_flag")
                ledger.end(len(rows), {})
            if self.cfg["outlier_action"] == "winsorize" and both:
                for i in both:
                    rows[i][cname] = min(max(rows[i][cname], lo), hi)
                flags.append({"column": cname, "flag": "winsorized", "n": len(both),
                              "fence": [round(lo, 6), round(hi, 6)]})

        # ---- P9 取值域违规 -------------------------------------------- #
        domain = self.cfg.get("domain_rules") or {}
        domain_flags = {}
        for cname, rule in domain.items():
            if not any(c.name == cname for c in columns):
                continue
            bad = []
            for i, r in enumerate(rows):
                v = r.get(cname)
                if not isinstance(v, (int, float)):
                    continue
                if "min" in rule:
                    if rule.get("exclusive_min") and v <= rule["min"]:
                        bad.append(i)
                    elif not rule.get("exclusive_min") and v < rule["min"]:
                        bad.append(i)
                if "max" in rule and v > rule["max"]:
                    bad.append(i)
            bad = sorted(set(bad))
            domain_flags[cname] = {"n": len(bad), "rule": rule,
                                   "examples": [rows[i].get(cname) for i in bad[:3]]}
            if bad:
                self._rule("domain_violation", "P9", cname, "flag",
                           rule, len(bad),
                           "取值域约束（单位/物理意义）被违反，标记并保留原值供人工确认",
                           domain_flags[cname])
                anomalies.append({
                    "type": "domain_violation", "column": cname,
                    "message": f"{cname} 有 {len(bad)} 个值超出允许范围 {rule}",
                    "examples": domain_flags[cname]["examples"],
                })

        # ---- P10 剩余缺失（非数值列） --------------------------------- #
        residual_missing = {}
        for c in columns:
            if c.kind == "text":
                n = sum(1 for r in rows if r.get(c.name) is None)
                if n:
                    residual_missing[c.name] = n
                    self._rule("text_missing_kept", "P10", c.name, "keep",
                               {"n_missing": n}, n,
                               "文本列缺失不做填充（填充会伪造类别），保持缺失并在报告注明",
                               {"missing_rate": round(n / max(1, len(rows)), 4)})

        return {
            "rows": rows,
            "columns": columns,
            "rules": self.rules,
            "columns_dropped": columns_dropped,
            "flags": flags,
            "anomalies": anomalies,
            "impute": impute_stats,
            "outliers": outlier_summary,
            "domain": domain_flags,
            "residual_missing": residual_missing,
            "dropped_columns": sorted(dropped_names),
            "n_outlier_rows_dropped": del_outlier_total,
        }
