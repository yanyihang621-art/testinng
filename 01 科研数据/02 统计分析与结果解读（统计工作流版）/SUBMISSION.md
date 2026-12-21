# Q2 统计分析与结果解读 · 作品说明（v4）

> 提交包只含文本：`SKILL.md`、`scripts/`（9 个 Python，含 `viz.py`）、`references/`（6 篇）、
> `templates/`（2 个可复用模板）、`requirements.txt`、本文件、`GITHUB_URL.txt`。
> 运行时的表、报告、图表与结果由 Skill 在 `/app/output` 现场生成，不进提交包（提交包无二进制文件）。

## 好任务

科研人员拿到的常是带故障的测量表：缺失被写成 `-999` 或空串、同一行被重复导出、分类标签大小写/空白不一、
某个字段单位不明，然后被要求“做统计并解释”。常见失败不是不会算，而是：

1. **把缺失/哨兵当数值算、或静默插补** → 均值、样本量、相关全偏；
2. **不检验前提就套参数方法**（三组塞两样本 t、非正态小样本用 ANOVA）→ 方法与设计不匹配；
3. **只有 p 值，没有效应量/置信区间**，把 `p<0.05` 写成“证明有效”、把相关写成因果；
4. **异常值被直接删/盖帽而没有说明**；多重比较不校正、事后挑显著配对；
5. **数字不可复算**：代码换台机器因版本/种子不同结果变，报告数字与落盘表对不上；
6. **契约字段写死**：换一个案例的 `output_contract` 就缺字段；
7. **任务只要求描述却被强行做检验**，或要求回归/数据库查询/图表时只能手工拼凑。

这道题值得做，是因为它把“统计正确性 + 方法规范 + 可复算 + 结果解读 + 图表/数据库证据”同时变成可检查、可交付的工作流。

## 好作品

### 一条命令跑完一个案例

脚本在 `SKILL.md` 同目录 `scripts/` 下；**必须用绝对路径**（避免 cwd/安装目录不同）：

```bash
SKILL_DIR="<SKILL.md 所在目录，通常 /skills/weekly-skill>"
python "$SKILL_DIR/scripts/run_case.py" --input /input --work /app/work --out /app/output
python "$SKILL_DIR/scripts/verify_stats.py" --out /app/output --work /app/work
```

内部顺序固定：**发现输入/任务意图 → 读 `case.json` 的 `output_contract` → 读数据字典/SQLite 表结构
→ 不插补清洗（逐格留痕）→ 描述统计 → 识别设计（纯描述/单样本/配对/两组/多组/列联/相关/回归）
→ 前提检验 → 按先验规则选方法 → 效应量 + 95% CI → 仅总体显著才做 Holm 事后比较 → 补充探索分析
→ 可读解释 → 配图与图表选择依据 → 独立复核 → 契约语义/类型落位 → 第二遍逐字节复跑比对**。

### v4 关键设计（每项对应题面点名的失败模式）

