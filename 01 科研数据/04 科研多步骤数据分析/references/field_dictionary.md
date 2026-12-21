# 字段字典

两部分：**(A) 产物字段**（`result.json` / `numbers.json` / `ledger.json` 的字段语义，他人照此可解析）；
**(B) 数据字段**（如何为一列自动生成语义、类型、取值范围、来源；附三个固定案例快照的字段参考）。

自动生成的"数据字段字典"会同时写进 `result.json.field_dictionary`，每个元素结构见 B.3。

---

## A. 产物字段

### A.1 `result.json`（顶层）

| 字段 | 类型 | 语义 | 来源 | 取值范围 / 备注 |
|---|---|---|---|---|
| `case_id` | string | 案例编号，契约必填 | `case.json` 的 `case_id`/`id`/`task_id`，取不到用目录名 | 非空字符串；取不到时会在 `input.warnings` 里说明 |
| `status` | enum | 运行状态 | 由异常严重级推导 | `ok` / `partial` / `blocked` / `failed` |
| `schema` | string | 结果模式版本 | 常量 | `mda-result/1.0` |
| `summary` | string | 一句话结论（含主比较的检验与 p） | 计算 | 可能为空串（无比较时） |
| `analysis_goal` | object | 分析目标与依据 | S3 推断 | 见 A.2 |
| `input` | object | 输入现场 | S1/S2 | `dir`/`case_json_present`/`task_md_present`/`datasets[]`/`warnings[]` |
| `cleaned_table` | object | 清洗表定位 | S4 | `path`/`rows`/`columns`/`n_columns`/`rules_applied`/`dropped_columns` |
| `statistics` | object | 统计结果 | S5 | `descriptive`/`comparisons`/`correlation`/`cleaning` |
| `figures` | array | 图表清单 | S6 | 每项含 `chart_id`/`type`/`title`/`reason`/`status`/`engine`/`files{svg,png}`/`meta` |
| `report` | object | 报告定位 | S7 | `path`/`numbers_path`/`n_numbers` |
| `code` | array | 实际运行的脚本与哈希 | S9 | `path`/`sha256`/`role` |
| `rules` | array | 清洗规则表 | S4 | 见 A.3 |
| `log` | string | 运行日志相对路径 | S9 | `evidence/run.log` |
| `evidence` | object | 证据链入口 | S9 | `manifest`/`input_sha256`/`ledger`/`statistics`/`datasets`/`verification`/`checkpoints` |
| `anomalies` | array | 异常登记 | 全程 | 见 A.4；**空数组表示没检出，不等于不存在** |
| `uncertainty` | object | 不确定性 | S7 | `limitations[]`/`target_inference_confidence`/`assumption_checks` |
| `row_counts` | object | 行数账目摘要 | S4 | `input_rows`/`output_rows`/`dropped_rows`/`conserved`/`ledger_stages` |
| `field_dictionary` | array | 数据字段字典 | S3 | 见 B.3 |
| `alignment` | object | 跨表对齐证据 | S3 | `aligned_fields[]`/`local_only[]`/`candidate_joins[]`/`notes[]` |
| `versions` | object | 版本 | S9 | `code`/`rules`/`schema`/`python`/`libraries` |
| `checks` | array | 自检项 | S8 | `[{"check":"V1 …","status":"pass|fail|skip","detail":"…"}]` |
| `contract` | object | 输出契约解析结果 | S1/S9 | `required[]`/`fields{}`/`resolved[]`/`unresolved[]`/`resolution[]`/`source`/`note` |

### A.2 `analysis_goal`

| 字段 | 类型 | 语义 |
|---|---|---|
| `target` | string\|null | 被分析的主变量 |
| `target_method` | enum | `declared`（case 指定）/ `task_text`（任务说明点名）/ `inferred`（字段名推断）/ `fallback_last_numeric`（兜底）/ `none` |
| `target_confidence` | number | 1.0 / 0.9 / 0.7 / 0.4 / 0.0，与方法一一对应 |
| `groups` | array | 分组列（可能是派生列 `<col>_band`） |
| `candidates` | array | 候选与理由（`column`/`score`/`reasons[]`），只排序不表态 |

### A.3 `rules[]`（清洗规则表）

| 字段 | 类型 | 语义 |
|---|---|---|
| `rule_id` | string | 规则标识（`type_coercion`/`duplicate_exact_row`/`missing_target`/`impute_median`/`outlier_flag`/`derived_group` …） |
| `priority` | string | `P0`–`P11`，数字越小越先执行 |
| `column` | string\|null | 作用字段（整表规则为 null） |
| `action` | string | `coerce_to_missing`/`drop_row`/`drop_column`/`fill`/`flag`/`derive_column` |
| `params` | object | 本规则的参数（阈值、边界、比较方式） |
| `rows_affected` | int | 影响行数（丢列规则记 0 或缺失行数） |
| `rationale` | string | **为什么这么处理**（写给人看，评审可据此反驳） |
| `evidence` | object | 支撑数据（示例值、边界、缺失率） |

### A.4 `anomalies[]`

| 字段 | 类型 | 语义 |
|---|---|---|
| `type` | string | 异常类型（见 `references/exceptions.md` 的七类 + 扩展） |
| `severity` | enum | `blocking`（阻断）/ `degrading`（降级）/ `informational`（仅登记） |
| `message` | string | 人读说明（含具体条数/列名/路径） |
| `column` / `stage` | string\|null | 定位 |
| `detail` | object | 机器可读细节（错误原文、阈值、示例值） |
| `handling` | string | 已采取的处置动作 |

### A.5 `numbers.json`

