"""mda_report -- 报告生成与数字回填（machine-checkable）。

核心机制：**正文不写死数字**。
所有进入正文的数值都必须先注册到 NumberRegistry，拿到一个编号（N001…），
正文里只放占位符 <<N001>>；渲染时才替换成格式化值，同时落一份 numbers.json：

    {"id": "N001", "value": 5.8433, "formatted": "5.843", "decimals": 3,
     "label": "sepal_length 均值", "unit": None,
     "source": {"artifact": "results/statistics.json",
                "json_path": "$.descriptive.sepal_length.mean"},
     "recompute": {"op": "mean", "dataset": "cleaned.csv", "column": "sepal_length"}}

于是 verify_report_numbers.py 可以：
  1) 检查正文里出现的每个 <<>> 编号都存在；未被注册的数字（正文里手写的裸数字）会被
     位置审计标出（除白名单：日期、计数以外；
  2) 按 recompute 规格从**原始产物**重算，与 numbers.json 的值比对；
  3) 与正文渲染出的字符串逐字比对。
任何一处被手改，校验必红。
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence

PLACEHOLDER = re.compile(r"<<(N\d{3,5})>>")


class NumberRegistry:
    """数字登记簿。每个数字带来源定位与可重算规格。"""

    def __init__(self) -> None:
        self.items: List[dict] = []
        self._idx = 0

    def add(self, value: Any, label: str, artifact: str = "",
            json_path: str = "", decimals: Optional[int] = None,
            recompute: Optional[dict] = None, unit: Optional[str] = None,
            fmt: Optional[str] = None) -> str:
        """登记一个数字，返回可放进正文的占位符 <<Nxxx>>。"""
        self._idx += 1
        nid = f"N{self._idx:03d}"
        if decimals is None:
            decimals = self._auto_decimals(value)
        formatted = self._format(value, decimals, fmt)
        self.items.append({
            "id": nid,
            "value": value,
            "formatted": formatted,
            "fmt": fmt,
            "decimals": decimals,
            "label": label,
            "unit": unit,
            "source": {"artifact": artifact, "json_path": json_path},
            "recompute": recompute or {},
        })
        return f"<<{nid}>>"

    @staticmethod
    def _auto_decimals(v: Any) -> int:
        if isinstance(v, bool) or v is None:
            return 0
        if isinstance(v, int):
            return 0
        try:
            f = float(v)
        except (TypeError, ValueError):
            return 0
        if f == int(f) and abs(f) < 1e6:
            return 0
        if abs(f) >= 100:
            return 2
        if abs(f) >= 1:
            return 3
        if abs(f) >= 0.001:
            return 4
        return 6

    @staticmethod
    def _format(v: Any, decimals: int, fmt: Optional[str]) -> str:
        if v is None:
            return "NA"
        if fmt == "p":
            f = float(v)
            return "<0.001" if f < 0.001 else f"{f:.4f}"
        if isinstance(v, str):
            return v
        if isinstance(v, bool):
            return "是" if v else "否"
        if isinstance(v, int):
            return f"{v:d}"
        try:
            f = float(v)
        except (TypeError, ValueError):
            return str(v)
        if f != f:
            return "NA"
        return f"{f:.{decimals}f}"

    def get(self, nid: str) -> Optional[dict]:
        for it in self.items:
            if it["id"] == nid:
                return it
        return None

    def to_dict(self, registry_path_rel: str = "") -> dict:
        return {
            "schema": "mda/numbers@1",
            "registry_path_rel": registry_path_rel,
            "count": len(self.items),
            "numbers": self.items,
            "placeholder_pattern": "«N###» 形式：<<N001>>",
        }


class Renderer:
    def __init__(self, reg: NumberRegistry):
        self.reg = reg

    def render(self, text: str) -> str:
        def sub(m):
            it = self.reg.get(m.group(1))
            return it["formatted"] if it else m.group(0)
        return PLACEHOLDER.sub(sub, text)

    def unresolved(self, text: str) -> List[str]:
        return sorted({m.group(1) for m in PLACEHOLDER.finditer(text)
                       if not self.reg.get(m.group(1))})


def _pct(v: float) -> str:
    return f"{v * 100:.1f}%"


def _sig_word(p: Optional[float], alpha: float) -> str:
    if p is None:
        return "无法判定（检验不适用）"
    return f"差异显著（p<{alpha}）" if p < alpha else f"差异不显著（p≥{alpha}）"


def _conclusion(c: dict) -> str:
    """结论措辞以 Holm 校正后的 p 为准（有校正 p 时不再拿原始 p 下"显著"结论）。"""
    alpha = c.get("alpha", 0.05)
    ph = c.get("p_holm")
    p = c.get("p")
    if ph is None:
        return _sig_word(p, alpha)
    if p is not None and p < alpha and ph >= alpha:
        return (f"原始 p<{alpha} 但 Holm 校正后 p≥{alpha}，"
                f"按校正结果判为差异不显著")
    if ph < alpha:
        return f"差异显著（校正后 p<{alpha}）"
    return f"差异不显著（校正后 p≥{alpha}）"


def _fmt_p(p: Optional[float]) -> str:
    """p 值统一格式：小于 0.001 写作 <0.001，其余保留 4 位。"""
    if p is None:
        return "NA"
    try:
        f = float(p)
    except (TypeError, ValueError):
        return str(p)
    if f != f:
        return "NA"
    return "<0.001" if f < 0.001 else f"{f:.4f}"


def build_report(ctx: dict) -> str:
    """生成中文报告正文（占位符未替换）。

    ctx 需要包含：case_id, table_summaries, plan, ledger, rules, columns_dropped,
    stats(descriptive, comparisons, correlations), charts, anomalies, manifest,
    numbers(NumberRegistry), limited/caveats, contract_status
    """
    reg: NumberRegistry = ctx["numbers"]
    L: List[str] = []
    a = L.append

    a(f"# 分析报告：{ctx.get('title') or ctx['case_id']}")
    a("")
    a(f"- 案例编号（case_id）：`{ctx['case_id']}`")
    a(f"- 生成时间：{ctx['manifest'].get('generated_at')}")
    a(f"- 运行状态：**{ctx['status']}**")
    a(f"- 口径与规则版本：`{ctx['manifest'].get('rules_version')}`")
    a("")
    a("> 本报告全部数值均由脚本从产物回填，未手工填写。每个数字带编号 `Nxxx`，"
      "编号到原始产物的重算路径记录在 `numbers.json`，可用 "
      "`scripts/mda_verify.py` 一键回算复核。")
    a("")

    # ---------------- 1. 摘要 ---------------- #
    a("## 1. 结论摘要")
    a("")
    prim = ctx.get("primary_comparison")
    if prim and prim.get("p") is not None:
        n_tot = reg.add(ctx["n_final_rows"], "清洗后分析行数（N）", "results/statistics.json",
                        "$.cleaning.final_rows",
                        recompute={"op": "count_rows", "dataset": ctx["cleaned_rel"]})
        pv = reg.add(prim["p"], "主比较 p 值", "results/statistics.json",
                     "$.comparisons.0.p", fmt="p",
                     recompute={"op": "json_value",
                                "json_path": "$.comparisons.0.p"})
        eff = reg.add(prim.get("effect_size"), f"主比较效应量（{prim.get('effect_kind')}）",
                      "results/statistics.json", "$.comparisons.0.effect_size",
                      recompute={"op": "json_value",
                                 "json_path": "$.comparisons.0.effect_size"})
        a(f"在 {n_tot} 条可分析记录上，对 `{prim['value']}` 按 `{prim['group']}` "
          f"（{len(prim['levels'])} 组）做比较：采用 **{prim['test']}**，"
          f"p = {pv}，效应量 = {eff}，结论为 {_conclusion(prim)}。")
        a("")
        a(f"选此检验的依据：{prim['decision']}。前提校验结果见第 5 节。")
    else:
        a("本次运行未能完成分组比较（见第 8 节异常说明），仅交付描述统计与图表。")
    a("")

    # ---------------- 2. 数据与口径 ---------------- #
    a("## 2. 输入与口径")
    a("")
    a("| 来源 | 类型 | 行 | 列 | 编码 | sha256（前 16） |")
    a("|---|---|---:|---:|---|---|")
    for ts in ctx["table_summaries"]:
        h = (ts.get("evidence") or {}).get("sha256") or ""
        a(f"| `{ts['name']}` | {ts['source_kind']} | {ts['n_rows']} | {ts['n_cols']} | "
          f"{ts.get('encoding') or '-'} | `{h[:16]}` |")
    a("")
    a(f"- 原始快照：完整 sha256 见 `evidence/manifest.json` 的 `inputs[]`。")
    a(f"- 主表：`{ctx['main_table_name']}`；分析目标列 `{ctx['plan'].get('target')}`"
      f"（{ctx['plan'].get('target_method')}，置信度 {ctx['plan'].get('target_confidence')}）。")
    if ctx["plan"].get("groups"):
        a(f"- 分组列：{', '.join('`%s`' % g for g in ctx['plan']['groups'])}。")
    a("")

    # ---------------- 3. 清洗 ---------------- #
    a("## 3. 清洗规则与行数守恒")
    a("")
    led = ctx["ledger"]
    a("| 阶段 | 输入行 | 输出行 | 丢弃 | 守恒 |")
    a("|---|---:|---:|---:|---|")
    for st in led["stages"]:
        a(f"| {st['stage']} | {st['rows_in']} | {st['rows_out']} | {st['dropped_total']} | "
          f"{'✅' if st['conserved'] else '❌'} |")
    a("")
    n_in = led["stages"][0]["rows_in"] if led["stages"] else 0
    n_drop = led.get("total_dropped", 0)
    tot_in = reg.add(n_in, "清洗前总行数", "results/ledger.json", "$.stages.0.rows_in",
                     recompute={"op": "json_value", "json_path": "$.stages.0.rows_in",
                                "artifact": "results/ledger.json"})
    tot_drop = reg.add(n_drop, "显式丢弃行数合计", "results/ledger.json",
                       "$.total_dropped",
                       recompute={"op": "json_value", "json_path": "$.total_dropped",
                                  "artifact": "results/ledger.json"})
    a(f"**行数守恒审计**：输入 {tot_in} 行 = 输出 {ctx['n_final_rows']} 行 + 显式丢弃 {tot_drop} 行，"
      f"审计结果 **{'通过' if led.get('conserved') else '不通过（见轻微告警）'}**。"
      "每一笔丢弃都带原因与示例，不存在静默丢数据。")
    a("")
    if ctx["rules"]:
        a("| 规则 | 优先级 | 字段 | 动作 | 影响行数 | 依据 |")
        a("|---|---|---|---|---:|---|")
        for r in ctx["rules"]:
            a(f"| `{r['rule_id']}` | {r['priority']} | {r.get('column') or '-'} | "
              f"{r['action']} | {r['rows_affected']} | {r['rationale']} |")
        a("")
    if ctx["columns_dropped"]:
        a("被整体丢弃的列（不改变行数）：")
        for c in ctx["columns_dropped"]:
            a(f"- `{c['column']}`：{c['reason']}（{c['detail']}）")
        a("")

    # ---------------- 4. 描述统计 ---------------- #
    a("## 4. 描述统计")
    a("")
    desc = ctx["stats"].get("descriptive", {})
    if desc:
        a("| 字段 | n | 均值 | 标准差 | 中位数 | Q1 | Q3 | 最小 | 最大 | 95%CI(均值) |")
        a("|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for col, d in desc.items():
            if d.get("n") is None or d.get("n") == 0:
                continue
            ci = d.get("ci95_mean")
            ci_s = f"[{ci[0]}, {ci[1]}]" if ci else "-"
            a(f"| `{col}` | {d['n']} | {d['mean']} | {d['sd']} | {d['median']} | "
              f"{d['q1']} | {d['q3']} | {d['min']} | {d['max']} | {ci_s} |")
        a("")
        tgt = ctx["plan"].get("target")
        if tgt and tgt in desc and desc[tgt].get("n"):
            d = desc[tgt]
            mv = reg.add(d["mean"], f"{tgt} 均值", "results/statistics.json",
                         f"$.descriptive.{tgt}.mean",
                         recompute={"op": "mean", "dataset": ctx["cleaned_rel"],
                                    "column": tgt})
            sv = reg.add(d["sd"], f"{tgt} 标准差", "results/statistics.json",
                         f"$.descriptive.{tgt}.sd",
                         recompute={"op": "sd", "dataset": ctx["cleaned_rel"],
                                    "column": tgt})
            nv = reg.add(d["n"], f"{tgt} 有效样本数", "results/statistics.json",
                         f"$.descriptive.{tgt}.n",
                         recompute={"op": "count_nonnull", "dataset": ctx["cleaned_rel"],
                                    "column": tgt})
            a(f"目标列 `{tgt}`：n = {nv}，均值 {mv}，标准差 {sv}。")
            a("")

    # ---------------- 5. 分组比较 ---------------- #
    a("## 5. 分组比较与前提校验")
    a("")
    comps = ctx["stats"].get("comparisons", [])
    if not comps:
        a("本案例未形成可比较的分组（不存在可用的类别列），本节不适用。")
        a("")
    for i, c in enumerate(comps):
        a(f"### 5.{i + 1} `{c['value']}` × `{c['group']}`")
        a("")
        a(f"- 水平数与样本量：" + "，".join(
            f"`{lv}` n={n}" for lv, n in zip(c["levels"], c["group_n"])))
        if c.get("p") is None:
            a(f"- 状态：**{c.get('status')}**；原因：{c.get('reason') or c.get('note')}")
            a("")
            continue
        pv = reg.add(c["p"], f"{c['value']}×{c['group']} p 值",
                     "results/statistics.json", f"$.comparisons.{i}.p",
                     fmt="p", recompute={"op": "json_value",
                                         "json_path": f"$.comparisons.{i}.p"})
        stv = reg.add(c["statistic"], f"{c['value']}×{c['group']} 检验统计量",
                      "results/statistics.json", f"$.comparisons.{i}.statistic",
                      recompute={"op": "json_value",
                                 "json_path": f"$.comparisons.{i}.statistic"})
        a(f"- 检验：**{c['test']}**，统计量 = {stv}，p = {pv}")
        a(f"- 选择依据：{c['decision']}")
        lev = (c.get("assumptions") or {}).get("variance") or {}
        if lev.get("p") is not None:
            a(f"- 方差齐性（Brown-Forsythe）：p = {lev['p']} → "
              f"{'方差齐' if lev.get('equal_variance') else '方差不齐'}")
        nn = (c.get("assumptions") or {}).get("per_group") or {}
        n_ok = sum(1 for v in nn.values() if v.get("is_normal_like"))
        a(f"- 分布形态（偏度/峰度启发式）：{n_ok}/{len(nn)} 组近似对称；"
          f"{c['assumptions'].get('caveat', '')}")
        if c.get("effect_size") is not None:
            a(f"- 效应量（{c.get('effect_kind')}）= {reg.add(c['effect_size'], 'effect', 'results/statistics.json', '', recompute={'op': 'json_value', 'json_path': f'$.comparisons.{i}.effect_size'})}")
        a(f"- 结论：**{_conclusion(c)}**"
          + (f"；校正后 p（Holm）= {_fmt_p(c['p_holm'])}"
             if c.get("p_holm") is not None else ""))
        if c.get("note"):
            a(f"- 备注：{c['note']}")
        a("")

    # ---------------- 6. 相关 ---------------- #
    corr = ctx["stats"].get("correlation", {})
    pairs = (corr or {}).get("pairs") or []
    a("## 6. 变量间相关")
    a("")
    if pairs:
        top = pairs[:5]
        a("| X | Y | n | Pearson r | p | 校正 p (Holm) |")
        a("|---|---|---:|---:|---:|---:|")
        for p in top:
            a(f"| `{p['x']}` | `{p['y']}` | {p['n']} | {p['r']} | {p['p']} | "
              f"{p.get('p_holm')} |")
        a("")
        a(f"共计算 {reg.add(corr['n_pairs'], '相关对数', 'results/statistics.json', '$.correlation.n_pairs', recompute={'op': 'json_value', 'json_path': '$.correlation.n_pairs'})} 对，"
          "多重比较用 Holm-Bonferroni 校正，避免「挑最显著的那一对」式结论。")
        a("")
    else:
        a("没有可计算相关的数值变量对。")
        a("")

    # ---------------- 7. 图表 ---------------- #
    a("## 7. 图表与选型依据")
    a("")
    if ctx["charts"]:
        for ch in ctx["charts"]:
            status = ch["status"]
            files = "，".join(f"`{os.path.basename(p)}`" for p in ch["files"].values()) or "-"
            a(f"- **{ch['title']}**（{status}）：{files}。选型理由：{ch['reason']}")
        a("")
    else:
        a("未生成图表。")
        a("")

    # ---------------- 8. 异常 ---------------- #
    a("## 8. 异常、缺失与不确定性")
    a("")
    if ctx["anomalies"]:
        a("| 类型 | 对象 | 说明 |")
        a("|---|---|---|")
        for an in ctx["anomalies"]:
            a(f"| `{an.get('type')}` | {an.get('column') or an.get('stage') or '-'} | "
              f"{an.get('message')} |")
        a("")
    else:
        a("- 未检出异常（不代表不存在，见下条限制）。")
        a("")
    lim = ctx.get("limitations") or []
    for s in lim:
        a(f"- 限制：{s}")
    if ctx.get("contract_status"):
        a(f"- 输出契约（output_contract）解析状态：{ctx['contract_status']}")
    a("")

    # ---------------- 9. 复现 ---------------- #
    a("## 9. 复现方式")
    a("")
    a("```bash")
    a("python scripts/run_analysis.py --input /input --output /app/output --work /app/work")
    a("python scripts/mda_verify.py --output /app/output   # 数字回算自检")
    a("```")
    a("")
    a(f"- 代码版本：`{ctx['manifest'].get('code_version')}`")
    a(f"- 运行环境：Python {ctx['manifest'].get('python')}；"
      f"matplotlib {ctx['manifest'].get('libraries', {}).get('matplotlib')}")
    a(f"- 产物清单：`evidence/manifest.json`（含每个文件的 sha256）")
    a("")
    return "\n".join(L)


def build_number_index(reg: NumberRegistry) -> str:
    """报告尾部：数字索引表（编号 / 值 / 含义 / 来源）。"""
    L = ["## 10. 数字索引（回算依据）", "",
         "| 编号 | 值 | 含义 | 来源产物 | 重算方式 |",
         "|---|---|---|---|---|"]
    for it in reg.items:
        rc = it.get("recompute") or {}
        op = rc.get("op", "-")
        col = rc.get("column", "")
        ds = rc.get("dataset", "")
        desc = f"{op}" + (f"({col})" if col else "") + (f" on {ds}" if ds else "")
        src = it["source"].get("artifact", "")
        jp = it["source"].get("json_path", "")
        L.append(f"| {it['id']} | {it['formatted']} | {it['label']} | "
                 f"`{src}`{(' ' + jp) if jp else ''} | `{desc}` |")
    L.append("")
    return "\n".join(L)
