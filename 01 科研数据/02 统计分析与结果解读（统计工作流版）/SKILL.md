---
name: research-stats-analysis-interpretation
description: 科研统计分析与结果解读技能（描述统计→前提检验→推断方法自动选择→效应量→置信区间→可读解释，含回归/单样本/相关矩阵/图表）。当输入是带数据字典的科研表格（CSV/TSV/XLSX/JSON/SQLite，可能含哨兵/缺失/重复/分类标签大小写污染/数据库 QC 限值），需要描述统计、两组/多组/配对比较、连续变量关联、分类列联、线性回归、单样本参考值比较，并要求数值可从落盘表复算、按 output_contract 交付 result.json 时使用。不插补缺失、不把 p 值写成证明、不作因果推断。
---

# 科研统计分析与结果解读（v4）

面向“实验测量/随访/问卷/数据库导出表 + 数据字典 + 研究问题”这类输入：
先把脏表**不插补地**整理成可分析表，再按任务意图与数据设计**先验规定**地选择检验，
交付可复算的统计量、效应量、95% 置信区间、图表与能读懂、不越界的解释。

## 0. 什么时候用 / 不用

**用**：给了数据表（可选字典：单位、物理可行域、QC 规则、字段角色/分组）与研究问题，
要求描述统计、假设检验、效应量、置信区间、回归或结果解释，且要求别人能复算同一组数字。

**不用**：
- 只做表格清洗/质量报告 → 属相邻清洗课题（本 Skill 只在统计所需范围内清洗并留痕）。
- 实验方案设计、样本量估算、论文写作、机器学习预测建模 → 不属本 Skill（可用线性回归解释关联）。
- 没有表也没有数据 → 不编造数据，直接 `status=failed` 并说明缺什么。

## 1. 运行时事实（每次先确认，别凭记忆）

1. 输入在 `/input`（`case.json`、`task.md`、表/字典/任务说明）；产出写 `/app/output`，中间件写 `/app/work`。
2. `output_contract` **逐案例变化**，`result.json` 必须覆盖它列出的**全部字段**；
   字段名可能叫 `descriptive` 也可能叫 `summary_stats` —— **不要写死字段名**，用 `align_contract.py` 按语义落位。
3. 表可能是 CSV/TSV/XLSX/JSON 记录数组/SQLite；字典可能是 JSON 或 YAML；文件名逐案例不同 → **按内容/角色发现，不认文件名**。
4. 预算：64 次模型请求 / 900 秒 / 单次响应 16384 tokens。优先**一条命令**跑完，再按需重跑单步，不要逐步试错。
5. 脚本在本 SKILL.md 同目录的 `scripts/`。当前工作目录常不是 Skill 目录（通常安装在 `/skills/weekly-skill`）→
   先定位 `SKILL_DIR="<SKILL.md 所在目录>"`，**务必用绝对路径** `/input`、`/app/work`、`/app/output`：

```bash
SKILL_DIR="<SKILL.md 所在目录，通常 /skills/weekly-skill>"
python "$SKILL_DIR/scripts/run_case.py" --input /input --work /app/work --out /app/output
python "$SKILL_DIR/scripts/verify_stats.py" --out /app/output --work /app/work
```

> `run_case.py` 已内置第二遍确定性复跑、独立复核与 `result.json` 契约落位；上面两条是默认完整流程。
> 只需一条命令时运行第一条即可（内部会调用复核与复跑；若复核失败会降级 `partial`）。

## 2. 硬规则（违反即扣分；编号供解释与自查引用）

- **H1 不插补、不造数**：缺失/哨兵/越界/不可解析值只登记状态并排除，绝不填均值/中位数/前值/回归值；
  不做没有数据的推断；不把缺失当 0，也不把真值 0 当缺失。
- **H2 前提检验先行**：做任何参数检验前必须检验并报告：正态性（Shapiro-Wilk；n>5000 用确定性等距子样本并说明）、
  方差齐性（Levene，中位数中心；正态时并报 Bartlett）、独立性（设计假设，数据无法检验须明说）。
  不做“三组数据塞两样本 t 检验”。
