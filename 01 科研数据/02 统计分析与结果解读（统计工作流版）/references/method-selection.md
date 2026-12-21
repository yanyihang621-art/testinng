# 方法选择规则（先验规定，避免反复换方法）

显著性水平 α=0.05。所有规则在分析前写死在 `stats_core.py`，结果中同时报告敏感性对照，**不用于挑选显著方法**。

## 1. 设计识别优先级

1. 显式声明：`--spec` 或 `case.json` 的 `analysis/design/stats/analysis_spec/statistical_design`。
2. 任务文本含配对词（配对/paired/前后/pre-post/before-after/重复测量）且有 ≥2 数值列 → `paired`。
3. 存在分组列（文本低基数，或数值整数低基数如 wine `class=1/2/3`，水平 2–12、覆盖 ≥70%），
   且（任务含组词：组/差异/比较/类别/物种/group/species/class/anova/... 或字典 role=group/class/category 或列名被点名）
   → 2 水平 `two_group`，≥3 水平 `multi_group`。
4. 任务含列联/卡方词且有 2 个分类列 → `categorical_association`。
5. 两连续数值列且（任务含 相关/关联/correlation/association 或字典有 `target_metric/outcome`）→ `correlation`，
   y 取 target/被点名指标，x 取点名预测变量。
6. 否则 `descriptive_only`（`status=partial`，只给描述统计与前提记录，不做未经设计的推断）。

## 2. 两组独立比较

前提：各组 Shapiro-Wilk（α=0.05）与 Levene（center=median）检验。

| 正态性（两组都过） | 方差齐（Levene p≥.05） | 主方法 | 效应量 | 关键估计 CI |
|-|-|-|-|-|
| 是 | 是 | Student t（df=n1+n2−2） | Hedges' g | 均值差 t 区间 |
| 是 | 否 | Welch t（Welch–Satterthwaite df） | Hedges' g | 均值差 Welch 区间 |
| 否（或某组 n<3） | — | Mann-Whitney U | rank-biserial r（bootstrap CI） | 中位数差 bootstrap CI + Hodges-Lehmann 估计 |

敏感性对照：Student↔Welch、Mann-Whitney；方向 = 第一水平（排序后前组）− 第二水平。
独立样本假设写清；配对/重复测量不可当独立样本。

## 3. 多组独立比较（k≥3）

| 条件 | 主方法 | 效应量 | 事后比较（仅总体 p<.05） |
|-|-|-|-|
| 全组正态 & 方差齐 | One-way ANOVA（df1=k−1, df2=N−k） | η²、ω²（bootstrap CI） | 两两 Welch t + **Holm** 校正 |
| 全组正态 & 方差不齐 | Welch ANOVA（Welch 1951，df2 近似） | η²、ω² | 两两 Welch t + Holm |
| 任一组正态性不满足 | Kruskal-Wallis H（df=k−1） | ε²=(H−k+1)/(N−k)（bootstrap CI） | 两两 Mann-Whitney U + Holm |

- 事后比较只对全部两两配对逐一做并用 Holm 控制 FWER：
  `p_adj_(i) = min(1, max_{j≤i} (m−j+1)·p_(j))`（按原始 p 升序）。
- 总体不显著 → **不做事后比较**（避免数据挖掘/多重比较膨胀），写入 `posthoc.note`。
- 分组均值/中位数、SD、n 在 `analysis.groups` 与 `interpretation_inputs`。

### Welch ANOVA 公式

`w_i = n_i / s_i²`，`W = Σw_i`，`x̄_w = Σw_i x̄_i / W`，
`A = Σw_i(x̄_i−x̄_w)²/(k−1)`，`B = 1 + 2(k−2)/(k²−1) · Σ (1−w_i/W)²/(n_i−1)`，
`F = A/B`，`df2 = (k²−1)/(3·Σ(1−w_i/W)²/(n_i−1))`。

## 4. 配对比较

- 差值 `d = x − y`；Shapiro-Wilk 检验差值正态性。
- 正态 → 配对 t（df=n−1），效应量 Cohen's dz；否则 Wilcoxon 符号秩（零差值按 `zero_method="wilcox"` 剔除并报有效 n），
  效应量 rank-biserial；关键估计 CI = 差值均值 t 区间或差值中位数 bootstrap 区间。
- 独立性假设是"配对阵之间独立"，数据无法检验须写明。

## 5. 两连续变量关联

| 条件 | 主方法 | 效应量 / CI | 敏感性对照 |
|-|-|-|-|
| 两变量 Shapiro 均 p≥.05 且 n≥10 | Pearson r | r、R²；Fisher z 变换 CI | Spearman ρ、Kendall τ |
| 否则（偏态/小样本） | Spearman ρ | ρ、R²；成对 bootstrap CI（2000 次） | Pearson r（Fisher CI）、Kendall τ、剔除稳健 z>3.5 异常点后的对照 |

