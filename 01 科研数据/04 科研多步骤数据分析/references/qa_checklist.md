# 交付前 QA 检查单（与 mda_verify 八项对齐）

> 这是人读的交付前核对单；机器校验以 `python scripts/mda_verify.py --output /app/output` 为准。
> 任何一项失败都不能写成 `ok`；`partial`/`blocked` 按实际状态交付并写清限制。

## A. 运行与产物

- [ ] `python scripts/run_analysis.py --input /input --output /app/output --work /app/work` 退出码 0（或明确记录失败阶段与原因）。
- [ ] `result.json` 存在，`status ∈ {ok, partial, blocked}`，`case_id` 非空。
- [ ] `report.md` 非空（建议 >500 字节），包含摘要、数据口径、清洗、统计、图表、异常、复现。
- [ ] `results/cleaned.csv` 行数等于 `result.row_counts.output_rows`。
- [ ] `figures/` 至少有一个 SVG；`result.figures[]` 的文件路径都落盘。
- [ ] `evidence/manifest.json` 记录输入哈希、产物哈希、代码版本。
- [ ] `evidence/inputs/` 有输入原始字节快照时，`result.raw_snapshot.all_match_source == true` 且 `verification == "verified"`；若环境导致未产出，`verification == "not_verified"`（soft，不降 status）并已写入 `uncertainty.snapshot_note`；哈希不符则为 `failed` 并降 `partial`。

## B. 数值与口径

- [ ] `numbers.json` 中每个数字都有 `recompute` 规格；报告正文没有未登记的统计数字。
- [ ] 报告里的数字能用产物重算（`V3`），且与登记值逐字一致（`V4`）。
- [ ] 没有把区间/缺失/非数字悄悄变成数值；没有为显著性临时改样本。
- [ ] 单位换算有显式声明与公式；没有未声明的静默换算。

## C. 行数与契约

- [ ] `results/ledger.json` 的 `conserved == true`，每个阶段 `rows_in == rows_out + dropped_total`。
- [ ] `result.contract.unresolved` 为空；每个契约字段有值，取不到时为 `null` 且在报告限制中说明，不编造。
- [ ] 统一变量、分组与目标选择理由写入 `analysis_goal`/`field_dictionary`；任务点名的变量已覆盖。

## D. 异常与诚实性

- [ ] `result.anomalies` 每条有 `type/severity/handling`，严重级与 `status` 一致（blocking → blocked）。
- [ ] 空表、列缺失、类型不符、编码错误、数据库失败、无权限等场景都会登记，不静默装作成功。
- [ ] 报告/结果中的限制与不确定性是真实存在的；没有「全部通过」但实际有未核验项。

## E. 复跑

```bash
python scripts/run_analysis.py --input /input --output /app/output --work /app/work
python scripts/mda_verify.py --output /app/output
```

八项全 PASS（V1 产物齐全、V2 占位符解析、V3 数字回算、V4 正文一致、V5 行数守恒、
V6 契约字段、V7 图表落盘、V8 证据清单）才算通过；不通过时按 V 项定位，不手改产物绕过。
