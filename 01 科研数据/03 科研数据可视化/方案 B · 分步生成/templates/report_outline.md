# 图件交付报告结构（模板）

> 本模板对应 `viz_assemble.py` 生成的 `report.md` 与 `result.json`；数字须来自 `drawn.json` / `verification.json`，不得手写。

## 1. 状态与结论

- 状态：{ok / partial / blocked 及含义}
- 图型：{chosen}（请求：{requested}；基线提议：{proposed}）
- 选型理由：{chart.reason}
- 核验：{checks_passed}/{checks_total} 通过；硬伤：{failed_hard}；软伤/瑕疵：{advisory_count}

## 2. 产物

- `figure.svg` / `figure.pdf` / `figure.png`（按实际落盘的格式列出字节数与 sha256 前缀）
- `figure_caption.md`：唯一图注来源
- `figure_code.py`：最小可复跑脚本
- `verification.json`：48 条检查逐条带 measured 实测值
- `result.json`：合同字段镜像 + task_spec_assumptions + baseline_comparison + format_gaps + layout_adjustment

## 3. 图注

{caption：数据范围、n、变量与单位、编码、误差线定义、检验与 p（若声明）、限制}

## 4. 任务 → spec 假设

| 项目 | 取值 | 依据 | 是否假设 |
|---|---|---|---|
| 分析目标 | {goal} | {goal_source} | {assumed} |
| 目标列 | {target} | {target_source} | {assumed} |
| 分组列 | {group} | {group_source} | {assumed} |
| spec 来源 | {proposed/agent} | work/spec.json 是否存在覆盖 | {assumed} |
| 缺失策略 | complete_case | 缺失计数与 n 账本 | false |

## 5. 不确定性与限制

- {逐条列出 uncertainty；无则写"无"}

## 6. 复跑

```bash
python scripts/viz_prep.py     --input /input --out /app/work
python scripts/viz_render.py   --work /app/work --out /app/output
python scripts/viz_check.py    --work /app/work --out /app/output
python scripts/viz_assemble.py --case /input/case.json --work /app/work --out /app/output
```