- **H3 方法由预先规定的规则自动选**：
  - 两组独立：两正态且方差齐 → Student t；两正态方差不齐 → Welch t；
    正态性不满足且小样本 → Mann-Whitney U（大样本也可用 Welch + 非参数对照）；并报告敏感性对照。
  - ≥3 组独立：全正态且方差齐 → One-way ANOVA；全正态方差不齐 → Welch ANOVA；
    正态性不满足 → Kruskal-Wallis。**仅总体检验 p<0.05 才做事后两两比较**，原始 p 用 **Holm** 校正（报告 family size）。
  - 配对：差值正态 → 配对 t；否则 Wilcoxon 符号秩（零差值剔除并报有效 n）。
  - 两连续变量关联：两变量正态（且 n≥10）→ Pearson r；否则 Spearman ρ（Pearson 作敏感性对照；反之亦然）。
  - 两分类变量：列联表卡方；2×2 且最小期望频数<5 → Fisher 精确检验；效应量 Cramér's V。
  - 单样本与参考值：样本正态 → 单样本 t；否则 Wilcoxon 符号秩（效应量 Cohen's dz 或 rank-biserial r）。
  - 回归（任务明确要求回归/预测/影响因素）：多元线性 OLS，报告系数、标准误、t、p、95% CI、标准化 β、
    R²/调整 R²、F 检验、残差正态/BP 异方差/VIF/Durbin-Watson；不把观测数据回归当因果。
  - **任务只要求描述/清洗/质量**（无推断/比较/关联/回归语义）：不强行做推断，输出描述统计与质量证据，
    `status=success`；若仅有描述需求但设计无法确认，则 `descriptive_only`。
  - **禁止“反复换方法凑显著”**：主方法与敏感性对照都预先写入结果，不挑选显著的那个当结论。
- **H4 效应量与区间必须给**：只给 p 值 = 未完成。两组给 Hedges' g（Cohen's d 修正）或 rank-biserial r；
  多组给 η²（附 ω²）或 ε²；配对给 Cohen's dz 或 rank-biserial；相关给 r/ρ 与 R²；列联给 Cramér's V；
  回归给 R²。关键估计给 95% CI 且 **lower ≤ estimate ≤ upper**；说明区间含义，**不得把 CI 当作个体取值范围**。
- **H5 解释不越界**：区分统计显著与实际/工程意义；p<0.05 不得写“证明”；相关/观察性差异不得写成“提高/导致”；
  不显著不得写“证明无差异”；每条结论带数字与方向，并写不适用条件、剩余不确定性与需人工确认环节。
- **H6 逐格留痕与可复算**：每条改动/缺失登记有 `原值→新值 + rule_id + 源文件物理行号 locator`；
  报告/`result.json` 的数字由落盘 `clean_table.csv` 重算（`verify_stats.py` 独立复核），不复用中间结论自证。
- **H7 重复记录不静默处理**：清洗后整行完全相同的重复保留首条、其余删除并登记被删行 locator 与 kept_row；
  默认 `drop_exact`；若判定为独立实验重复可用 `--duplicate-policy flag_only` 只标记不删。
- **H8 分类标签规范化可回查**：同一水平的大小写/首尾空白变体（如 `IRIS-SETOSA` / ` Iris-setosa `）
  归到出现最多的规范写法（R10），避免把 3 组错算成 5 组；每条规范化入 change_log。
- **H9 不确定就写不确定**：样本量不足、方差为零、缺失比例过高、假设不成立、单位不明/缺失、未识别设计、
  复核不过、契约字段只能补默认值 → 写进 `uncertainty` 并把 `status` 降为 `partial`（完全无法处理写 `failed`）。
- **H10 确定性**：固定随机种子 `SEED=20261214`；记录 Python/numpy/scipy/pandas 版本；同输入第二遍运行
  关键产物（含表格/JSON/报告/PNG 图）逐字节一致。