- 稳健异常点只**标记**（MAD 尺度 |z|>3.5）不删除；异常点数与去异常敏感性写入 `assumptions/sensitivity`。
- 线性/单调性：Pearson 与 Spearman 差异大提示非线性/异常点影响，解释中说明。
- 方差异为 0 或 n<3 → 不可定义，降级 `partial/failed`。

## 6. 分类变量关联（列联表）

- Pearson 卡方（无连续性校正）；若 2×2 且最小期望频数 <5 → Fisher 精确检验；其他最小期望 <5 时在结果中提示谨慎。
- 效应量 Cramér's V = sqrt(χ²/(n·min(r−1,c−1)))，bootstrap CI（1000 次）。
- 独立性由设计假设；不能推出因果方向。

## 6b. 异常值与敏感性（不替代主结果）

所有数值列统一用 MAD 稳健 z（>3.5 且越过 Tukey 1.5×IQR 内篱笆）与 Tukey 3×IQR 远端点标记异常值
（只标记不改值，`outlier_flags.csv`）；这样的"双条件"避免零膨胀/强偏态分布把大量正常上尾值误标。
主分析完成后，仅针对主检验涉及的字段剔除被标记行再跑同一主方法，写入
`sensitivity.without_flagged_outliers`（n_removed、test、statistic、p_value、effect_size、ci）。
- 结果只作稳健性对照，**不替换主结果**；若方向/显著性改变，解释中必须说明该不稳定性。
- 不因异常值删行或盖帽——异常可能是真实极端观测，删掉等于替领域做决定。

## 7. 样本量/规模/退化处置

| 情况 | 处置 |
|-|-|
| 某组 n<2 或配对数<2 | 不做该检验，仅描述，`status=partial`，写 `warnings/uncertainty` |
| 两组都为常数（方差 0） | 检验不可定义，`partial`，CI 记常数差并说明无抽样不确定性 |
| 多组全常数 | `failed`（差异不可定义） |
| 相关变量零方差/全缺失 | `failed/partial`，不造数 |
| 有效 n<30 | 照常分析但写"样本量较小、区间不稳定、功效不足" |
| n>5000 正态性 | Shapiro 用确定性等距子样本 n=5000 并记录偏度；bootstrap 保持确定性种子 |
| 大样本（数万行） | 描述/检验向量化；bootstrap 次数自适应设上限（n>20000 时 ≤500），仍固定种子并记录方法 |
| 契约 JSON-Schema（type/properties/required） | `contract_adapter._normalize_contract` 解析 properties；语义槽落位 |


## 8. v4 新增：意图门控、回归、单样本与补充分析

### 8.1 任务意图门控
- 任务说明只出现描述/清洗/概括/数据质量语义、且**没有**比较/差异/相关/回归/预测/参考值等推断语义时：
  `descriptive_only`（approach=`task_intent_descriptive`），`status=success`，不做未经要求的推断。
- 明确否定的子句（如“不要求推断检验”“不做比较”）在关键词判定前移除，避免把否定词误当推断意图。

### 8.2 单样本（检测到“参考值/标准值/one-sample/是否等于…”并可解析 mu0）
- 均值差 d̄ = 样本均值 − μ0；正态性满足 → 单样本 t；否则 Wilcoxon 符号秩（零差值剔除并报 n_eff）；
  效应量 Cohen's dz（近似 CI）或 rank-biserial r（bootstrap CI）；关键估计差值的 bootstrap 95% CI；
  同时给 t 法参数 CI 作为对照，不互相替代结论。

### 8.3 多元线性回归（任务明确要求回归/预测/影响因素/解释变异；连续 y + ≥1 连续预测变量）
- OLS 完整观测分析：列出 n、k、缺失排除数；秩亏→partial 不硬解；n<k+3→partial。
- 报告：系数 b、SE、t、p、95% CI、标准化 β（连续变量）、截距；模型 F(k, n−k−1)、p、R²（bootstrap 95% CI）、
  调整 R²、Cohen's f²、RMSE；残差 Shapiro、Breusch-Pagan LM、VIF/条件数、Durbin-Watson。
- 诊断告警（VIF>5/10、BP<0.05、残差非正态、DW 偏离 2）写入 `warnings` 与 `uncertainty`，不隐瞒。
- 低基数整数列（如 class=1/2/3）默认不作为连续预测变量，避免把编码类别当连续。
- 非线性/交互/因果不自动建模：需用户在 `--spec` 或任务中明确；观测数据回归只解释关联与解释方差。

### 8.4 补充分析（supplementary）
- 相关矩阵：连续变量两两完整观测 Pearson/Spearman + p，各 method family 内 Holm 校正（探索性，不替代主方法）。
- 全指标组间比较：分组设计下对每个连续指标按同一前提规则做 ANOVA/Welch ANOVA/KW，并做 Holm 校正；
  主指标由任务/字典决定，其余指标仅作补充证据。
- 单变量 OLS：目标变量 ~ 各连续 predictor，斜率、CI、t、p、R²、Holm p；用于展示哪一变量解释度更高，
  但不得与多元模型或因果解释混同。
- 所有补充结果写 `supplementary.json` 与 CSV，并在解释中标注“探索性、Holm 校正、不替代主分析”。
