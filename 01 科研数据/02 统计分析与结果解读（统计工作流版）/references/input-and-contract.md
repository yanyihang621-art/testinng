# 输入与契约（Q2 统计分析与结果解读）

## 1. 输入目录形态（/input）

| 角色 | 可能形式 | 识别方式 |
|-|-|-|
| 案件描述 | `case.json` | 文件名；含 `case_id`、`files`、`output_contract`（可能嵌套在 `output.outputContract.fields`） |
| 数据表 | `.csv .tsv .xlsx .xls .json(记录数组) .sqlite/.db` | `case.json.files.table` 优先；否则按扩展名与多行分隔结构 |
| 数据字典 | `.json .yaml .yml` | 含 `units/physical_bounds/qc_rules/fields/columns/bounds` 任一 |
| 任务说明 | `task.md`、`question.md`、`README.md`、`.txt` | `files.task` 优先；文本含研究问题/必须完成的统计环节 |

**不认文件名**：`Table_2_measurements.csv`、`iris_measurements.csv`、`lab_records.sqlite` 都可能出现。
角色判错时用 `--set table=<相对路径>` 覆盖。

## 2. 数据字典字段（兼容多种写法）

```json
{
  "units": {"cement": "kg/m3", "compressive_strength": "MPa"},
  "physical_bounds": {"cement": [0, 600], "compressive_strength": [0, 100]},
  "roles": {"species": "group", "petal_length": "target_metric"},
  "qc_rules": [{"rule": "sentinel_-999_is_missing", "detail": "..."}],
  "fields": {"cement": {"unit": "kg/m3", "range": [0, 600], "role": "predictor"}}
}
```
- `roles` 识别分组（group/class/category/label/treatment/arm）与目标指标（target/target_metric/outcome/response/value）。
- 缺字典：单位记"未声明"，按内容判断数值列；不猜测单位换算，写入 `uncertainty`。
- YAML 无 PyYAML 时用内置缩进解析器兜底；仍有问题在 `dictionary_notes` 记录。

## 3. output_contract 与 result.json

`output_contract` 逐案例变化，**禁止写死字段名**。`align_contract.py` 做三层落位：

1. 精确名 / 别名（`contract_adapter.ALIASES`）；
2. 语义槽（`align_contract.SEMANTIC`）：描述/方法/效应量/置信区间/解释/变更/来源/不确定性/复核/代码/环境/种子/状态等；
3. 仍无值 → 按类型补默认并在 `work/_contract_report.json` 的 `defaulted_by_type` 列出，`status` 降为 `partial`。

`result.json` 永远包含：`case_id`、`status`（`success|partial|failed|stuck`）、`uncertainty`、`sources`、`artifacts`、
`changes`，以及契约字段的真实值。**交付前看 `work/_contract_report.json`：`defaulted_by_type` 与 `missing` 应为空。**

### 常见字段语义映射

| 契约可能命名 | 实际值来源 |
|-|-|
| `descriptive` / `descriptive_statistics` / `summary_stats` | `describe_array` 全列结果（含单位、n、缺失、分位数、偏度） |
| `method` / `methods` / `assumptions` | 设计、所选检验、前提检验结果与选择依据、多重校正、敏感性 |
| `effect_size` / `effects` | 效应量类型、值、95% CI、量级、方向 |
| `confidence_interval` / `ci` / `ci_95` | 关键估计的点估计与上下界、水平、方法、估计目标 |
| `interpretation` / `conclusion` / `narrative` | 由实际数字生成的解读段落（含限制与不确定性） |
| `changes` / `change_log` | `change_log.csv` 同等内容的数组 |
| `sources` / `evidence` | locator 列表（列、行、统计对象） |

## 4. 显式设计覆盖（可选）

`case.json` 可用 `analysis` / `design` / `stats` / `analysis_spec` / `statistical_design` 字段，或命令行 `--spec file.json`：

```json
{"type": "two_group", "group_col": "species", "value_col": "petal_length"}
{"type": "multi_group", "group_col": "class", "value_col": "alcohol"}
{"type": "paired", "x": "pre_treatment", "y": "post_treatment"}
{"type": "correlation", "x": "cement", "y": "compressive_strength"}
{"type": "categorical_association", "x": "group", "y": "outcome"}
```
显式声明的优先级最高；未声明时按 `task.md` 关键词 + 数据形态推断（见 `method-selection.md`）。


## v4：契约落位增强与绝对路径

- `align_contract.enrich_values` 现在**类型感知**：标量字段（`sample_size`/`p_value`/`test_statistic`/
  `effect_size_value`/`ci_lower`/`ci_upper`/`r_squared`/`correlation_coefficient` 等）不会被误填成对象；
  对象字段（`method`/`results`/`supplementary`/`data_quality` 等）同理。
- 常见契约别名现在直接可取真实值：`visualizations`/`figures`、`data_quality`/`quality`/`cleaning`、
  `summary_stats`/`descriptive_statistics`、`conclusion`/`answer`、`coefficients`/`slope`、
  `reproduction`/`verification`、`sample_size`/`n`、`p_value`、`statistic` 等。
- 命令必须用绝对路径：`--input /input --work /app/work --out /app/output`（默认值也如此）；
  契约字段不确定时查看 `work/_contract_report.json` 的 `defaulted_by_type`/`missing`。
- `result.json` 顶层自带 `data_quality`、`supplementary`、`figures`、`conclusion`、`sample_size`、`p_value`、
  `test_statistic`、`effect_size_value`、`ci_lower`、`ci_upper`、`reproducibility`、`db_profile`、`sql_query`。