## 3. 步骤（由 `run_case.py` 自动完成）

### Step 0 意图与输入发现
- 先读 `/input/case.json` 的 `output_contract`（兼容 `outputContract`/嵌套 `fields`/JSON-Schema `properties`），
  列出字段清单写 `work/01_contract.json`。
- 认表/字典/任务说明：先看 `case.json` 的 `files` 映射，否则按扩展名与内容特征（`units/physical_bounds/qc_rules/fields`）认；
  认不准用 `--set table=<相对路径>` 覆盖，不静默忽略未识别文件。
- 没有任务说明/字典：继续做能确定的部分并在 `uncertainty` 写明（不猜单位换算）。
- **任务意图**：任务说明只要求描述/清洗/质量检查（且明确不要求推断检验）时，不强行做推断；
  有比较/差异/相关/关联/回归/预测/参考值等语义才选择相应设计（识别依据写进 `method.rationale`）。
- **SQLite**：只读打开，记录所有表/视图、行数、字段类型（`db_profile.json`）；
  选行数最多的表为主表；若辅助表具有 `lower/upper/unit` 列且键值对应主表字段名，自动作为字段 QC 限值/单位参与清洗并留痕；
  若 `case.json` 提供 `sql`/`query` 或 `task.md` 中有 sql 代码块（SELECT/WITH），则执行该查询并把结果当表分析（记录 `sql_evidence.json`）。
  未关联的辅助表写入 `uncertainty`，不猜测 JOIN。

### Step 1 清洗与盘点（规则外置 + 逐格留痕）
`clean_dataset`（`stats_core.py`）对每个单元格判状态并写日志（R01–R10）：

| 规则 | 处理 |
|-|-|
| R01 | 短行补空/超长截断并登记 |
| R02 | 数值带单位后缀：与字典单位一致 → 剥离并记录；不一致/未知 → `unit_unknown` 排除并记不确定 |
| R03 | 越出字典/QC 物理可行域 → 排除（不插补、不改值），登记 `out_of_range` |
| R04 | 数值规范写法（千分位/全角/科学计数）保持数值不变 |
| R05 | 哨兵 `-999/-9999`（及字典 qc_rules 提到的哨兵）→ `sentinel` 缺失，保持空 |
| R06 | 空白/NA/ND/`<LOD` → `blank/nd/lod` 缺失，保持空 |
| R07 | 数值列中不可解析文本 → `text` 缺失并登记 |
| R08 | 文本首尾/重复空白归一 |
| R09 | 清洗后整行完全重复：保留首条，其余删除并登记 kept_row/locator |
| R10 | 分类标签大小写/空白同义变体归到规范写法 |

输出：`clean_table.csv`（缺失为空，不插补）、`change_log.csv`、`dropped_rows.csv`、`missing_states.csv`、`field_profile.csv`。
异常值另由 `detect_outliers` 统一标记（MAD 稳健 z>3.5 **且**越过 Tukey 1.5×IQR 内篱笆，或 Tukey 3×IQR 远端点，
避免零膨胀/强偏态下一片正常上尾值被误标）：**只写 `outlier_flags.csv`，不删除不改值**；
主方法额外给“剔除标记行后”的敏感性对照（不替代主结果）。

### Step 2 描述统计
- 全数值字段：n、缺失数、均值、均值 95% CI（t 区间）、中位数、SD(ddof=1)、SE、Q1/Q3（线性插值）、min/max、偏度，并写单位。
- 分类字段：n 与各水平频数/占比。
- 分组设计附各组描述（含每组均值 95% CI）；配对附两变量与差值描述。输出 `descriptive_stats.csv`。