| 字段 | 类型 | 语义 |
|---|---|---|
| `id` | string | `N001` 形式编号，与报告正文一一对应 |
| `value` | number | 真实数值（未格式化） |
| `formatted` | string | 报告里出现的字符串（回算时逐字比对） |
| `decimals` | int | 展示位数（自动：整数 0 位、≥100 两位、≥1 三位、小值 4–6 位） |
| `fmt` | string\|null | 特殊格式，`p` 表示 p 值（<0.001 显示为 `<0.001`） |
| `label` | string | 人读含义 |
| `source` | object | `artifact`（产物相对路径）+ `json_path`（如 `$.descriptive.petal_length.mean`） |
| `recompute` | object | 回算规格：`{"op":"mean|median|sd|count_rows|count_nonnull|min|max|q1|q3|json_value","dataset":"results/cleaned.csv","column":"…","json_path":"…","artifact":"…"}` |

### A.6 `ledger.json`

| 字段 | 类型 | 语义 |
|---|---|---|
| `stages[]` | array | 每个清洗阶段一条：`stage`/`rows_in`/`rows_out`/`dropped[]`/`added[]`/`dropped_total`/`added_total`/`expected_rows_out`/`conserved`/`distribution_before`/`distribution_after` |
| `dropped[]` | array | `reason`（原因）/`count`（条数）/`rule_id`/`columns_affected`/`examples`（前 3 条示例） |
| `violations[]` | array | 不守恒阶段清单，含 `delta` 与说明 |
| `conserved` | bool | 全阶段是否守恒 |
| `invariant` | string | 不变量原文：`rows_in == rows_out + dropped_total - added_total` |

---

## B. 数据字段

### B.1 自动生成的字典项（`result.json.field_dictionary[]`）

| 字段 | 语义 |
|---|---|
| `field` | 规范化后的字段名（小写下划线） |
| `raw_name` | 原始表头（含单位与括号噪音，照抄） |
| `semantic_key` | 语义键（`compressive_strength`/`species`/`alcohol` …），未识别为 `null` |
| `kind` | `numeric` / `text` / `empty` |
| `unit` | 从表头解析出的单位（`MPa` / `kg/m^3` / `day` / `mm` / `g` / `percent` …），无则 `null` |
| `derived_type` | `float` / `string` |
| `declared_type` | 若来自 SQLite，取 `PRAGMA table_info` 的声明类型；否则 `null` |
| `value_range` | 数值列的 `{min,max}`；文本列 `null` |
| `n_distinct` | 去重取值数（上限 2000 后不再精确） |
| `missing` / `missing_rate` | 缺失条数与占比 |
| `coerce_fail` | 非空但无法解析为数字的条数（类型不符证据） |
| `examples` | 前 3 个原始示例值 |
| `derived` | 是否派生列（如 `age_band`），`true` 时带 `derivation{source,scheme,bounds}` |
| `source` | `{table, path, column_position, role}` |

### B.2 单位解析规则

从表头中识别并归一：`MPa/megapascal → MPa`、`kg in a m^3 mixture → kg/m^3`、`(day)/（天）→ day`、`% → percent`、`°C/℃ → degC`、`mm/cm/g/kg/mL/L`。
**不做静默换算**：只有 `case.json` 明确要求目标单位、且存在换算对（见 `scripts/mda_schema.py` 的 `UNIT_CONVERSIONS`）时才换算，换算记录进规则表。

### B.3 三个固定案例快照的字段参考（供人读，不写死进代码）

**Iris（bezdek 变体，150 行）**

| 字段 | 类型 | 单位 | 取值 | 语义 |
|---|---|---|---|---|
| `sepal_length` | float | cm | 4.3–7.9 | 花萼长度 |
| `sepal_width` | float | cm | 2.0–4.4 | 花萼宽度 |
| `petal_length` | float | cm | 1.0–6.9 | 花瓣长度 |
| `petal_width` | float | cm | 0.1–2.5 | 花瓣宽度 |
| `species` | string | – | setosa / versicolor / virginica（各 50） | 物种 |

**Wine（178 行）**

| 字段 | 类型 | 语义 |
|---|---|---|
| `class` | int | cultivar 类别（1/2/3，59/71/48 条） |
| `alcohol` | float | 酒精度 |
| `malic_acid` | float | 苹果酸 |
| `ash` | float | 灰分 |
| `alcalinity_of_ash` | float | 灰分碱度 |
| `magnesium` | float | 镁含量 |
| `total_phenols` | float | 总酚 |
| `flavanoids` | float | 黄酮类 |
| `nonflavanoid_phenols` | float | 非黄酮类酚 |
| `proanthocyanins` | float | 原花青素 |
| `color_intensity` | float | 色泽强度 |
| `hue` | float | 色调 |
| `od280_od315_of_diluted_wines` | float | 稀释酒吸光度 |
| `proline` | float | 脯氨酸 |

**Concrete（1030 行）**

| 字段 | 类型 | 单位 | 语义 |
|---|---|---|---|
| `sample_id` | int | – | 样本编号（标识列，统计时排除） |
| `cement` | float | kg/m^3 | 水泥 |
| `slag` | float | kg/m^3 | 高炉矿渣 |
| `fly_ash` | float | kg/m^3 | 粉煤灰 |
| `water` | float | kg/m^3 | 用水量 |
| `superplasticizer` | float | kg/m^3 | 减水剂 |
| `coarse_aggregate` | float | kg/m^3 | 粗骨料 |
| `fine_aggregate` | float | kg/m^3 | 细骨料 |
| `age` | int | day | 养护龄期（取值 1–365，离散等级） |
| `compressive_strength` | float | MPa | 抗压强度（目标变量） |

> 这些是**参考**，不是代码里的常量：字段靠 `mda_schema.SYNONYMS` 的语义别名与单位解析识别，
> 换一份同结构的表（中文表头、带单位后缀、列顺序不同）也能对齐。
