---
name: research-figure-forge
description: 把一份科研数据表做成**可直接进报告/投稿的图件**，并同时交付可复跑的绘图代码、图注与逐元素核验证据。流程：读 /input 的 case.json、task.md 与 CSV/TSV/JSON/SQLite 材料 → 数据口径体检（缺失/重复/常数列/类别过多/单位证据） → 按「数据类型 × 分析目的」规则表选图型并写出被拒备选的理由 → 出图（12 种规范图型：bar/grouped_bar/stacked_bar/horizontal_bar/box/violin/hist/line/scatter/heatmap/pie/dual_axis，含常见别名）→ 三层核验：①柱高·误差线·箱统计·直方箱计数·散点坐标·相关矩阵与源数据逐元素复算 ②像素与几何层（字体缺字形、标签重叠、文字出界、最小字号、绘图区真有墨、系列色真的画了出来、色盲与灰度可分辨） ③导出层（PDF 字体是否嵌入、PNG 分辨率与物理尺寸、SVG 文字是否被转成路径）→ result.json 镜像 output_contract 全部字段并带 case_id。当任务要求「把数据做成科研图」「画图/出图/可视化」「复现某图型」「统一图表样式·配色·字号」「发表级导出（300 dpi / 矢量 / 字体嵌入）」「核对图上元素与源数据是否一致」时使用。
---

# research-figure-forge

## 四条硬规矩（先读）

1. **每个视觉元素都要能回读、能复算**。柱高、误差线半长、箱体中位数与四分位、直方箱计数、
   散点每个坐标、相关矩阵每一格、饼图每个扇区的角度与比例、堆叠段的底边、双纵轴两条曲线
   的逐点值，全部从 matplotlib 的 artist 上读回来写进 `work/drawn.json`，
   再由核验脚本用 `work/data.json` **独立重算**一遍对账（差 > 1e-6 即硬伤）。
   不靠"我画的时候是这么想的"。
2. **案例点名要的图型，一律画出来；画得不完美，就如实标注 —— 绝不白卷。**
   本包不替调用方决定"这图型不值得画"：任务明确要求的图型优先于本包的审美偏好，
   而"看不出毛病、但其实画错了/数据对不上"才是必须拦住的问题。
   本包的处置是三档：
   - **能画就画**：饼图、横向柱、堆叠柱、分组柱、双纵轴、折线落在无序分类上、
     连续 x 画柱没声明分箱 —— 全部出图，并把代价写进 `result.json.warnings`
     （例如"扇区角度不如长度准"、"堆叠段只有底层基线对齐"、"双轴交叉不代表相关"、
     "无序分类连线会造出不存在的相邻关系"，同时对重复 x 只画点不连线）。
   - **缺条件就换一条能说明数据的退路**：认不出的图型名、双轴缺第二数值列、
     饼图全为非正值 —— 退到 line/bar/scatter，并写明「请求了什么 / 实际画了什么 / 为什么」。
   - **只有真的没有产物才 blocked**：数据读不出、一行都画不出、导出文件不存在、
     依赖缺 matplotlib。
3. **单位与来源不许脑补**。轴上的物理单位必须能在来源里找到证据（列名括号里写着，或登记表里有）；
   来源没声明量纲就只写变量名。列名像某个公开数据集但**行数对不上**时，不借那个数据集的量纲登记。
   违反不进 blocked，但必进 `warnings`（`units_scope_honest`）。
4. **只产出一份图注**。图注由 `viz_render.py` 生成一次，写进 `drawn.json` 与 `figure_caption.md`；
   组装脚本只搬运、不重写。图注里每个数字都能追到"数据算出来的量"或"生成图注的那处自己声明写进去的量"。

> **硬伤只留给"撒谎"与"没产物"。** 图型不是最优、单位没证据、标签挤、字号小、配色不达标、
> 分辨率不够、缺字形 —— 这些是"诚实的有瑕疵"，进 `warnings` 与 `uncertainty`，照常交付；
> 而"图上的数和源数据对不上"、"行数账不平"、"图注与产物自相矛盾"一律 blocked，因为假图比不画更糟。

## 何时触发 / 不该用

