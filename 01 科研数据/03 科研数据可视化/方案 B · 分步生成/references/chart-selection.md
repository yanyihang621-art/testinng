# 图型选择：规则、理由与扩展方式

机器可读的规则表是 `scripts/chart_rules.json`，本文件是它的口径说明。
**改规则表就能适配新任务**，不需要改代码。

## 1. 规则表的字段

| 字段 | 作用 |
|---|---|
| `goals` | 该图型服务哪些分析目的（`compare` / `distribution` / `correlation` / `trend` / `relationship` / `composition` / `unspecified`） |
| `x_role` / `y_role` / `group_role` | 允许的列角色（`categorical` / `ordinal` / `numeric` / `time`，`null` = 不限） |
| `priority` | 基础分；同目标下分高者当选 |
| `prefer_when_category_count_lte` | 类别数少时的加分（类别多则柱状难读） |
| `prefer_when_rows_lte` | 行数少时的加分（散点少到看不出形状时更该用别的） |
| `requires_numeric_columns` | 需要至少这么多个数值列（热图 ≥ 3） |
| `why` | **面向人读的理由**，会原样写进 `plan.chart_proposal.why` 与 `result.json` |

打分 = `priority` + 场景加分；同分按图型名字典序。**被拒的备选也会记下来**：
`plan.chart_proposal.rejected` 里每条写"分数 N < M"并附上该图型自己的 why。

## 2. 目的怎么定出来的

`viz_prep.infer_goal` 依次看：

1. `case.json` 的 `goal` / `analysis_goal` / `question_type`（显式指定，最高优先）；
2. `task.md` 里的关键词命中（正则见 `GOAL_PATTERNS`）：趋势 / 相关 / 构成 / 分布 / 对比 / 关系；
3. 都没命中 → `unspecified`，走兜底：有分类列+数值列 → 按"分类间比较"；否则按"单变量分布"。

`plan.task.goal_source` 会写明目标是从哪儿来的（`case` / `task.md` / `case.json:task` / `none` /
`data_shape`），命中片段记在 `goal_signals` 里 —— 调用方可以核对"这个目标是任务真的要求，还是脚本从形状读出来的"。

## 3. 为什么禁掉那几种图

`avoid` 表里的每条都会在触发时写进 `plan.chart_proposal.forbidden`，
并由核验项 `chart_avoid_respected` 检查"选中的图型不在其中"。
**注意这条只是 advisory**：任务显式要求 > 规则表偏好，命中 forbidden 会照画，
只把「为什么不推荐」写进 `warnings`，不拒绝交付（交付一张带标注的可用图，
比因为不完美而不出图更有用）。

| 被禁图型 | 触发条件 | 理由 |
|---|---|---|
| `pie` | 目的为 compare / composition | 角度与面积的分辨精度远低于位置与长度；超过 3 类时小扇区无法比较 |
| `bar` | 目的为 trend | 时间序列画成并列柱会把连续趋势切成离散类别，读者会把相邻柱当独立组 |
| `line` | 目的为 compare / composition，或 x 是无序分类 | 无序分类之间没有相邻关系，连线凭空造出"中间还有值"的暗示 |
| `dual_axis` | compare / trend / relationship | 双纵轴可以让任意两条曲线看起来相关。**案例要就画**，但图注与 warnings 必须写明「两轴独立、交叉不代表相关」 |
| `stacked_bar` | compare | 堆叠后只有最底层柱基线对齐，其余层的长度不可直接比较 |

注意 `avoid` 的匹配规则：**只写了 `goals` 的条目按目标命中，写了角色条件的条目才用角色匹配**。
（这一条是踩出来的：早期版本让一条没有角色条件的禁令变成"永远禁这个图型"。）

## 4. 角色是怎么判的

`viz_prep.profile` 逐列判：

