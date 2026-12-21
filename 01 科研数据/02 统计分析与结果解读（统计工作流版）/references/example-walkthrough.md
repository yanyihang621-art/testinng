# 最小走查示例（示意，非正式案例结果）

> 以下全部是**合成/示意数据**，仅说明接口与输出形态，不是平台案例结果、也不是任何得分。

## 1. 两组独立比较（示意）

输入 `input/task.md`：`比较 treatment 与 control 两组的 response（mg/dL）差异，先做前提检验。`
`input/data.csv` 含哨兵 `-999` 与一行完全重复。

```bash
SKILL_DIR="/skills/weekly-skill"
python "$SKILL_DIR/scripts/run_case.py" --input input --work work --out output
```

走查预期（数字为示意）：

1. `work/00_manifest.json` 认表/任务；`work/01_contract.json` 记录契约字段（假设为
   `descriptive, method, effect_size, confidence_interval, interpretation`）。
2. 清洗：`-999` 记 `sentinel` 保持空，重复行保留首条并登记 kept_row；`row_accounting.conserved=true`。
3. 前提检验：Shapiro-Wilk 两组 p 值、Levene p 值写入 `assumption_checks.csv`。
4. 若两正态但方差不齐 → `welch_t`；`effect_size = hedges_g`（含 95% CI）；`confidence_interval` 为均值差及 CI。
5. `verify_stats.py` 从 `clean_table.csv` 重算通过 → `verification.json all_pass=true`。
6. `result.json` 覆盖契约 5 字段 + `case_id/status/uncertainty/sources/artifacts`。

`work/summary.json`（示意）：
```json
{"case_id":"demo-two-group","status":"success","design":"two_group","test":"welch_t",
 "verification":"11/11","verification_all_pass":true,
 "contract_fields":["descriptive","method","effect_size","confidence_interval","interpretation"]}
```

## 2. 多组比较（示意）

任务：`比较 3 个 species 组的 petal_length 差异`。清洗把 `IRIS-SETOSA`/` Iris-setosa ` 归一为 `Iris-setosa`
（R10），组数保持 3。
- 若三组非正态 → Kruskal-Wallis；`effect_size.type=epsilon_squared` + bootstrap CI；
  总体显著才做 3 个两两 Mann-Whitney 并用 Holm 校正（`posthoc.pairs[].p_adj_holm`）。
- 若三组正态且方差齐 → One-way ANOVA；`eta_squared` + `omega_squared`；
  事后两两 Welch t + Holm，附 Hedges' g。
- 解释段落明确"总体显著但校正后无配对显著"时不得挑原始 p 显著的配对下结论。

## 3. 相关（示意）

任务：`研究 x 与 y 的关联`。若 x/y 正态性不满足（Shapiro p<.05）→ Spearman ρ 为主方法（bootstrap CI），
Pearson r 与 Fisher CI 作为敏感性对照；解释包含方向、量级、R²、异常点敏感性、非因果提醒。

## 4. 退化与失败（示意）

| 输入 | 结果 |
|-|-|
| 空 CSV（只有表头） | `status=failed`，不写 `clean_table.csv`，`interpretation` 说明原因 |
| 某组仅 1 个观测 | `status=partial`，仅描述统计，`uncertainty` 写"样本量不足" |
| 三组全为常数 3.0 | `status=failed`（差异不可定义），不编造 p 值 |
| 缺数据字典 | 单位标"未声明"，`uncertainty` 记字典缺失，不猜测单位换算 |

## 5. 人工指定设计（示意）

当任务说明措辞含糊时，可给 `--spec` 覆盖：
```json
{"type": "correlation", "x": "height_cm", "y": "weight_kg"}
```
```bash
python "$SKILL_DIR/scripts/run_case.py" --input input --work work --out output --spec spec.json
```

## 6. 自测与复核命令

```bash
python "$SKILL_DIR/scripts/selftest.py"                       # 20 项夹具自测
python "$SKILL_DIR/scripts/verify_stats.py" --out output --work work
```


## v4 快速检查清单（本地夹具/示例，不是平台得分）

- 纯描述任务（任务写明“不要求推断检验”）：`design=descriptive_only`、`status=success`、无推断 CI；
  配 `fig_missingness.png`/`fig_distributions.png`/`fig_qq_plots.png`。
- 回归任务（如 Concrete `compressive_strength ~ 8 个配料/龄期`）：`design=regression`、
  `test=multiple_linear_regression`、R²≈0.606（本地复刻故障表，独立复算 12/12）、
  `fig_regression_diagnostics.png` 与 `regression_coefficients.csv`。
- 单样本（Iris `petal_length` 对 μ0=3.5）：`test=one_sample_wilcoxon`（非正态）或 `one_sample_t`，
  报告 CI 与效应量；不复用配对命名。
- SQLite `lab.sqlite`：主表 `samples`（120 行），辅助表 `qc_limits` 自动附加 `conc_mg_per_L∈[0,100] mg/L`、
  `ph∈[0,14]`；`db_profile.json`、`sql_evidence.json` 留档；SQL 查询按只读执行并可作为表分析。