**该用**：给一份表要一张能进报告或投稿的图；任务里点了图型要求复现；要求统一配色/字号/栏宽；
要求 300 dpi 或矢量导出、字体嵌入；要求交代「图上元素与源数据是否一一对应」；图注要能独立读懂。

**不该用**：只要文字结论不要图（用统计分析类工具）；只做数据清洗不做图；
要做地图/网络图/3D 图（本包不支持，会退到能说明数据的 2D 图并写明）。

## 输入

- `/input/case.json`：可为空对象。识别这些键（同义名都支持，大小写/空格/下划线不敏感）：
  - 内嵌数据：`rows` / `data` / `records` / `items` / `table`
  - 数据文件：`datasets: [{path, role, target, group_by}]`、`data: {"文件名": {role, table, group_by}}`，
    以及 `data_file` / `csv` / `path` / `file` / `dataset` / `db` / `sqlite` / `database`
    （**声明的路径优先于目录扫描**；SQLite 可用 `table_name` / `table` 指定表）
  - 角色指定：`x_key` / `x_column` / `x`，`y_key` / `y_column` / `value_key` / `target` / `response` / `outcome` / `y`，
    `group_key` / `group_column` / `group_by` / `group`（也支持 `datasets[].target`、`datasets[].group_by`
    与 `data` 映射里的同名键；显式键**原样保留**）
  - 案例编号：`case_id` / `caseId` / `caseID`
  - 图型强制：`chart` / `chart_type`（**强制覆盖时仍要写 `chart.override_reason`，否则硬伤**）
  - `output_contract` / `contract` / `output_spec` / `result_contract` / `required_fields`：
    支持**映射**（`{"caption": null}`）、**规格**（`{"caption": {"required": true}}`）、
    **字符串列表**（`["case_id", ...]`）、**JSON Schema**（`properties` / `required`，含嵌套对象）
    与嵌套包装（`fields` / 嵌套 `properties`）；列出的字段（含嵌套路径，如 `chart.type`）
    都必须出现在 `result.json` 根层；原生根值（`case_id`/`sources`/`status`/`changes`/
    `change_records`/`verification`/`evidence` 等）按真内容镜像，不塞空壳。
- `/input/task.md`（同义名 `task.txt` / `requirement.md` / `requirements.md` / `instructions.md`）：
  读不到就记录找过哪里，并尝试 `case.json` 的 `task`/`question` 文本；两者都没有就如实标 `found=false`，不假装读过。
- 数据文件：`.csv` / `.tsv` / `.txt` / `.data` / `.json`（对象数组、数组的数组、`{列:[...]}`）/ `.db` / `.sqlite`。
  搜索顺序：`case.json` 内嵌 → `case.json` 声明的路径 → `case.json` 同目录 → `materials/` → `data/`；
  目录扫描跳过 `readme` / `notes` / `names` / `metadata` / `task` 等说明文件，优先含数值列、行数多的文件。
- 分隔符与表头：嗅探 `, ; tab | 空白`，打分依次看「列数 ≥ 2 → 不稳定行比例 → 列数 → 数值占比 → 行数」
  （防止含逗号的 CSV 被当成单列）；表头按「首行数值格占比 < 0.6」判定，不猜；
  表头格数多于/少于数据列时按括号配平合并或补齐。
  无表头或表头全是 `column_N` 占位时，若列数/行数/类型与已知 UCI 目录（Iris 5 列 / Wine 14 列 /
  Concrete 9 列）吻合，按目录命名（Wine 首列为 `Class`，Iris 末列为 `species`），并在
  `plan.data.notation.catalog` 如实记录用了哪个目录。

## 流程（四步，第一/三/四步确定性）

```bash
python scripts/viz_prep.py    --input /input --out /app/work
#  ↓ 需要覆盖规则提议时：写 /app/work/spec.json（字段见下），不需要就跳过
python scripts/viz_render.py  --work /app/work --out /app/output
python scripts/viz_check.py   --work /app/work --out /app/output
python scripts/viz_assemble.py --case /input/case.json --work /app/work --out /app/output
```