### Step 3 设计识别 → 前提检验 → 方法选择 → 效应量与区间
- 设计识别顺序：`--spec`/`case.json` 的 `analysis|design|stats` 显式声明 → 任务意图（纯描述不推断）→ 单样本参考值
  → 配对关键词 → 分组列+组词/字典角色 → 列联 → 回归（任务明确回归/预测/影响因素）→ 两连续变量相关 → 描述-only。
  分组列支持文本列与数值低基数（如 wine `class`=1/2/3）；任务文本点名了哪个指标就优先用哪个。
- 前提检验写入 `assumption_checks.csv` 与 `method.assumptions`；方法选择依据写入 `method.rationale`。
- 效应量、CI、检验统计量/自由度/p 值写入 `effect_size`、`confidence_interval`、`results`；总体显著才做 Holm 事后比较并写入 `posthoc`。
- **补充分析（探索性，不替代主分析）**：`supplementary.json` +
  `correlation_matrix.csv`（连续变量两两 Pearson/Spearman，family 内 Holm 校正）、
  `group_outcomes.csv`（分组设计下所有数值指标的总体检验，Holm）、
  `supplementary_simple_models.csv`（相关/回归目标对各连续变量的单变量 OLS，Holm）；
  回归另有 `regression_coefficients.csv`。所有补充结果明确标注探索性。
- 需要人工指定设计时写 JSON 并用 `--spec`：
  `{"type":"multi_group","group_col":"species","value_col":"petal_length"}`；
  类型：`two_group`/`multi_group`/`paired`/`correlation`/`categorical_association`/`regression`/`one_sample`（带 `mu0`）/`descriptive_only`。

### Step 4 图表与可视化（`viz.py`，matplotlib 缺失时降级记录）
按变量类型与设计选择图表（并写 `chart_selection.json` 说明依据）：
- 缺失 → `fig_missingness.png`；连续变量 → `fig_distributions.png` + `fig_qq_plots.png`；
- 分组 → `fig_group_compare.png`（箱线图+散点+均值95%CI，不画只有均值的柱状图）；
- 相关 → `fig_correlation_scatter.png`（散点+OLS 线+95%CI 带）；
- 回归 → `fig_regression_diagnostics.png`（残差-拟合 + 残差 Q-Q）；
- 配对 → `fig_paired_comparison.png`（前后连线+差值直方图）；
- 列联 → `fig_categorical_association.png`（组内比例堆叠条+标注 n）；
- 单样本 → `fig_one_sample.png`。
所有图英文轴标签（字段原名）+ 单位，固定 150dpi、无时间戳/可变 metadata，PNG 逐字节可复现。

### Step 5 独立复核与确定性
```bash
python "$SKILL_DIR/scripts/verify_stats.py" --out /app/output --work /app/work
```
不复用主分析结论：从 `clean_table.csv` 重算行数/哨兵残留/缺失未插补/描述统计/主检验统计量与 p（含 t/Welch/MWU/ANOVA/Welch ANOVA/KW/配对/相关/列联/单样本/回归）/效应量/CI 自洽/契约字段覆盖；
任一项不过 → `status=partial`，不得声称完成。`run_case.py` 默认再做第二遍运行逐字节比对写 `work/determinism.json`。

### Step 6 交付
- `/app/output`：`clean_table.csv`、`change_log.csv`、`dropped_rows.csv`、`missing_states.csv`、`field_profile.csv`、
  `outlier_flags.csv`、`descriptive_stats.csv`、`assumption_checks.csv`、`stats_results.json`、
  `supplementary.json`、`figures.json`、`chart_selection.json`、`fig_*.png`、`analysis_report.md`、`usage.md`、
  `verification.json`、`run_manifest.json`、`code/`（脚本快照）、`result.json`；
  条件文件：`correlation_matrix.csv`、`group_outcomes.csv`、`supplementary_simple_models.csv`、
  `regression_coefficients.csv`、`db_profile.json`、`sql_evidence.json`。
- `result.json` 用 `align_contract.py` 按 `output_contract` 语义落位（类型感知，标量与对象不混填）；
  `_contract_report.json` 写 `work/`，其中 `defaulted_by_type` 非空说明有字段只是按类型占位，必须补齐否则 `status=partial`。
