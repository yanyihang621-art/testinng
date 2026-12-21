# 异常与降级处置（七类 + 扩展）

原则：**识别到就登记，登记就有处置，处置结果必须进 `result.json.anomalies`**。
不允许"吞掉异常继续假装成功"。严重级 `blocking` → `status=blocked`；`degrading` → `partial`；
`informational` → 仍可为 `ok`。

| # | 异常类型 | 识别点（代码位置） | 严重级 | 处置 | 证据位置 | 自检用例 |
|---|---|---|---|---|---|---|
| 1 | `empty_table` 空表 | `mda_io.read_delimited`（0 字节 / 只有表头 / 全空行）、`read_sqlite`（0 行） | blocking | 停止该数据源后续步骤；若全部数据源不可用则 `status=blocked`，仍写出 `result.json` 说明原因 | `anomalies[].detail`（字节数、行数、路径） | C4 只有表头 / C5 0 字节 |
| 2 | `missing_column` 列缺失 | `mda_guard.detect_missing_columns`（`constraints.required_columns` 或分析所需列） | degrading | 先按语义键→规范化名找同义列救援，记 `detail.resolved_to`；无救援则该项分析 `not_applicable` | `anomalies[].detail.{requested,resolved_to,available}` | C6 |
| 3 | `type_mismatch` 类型不符 | `mda_io.build_columns` 类型推断（非空值解析失败计数） | informational（率≤0.15）/ degrading（不得已降级为文本列） | 失败率≤阈值：单元格按缺失处理；>阈值：整列降级为文本并列进 `read_issues` | `field_dictionary[].coerce_fail`、`anomalies[].detail.n_fail` | C7 |
| 4 | `division_by_zero` 除零 | `mda_guard.safe_div`、统计层（`welch_t`/`student_t`/`anova_oneway`/`pearson` 的零方差分支）、`run_analysis` S5（比较不可定义时登记） | degrading | 返回 `None` 并写明"不可定义"，**绝不返回 `inf`/`nan` 冒充数值**；报告写"无法判定" | `statistics.comparisons[].{status,reason}`、`anomalies[]` | C8 / 对照实验 `4_division_by_zero` |
| 5 | `encoding_error` 编码错误 | `mda_io.decode_bytes`（编码链 `utf-8-sig → utf-8 → gb18030 → big5 → cp1252 → latin-1`，含"不可打印字符 >1% 判为编码不符"） | blocking（全链失败）/ informational（回退成功记 `encoding_fallback`） | 回退成功：记录实际编码与尝试链；全失败：抛 `SourceError` → 跳过该源 | `input.datasets[].encoding`、`anomalies[].detail.encoding_used` | C9 / 对照实验 `5_encoding` |
| 6 | `db_connect_failed` 数据库连接失败 | `mda_io.sqlite_connect`（`sqlite3.DatabaseError`/`OperationalError`，只读 URI） | blocking | 保留错误原文与路径，跳过该源；其余数据源继续 | `anomalies[].detail.{path,error}` | C10 / 对照实验 `6_db_failure` |
| 7 | `permission_denied` 权限不足 | `mda_guard.preflight_output`（写探针）、`read_delimited`（`PermissionError`）、`write_text` | blocking | 预检阶段就登记（不等写一半才发现）；产物目录不可写时明确说明"result.json 未能落盘"，不写半成品 | `anomalies[]`、`preflight` 结果 | C11 / 对照实验 `7_permission` |

## 扩展类型（同样进 `anomalies`）

| 类型 | 何时出现 | 严重级 |
|---|---|---|
| `db_query_failed` | SQL 语法/表名错误（保留失败 SQL 原文） | degrading |
| `parse_error` | CSV/JSON 结构损坏 | blocking |
| `unsupported_format` | `.xls/.xlsx`（本包不依赖 openpyxl，建议另存 CSV） | blocking |
| `missing_input` | case 登记的文件不存在 | blocking |
| `domain_violation` | 取值超出 `domain_rules` | informational |
| `impute_impossible` | 整列全缺失，无法填补 | degrading |
| `row_conservation_violation` | 某阶段行数不守恒（**最危险的一类**） | degrading |
| `self_check_failed` | 回算自检未全过（会同时把 status 降为 partial） | degrading |
| `derived_group` | 无类别列，构造了派生分组（暴露而不是隐藏） | informational |
| `encoding_fallback` | 非 UTF-8 但回退成功 | informational |
| `constant_input` | 输入列恒定 / 组内零方差 | informational |
| `report_placeholder_unresolved` | 报告模板残留 `<<Nxxx>>` | degrading |

## 设计取舍

- **空表不当"零结果"**：`0 行` 与 `分析完成但没差异` 是两件事。前者 `blocked`，后者 `ok` + 不显著。
- **不重试**：权限错误与连接失败只登记一次，不循环重试（重试会掩盖问题、也浪费时间预算）。
- **降级要可见**：所有降级都会改变 `status`，并在报告第 8 节列出，不会只写在日志里。