| 步骤 | 产出 | 说明 |
|---|---|---|
| prep | `work/plan.json`、`work/data.json`、`work/issues.md` | 剖面、角色、单位证据、质量体检、图型提议（含被拒备选与 forbidden 清单）；数据含真实零时 `plan.quality.missing_zero_tracking` 逐列分开记空单元格/缺失与真实零 |
| render | `out/figure.svg|pdf|png`、`out/figure_caption.md`、`work/drawn.json`、`work/render.json` | 真画 + 元素回读 + 导出；`drawn.json` 是核验的唯一依据；`drawn.missing_zero_tracking` 记录图上使用列的空缺/零与断线 |
| check | `out/verification.json` | 48 条检查（**16 条硬**，其余为 advisory 瑕疵），**每条都带 measured 实测值**；数据含真实零时另启用软检查 `missing_zero_tracking` |
| assemble | `out/result.json`、`out/report.md`、`out/figure_code.py` | 合同字段镜像到根层、`case_id`、状态与不确定性 |

## 图型与编码（规则表 `scripts/chart_rules.json`）

按 **分析目的 × 列角色** 选图，提议与理由都落进 `plan.chart_proposal`；Agent 可以改，
但必须写 `chart.override_reason`，且**不能选进 forbidden 清单**的图型。

| 目的 | 首选 | 次选 | 被禁（写进 forbidden） |
|---|---|---|---|
| compare（分类间比大小） | `bar`（x 为连续列时**先声明分箱**） | `box` / `violin` | `pie`、`line`、`stacked_bar`、`dual_axis` |
| distribution（分布） | `hist`（单变量）/ `box`（分组） | `violin` | — |
| correlation（多列关联） | `heatmap`（≥3 个数值列） | `scatter`（两列） | `dual_axis` |
| trend（时间/有序趋势） | `line` | `scatter` | `bar`、`dual_axis` |
| relationship（两连续量关系） | `scatter` | `line` | `dual_axis` |

硬约束（**全部只记 warning，不拒绝出图**；理由：任务明确要求的图型优先于本包的审美偏好）：

- **折线的 x 最好有内在顺序**（time / ordinal / numeric）。无序分类列画折线 → **照画**，
  按类别出现顺序连线，并在 `warnings` 写 `line_on_unordered_x` 说明"连线会让人以为相邻类别之间还有中间值"；
  x 上有重复值时**只画点不连线**（`line_with_duplicate_x`）。
- **连续 x 画柱**：未声明分箱时自动按等宽 8 箱分箱（`auto_binned_x`），箱宽写进图注。
- **柱图基线不许截断**：y 轴（横向柱为 x 轴）下界 ≠ 0 且没有 `encoding.y.truncate_baseline.reason`
  → `baseline_not_truncated` 进 `warnings`；写了理由就放行（**不是"一截断就死"**）。
- **log 轴**要么不用，要么用且数据全为正 → 否则 `log_scale_declared` 进 `warnings`。

目标 / 分组 / 角色怎么定（`plan.target`、`plan.group`、`plan.roles` 如实落盘）：

- 目标列 = 显式提示（`value_key` / `target` / `y_key` / `datasets[].target`）→ 否则任务文本点名的测量列
  （列名与任务做 NFKC/大小写/空白/下划线归一匹配 + 有限中英别名表，如「花瓣长度」对上 `petal_length`）。
- 分组列 = 显式提示 → 否则任务点名的分类/有序列 → 否则低基数类别列；`Class={1,2,3}` 这类
  **低基数编码分组列**可作分组轴，但不作测量量（不进相关矩阵/热图，也不默认当 y）。
- 角色：`correlation` / `relationship` 的目标列当 y、x 取另一个测量列（`relationship` 且 x 连续 → `scatter`）；
  `distribution` 任务点名单个指标 → 单变量 `hist`（x=目标列，y=None）；有分组键 → `box`；
  `compare` 有分组/类别 → x=分组、y=目标；显式 `x_key`/`y_key`/`group_key` 原样保留。
- 热图：只取连续测量列，最多 13 列（超出的列写进 `heatmap_coverage` 与图注，不静默丢）；
  画布随列数放大但封顶 ~7.2 in；`pcolormesh` 矢量渲染（PDF 内无位图 XObject）；
  色标以 0 为中心对称 `[-vmax, +vmax]`（`vmax = max|r|`，数据驱动，不写死 ±1），
  图注写明取值范围与 `±max|r|`、覆盖列数 N/M、被排除的编码列。

