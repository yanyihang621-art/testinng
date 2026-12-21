# 最小调用示例与示意输出

> ⚠️ **本文所有数字都是"示意输出"**：它们来自本包在合成演示数据上的实际运行，
> 用于说明接口与产物形态，**不是**平台固定案例的正式结果，也不代表任何评分。
> 正式案例由平台用固定数据自己跑。

## 1. 一组输入

```bash
python examples/make_demo_data.py --out /tmp/mda_demo
```

生成 `/tmp/mda_demo/demo/input/`：

- `case.json`（内容同 `examples/case.demo.json`）
- `task.md`
- `measurements.csv`：92 行 × 6 列（`sample_id, group, length_mm, width_mm, mass_g, note`），
  刻意埋了 3 个缺失长度、2 个缺失质量、2 个非数字值（`n.a.` / `约 25`）、2 行完全重复、
  1 个缺失分组标签、1 个离群值（48.5 mm）。

## 2. 调用方式

```bash
python scripts/run_analysis.py \
    --input  /tmp/mda_demo/demo/input \
    --output /tmp/mda_out \
    --work   /tmp/mda_work

python scripts/mda_verify.py --output /tmp/mda_out     # 八项回算自检
```

## 3. 示意输出（示例，非正式结果）

`result.json` 关键字段：

```json
{
 "case_id": "demo-messy-92",
 "status": "ok",
 "summary": "清洗后 88 行；状态 ok。主比较 length_mm×group：Kruskal-Wallis，p=<0.001，效应量=0.669138。",
 "row_counts": {"input_rows": 92, "output_rows": 88, "dropped_rows": 4,
                "conserved": true, "ledger_stages": 4},
 "contract": {"resolved": ["case_id", "cleaned_table", "statistics", "figures",
                           "report", "rules", "evidence", "anomalies",
                           "uncertainty", "row_counts"],
              "unresolved": []},
 "anomalies": [{"type": "type_mismatch", "severity": "informational",
                "column": "mass_g", "message": "列 mass_g 中 1 个非空值无法解析为数字（占非空值 1.1%），已按缺失处理"}],
 "rules": [
   {"rule_id": "type_coercion", "priority": "P0", "action": "coerce_to_missing", "rows_affected": 1},
   {"rule_id": "duplicate_exact_row", "priority": "P1", "action": "flag", "rows_affected": 2},
   {"rule_id": "missing_target", "priority": "P3", "action": "drop_row", "rows_affected": 3},
   {"rule_id": "missing_group", "priority": "P4", "action": "drop_row", "rows_affected": 1},
   {"rule_id": "constant_column", "priority": "P5", "action": "drop_column", "rows_affected": 0},
   {"rule_id": "impute_median", "priority": "P7", "action": "fill", "rows_affected": 4},
   {"rule_id": "outlier_flag", "priority": "P8", "action": "flag", "rows_affected": 1},
   {"rule_id": "outlier_flag", "priority": "P8", "action": "flag", "rows_affected": 1}
 ]
}
```

`report.md` 第 1–3 节（原样摘录，数字由登记簿回填）：

```markdown
## 1. 结论摘要

在 88 条可分析记录上，对 `length_mm` 按 `group` （3 组）做比较：采用 **Kruskal-Wallis**，
p = <0.001，效应量 = 0.6691，结论为 差异显著（p<0.05）。

选此检验的依据：多组且正态/方差前提不满足 → Kruskal-Wallis（秩检验）。前提校验结果见第 5 节。

## 2. 输入与口径

| 来源 | 类型 | 行 | 列 | 编码 | sha256（前 16） |
|---|---|---:|---:|---|---|
| `measurements` | csv | 92 | 6 | utf-8-sig | `f5a67adc8512c531` |

## 3. 清洗规则与行数守恒

| 阶段 | 输入行 | 输出行 | 丢弃 | 守恒 |
|---|---:|---:|---:|---|
| clean:dedup_exact | 92 | 92 | 0 | ✅ |
| clean:missing_target | 92 | 89 | 3 | ✅ |
| clean:missing_group:group | 89 | 88 | 1 | ✅ |
| clean:impute_missing | 88 | 88 | 0 | ✅ |

**行数守恒审计**：输入 92 行 = 输出 88 行 + 显式丢弃 4 行，审计结果 **通过**。
```

`mda_verify.py` 输出：

```
  [PASS] V1 产物齐全: 全部产物存在且非空
  [PASS] V2 占位符全部解析: 正文无残留占位符，登记簿 18 个数字
  [PASS] V3 数字与产物一致: 18 个数字从产物重算，全部一致
  [PASS] V4 正文与登记一致: 正文中的 18 个数字与登记值逐字一致
  [PASS] V5 行数守恒: 所有阶段 rows_in == rows_out + dropped
  [PASS] V6 契约字段: case_id 存在；10 个契约字段全部有值
  [PASS] V7 图表落盘: 8 张图、13 个文件全部落盘
  [PASS] V8 证据清单: 1 个输入均有 sha256；产物 20 个

结论: 全部通过 (pass=8 fail=0 skip=0)
```

## 4. 产物目录（示意）

```
/tmp/mda_out/
  report.md                  ~7 KB
  result.json                ~60 KB
  results/{cleaned.csv, statistics.json, ledger.json, numbers.json, datasets.json}
  figures/                   8 张 SVG（有 matplotlib 时另附 PNG）
  evidence/{manifest.json, run.log}
```

判断是否成功，看三处：`result.json.status == "ok"`、`row_counts.conserved == true`、
`mda_verify.py` 八项全 PASS。
