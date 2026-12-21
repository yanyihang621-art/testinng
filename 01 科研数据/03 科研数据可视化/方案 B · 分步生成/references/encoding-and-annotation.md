# 编码、误差线与图注：口径与算法

## 1. 误差线的三种口径（都在核验里被独立复算）

| `errorbar.kind` | 画的是什么 | 复算方式 | 图注必须写明 |
|---|---|---|---|
| `sd` | 均值 ± 样本标准差 | `s = sqrt(Σ(x−x̄)²/(n−1))`（**n−1**，样本标准差） | "误差线为标准差（SD）" |
| `sem` | 均值 ± 标准误 | `s/√n` | "误差线为标准误（SEM）" |
| `ci95` | 均值 ± t 双侧 95% 半宽 | `t*·s/√n`，`t*` = t 分布双侧 95% 临界值（df = n−1） | "95% 置信区间（t 分布，误差线为半宽）" |
| `none` | 不画误差线 | — | 自动图注写"无误差线" |

`t*` 的求法（**不查表、不用正态近似兜底**）：不完全 Beta 的连分式展开实现 Student-t CDF，
再对它二分求根到 1e-7。核验脚本用同一算法复算，`drawn.errorbar_spec.t_crit_used` 记录实际用的临界值。

误差线的**中心也必须等于该组均值**（`center == mean`）——只对长度不对中心，
会让"误差线画在了中位数上"这种错漏过去。

## 2. 分组与聚合

- `y.aggregate` ∈ `mean | median | sum`（逐点图型为 `raw`）。
- 一行数据只在**用到的列全部非缺失**时进入聚合（complete-case），
  丢了多少行、哪几列缺，全部记进 `drawn.dropped_rows` 与图注，**不插补**。
- **空单元格/缺失 ≠ 真实零**：空单元格、NA/N/A/NaN/Null/None/-/? 等缺失哨兵与数值列无效文本
  都按缺失处理（不补 0）；能解析成数值 0 的单元格是真实零，保留进统计。
  数据含真实零时，`plan.quality.missing_zero_tracking` / `drawn.missing_zero_tracking` /
  `result.json.missing_zero_tracking` 逐列记 `empty_cells / missing_sentinels /
  invalid_numeric / missing_total / real_zero / nonzero`；折线在缺失处断线留白、
  不跨缺失连线，散点/折线的真实零以实心点画在 0；无真实零的样例不启用该字段。
- 缺失率 > 50% 的列会被排除出可用列（并在 `plan.quality.issues` 说明）。
- 列排序：`sort ∈ none(按出现顺序) | asc | desc`。折线一律按 x 升序，
  并在图注写明"按 x 升序连接相邻观测点"。

## 3. 分布的三种画法与它们的"能被验证的部分"

| 图型 | 画什么 | 可被逐元素核验的量 |
|---|---|---|
| `box` | 四分位箱 + 中位数 + 须 + 离群点 | 中位数、Q1、Q3（线性插值分位）、须（**1.5×IQR 栅栏内最远的实测值，不插值**） |
| `violin` | 核密度曲线 + 中位数线 | 每个小提琴的纵向范围必须覆盖该组 min/max；**宽度不是概率**，图注据此写明 |
| `hist` | 等宽箱计数 | 每箱计数（箱数由 spec 指定，图注写明） |

箱线用 `ax.bxp(stats)` 而不是 `boxplot`：**统计量先算好再画**，所以图上画的就是被复算的那组数，
不存在"图里算一遍、核验里再算一遍、两边算法悄悄不同"的空子。

## 4. 相关系数（热图）

- 口径：**逐对完整案例的 Pearson r**（每一对列各自丢掉含缺失的行）。
- `drawn.heatmap.matrix` 记录整张矩阵；`undefined_pairs` 记录无法定义（样本 < 3 或零方差）的格数。
- 列：只取连续测量列（排除 identifier、常数列与低基数编码分组列如 Wine 的 `Class={1,2,3}`），
  最多 `HEATMAP_MAX_COLS = 13` 列；`drawn.heatmap_coverage` 记 `columns_drawn / numeric_columns_total /
  omitted / excluded_encoded_group_columns`，部分覆盖时图注写明「本图只覆盖 N/M 个数值列」与未画列。
- 色标范围是**按数据对称的** `[−vmax, +vmax]`，`vmax = max|r|`（不是固定 ±1），**0 居中**，
  发散配色 `RdBu_r`。图注写出实际区间与 `±max|r|`、0 居中、覆盖列数与排除的编码列；
  `endpoint_colors` 记录**数据极值在色标上对应的颜色**（不是色标两端），
  核验据此在 PNG 上数像素，确认色标真的被渲染出来。
- 渲染走 `pcolormesh`（PDF 里是矢量网格，无位图 XObject；色条 solids 也关闭 rasterized），
  `drawn.heatmap.render` 记为 `pcolormesh`；只有 numpy 不可用才退回 `imshow` 并写 warning。
- 秩相关（Spearman）**不在支持范围**：未实现，不声称。

## 5. 图注（caption）的构成与"唯一来源"

自动图注由 `viz_render.build_caption` **只生成一次**，随后：

- 写进 `work/drawn.json` 的 `caption`；
- 写进 `out/figure_caption.md` 的正文（并把拆开的要素逐条列出）；
- 写进 `work/render.json`；
- 由 `viz_assemble.py` **原样搬进** `result.json`（组装脚本不重新生成）。

核验项 `caption_consistent` 把四处逐字比对；`caption_numbers_traceable` 再要求
图注里每个数字都能追到来源。**自动图注**里出现的数字（n、合计、行数、箱数、色标界）
由生成它的那处声明进 `drawn.caption_numbers`；**Agent 手写的图注**没有这份自证，
所以其中每个数字都必须能在"数据算出来的量"里找到 —— 编一个 n 进去就是软伤。

图注要素清单（自动图注会尽量给全，缺的会被核验项点名）：

- 统计口径（均值/中位数/计数）与误差线定义
- 样本量 n（每组区间或每组值）与合计观测数
- 被丢弃的行数与原因（哪列缺失，complete-case，未插补）
- 分箱信息（箱数、箱宽、闭区间方向）
- 分布图型的算法口径（箱线分位方法 / 小提琴核密度带宽 / 直方图箱数）
- 散点/折线的"每个点是一次实测，未抖动、未平滑"
- 热图的方法、色标范围与"0 居中"

## 6. 显著性标记的口径

- 只接受**显式的** `annotation.significance: [{test, p, group_a, group_b}]`；
  缺 `test` 或 `p` 非法 → 硬伤 `significance_declared`。
- **本包不复算该检验的 p 值**。图注与 `result.json` 的 `uncertainty` 会写明：
  "p 值来自调用方，本包只核对了有检验名与合法 p"。**不声称验证过**。
- 没有做过的检验一律不画星号：不自动做 t 检验，也不由 P 值反推结论。

## 7. 单位的口径

单位只认三种证据，与 `scripts/unit-scope.json` 配合使用：

1. **列名里写着**（如 `Cement (kg in a m^3 mixture)`、`Age (day)`、`strength (MPa)`）—— 证据 = 正则命中的原文；
2. **登记表里有**（`unit-scope.json` 的 `families[].columns`）—— 但它只在
   **观测行数 == 登记发布行数**时启用；行数不符就不借（防止给一个不相干的表贴上公开数据集的单位）；
3. 都没有 → 该列**没有声明单位**，图上只写变量名，`plan.units.scope_note` 写明"来源未声明任何量纲"。

核验项 `units_scope_honest` 双向核：轴上的单位必须有证据；有证据的单位不该漏写。
