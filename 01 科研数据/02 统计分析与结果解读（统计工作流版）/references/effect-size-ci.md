# 效应量与置信区间（口径、公式、解释）

> 量级基准仅作参照，必须结合领域"最小有意义差异"判断；统计显著 ≠ 实际重要。

## 0. 均值本身的不确定性

- 组/总体均值 95% CI：`x̄ ± t_{0.975,n−1}·s/√n`（s 为 ddof=1 样本 SD）；`describe_array` 输出 `mean_ci95=[lower, upper]`，
  与均值同单位；不把均值 CI 与个体取值范围混淆。

## 1. 两组比较

- Cohen's d（合并 SD）：
  `s_p = sqrt(((n1−1)s1² + (n2−1)s2²)/(n1+n2−2))`，`d = (x̄1−x̄2)/s_p`
- Hedges' g 小样本修正：`J = 1 − 3/(4(n1+n2)−9)`，`g = J·d`
- CI（Hedges & Olkin 近似）：`SE_d = sqrt((n1+n2)/(n1 n2) + d²/(2(n1+n2)))`，
  `d ± 1.96·SE_d` 再乘 J 得 g 的 95% CI；方向 = 组1−组2。
- 量级参照：|d|=0.2 小 / 0.5 中 / 0.8 大（仅参照）。
- 非参数（Mann-Whitney）：rank-biserial `r = 2U/(n1 n2) − 1`（∈[−1,1]），bootstrap CI；
  关键估计 CI 用中位数差（或 Hodges-Lehmann 位置差）的 bootstrap 区间。
- 均值差 CI：`(x̄1−x̄2) ± t_{0.975,df}·SE`，Student 用合并方差 SE，Welch 用 `sqrt(s1²/n1+s2²/n2)` 与 Welch df。

## 2. 多组比较

- `η² = SS_between / SS_total = Σ n_i(x̄_i−x̄)² / ΣΣ(x_ij−x̄)²`（方差解释比例，0–1，无方向）。
- `ω² = (SS_between − (k−1)MS_within) / (SS_total + MS_within)`（总体方差解释的无偏倾向估计）。
- 非参数 Kruskal-Wallis：`ε² = (H − k + 1)/(N − k)`（限制在 [0,1]）。
- CI：组内重采样（保持每组 n 不变）计算效应量 2000 次，百分位 2.5%/97.5%，并保证点估计落入区间。
- 量级参照：η²/ε² 小 0.01 / 中 0.06 / 大 0.14。
- 事后配对效应量：Hedges' g（参数）或 rank-biserial r（非参数），同时给差值 CI 或中位数。

## 3. 配对比较

- Cohen's dz = `mean(d)/sd(d)`，`d = x − y`；近似 `SE_dz = sqrt(1/n + dz²/(2n))`，CI = dz ± 1.96·SE_dz。
- Wilcoxon 符号秩：秩双列相关 `r_rb = (R+ − R−)/(R+ + R−)`（按非零差值秩和）；
  对差值向量重采样 1000 次（seed=20261214+3）给 bootstrap 95% CI，点估计必在区间内。
- 差值均值 CI：`mean(d) ± t_{0.975,n−1}·sd(d)/sqrt(n)`；非参数用差值中位数 bootstrap CI。

## 4. 相关

- Pearson r∈[−1,1]：`R² = r²`（共享变异比例）；Fisher z CI：`z=atanh(r)`，`SE=1/sqrt(n−3)`，
  `CI = tanh(z ± 1.96·SE)`（截断到 [−1,1] 并保证包含 r）。
- Spearman ρ：成对整行 bootstrap（2000 次，seed=20261214）百分位 CI。
- 量级参照 |r|：0.1 小 / 0.3 中 / 0.5 大（仅参照）。
- **CI 含义**：总体相关系数/效应量的可能范围，不是个体取值范围；R² 低时不能用 r 做个体预测。

## 5. 列联表

- Cramér's V = `sqrt(χ²/(n·min(r−1,c−1)))`（0–1，无方向）；bootstrap CI（1000 次）。
- 量级参照取决于自由度：常用小 0.1 / 中 0.3 / 大 0.5（df_min=1 时更保守）。

## 6. CI 的通用硬约束

1. 必须含点估计：`lower ≤ estimate ≤ upper`。
2. 报告 `level`（95%）、`method`（Fisher z / t / bootstrap）、`estimand`（估计目标）、单位。
3. 显著性结论与 CI 方向一致：均值差 CI 跨 0 时不得宣称方向；p<0.05 但 CI 跨 0 视为证据不一致，需复核。
4. bootstrap 固定种子并记录次数；结果必须可复跑。
5. 不把"置信区间"写成"可信区间/概率区间"；频率派 95% CI：重复抽样下约 95% 的区间会覆盖真值。


## v4：回归 / 单样本 / 补充分析效应量

- 回归：`R²`（bootstrap 95% CI，点估计必在区间内）、调整 R²、Cohen's f² = R²/(1−R²)；
  系数 CI 用 t_{0.975, n−k−1}·SE；标准化 β 仅作相对重要性（连续预测变量），不改变 p 值（同一 t）。
- 单样本：Cohen's dz = (mean−μ0)/SD（Hedges-Olkin 近似 SE 给 CI）或 Wilcoxon rank-biserial
  r=(R+−R−)/(R++R−) 的 bootstrap CI；均值差 CI 同时给 bootstrap 与非参数对照。
- 相关矩阵/单变量 OLS/全指标组间比较属于探索性补充：p 值在各 family 内做 Holm 校正；
  效应量仍报告 η²/ε²/R²/r/ρ，但不得用其单独下结论；主分析的效应量与 CI 不受补充分析影响。