`work/spec.json` 的最小写法（照抄改数即可）：

```json
{
  "chart": {"type": "bar", "reason": "分类间比大小，位置与长度最准",
            "override_reason": "仅当与规则提议不同才需要"},
  "encoding": {
    "x": {"column": "process", "bin": null, "level_order": null},
    "y": {"column": "strength", "aggregate": "mean"},
    "group": {"column": "batch"},
    "errorbar": {"kind": "sd"},
    "scale_x": "linear", "scale_y": "linear",
    "sort": "none"
  },
  "labels": {"xlabel": "process", "ylabel": "Mean strength (MPa)",
             "unit_x": null, "unit_y": "MPa", "title": null, "caption": null},
  "annotation": {"significance": []},
  "export": {"formats": ["svg", "pdf", "png"], "png_dpi": 300,
             "width_in": 3.4, "height_in": 2.6, "min_font_pt": 6.0, "file_stem": "figure"},
  "style": {"palette": "cvd_gray_verified", "grid": "y"}
}
```

- `errorbar.kind` ∈ `sd | sem | ci95 | none`。`ci95` 用 **t 分布双侧 95% 临界值**（不完全 Beta 二分求根，
  容差 1e-7），核验用同一算法复算。
- `annotation.significance` 每条必须有 `{test, p}`，否则硬伤 `significance_declared`。
  **包内不复算 p 值**，这一点会写进 `uncertainty` —— 不声称验证过。
- `labels.caption` 留 `null` 就用自动图注；自己写也行，但里面的数字必须能追到来源，
  否则软伤 `caption_numbers_traceable`。

## 空单元格 vs 真实零（R4）

数据里同时出现空缺与 0 时，**0 不是缺失**，两者必须分开记录、分开绘制：

- **prep**（`plan.quality.missing_zero_tracking`）：逐列记 `empty_cells`（空单元格）、
  `missing_sentinels`（NA/N/A/NaN/Null/None/-/?）、`invalid_numeric`（数值列里解析不成的文本）、
  `missing_total`、`real_zero`（能解析成数值 0，含 `0.0`）、`nonzero`、`both_present` 与总数。
  空单元格/缺失按 complete-case 丢弃、**绝不补零**；真实零原样保留进统计。
- **render**（`drawn.missing_zero_tracking`）：记录图上使用列的同一套计数；折线遇到缺失在缺口处
  **断线留白**、不跨缺失连线；散点/折线的真实零在 `y=0` 画**实心点**；图注追加
  “空单元格/缺失 N 个…真实零 M 个…”与按列计数。数据不含真实零时不启用该字段。
- **check**：数据确有真实零时发出软检查 `missing_zero_tracking`（**不新增硬门槛**），
  独立重算逐列计数，与 plan/drawn 台账、缺失行丢弃数、折线缺口数、零点数、图上编码说明对账；
  无真实零的样例不发出该检查，正常输出保持不变。
- **assemble**：`result.json.missing_zero_tracking` 镜像数据集总数、图使用列计数、图上编码与
  缺口/零点证据；`task_spec_assumptions` 追加 `missing_zero_policy`。

## R2 契约扩展（输出字段）

`viz_assemble.py` 在原有字段之外固定附加四项（不改变原有 48 条核验与三状态判定；仅在数据含真实零时追加 `missing_zero_tracking` 字段与对应软检查）：

- `task_spec_assumptions`：任务/案例→spec 的确定性假设清单（name/value/basis/assumed）；task.md 缺失、未写 spec.json、单位无来源、规则推断等如实标 `assumed=true`。
- `baseline_comparison`：规则表自动提议（baseline）与实际采用（chosen）的差异、覆盖理由、fallback 与核验状态；baseline 不是另一套实测结果。
- `format_gaps`：请求格式 vs 实际落盘格式、缺失格式、导出设置、软伤与 skip 检查（只列真正缺口，不把 skip 当失败）。
- `layout_adjustment`：标签重叠、最小字号与单栏宽度的观测证据及可执行建议；`auto_applied=false`（不偷偷改用户 spec）。

