# 多步骤科研数据分析 Skill

一份原始科研表 + 一句需求 → 清洗表、统计、图表、报告，以及**能被别人复算的证据链**
（输入哈希、规则表、行数守恒账本、报告数字回算索引）。

- 入口：`SKILL.md`
- 设计说明与实测效果：`SUBMISSION.md`
- 规则 / 字段字典 / 异常处置 / 环境：`references/`
- 自检：`tests/selftest.py`（60 项，含 11 类异常注入、篡改/快照注入与 37 项修复回归）
- 对照实验：`evidence/baseline_vs_skill/`

## 环境

- Python **3.9+**（开发与实测：3.14.6）
- **零第三方依赖**：仅标准库（`csv` `json` `sqlite3` `hashlib` `re` `math` `statistics` 等）
- 可选：`matplotlib`（有则额外导出 PNG 预览；没有也照样出 SVG 图，不影响任何检查）

不需要 pandas / numpy / scipy / scikit-learn —— 统计检验（t / F / χ² 分布、Levene、ANOVA、
Kruskal-Wallis、Mann-Whitney、Holm 校正）都在 `scripts/mda_stats.py` 里用标准库实现。

## 快速开始

```bash
# 1) 生成一个最小演示案例（包里不带数据文件）
python examples/make_demo_data.py --out /tmp/mda_demo

# 2) 跑完整管线
python scripts/run_analysis.py \
    --input  /tmp/mda_demo/demo/input \
    --output /tmp/mda_out \
    --work   /tmp/mda_work

# 3) 回算自检（八项）
python scripts/mda_verify.py --output /tmp/mda_out

# 4) 全部自检（端到端 + 负向注入 + 包体）
python tests/selftest.py
```

平台运行时路径是固定的：`--input /input --output /app/output --work /app/work`。

## 用一个新案例

```
my_case/
  case.json        # 见下；可以只写最小集合
  task.md          # 写清"要比较什么"，Skill 会从里面识别被点名的变量
  data.csv         # 或 .tsv / .json / .sqlite / 无表头 .data（Iris/Wine/Concrete 自动合成列名）
```

最小 `case.json`：

```json
{
  "case_id": "my-case-001",
  "datasets": [
    {"path": "data.csv", "target": "petal_length", "group_by": "species"}
  ],
  "output_contract": ["case_id", "cleaned_table", "statistics", "figures",
                      "report", "evidence", "anomalies"]
}
```

可选的 `constraints`（都在 `references/rules.md` 里有说明）：

```json
{"duplicate_policy": "flag|drop_all",
 "numeric_impute": "median|mean|none",
 "outlier_action": "flag|winsorize|drop",
 "max_missing_column_rate": 0.5,
 "required_columns": ["petal_length"],
 "domain_rules": {"age": {"min": 0, "exclusive_min": true}}}
```

`case.json` 不写 `output_contract` 也能跑：会输出完整超集，并把契约标记为 `absent`。

## 用真实固定案例复跑

包内**不放数据文件**（题面只收文本资源）。要复跑真实的 UCI 快照：

```bash
# 1) 下载（任选镜像；原始文件来自 UCI ML Repository）
#    Iris:     bezdekIris.data（150 行，5 列，无表头；可直接读入）
#    Wine:     wine.data（178 行，14 列，无表头；可直接读入）
#    Concrete: Concrete_Data.xls 或 concrete_data.csv（1030 行，9 或 10 列）
# 2) 写一个最小 case.json（可直接指向原始 .data / .csv / .sqlite；本仓库开发时
#    也用过转成 CSV 的版本，见 SUBMISSION.md 里三份数据的实测数字）
# 3) 跑同一条命令
python scripts/run_analysis.py --input <case_dir> --output <out> --work <work>
```

数据归属：Iris（R. A. Fisher / 常见 bezdek 变体）、Wine（M. Forina）、
Concrete Compressive Strength（I-Cheng Yeh, UCI, 2007, CC BY 4.0）。本包不打包这些数据。

## 目录

```
SKILL.md  SUBMISSION.md  README.md  GITHUB_URL.txt
scripts/
  run_analysis.py   编排入口（S1–S9）
  mda_case.py       案例装载 + output_contract 解析
  mda_io.py         读入（CSV/JSON/SQLite，编码链、类型推断、哈希）
  mda_schema.py     字段对齐、同义词、单位、目标/分组推断、字段字典
  mda_clean.py      11 条优先级清洗规则
  mda_audit.py      行数守恒账本 + 检查点（失败事件登记，不撤销产物）
  mda_stats.py      描述与推断统计（纯标准库）
  mda_viz.py        图表选型 + SVG/PNG 渲染
  mda_report.py     数字登记簿与报告回填
  mda_verify.py     八项回算自检（可独立 CLI）
  mda_manifest.py   证据清单
  mda_guard.py      七类异常识别与降级登记
references/         字段字典 / 规则 / 异常 / 环境 / 契约 / 创新点；R2 增补方法选择、图注统计、QA、缺失码、单位换算
templates/          R2 契约件：clean/stats/figure 计划、report 模板、output_contract 模板
schema/             R2 result.json 顶层 schema
examples/           最小案例、示意输出、数据生成器
tests/selftest.py   60 项自检
evidence/baseline_vs_skill/  公平对照实验（脚本 + 结果表）
```

## 边界

不处理图像/信号/文本语料、模型训练、联网取数、Excel 二进制。详细限制见 `SUBMISSION.md` 第 4 节。

## 许可

本作品代码与文档以 MIT 授权（示例数据除外：由 `examples/make_demo_data.py` 现场合成）。
