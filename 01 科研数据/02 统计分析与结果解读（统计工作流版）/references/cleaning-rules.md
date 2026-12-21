# 清洗规则与留痕（Q2）

统计前的清洗只做"让数据可分析且不改变科学含义"的动作；所有动作有规则编号与源文件物理行号 locator。

## 1. 规则表（与 `stats_core.clean_dataset` 一致）

| 规则 | 触发 | 动作 | 备注 |
|-|-|-|-|
| R01 | 行宽短/长 | 补空/截断并登记 | 不丢行 |
| R02 | 数值单元带单位后缀 | 与字典单位一致（同量纲写法归一后）→ 剥离记录；不一致/目标单位未声明 → `unit_unknown` 排除 | 不静默丢后缀 |
| R03 | 数值超出 `physical_bounds` | 记 `out_of_range`，不参与统计、不插补、不改值 | 越界常是录入/单位错误 |
| R04 | 千分位/全角/科学计数/负号写法 | 规范成十进制数值，数值不变 | 保留小数位 |
| R05 | 哨兵 `-999 / -9999`（及字典 qc_rules 提到的哨兵） | 记缺失状态 `sentinel`，保持空 | 不当作真实低值 |
| R06 | 空白/NA/ND/`<LOD`/`-`/`—` | 记 `blank` / `nd` / `lod`，保持空 | 不插补 |
| R07 | 数值列不可解析文本 | 记 `text` 缺失并登记 | 如 `oops` |
| R08 | 文本首尾/重复空白 | 归一 | 不改语义 |
| R09 | 清洗后整行完全相同 | 默认保留首条、删除其余并登记 kept_row + locator | `--duplicate-policy flag_only` 只标记不删 |
| R10 | 分类标签大小写/空白同义变体 | 归到出现最多的规范写法并逐条记录 | 防止组数虚增 |

## 2. 缺失状态与不插补

- 数值列缺失状态：`sentinel`（哨兵）、`blank`（空白/NA）、`nd`（未检测）、`lod`（低于检出限）、
  `text`（不可解析）、`out_of_range`（越界）、`unit_unknown`（单位不明）；**`true_zero` 是有效观测 0，不是缺失**。
- 缺失单元格在 `clean_table.csv` 中保持空串；`missing_states.csv` 列出每个缺失格（行号、字段、原值、状态）。
- 分析时按可用观测：描述统计每列单独扣减 n；相关用完整观测对并报告排除数；分组用各组有效值。
- 缺失机制（MCAR/MAR/MNAR）不可由数据单独证明 → 写入 `uncertainty`，不做任何插补或"删除并沉默"。

## 3. 重复行与行数守恒

- `row_accounting = {raw_rows, kept_rows, dropped_rows, conserved}`，必须满足 `raw = kept + dropped`。
- 删除行记录：`row, locator, kept_row, kept_locator, rule_id, reason`。
- 若源表自带重复行可能代表真实实验重复：默认按"重复导出"删除首条保留逻辑，并在 `uncertainty` 明写
  "可用 `--duplicate-policy flag_only` 保留并仅标记"。

## 4. 分类标签污染

Iris 类数据常注入大小写/空白污染：`Iris-setosa` / ` Iris-setosa ` / `IRIS-SETOSA`。
不规范化会把 3 个物种算成 5 组，自由度与 p 值全错。R10 用大小写不敏感 + 空白归一后的 key
统计各变体频次，选出现最多者为规范写法，其余映射过去并写 `change_log`；映射是确定性的。

## 4b. 异常值（只标记不改值）

- 数值列逐字段：MAD 稳健 z = |x−median|/(1.4826·MAD) > 3.5 **且**越过 Tukey 1.5×IQR 内篱笆；
  或 Tukey 远端点 x<Q1−3·IQR 或 x>Q3+3·IQR（IQR>0）；
  MAD=0 时尺度退到 IQR/1.349；n<5 不标记。
- 命中写 `outlier_flags.csv`（row, locator, field, value, methods, robust_z, median, q1, q3），
  `field_profile.csv` 增 `n_outliers_flagged`；`outliers_summary.policy=flag_only_not_removed`、`removed_rows=0`。
- 主结果基于全部有效观测；另做"剔除被标记行"的敏感性对照写入 `method.sensitivity.without_flagged_outliers`
  与 `outliers_summary.sensitivity_without_outliers`，不替代主结果；若方向/显著性改变会在解释与 uncertainty 说明。

## 4c. 缺失率告警

`high_missing_fields`：字段缺失率 ≥20% 记 `warn`，≥50% 记 `severe`（缺失率过高，仅可作探索性描述，不建议用于推断）；
写入 `uncertainty`、`analysis_report.md §2` 与 `field_profile.csv` 的 `missing_rate`。

## 5. locator 约定

- 表单元格：`<表文件名>#L<源文件物理行号>`（前排说明行、空行、CSV 引号换行都按真实物理行计）。
- SQLite：行号为读取顺序 index（1-based），表名记录在 `meta.table_chosen`。
- 报告与结果定位：`clean_table.csv`、`stats_results.json#analysis`、`task.md`、`case.json#analysis`、
  `data_dictionary.json`。

## 6. 输出文件

| 文件 | 内容 |
|-|-|
| `clean_table.csv` | 清洗后分析表（数值保留原精度，缺失为空） |
| `change_log.csv` | 逐格变更/缺失登记：row, locator, field, old, new, rule_id, action |
| `dropped_rows.csv` | 被删重复行：row, locator, kept_row, kept_locator, rule_id, reason |
| `missing_states.csv` | 缺失格清单：row, locator, field, raw, state |
| `field_profile.csv` | 字段级盘点：类型、单位、有效/缺失 n、缺失率、异常标记数、状态计数 |
| `outlier_flags.csv` | 异常值标记（只标记不改值）：row, locator, field, value, methods, robust_z, median, q1, q3 |


## 6. v4 新增：SQLite 多表 / QC 限值 / SQL 查询

- **只读连接**：`file:<abs>?mode=ro`，不写库、不改表；列全部 table/view 的行数与字段类型（`db_profile.json`）。
- **主表选择**：行数最多的表；其余表：
  - 若含 `lower/upper`（或 min/max）与可选 `unit`，且某一文本键列的取值可匹配主表字段名（规范化大小写/符号）→
    作为该字段的 QC 限值/单位合并进清洗字典（仅补缺，不覆盖显式字典；合并来源写入 `dictionary_notes` 与 `db_profile.json`）。
  - 不能匹配 → `role=auxiliary_unlinked`，写入 `uncertainty` 与 `db_profile.json`，不猜 JOIN。
- **SQL 查询**：若 `case.json` 含 `sql/query/sql_query`、输入目录有 `.sql` 文件、或 `task.md` 有 fenced sql SELECT/WITH 块：
  - 只执行只读 SELECT/WITH/PRAGMA；拒绝 INSERT/UPDATE/DELETE/DROP 等写操作；
  - 查询结果当表做同一清洗/描述/识别流程；结果与 SQL 原文写 `sql_evidence.json`，`query_result.csv` 留档；
  - 查询失败记录错误并回退主表（在 uncertainty 说明）或如实 failed。
- 字段单位/QC 限值来自数据库时，字段表 `unit` 与 `physical_bounds` 对应的 out_of_range 仍照常逐格登记，不静默改值。