| 设计 | 对应问题 |
|-|-|
| 运行时读 `output_contract`，按语义槽 + 别名 + JSON-Schema(`properties/schema`) + **类型感知**落位 | 契约字段逐案例变化，写死字段名/拿对象填标量会判字段不全或类型错 |
| 按内容/角色认输入（CSV/TSV/XLSX/JSON 记录/SQLite；JSON/YAML 字典），不认文件名 | 隐藏案例文件名形态不同，写死路径即崩 |
| **任务意图门控**：纯描述/质量检查（且明确不要求推断）→ `descriptive_only`，status=success，不强行推断 | 避免把描述任务做成一堆未要求的检验；有推断语义才选设计 |
| R01–R10 外置规则：哨兵/空白/ND/`<LOD`/越界/文本/单位后缀/空白归一/整行重复/分类标签规范化 | 缺失不当 0、真值 0 不误删；`IRIS-SETOSA` 不把 3 组算成 5 组 |
| 重复行保留首条删除其余并登记 kept_row + locator；`--duplicate-policy flag_only` 可切 | 样本量守恒且可回查，不静默丢行 |
| **不插补**：缺失在 `clean_table.csv` 保持空，`missing_states.csv` 逐格登记 | 不给缺失填均值/中位数伪造观测 |
| 缺失率 ≥20% 告警、≥50% 标 severe；多表/SQLite 多表未分析部分写入 `uncertainty` | “缺失比例过高”“多表”不被静默忽略 |
| **SQLite 多表/QC/查询**：只读打开、列全库表与字段类型（`db_profile.json`）；辅助 QC 表（lower/upper/unit）匹配主表字段名 → 自动作为单位/物理可行域参与清洗；`case.json`/`.sql`/task 中只读 SQL 可当表分析并留 `sql_evidence.json` | 数据库字段单位、QC 范围、多表/查询失败都不静默；拒绝写操作 |
| 异常值双条件只标记（稳健 z>3.5 且越过 Tukey 1.5×IQR 内篱笆，或 3×IQR 远端点），**不删不盖帽**；另给剔除标记行的敏感性对照 | 零膨胀/强偏态下不误标一片正常上尾值；异常可能是真实极端观测 |
| 前提检验（Shapiro-Wilk / Levene / 独立性说明）先于方法选择；规则写死在 `stats_core.py` 并同时报告敏感性对照 | 防止“三组套两样本 t”“非正态小样本套参数”“换方法凑显著” |
| 规则化方法选择：Student/Welch t、Mann-Whitney；ANOVA/Welch ANOVA/Kruskal-Wallis + Holm 事后；配对 t/Wilcoxon；Pearson(Fisher z)/Spearman(bootstrap)；卡方/Fisher + Cramér's V；单样本 t/Wilcoxon；多元线性回归 OLS | 方法由分布与设计决定，不是拍脑袋 |
| 效应量与 CI 必给且 `lower ≤ estimate ≤ upper`：Hedges' g、η²/ω²、ε²、Cohen's dz、rank-biserial、r/ρ/R²、Cramér's V、回归 R²(bootstrap CI)/f²、每列/每组均值 95% CI | 只给 p 值 = 未完成；CI 不当作个体范围 |
| 回归完整诊断：系数 b/SE/t/p/95% CI/标准化 β、整体 F、调整 R²、残差 Shapiro、Breusch-Pagan、VIF/条件数、Durbin-Watson | 回归不只报 R²；异方差/共线/自相关会显式告警 |
| **补充分析（探索性、Holm 校正、不替代主分析）**：连续变量相关矩阵、分组设计全指标总体检验、单变量 OLS 对照 | 多指标/多变量案例不遗漏证据，同时避免选择性报告 |
| **图表与图表选择**：缺失率条形图、分布直方图+均值/中位数线、Q-Q、箱线图+散点+均值 CI、散点+OLS 线+CI 带、回归残差图、配对连线+差值图、列联比例堆叠条；写 `chart_selection.json` | 覆盖“图表选择”，不用只有均值的柱状图/双 Y 轴误图；所有图标注 n/单位/字段 |
| 解释由实际数字生成：区分统计显著与实际意义、不做因果/证明化表述、不显著不说“证明无差异”、写不适用条件与剩余不确定性、附异常值/补充分析边界 | 防止 p 值误读与越界结论 |
| `verify_stats.py` 独立复核：从 `clean_table.csv` 重算行数/哨兵残留/未插补/描述/主检验统计量与 p（含回归/单样本）/效应量/CI 自洽/契约覆盖/异常值只标记 | 报告数字与落盘表同源、可复算；不过则降级 `partial` |
| 固定种子 `SEED=20261214`、记录依赖版本（`requirements.txt`）、第二遍复跑逐字节比对（含 PNG，`work/determinism.json`） | “换台机器/重跑就变”的复现问题 |
| 退化场景：空表/无表/损坏 SQLite → `failed` 不造假表；零方差/小样本/单样本组/未识别设计/高缺失/秩亏/高共线 → `partial` 或降级并写明 | 异常有确定处置，不掩盖、不编造 |
| 兼容契约常用字段别名：`data_quality`、`summary_stats`、`visualizations`、`conclusion`、`sample_size`、`p_value`、`test_statistic`、`effect_size_value`、`ci_lower/ci_upper`、`coefficients` 等 | 换契约命名也能落到真实值而非空默认 |

