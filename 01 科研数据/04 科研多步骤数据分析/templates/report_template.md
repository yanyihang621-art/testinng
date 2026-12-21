# mda 报告模板（结构参考；正式数字一律由 numbers.json 登记后回填）

> 用法：本文件是报告章节与口径的结构模板，不直接代替 `mda_report.py` 渲染。
> 正文中的数字必须写成 `<<N001>>` 形式并由登记簿回填；不得手写统计数字。
> 示例内容用 `{}` 表示占位；`{}` 内的说明在正式报告中替换为实际内容。

## 1. 结论摘要

在 <<N001>> 条可分析记录上，对 `{target}` 按 `{group}`（<<N002>> 组）做比较：
采用 **{test}**，p = <<N003>>，效应量 = <<N004>>，结论为 {显著/不显著}。
选此检验的依据：{依据，链接到第 5 节的前提校验}。

## 2. 数据与口径

| 来源 | 类型 | 行 | 列 | 编码 | sha256（前 16） |
|---|---|---:|---:|---|---|
| `{dataset}` | {csv/json/sqlite/data} | <<N005>> | <<N006>> | {encoding} | `{hash}` |

- 分析目标：`{target}`（来源：{declared/task_text/inferred/fallback}）
- 分组列：`{group}`（{derived?}）
- 单位与换算：{无 / 明确声明后换算；未静默换算}

## 3. 清洗规则与行数守恒

| 阶段 | 输入行 | 输出行 | 丢弃 | 守恒 |
|---|---:|---:|---:|---|
| {stage} | <<N007>> | <<N008>> | <<N009>> | ✅ |

**行数守恒审计**：输入 <<N010>> 行 = 输出 <<N011>> 行 + 显式丢弃 <<N012>> 行，审计结果 **通过/不通过**。

## 4. 描述统计

{按目标/分组列出的 n、均值/中位数、标准差/IQR、最小/最大；数字均由登记簿回填。}

## 5. 分组比较

| 比较 | 组数 | 检验 | 前提校验 | p | 效应量 | 校正 |
|---|---:|---|---|---:|---|---|
| {target} × {group} | <<N013>> | {test} | {normality/variance} | <<N014>> | <<N015>> | {Holm/无} |

选型依据：{为什么没有选另一个检验；前提不满足时如何降级}。

## 6. 相关

{相关矩阵/目标相关；未做则写明原因，不编造。}

## 7. 图表

| 图 | 类型 | 选型理由 | 文件 |
|---|---|---|---|
| {chart_id} | {histogram/boxplot/scatter/heatmap/bar} | {理由} | `{relative/path.svg}` |

## 8. 异常与限制

- 异常：{逐条列出 type/severity/handling；没有则写"未检出"，不是"不存在"}
- 限制：{样本量、缺失、推断口径、无法解释项}

## 9. 复现

```bash
python scripts/run_analysis.py --input /input --output /app/output --work /app/work
python scripts/mda_verify.py --output /app/output
```

证据入口：`evidence/manifest.json`；行数账本：`results/ledger.json`；数字登记簿：`results/numbers.json`。
