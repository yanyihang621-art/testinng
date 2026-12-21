# 输出契约（output_contract）解析规则

平台的 `case.json` 形状不固定，`output_contract` 可能是对象、数组、嵌套 schema。
`scripts/mda_case.py` 用"抽取字段名 + 别名映射 + 未解析如实登记"三步处理，
**绝不编造值去凑字段名**。

## 1. 支持哪些契约形状

| 形状 | 例子 | 抽取结果 |
|---|---|---|
| 对象（字段 → 说明） | `{"case_id":"案例编号","cleaned_table":"清洗后的表"}` | `["case_id","cleaned_table"]` |
| 字符串数组 | `["case_id","statistics","report"]` | 同名数组 |
| 数组套对象 | `[{"name":"case_id"},{"field":"report"}]` | 取 `name`/`field`/`key`/`id` |
| 嵌套 schema | `{"fields":{"case_id":{"type":"string"}}}` | 取 `fields` 的键 |
| 其他键名 | `required_fields` / `requiredFields` / `outputs` / `output_schema` / `contract` | 同上 |

`case.json` 里没有契约时：输出完整超集，`contract.source="none"`、`contract.required=[]`，
并在 `input.warnings` 与报告"限制"里说明。这不算失败，但会被评审看到（不隐瞒）。

## 2. 字段名 → 产物 的别名映射

对每个契约字段名做归一化（小写、去掉非字母数字），在下面的别名表里找最匹配的产物条目：

| 产物键 | 别名关键词（归一化后做子串匹配） |
|---|---|
| `case_id` | caseid / case / taskid / id / 案例 / 编号 |
| `status` | status / state / runstatus / 状态 |
| `summary` | summary / abstract / conclusion / mainresult / 结论 / 摘要 |
| `cleaned_table` | cleaned / clean / cleanedtable / 清洗表 / processed / table |
| `statistics` | statistic / stats / analysis / results / descriptive / inference / 统计 / 结果 / 分析 |
| `figures` | figure / chart / plot / visual / image / 图 |
| `report` | report / markdown / writeup / 报告 |
| `code` | code / script / program / source / 代码 |
| `rules` | rule / policy / decision / 规则 |
| `log` | log / trace / 日志 |
| `evidence` | evidence / provenance / manifest / snapshot / hash / 证据 / 来源 |
| `anomalies` | anomal / issue / warning / error / exception / quality / 异常 / 缺失 / 质量 |
| `uncertainty` | uncertain / limitation / caveat / confidence / 不确定 / 限制 |
| `row_counts` | row / count / nrow / rowcount / 行 |
| `versions` | version / env / dependenc / 版本 |
| `field_dictionary` | fielddictionary / dictionary / schemadict / 字段字典 / 字段 |
| `datasets` | dataset / input / source / 数据源 / 输入 |
| `contract` | contract / schema / output / 契约 |
| `checks` | check / validation / audit / 检查 / 校验 |

匹配得分：完全相等 1.0；互相包含 0.75；别名（≥4 字符）被包含 0.6。
最高分 < 0.6 视为未解析。

## 3. 结果 JSON 的形状

```json
{
  "case_id": "…",
  "status": "ok",
  "contract": {
    "required": ["case_id", "cleaned_table", "…"],
    "fields": {"case_id": "…", "cleaned_table": {"path": "results/cleaned.csv", "rows": 150}},
    "resolved": ["case_id", "cleaned_table"],
    "unresolved": [],
    "resolution": [{"field": "cleaned_table", "target": "cleaned_table", "method": "alias", "score": 1.0}],
    "source": "case.json",
    "note": "契约字段全部解析"
  },
  "cleaned_table": {"path": "results/cleaned.csv", "...": "..."}
}
```

- `contract.fields` 是**权威**回填结果；
- 解析成功的字段同时**提升到顶层**（便于 `result.json["cleaned_table"]` 直接取用）；
- 顶层已有的同名键（如 `case_id`）不会被覆盖。

## 4. 未解析怎么办

- 置 `null`，写进 `contract.unresolved[]`，`contract.note` 说明"未编造填充"；
- `mda_verify.py` 的 **V6** 会检查：有 `null` 且不在 `unresolved` 里 → 失败；
- 报告第 8 节会打印"输出契约解析状态"。

这条取舍是刻意的：宁可让"完整性"扣分，也不造一个看起来像样的假值。
如果你发现某个真实契约字段没被映射，在 `mda_case.py` 的 `_CONTRACT_ALIASES` 里加一行关键词即可。