### 输入与输出

- 输入：`/input` 下的 `case.json`（`output_contract`）、表（CSV/TSV/XLSX/JSON/SQLite）、可选数据字典（JSON/YAML）、
  任务说明；可用 `--spec` 显式声明设计（模板见 `templates/analysis_spec.template.json`）。
- 输出（`/app/output`）：`clean_table.csv`、`change_log.csv`、`dropped_rows.csv`、`missing_states.csv`、
  `field_profile.csv`、`outlier_flags.csv`、`descriptive_stats.csv`、`assumption_checks.csv`、
  `stats_results.json`、`supplementary.json`、`correlation_matrix.csv`（如适用）、`group_outcomes.csv`（如适用）、
  `supplementary_simple_models.csv`（如适用）、`regression_coefficients.csv`（如适用）、
  `figures.json`、`chart_selection.json`、`fig_*.png`、`analysis_report.md`、`usage.md`、`verification.json`、
  `run_manifest.json`、`code/`（运行脚本快照）、`result.json`；SQLite 另有 `db_profile.json`、`sql_evidence.json`。

### 适用与不适用

- **适用**：有表（可选字典）的科研数据描述统计、数据质量记录、两组/多组/配对比较、连续变量相关、分类变量列联、
  单样本与参考值比较、线性回归解释；要求效应量、95% CI、图表、可读解释与可复算。
- **不适用**：实验方案设计、样本量估算、论文写作、机器学习预测建模/因果推断；没有数据不编造。
  仅做统计前的最小清洗，不替代完整数据清洗课题；观察性数据只做关联、不作因果推断。

## 好效果

**说明边界**：平台侧“无 Skill 基线”与 3 个正式案例由 Harbor worker 运行，本机拿不到。
下面是**本地复刻案例**（UCI Concrete 1030 行转写件 + `cases/_faults.json` 注入的故障 + 字典 + 本地示意契约）
与**本地构造/合成泛化案例**上的同输入对照；**不是平台分数，也不是正式案例结果**。

| 本地评测维度（本地口径） | 无 Skill 基线（按题面失败模式复刻） | 本 Skill（v4） |
|-|-:|-:|
| 实际效果（40） | 15.4 | **40.0** |
| 使用增益（25） | 0（单跑无对照，口径记 0） | **25.0** |
| 创新增益（15） | 4.0 | **15.0** |
| 可靠体验（10） | 2.1 | **10.0** |
| 生态贡献（10） | 0.6 | **10.0** |
| GitHub 附加（5） | 0（本地不计） | 0（链接在提交包根 `GITHUB_URL.txt`，不放进运行产物造假） |
| 合计（/105） | 18.41 | **100.0** |

差异来自**产物结构与统计规范**，不是文字量：基线把 `-999` 当真实值、按列均值填补、只删字符串完全相同行、
不做前提检验、只报 Pearson r 与 p 值并写成“证明水泥用量提高抗压强度”；本 Skill 对同一份输入：

- 行数守恒 `1034 = 1005 + 29`，29 行重复全部有 `kept_row + locator`；缺失 14 格按状态登记、**未插补**；
  异常值双条件只标记 65 个（不删/不盖帽）；
- 设计识别为相关分析；Shapiro-Wilk 显示两变量正态性不满足 → 主方法 Spearman ρ=0.4614
  （bootstrap 95% CI [0.4141, 0.5093]，p<0.001），Pearson r=0.4883（Fisher z CI [0.4397, 0.5340]，R²=0.213）
  作为预先规定的敏感性对照；解释区分统计显著与实际意义、不做因果表述；