- `result.json` 额外自带：`data_quality`、`supplementary`、`figures`/`visualizations`、`conclusion`、
  `sample_size`、`p_value`、`test_statistic`、`effect_size_value`、`ci_lower/ci_upper`、`reproducibility` 等常用别名，
  方便契约字段名不同也能落到真实值。
- 重新对齐单步：`python "$SKILL_DIR/scripts/align_contract.py" --case /input/case.json --values /app/work/values.json --out /app/output/result.json`。

## 4. 脚本

| 脚本 | 作用 | 失败时 |
|-|-|-|
| `run_case.py` | 端到端 Step0–6 + 第二遍确定性比对 | 无表/空表 → `status=failed` 不造结果；读表异常 → 如实报错 |
| `stats_core.py` | 清洗/描述/前提检验/方法选择/效应量/CI/解释/回归/单样本/补充分析 | 零方差、单样本组、空列 → 降级 partial/failed 并写明 |
| `viz.py` | 按设计生成确定性 PNG 图 + 图表选择原则 | 无 matplotlib → 记录原因，不影响主流程与结果 |
| `verify_stats.py` | 独立复算复核 | 任一项不过 → 退出码 1，`verification.json` 列差异 |
| `align_contract.py` + `contract_adapter.py` | 契约发现、语义/类型落位、别名/嵌套/Schema 适配 | 缺字段按类型补并标 defaulted，status 降 partial |
| `discover_inputs.py` | 按内容判输入角色（抽样/覆盖） | 低置信度提示 `--set` |
| `cleanlib.py` | 读表/编码探测/数值解析/四态分类底座 | 编码逐种试读并记录 |
| `selftest.py` | 20 项夹具自测（各设计/退化/清洗/契约/回归/单样本/图表/SQLite） | 任一项 FAIL → 退出码 1，不得交付 |

## 5. 异常处理（逐条给处置，不许沉默）

| 情况 | 处置 |
|-|-|
| 空表/只有表头/全空行 | `status=failed`，说明无可分析数据，不产出假表 |
| 表格损坏/编码乱码 | 逐编码试读并记录实际编码与替换字符；都不行 → `failed` 并报原因 |
| SQLite 连接失败/无表/损坏 | 只读连接失败如实报 `failed`，不伪造查询结果 |
| SQLite 辅助表/多表 | 主表选行数最多；可对应字段的 QC 限值表自动附加单位/范围；其余写 `uncertainty` 与 `db_profile.json` |
| SQL 查询失败/非只读 | 报错并记录 `sql_evidence.json`（不执行写操作），回退默认读主表或如实失败 |
| 样本量不足（n<3 或某组 n<2） | 仅描述统计，`status=partial`，写 `uncertainty`（样本量不足） |
| 组内/差值方差为零（常数） | 不做无定义的检验，`partial/failed`，效应量置空并说明 |
| 缺失比例过高/整列缺失 | 缺失率≥20% 告警、≥50% 标 severe（不建议用于推断）；该列不进入强推断，写 `uncertainty` 与报告 §3 表 |
| 多表 / SQLite 多表 | 选行数最多的主表分析；其余表列入 `uncertainty` 与 manifest，不静默忽略 |
| 统计假设不成立（正态/方差齐） | 自动切非参数或 Welch，并报告敏感性对照 |
| 单位不明/单位后缀不匹配 | 不猜测换算；登记 `unit_unknown` 排除并写不确定 |
| 分类标签大小写/空白变体 | R10 规范化为同一水平并逐条记录，防止组数虚增 |
| 潜在异常值（稳健 z/Tukey 远端点） | 只标记进 `outlier_flags.csv`，不删不盖帽；给剔除标记行的敏感性对照 |
| 契约是 JSON-Schema 形态（type/properties/required） | `contract_adapter` 解析 properties 并按 required 校验；字段语义/类型落位 |
| 契约字段语义无法映射 | 按类型占位并在 `_contract_report.json` 标 defaulted，`status=partial` |
| 多表/多文件 | 主表按 files 声明优先；其余列 `work/00_manifest.json` 并在 uncertainty 提醒未分析 |
| 中文路径/Windows 与 Linux | 全部用 `pathlib`/`os.path` 相对路径，不写死盘符；输出 UTF-8 |