对应模板与 schema：`templates/spec.template.json`、`templates/task_spec.template.json`、`templates/report_outline.md`、`schema/result.schema.json`；字段语义见 `references/contract-extensions.md`。原有 `work/spec.json` 写法、48 条检查与三状态口径不变。

## Validation（48 条 + 条件检查 `missing_zero_tracking`，脚本执行并逐条落盘）

硬伤（16 条：**只覆盖"没产物"与"图在撒谎"**，出现即 `blocked` + rc 2）：

| 组 | 检查 | 判据 | 级别 |
|---|---|---|---|
| 材料 | `input_read` | 数据/剖面产物读到了，且记下 kind/path/sha256 | **硬** |
| 材料 | `columns_resolved` | spec 用到的列都在数据里，且数值列真的能解析成数 | **硬** |
| 材料 | `task_recorded` | task.md 读到就记路径+sha256+正文；没读到就记"找过哪里" | 软 |
| 口径 | `missing_zero_tracking` | 仅数据含真实零时启用：空单元格/缺失与真实零逐列独立复算一致，drawn 使用列台账、缺失丢弃数、断线缺口数与图上编码说明对账 | 软 |
| 材料 | `units_scope_honest` | 轴上的单位 ⇔ 来源有证据（双向核：没证据不许标、有证据不该漏） | 软 |
| 图型 | `chart_type_allowed` | 图型在支持集合内（含饼图/堆叠/横向/分组/双轴及常见别名） | 软 |
| 图型 | `chart_avoid_respected` | 没选 forbidden 里的图型（forbidden 由规则表按目标/角色触发） | 软 |
| 图型 | `chart_choice_reasoned` | `chart.reason` 非空 | 软 |
| 图型 | `chart_override_reasoned` | 与规则提议不一致时必须有 `override_reason` | 软 |
| 图型 | `line_on_ordered_x` | 折线 x 有顺序（不适用则 skip 并记入 uncertainty） | 软 |
| 图型 | `log_scale_declared` | log 轴已声明且数据全正 | 软 |
| 元素 | `drawn_rows_accounted` | 总行 = 保留 + 声明丢弃（丢了几行、哪些列缺，都要写） | **硬** |
| 元素 | `points_drawn_equals_rows` | 散点/折线点数 = 保留行数 | **硬** |
| 元素 | `scatter_coords_recompute` | **逐点坐标**与数据一致 | **硬** |
| 元素 | `bar_heights_recompute` | 每根柱高 = 数据复算的 mean/median/sum（含横向/堆叠段） | **硬** |
| 元素 | `stack_bases_recompute` | 每个堆叠段底边 = 同层前序段累计和 | **硬** |
| 元素 | `pie_geometry_recompute` | 扇区数值/比例/角度 = 数据复算（360°×v/Σv） | **硬** |
| 元素 | `dual_axis_series_recompute` | 双轴两条曲线逐点值 = 数据（三列完整的行） | **硬** |
| 元素 | `errorbar_lengths_recompute` | 每根误差线半长 = 复算的 sd/sem/ci95，且中心 = 均值 | **硬** |
| 元素 | `hist_counts_recompute` | 每箱计数 = 复算 | **硬** |
| 元素 | `box_stats_recompute` | 中位数/四分位/须 = 复算（须 = 1.5×IQR 内最远实测值，不插值） | **硬** |
| 元素 | `heatmap_matrix_recompute` | 相关矩阵逐格 = 复算（逐对完整案例 Pearson） | **硬** |
| 元素 | `violin_extent_matches` | 每个小提琴的纵向范围覆盖该组极值 | 软 |
| 元素 | `axis_limits_contain_data` | 所有数据点在轴范围内 | 软 |
| 元素 | `baseline_not_truncated` | 柱图基线 = 0，或已声明截断理由 | 软 |
| 元素 | `series_count_matches` | 画的系列数 = 数据里的组数 | 软 |
| 元素 | `legend_matches_series` | 图例文字集合 = 组名集合 | 软 |
| 标注 | `axis_labels_present` | x/y 轴标目非空（热图/饼图除外；双轴要两个纵轴标目） | 软 |
| 标注 | `errorbar_definition_stated` | 有误差线 → 图注必须写明 SD/SEM/CI 口径 | 软 |
| 标注 | `n_and_method_in_caption` | 图注含 n 与统计口径词 | 软 |
| 标注 | `caption_present` | 图注非空 | 软 |
| 标注 | `caption_consistent` | drawn / md / render / result 四处逐字一致 | **硬** |
| 文本 | `text_sanity` | 无 U+FFFD、无连写标点（`••` 类）、无 None/nan 占位串 | 软 |
| 可读性 | `font_glyph_coverage` | **逐字符查字形**，任何要画的字缺字形即告警（报缺哪几个字） | 软 |
| 可读性 | `no_label_overlap` | 文本包围盒两两重叠率 ≤ 30% | 软 |
| 可读性 | `text_inside_canvas` | 所有文本在画布内（不被裁掉） | 软 |
| 可读性 | `min_font_size` | 最小字号 ≥ `export.min_font_pt` | 软 |
| 可读性 | `ink_in_axes` | 在**真实 PNG 像素**上，绘图区非背景占比 ≥ 0.3% | 软 |
| 可读性 | `series_colors_present` | 每个系列色（热图为色标数据端点）在 PNG 上的像素数 ≥ 5 | 软 |
| 可读性 | `colourblind_distinct` | 系列色两两：三型色觉障碍模拟 ΔE76 ≥ 8 **且**灰度 |ΔL*| ≥ 6 | 软 |
| 导出 | `export_formats_present` | 声明的格式都存在且字节 > 0 | **硬** |
| 导出 | `png_resolution` | PNG 像素 = 物理尺寸 × dpi（±1），且头部 dpi ≥ 声明值 | 软 |
| 导出 | `pdf_fonts_embedded` | PDF 里有 `/FontFile*`（字体真的嵌入了） | 软 |
| 诚实性 | `checks_have_measurements` | 每条 pass/fail 都有 measured（防"恒 pass 的空断言"） | **硬** |