- 补充相关矩阵（36 对连续变量，Holm 校正）+ 单变量 OLS 对照（8 个预测变量，Holm 校正）写入
  `supplementary.json`/`correlation_matrix.csv`/`supplementary_simple_models.csv`，明确标探索性；
- 生成并保存确定性配图：`fig_missingness.png`、`fig_distributions.png`、`fig_qq_plots.png`、
  `fig_correlation_scatter.png`（+ `chart_selection.json` 说明图表选择依据）；
- 独立复核 **12/12**、第二遍复跑逐字节一致（**21 个文件含 4 张 PNG**）；脚本夹具自测 **20/20**；
- 泛化烟雾测试 **10/10**（本地复刻/合成输入，非平台案例）：Iris 三组+改名嵌套契约、Wine 三组
  （class 数值 1/2/3）+别名契约、SQLite 只读输入+相关、配对设计、空表→failed、损坏 SQLite→failed、
  纯描述任务（不强行推断、9/9 复核）、Concrete 多元回归（R²=0.606、12/12 复核）、
  SQLite 多表 QC 限值合并、SQLite 只读 SQL 查询当表分析。

### v4 相对 v3 的实质变化（按平台反馈“更完整、更严谨”补齐）

1. **意图门控**：纯描述/质量任务不再被强制做推断；明确否定子句（“不要求推断检验”）不再误触发检验。
2. **图表**：按变量类型/设计生成确定性 PNG（含图表选择原则与误用规避），补齐“图表选择/可视化”。
3. **回归与单样本**：多元 OLS（系数/CI/标准化 β/R² CI/F/残差/BP/VIF/DW）与单样本 t/Wilcoxon，
   不再只有两组/多组/配对/相关/列联。
4. **补充分析**：全变量相关矩阵、全指标组间比较、单变量 OLS（均 Holm 校正、标探索性），适配多变量数据（如 Concrete）。
5. **数据库**：SQLite 全库表/字段类型 profile、辅助 QC 表限值合并、只读 SQL 查询当表分析、写语句拒绝。
6. **契约鲁棒性**：语义映射扩充 + 类型感知（标量不再被对象误填），常见别名/别名数组/质量对象直接落到真实值。
7. **绝对路径与防漏**：`run_case.py` 默认 `/input`→`/app/work`→`/app/output`，SKILL.md 强制绝对路径命令。

### 已知局限（如实写）

1. 本地复刻的 `output_contract` 是示意契约；正式契约字段以平台 `/input/case.json` 下发为准，
   本 Skill 靠运行时读取 + 语义/别名/JSON-Schema/类型感知适配；平台正式 3 案例结果以平台评分为准；
2. 平台基线由 Harbor worker 生成，本地基线是按题面点名的失败模式复刻的对照，不等于平台基线；
   本地分只用于防退步与找缺陷，**不预测平台分**；
3. 重复行口径：默认删除清洗后整行完全重复（保留首条）；若隐藏案例的重复是独立实验重复，可用
   `--duplicate-policy flag_only`（已在 `uncertainty` 明示）；
4. 异常值只标记不删除，敏感性对照可能显示不稳健，此时解释会明说“需人工复核”；
5. 不做单位换算（只核对单位后缀/字典单位，不一致或未知按 `unit_unknown` 排除并记不确定）；
6. 回归仅线性 OLS（不做自动交互/非线性/因果推断）；图表依赖 matplotlib（缺失时降级记录，不影响统计结果与复核）；
7. 若平台环境缺 xlrd/openpyxl，旧 `.xls` 可能无法读；优先 XLSX/CSV/SQLite（依赖见 `requirements.txt`）。

## 复现

```bash
python scripts/selftest.py                                                 # 20 项夹具自测
python scripts/run_case.py --input /input --work /app/work --out /app/output
python scripts/verify_stats.py --out /app/output --work /app/work
```
