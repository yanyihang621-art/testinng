# 契约扩展字段（R2）

以下字段在 `viz_assemble.py` 产出中固定出现，用于让下游区分「规则提议 / 手动覆盖 / 基线差异 / 格式缺口 / 版式调整建议」。
它们不改变原有的 48 条核验与三状态判定，也不改变硬伤定义。
R4 仅在数据确有真实零时追加 `result.json.missing_zero_tracking`（与条件软检查同名）：
`dataset_totals` / `dataset_columns` 记空单元格、缺失哨兵、无效数值、缺失合计与真实零计数；
`chart_totals` / `chart_used_columns` 记图使用列；`visual_encoding` / `line_gaps` / `zero_points_drawn`
记图上分开编码与断线/零点证据。空单元格/缺失 complete-case 不补零，数值 0 保留参与统计。
`task_spec_assumptions` 同步追加 `missing_zero_policy`。

## `task_spec_assumptions`

列表，每项 `{name, value, basis, assumed}`：
- `name`：假设项（task / analysis_goal / target / group / spec_source / units / missing_policy）
- `value`：实际采用的值（任务文本缺失时为 null）
- `basis`：值来自哪里（task.md、case.json、规则推断、来源单位等）
- `assumed`：是否为推测而非显式来源

原则：任务/案件明确给出的不计入 assumed；规则推断、缺 task.md、缺 spec 覆盖等如实标记，不伪装成显式输入。

## `baseline_comparison`

对比「规则表自动提议（baseline）」与「实际采用（chosen）」：
- `baseline`：chart / goal / why
- `chosen`：chart / reason / override_reason / requested
- `comparison`：changed_from_baseline、changed_because、fallback_from_requested
- `verification`：status / failed_hard / advisory_count
- `note`：基线是规则提议，不是另一套实测结果

## `format_gaps`

- `requested` / `delivered` / `missing`：请求与落盘格式（svg/pdf/png）
- `format_complete`：是否全部请求格式都有文件
- `export_settings`：png_dpi、width_in、height_in、min_font_pt
- `advisory_checks` / `skipped_checks`：软伤与未执行（不适用）的检查
- `note`：只列真正缺失的格式，不把 skip 当失败

## `layout_adjustment`

- `needed`：是否观察到需要调整的版式问题（标签重叠、字号低于 min_font、单栏宽度过宽）
- `auto_applied`：恒为 false（本包不偷偷改用户 spec）
- `evidence`：label_overlap_pairs、observed_min_font_pt、min_font_pt、width_in
- `recommendations`：可执行建议
- `note`：记录观测与建议；实际渲染使用 `work/figure_spec.json`