- `identifier`：列名像 id/index/编号/序号；或**从 0/1 开始的稠密整数序列**（如 1,2,3,…,8）。
  **只看"整数且范围窄"会误杀**（40–63 这种窄区间整数是测量量，本包真踩过）。
- `time`：列名含 date/time/year/month/day/日期/时间/年份/月份/天 且是数值。
- `ordinal`：数值列但取值很少（≤ max(2, min(12, n//4))）。
- `categorical`：非数值列。
- `numeric`：其余数值列。

`y` 的候选按"像不像测量量"排序（`rank_numeric`）：有小数的最像测量；
名字与任务文本匹配再加分（NFKC + 小写 + 去掉空白/下划线/连字符/括号 后做包含/词元匹配，
再加一张**有限**的中英对照表，如「花瓣」→`petal`、「抗压/强度」→`strength`、「水泥」→`cement`）。
**`identifier`、常数列、缺失率 > 50% 的列不进可用列**；一个可用数值列都没有时直接拒答
（`no_numeric_column`，并逐列说明为什么不可用）。

**低基数编码分组列**（`viz_kit.is_group_encoded`）：数值 + `role=ordinal` + 取值 ≤ 4，
且列名像 `class/species/group/label/category/.../类别/种类/品种/物种/分组/类型`（或取值 ≤ 3）。
它**可以当分组轴**，但不进测量列：不进相关矩阵/热图、不默认当 y。
典型：Wine 的 `Class={1,2,3}`。

## 4b. 目标、分组与角色怎么定

1. **目标列**：显式提示（`value_key` / `target` / `y_key` / `datasets[].target` / `data` 映射元数据）优先；
   否则在测量列里取"任务文本匹配分 + `_y_score`"最高者；`plan.target` 记 `{column, source}`。
2. **分组列**：显式提示（`group_key` / `group_by` / `datasets[].group_by`）优先；否则任务点名的
   分类/有序列（含低基数 `time` 列，如 Age）；否则低基数类别列；`plan.group` 记 `{column}`。
3. **角色**（`plan.roles`）：
   - 显式同时给了 `x_key` 与 `y_key` → 原样保留（含 `group_key`）。
   - `correlation` / `relationship`：目标列当 **y**，x 取另一个测量列；无目标时 x=第一、y=第二测量列。
     `relationship` 且 x 连续 → `scatter` 优先（折线会按行序硬连不相邻的点）。
   - `distribution`：任务点名单个指标且无分组 → 单变量 `hist`（x=目标列，y=None）；
     有分组（显式或任务点名）→ `box`（x=分组，y=目标列）。
   - `compare`：x=分组/类别列，y=目标列；有第二个低基数类别时可作 group。
   - `trend`：x=时间列（或任务点名的 age/time 等自变量），y=目标列或另一测量列。
   - `unspecified`：有分组+目标 → 分类比较（bar/box）；有类别+数值 → x=类别、y=目标/首测量列；
     只有单个测量列 → 按单变量分布（hist）走。
4. 被救回来的轴列（原判 identifier、实为单调序号轴）优先当 x；x 单调且逐行唯一的两数值列
   会被形状启发式改判为 `trend`（计划里 `goal_source=data_shape`）。
5. 热图只看**连续测量列**（排除 identifier 与编码分组列），最多 13 列；超出部分与排除列
   写进 `drawn.heatmap_coverage` 与图注，不静默丢。

## 5. 扩展方式

- **新图型**：在 `chart_rules.json` 加一条规则，并在 `viz_render.build_figure` 里加对应分支
  （必须同时回读元素，否则核验项会 skip 而不是 pass —— 核验宁可少说，不肯假装）。
- **新目的**：在 `viz_prep.GOAL_PATTERNS` 加关键词，在规则表里给该目的配图型。
- **改口径阈值**：可辨性阈值只在 `scripts/viz_kit.py` 定义一次
  （`CVD_MIN_DELTA_E` / `GRAY_MIN_DL`），选择器与核验器共用，不会出现两套标准。
