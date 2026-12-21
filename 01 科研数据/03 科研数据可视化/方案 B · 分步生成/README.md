# research-figure-forge —— 科研数据可视化 Skill

把一份科研数据表做成**可直接进报告/投稿的图件**，并同时交付：可复跑的绘图代码、能独立读懂的图注、
以及**逐元素**的核验证据（图上的每个视觉元素都能用源数据复算出来）。

题目：数据可视化 `challenge-9562cc8d`。

## 30 秒上手

```bash
# 输入：/input/case.json（可空）+ /input/task.md + 数据文件（csv/tsv/json/sqlite）
python scripts/viz_prep.py     --input /input --out /app/work
python scripts/viz_render.py   --work /app/work --out /app/output
python scripts/viz_check.py    --work /app/work --out /app/output
python scripts/viz_assemble.py --case /input/case.json --work /app/work --out /app/output
```

产物在 `out/`：`figure.svg` `figure.pdf` `figure.png` `figure_caption.md` `figure_code.py`
`result.json`（合同字段镜像到根层、带 `case_id`）`verification.json` `report.md`。

看它能不能跑：`python tests/selftest.py` —— **112 条断言，rc=0 即全过**。

## 目录

```
SKILL.md                        入口（触发条件 / 四步流程 / 48 条核验判据（16 硬）+ 条件检查 / 边界）
SUBMISSION.md                   提交说明（好任务 / 好作品 / 好效果）
GITHUB_URL.txt                  原链接已隐去
scripts/
  viz_prep.py                   第 1 步：读材料 → 剖面 → 单位证据 → 图型提议
  viz_render.py                 第 2 步：出图（12 种规范图型：bar/grouped_bar/stacked_bar/
                                horizontal_bar/box/violin/hist/line/scatter/heatmap/pie/dual_axis）
                                + 元素回读 + 导出
  viz_check.py                  第 3 步：48 条核验（16 硬）+ 条件软检查 missing_zero_tracking，读像素/PDF/SVG 字节
  viz_assemble.py               第 4 步：result.json + report.md + figure_code.py
  viz_kit.py                    共用原语（字形覆盖 / ΔE / 色觉模拟 / 几何 / 文本体检）
  palette_select.py             分类调色板选择器（带反证实测）
  chart_rules.json              图型规则表（改这里适配新任务）
  unit-scope.json               单位证据登记表
参考文档：
  chart-selection.md            图型规则与角色判定的口径
  encoding-and-annotation.md    误差线/分箱/相关/图注/单位的算法口径
  readability-and-export.md     可辨性阈值、版式、像素层与导出规格
  honesty.md                    诚实性铁律与"不做/不声称"清单
  contract-extensions.md        R2 输出扩展字段语义
templates/
  spec.template.json            work/spec.json 最小模板
  task_spec.template.json       任务→spec 假设记录模板
  report_outline.md             交付报告结构模板
schema/
  result.schema.json            result.json 顶层契约（含 R2 扩展）
examples/
  demo/                         合成示例 1（45 行 3 组，含缺失）
  wide/                         合成示例 2（60 行 7 列宽表）
  make_specs.py                 生成 6 个正例 + 4 个负例 spec
tests/
  selftest.py                   112 条断言（含逐元素负向注入、降级路径、案例强制图型、回归组 I、空单元格/真实零组 J）
  check_skill_md.py             14 条断言：SKILL.md 与代码/文档口径一致性检查
```

R2 在 `result.json` 增加 `task_spec_assumptions` / `baseline_comparison` / `format_gaps` / `layout_adjustment` 四个契约扩展字段；不改原有 48 条核验与三状态。R4 新增**空单元格/缺失 vs 真实零**记账（`plan.quality.missing_zero_tracking` / `drawn.missing_zero_tracking` / `result.json.missing_zero_tracking`）与条件软检查 `missing_zero_tracking`：仅数据含真实零时启用，缺失按 complete-case 不补零、折线断线留白，真实零保留参与统计并以实心点落在 0；无真实零的正常样例输出不变。字段语义见 `references/contract-extensions.md`。

> 自检**不往包里写报告**：`--json` 传包内路径时会自动改写到临时目录，
> 因为题面明令「不许交正式测试输出」（`Do not submit prepared answers or formal test outputs`）。

## 三条设计要点

1. **元素级回读 + 独立复算**：柱高/误差线/箱统计/直方箱计数/散点坐标/相关矩阵从 artist 上读回来，
   核验脚本用**另写一遍**的统计函数拿原始数据复算对账（差 > 1e-6 即硬伤）。
2. **把"看不懂的图"变成可测量的量**：逐字符查字形（报缺哪几个字）、量真实文本包围盒的重叠、
   在 PNG 像素上数绘图区的墨与系列色的像素、用 Machado 2009 模拟算色觉障碍与灰度的可辨距离。
3. **先出图，再如实标注**：案例点名要的图型（含饼图 / 横柱 / 堆叠 / 双轴 / 无序分类折线 /
   连续 x 未分箱）一律画出来，代价写进 `warnings`；缺条件才退到能说明数据的图（写明请求与实际）。
   **只有"没产物"与"图在撒谎"才 rc=2**：交付一张带标注的可用图、并把瑕疵逐条说清楚，
   比因为不完美而不出图更有用。
   不脑补单位、不编数字两条没有放松，只是改成"交图 + 进 warnings"。

## 状态读法

| status | 退出码 | 含义 |
|---|---|---|
| `ok` | 0 | 无硬伤无软伤 |
| `partial` | 0 | 图已出、数据对得上，但有 advisory 瑕疵（图型不是最优、单位没证据、标签挤、配色不达标、图注数字追不到来源等），逐条读 `warnings` 与 `uncertainty` —— **照常交** |
| `blocked` | 2 | **只有两件事会走到这里**：真的没有产物（数据读不出／一行画不出／导出缺失／缺 matplotlib），或图在撒谎（元素复算不符、行数账不平、图注自相矛盾） |

## 依赖与限制

仅需 Python 标准库 + numpy + matplotlib（Agg）+ Pillow（**不需要 pandas / scipy**）。
不支持的图型、p 值复算、真值逐值比对等已在 `SUBMISSION.md` 的"已知限制"与
`SKILL.md` 的"边界"里逐条写明。