> 硬检查集合只在 `viz_check.HARD` 定义**一处**，`tests/selftest.py` 的 G2 断言
> "这张表里标的硬检查 == 代码里真的发出的硬检查"，`tests/check_skill_md.py` 再核一遍
> 上表的每个检查名都真的存在于 `viz_check.py`。表与代码不许各说一套。

其余（只降 `partial`，不判死）：`caption_numbers_traceable`（图注数字追不到来源）、
`significance_declared`（显著性标记缺检验名或 p）、`palette_declared`（调色板未记录/发生回退）、
`pdf_no_fullpage_raster`（PDF 含位图对象；热图已改走 `pcolormesh` 矢量路径，只有 numpy
缺失退回 `imshow` 位图时才会触发并如实写明）、`svg_text_preserved`（SVG 里 `<text>` 数为 0，即文字被转成路径）。

## 三个状态怎么读

- `status = ok`：无硬伤无瑕疵 → 直接交。
- `status = partial`（**rc 仍是 0**）：图已经出了、数据也对得上，但有 N 条 advisory 瑕疵
  —— 读 `result.json.warnings`（每条带 `check`/`what`/`measured`）与 `uncertainty`，
  这些是"诚实的有瑕疵"，照常交付，不要因为瑕疵把图删了。
- `status = blocked` + 退出码 2：**只有两种情况** —— 真的没有产物（数据读不出／一行画不出／
  导出缺失／缺 matplotlib），或图在撒谎（元素复算不符、行数账不平、图注自相矛盾、
  堆叠底边不对、饼图角度不对、双轴曲线与数据不符）。这时按 `failed_hard` 逐条修。

## Failure modes