## 6. 交付前自查

- [ ] `result.json` 含 `case_id` 且覆盖 `output_contract` 全部字段，是真实值而非类型占位
- [ ] `status` 诚实（有未决项/复核不过 → `partial`；空表/无表 → `failed`；纯描述任务完成 → `success`）
- [ ] `verification.json` 的 `all_pass=true`；报告数字能从 `clean_table.csv` 复算
- [ ] 缺失/哨兵/越界未插补；真值 0 保留；重复删除有 kept_row + locator
- [ ] 每条改动/规范化都有 rule_id + locator（`change_log.csv`）
- [ ] 前提检验（正态/方差齐/独立）已做且有 p 值；方法选择有依据；未三组套两样本 t
- [ ] 效应量与 95% CI 都有，CI 含点估计；多重比较已 Holm 校正（主事后与补充探索分别校正）
- [ ] 回归：系数表、R² CI、F 检验、残差/异方差/VIF/DW 诊断齐全（如适用）
- [ ] 图：至少配设计相关图与缺失图（如 matplotlib 可用），`chart_selection.json` 说明依据
- [ ] 解释区分统计显著与实际意义、不做因果/证明化表述、写明限制与不确定性
- [ ] 种子与依赖版本已记录；第二遍运行逐字节一致（含 PNG）
- [ ] `python "$SKILL_DIR/scripts/selftest.py"` 20/20 通过
- [ ] 提交包里没有二进制文件（pdf/docx/pptx/png…）；PNG 图只作为运行时产物在 `/app/output`

## 7. 最小调用示例（示意，非正式案例结果）

```bash
SKILL_DIR="<SKILL.md 所在目录，通常 /skills/weekly-skill>"
python "$SKILL_DIR/scripts/run_case.py" --input /input --work /app/work --out /app/output
python "$SKILL_DIR/scripts/verify_stats.py" --out /app/output --work /app/work
python "$SKILL_DIR/scripts/selftest.py"
```
示意输出（**示例，不是本次或平台的得分**）：
`/app/output/result.json` 顶层（契约字段以实际 `case.json` 为准）：
```json
{"case_id":"<案例ID>","status":"success",
 "descriptive":{"columns":{"<字段>":{"n":100,"mean":12.3,"sd":1.2,"unit":"MPa"}}},
 "method":{"design":"correlation","test_name":"spearman_rho","label":"Spearman 秩相关...",
           "assumptions":{"normality_x":{"p_value":0.001},"variance_homogeneity":{"equal_var":true}}},
 "effect_size":{"type":"spearman_rho","value":0.46,"ci_lower":0.41,"ci_upper":0.51,"magnitude":"中等"},
 "confidence_interval":{"estimate":0.46,"lower":0.41,"upper":0.51,"level":0.95},
 "interpretation":"【结论】...【解释】...【实际意义与因果】...【不适用条件与限制】...",
 "supplementary":{"correlation_matrix":[],"simple_models":[],"group_outcomes":[]},
 "figures":[{"file":"fig_correlation_scatter.png","chart_type":"scatter_with_ols_and_ci"}],
 "sample_size":100,"p_value":0.0001,"test_statistic":0.46,
 "effect_size_value":0.46,"ci_lower":0.41,"ci_upper":0.51}
```
方法判定表、公式与阈值见 `references/`：`input-and-contract.md`、`cleaning-rules.md`、
`method-selection.md`、`effect-size-ci.md`、`interpretation-limits.md`、`example-walkthrough.md`；
可复用配置模板见 `templates/analysis_spec.template.json` 与 `templates/report-outline.md`。