| 症状 | 动作 |
|---|---|
| `reason=no_data`（rc2） | 没有可用数据源；`detail` 里列了找过哪里、扫过哪些目录 |
| `reason=no_numeric_column`（rc2） | 没有任何可用作测量轴的数值列；输出里带 `columns_state`（每列为什么不可用） |
| `reason=no_chart_rule`（rc2） | 按目标+角色没有可推荐的图型；补 `case.json` 的 `chart` 或在 `chart_rules.json` 加规则 |
| `reason=dependency_missing`（rc2） | 缺 matplotlib；`environment` 里有依赖体检结果 |
| `reason=render_failed`（rc2） | 见 detail：`no_complete_rows` / `no_aggregatable_groups` / `pie_has_no_positive_values` / `dual_axis_no_paired_rows` |
| `reason=missing_data`（rc2） | 没先跑 prep |
| 图型被要求但本包不认 | **仍然出图**：退到 line/bar/scatter，`warnings` 里有 `chart_unsupported` 说明请求与实际 |
| `chart_fallback` 出现在 warnings | 请求的图型画不了（缺第二数值列/缺列/非正值），已换成能说明数据的图 |
| `bar_heights_recompute` 失败（blocked） | 图不是从这份数据画的，或聚合口径写错 |
| `units_scope_honest` 进 warnings | 轴上的单位没有来源证据，或来源有单位但轴上没写 |
| `no_label_overlap` 进 warnings | 类别太多或标签太长：改旋转/换 box/减少类别，不要靠缩字号糊过去 |
| `font_glyph_coverage` 进 warnings | 环境没有覆盖这些字符的字体；报出的缺字要么换字体，要么改文本 |
| `colourblind_distinct` 进 warnings | 换调色板：`python scripts/palette_select.py --n <组数>` 现算一组 |

## 边界（明确不做的事）

- **不做**地图、网络图、3D 图、桑基图 —— 不在支持集合内，请求会**退到能说明数据的 2D 图并写明**。
- **饼图/双轴会画，但会写明代价**：扇区角度不如长度准、双轴交叉不代表相关。这是取舍，不是沉默。
- **不复算显著性检验的 p 值**：`annotation.significance` 里的 p 由调用方给出，包内只核"有检验名与合法 p"，
  并在 `uncertainty` 里写明未复算。
- **不做数据清洗**：只做 complete-case 丢弃并如实记账（丢了几行、哪几列缺），不插补、不去重、
  不改写原值、不剔除离群点；空单元格/缺失与真实零分开记账（0 保留参与统计，缺失不补零）。
  缺失率 > 50% 的列会被排除出可用列并说明。
- **不做 PDF/图片里的数据提取**：输入是表格或 SQLite，不是扫描件。
- **不判领域对错**：不说"这个指标该不该测"；只保证图上元素与源数据一一对应、单位有据、导出可核。

## 自检

```bash
python tests/selftest.py                     # 112 条断言，rc=0 即全过（不落盘，包内不留测试输出）
python tests/check_skill_md.py               # 14 条：SKILL.md 与代码/文档口径对齐
```

> **自检报告不留在包里**：`--json` 若指向包内路径，脚本会自动改写到系统临时目录 ——
> 题面明令不许交正式测试输出。

覆盖 A 预处理 / B 正常路径 / C 元素级负向注入（把柱高、误差线、箱统计、直方箱计数、
相关矩阵、散点坐标、系列配色、图注分别改坏，证明核验会真的失败）/ D spec 负向注入
（含饼图、截断基线、假单位、编造 n；**以及"截断但写了理由必须放行"的反向断言**）/
E 降级路径 / F 字形·配色·几何的原语真值 / G 诚实性 / H 显式图型与覆盖率 /
I 第一轮回归（分隔符/无表头目录/任务感知目标与分组/热图矢量与尺寸/合同写法，13 条）/
J 空单元格 vs 真实零（分列记账、折线断线、柱图零进均值、负向注入保持软伤、无零样例不启用，5 条）。
负向注入失败的期望是 `rc=2` 且**指名的那条检查**出现在 `failed_hard`（或软伤）里 —— 不是"随便报点错"。

## 预算与边界

- 四步里三步是纯脚本；Agent 只需要写一次 `work/spec.json`（或不写，用规则提议），
  3 个案例远用不满 64 次模型请求。
- 依赖：Python 标准库 + numpy + matplotlib（Agg 后端）+ Pillow。**不需要 pandas / scipy**。
- 资源上限：纯文本包，≤50 个文件、单文件 ≤500 KB、总计 ≤2 MB、无软链接、无二进制。
