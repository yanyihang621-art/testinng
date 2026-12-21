# SUBMISSION — 多步骤科研数据分析 Skill（agent-6aefb2fd）

## 好任务

科研人员交给 Agent 的很少是干净的编程题，而是一批原始表格加一句话需求：这份记录里缺失值和重复怎么处理、几个分组之间有没有差异、结果该画成什么图、最后能不能给一份能放进组会材料的说明。

这类任务真正难的不是"算一个数"，而是**整条链不跑偏**：

- **边界不清**：该读哪张表、该算哪一列，Agent 常自己"猜一个"，猜错了后面全错；
- **过程不可复核**：最后只剩一个结论和一张截图，清洗掉多少行、按什么规则筛的、异常值怎么定的都说不清；
- **静默丢数据**：缺失值一 `dropna()`，样本少了 30% 也没人知道，结论却照常给；
- **失败不可定位**：空表、编码不对、数据库连不上，Agent 一路跑到底"看起来成功了"。

所以本作品瞄准的不是"多写几个分析脚本"，而是**把一条分析链变成可重跑、可回算、失败可定位的东西**：从原始表到报告，每一步都留证据；报告里的每个数字都能回到产物里重算；每丢掉一行都有账。

**适用对象**：需要把实验记录整理成可复核结论的课题组、需要以 Agent 批量处理同结构数据的平台、以及要把"数据分析过程"本身当作交付物的评审场景。

**典型输入**：`/input/case.json`（数据集登记 + 输出契约 + 约束）、`/input/task.md`（任务说明，常点名要比较的变量）、以及 CSV/TSV/JSON/SQLite/无表头 `.data` 数据文件。
**期望产出**：清洗表、统计结果、图表、报告、规则表、行数账本、证据清单（含 `evidence/inputs/` 原始输入逐字节快照）、`result.json`（含顶层 `sources`、`raw_snapshot`、`output_files`/`artifacts`、`quality_report` 与变更记录）。

**明确不处理**：图像/信号/文本语料；需要训练预测模型的任务；需要联网取数；Excel 二进制（`.xls/.xlsx`，依赖 openpyxl，本包不引入，遇到会报 `unsupported_format` 并给转换建议）。

## 好作品

一条命令跑完整链，**只用 Python 标准库**（matplotlib 可选，仅用于额外导出 PNG 预览）：

```bash
python scripts/run_analysis.py --input /input --output /app/output --work /app/work
python scripts/mda_verify.py --output /app/output      # 八项回算自检
```

九个阶段，每阶段成功即写检查点，失败会登记 `failed` 事件并按 degrading 异常降级（`partial`/`blocked`），不假装成功；已落盘产物不做回滚也不删除：

| 阶段 | 做什么 | 留下的证据 |
|---|---|---|
| S1 装载 | 读 `case.json` / `task.md` / 材料文件，不假设 JSON 形状 | 数据源清单、契约字段清单 |
| S2 读入 | CSV/TSV/JSON/SQLite/无表头 `.data`；编码链回退、分隔符嗅探、类型推断 | 原始字节 sha256、实际编码、每列缺失/转换失败计数 |
| S3 字段对齐 | 字段名规范化 + 同义词映射 + 单位解析 + 目标/分组推断 + 跨表对齐 | 字段字典、映射方法与置信度、候选排序及理由 |
| S4 清洗 | 11 条优先级规则（P0–P10），丢行必须过账本 | 规则表（含依据与影响行数）、行数守恒账本、分布快照 |
| S5 统计 | 描述统计 + 前提校验（偏度/峰度启发式 + Brown-Forsythe）+ 检验选择 + 效应量 + Holm 校正 | 每个比较的 `decision`（为什么选这个检验） |
| S6 可视化 | 按数据形态选图型（直方图/分组箱线/散点+趋势/相关热力/条形），每张图带选型理由 | SVG（+可选 PNG），坐标范围与底层数据同源 |
| S7 报告 | 数字先登记再回填；S8 之后用最终状态重写报告（最终 status / 异常 / 限制写回） | `numbers.json`（每个登记数字的 `recompute` 规格） |
| S8 自检 | 八项：产物齐全 / 占位符解析 / 数字回算 / 正文一致（含反向数值审计） / 行数守恒 / 契约字段 / 图表落盘 / 证据清单（快照未产出/未核记 skip/soft，哈希或源不一致才 fail）；失败则降级为 `partial` 并把失败项写回 summary、报告第 8 节与 `result.json.checks` | `result.json.checks` |
| S9 落盘 | manifest（输入与产物哈希、代码哈希、版本）+ `result.json`（契约字段逐项回填） | 可交给别人复跑的证据链 |

**四个关键设计（也是相对"直接让 Agent 写个脚本"的差别）**：

1. **行数守恒账本**：`rows_in == rows_out + 显式丢弃(带原因)`，逐阶段校验。丢行只能走 `ledger.drop()`，绕过账本改行列表会被审计抓出并降级状态。这条是"静默丢数据"的机器化防线。
2. **数字绑定与回算**：报告正文的统计数字经登记簿回填（编号 `Nxxx` + `recompute` 规格，如 `{"op":"mean","column":"petal_length"}`）；`mda_verify.py` 从**产物**重算并比对，同时反向审计正文与表格里的每个数值 token（必须能回溯到登记簿或结果产物，日期/版本/章节号/阈值常数在白名单）；描述表、相关表、账本表里的数字由产物直接生成。篡改报告正文/表格里的数据数值或登记簿里的重算值，都会触发自检失败。
3. **阶段检查点与失败登记**：每阶段落检查点；阶段异常 → 记录 `failed` 事件（异常类型、消息、traceback 尾行、最后成功检查点）+ 按 `unexpected_error`（degrading）登记进 anomalies → 继续以降级模式产出（不撤销已落盘产物、不假装回滚），`status` 如实变成 `partial`/`blocked`，并在 summary、报告第 8 节与 `result.json` 三处保持一致。
4. **任务边界对齐**：从 `task.md` 里挖出被点名的变量当分析目标（"比较 alcohol 与 flavanoids" → 目标列 alcohol，比较项 flavanoids），支持 `petal length`/`compressive strength`/中文别名与数值编码分组列（Wine `class`）；比"猜最后一列"稳；猜的时候也给置信度与候选理由。

**复用到新案例**：把数据文件放进 `input/`，写 `case.json`（可不写契约，会输出完整超集）、`task.md`（写清要比较什么），然后跑同一条命令。要改口径就在 `constraints` 里写：`duplicate_policy`、`numeric_impute`、`outlier_action`、`outlier_iqr_k`、`outlier_mad_z`、`key_columns`、`domain_rules`、`required_columns`。字段说明见 `references/field_dictionary.md`，规则见 `references/rules.md`。

## 好效果

### 1. 三个固定案例的真实运行（本机，真实 UCI 数据快照）

| 案例 | 输入 | 行数 | 图表 | 回填数字 | 分组比较 | 自检 | 主结果 |
|---|---|---:|---:|---:|---:|---|---|
| Iris（bezdek 变体，150） | 单 CSV / 无表头 `.data` | 150→150 | 10 | 21 | 4 | 8/8 PASS | `petal_length × species`：Kruskal-Wallis p<0.001，ε²=0.8735 |
| Wine（178，SQLite / 无表头 `.data`） | `.sqlite` 表 / `.data` | 178→178 | 10 | 33 | 8 | 8/8 PASS | `alcohol × class`：ANOVA p<0.001，η²=0.6069 |
| Concrete（1030） | 单 CSV / 无表头 9 列 | 1030→1030 | 10 | 33 | 8 | 8/8 PASS | `compressive_strength × age_band`：ANOVA p<0.001，η²=0.3307 |

三例都满足：`status=ok`、行数守恒、契约字段（7/10/0 项）全部回填、`mda_verify` 八项全绿。
Concrete 表里没有任何类别列，Skill 用 `age` 派生了分段分组列（边界落盘、标记 `derived`），否则只能给描述统计。

> 说明：上表是我们在本机用公开的 UCI Iris/Wine/Concrete 快照跑出来的结果，用于验证"管线在真实数据上确实跑通"。它不是平台的正式案例结果，平台会用固定案例自己跑。

### 2. 公平对照实验（可复跑，数字是实测的）

```bash
python evidence/baseline_vs_skill/run_experiment.py --out /tmp/mda_exp
```

对照条件：**同一份输入、同一台机器、同一 Python、只读输入目录**。
基线条件 `evidence/baseline_vs_skill/baseline_adhoc.py` 是我们按"Agent 拿到一句话需求后一次性写出的单文件脚本"的典型形态写的可复现代理（不是平台白板，也不代表平台评分）。

> 本次实测的完整表格（逐数据集明细 + 七类异常的判定依据）在 `evidence/baseline_vs_skill/RESULTS.md`，
> 机器可读版在 `evidence/baseline_vs_skill/results.json`——都是脚本跑出来的，可按上面命令复现。

| 指标 | 基线（无 Skill） | 加载本 Skill |
|---|---:|---:|
| 8 类关键产物落盘数（4 数据集 × 8，满分 32） | 9 | **32** |
| 静默丢失行数（越低越好） | 92 | **0** |
| 报告数字中可回算的数量 | 0 | **99** |
| 记录的统计前提校验条数 | 0 | **44** |
| 回算自检通过的运行数（共 4） | 0 | **4** |
| 七类异常里"需要人工介入"的场景（崩溃或静默装作成功） | **7 / 7** | **0 / 7** |
| 其中崩溃 | 2 | 0 |
| 其中静默装作成功 | 5 | 0 |
| 端到端秒数合计（4 个数据集） | 3.9–4.3 s | 4.9–8.6 s |
| 代码行数（成本，不是越高越好） | 130 | 5248 |

七类异常注入的逐条处置（`results.json` 里有完整判定）：

| 注入场景 | 基线 | 本 Skill |
|---|---|---|
| 空表（只有表头） | 静默装作成功 | `blocked` + `empty_table` |
| 列缺失 | 静默装作成功 | `partial` + `missing_column`（含同义救援） |
| 类型不符 | 静默装作成功 | 识别并登记 `type_mismatch`（超额则列降级为文本） |
| 除零（组内零方差） | 静默装作成功 | `partial` + `division_by_zero`，结果是 null 不是 inf |
| 编码错误（GBK） | 崩溃 | 回退 `gb18030` 并登记 `encoding_fallback`；不可解码则 `encoding_error` |
| 数据库连接失败 | 静默装作成功 | `blocked` + `db_connect_failed`（保留错误原文与路径） |
| 权限不足（产物目录不可写） | 崩溃 | `blocked` + `permission_denied`，并明说 result.json 未能落盘 |

**效率要说实话**：单次机时本 Skill 更慢（+1~4 秒，多做哈希、账本、回算）。效率增益体现在**减少返工**——基线在 7 个注入场景里 7 次需要人回去收拾（2 次崩溃、5 次静默给了错结论），本 Skill 是 0 次。

### 3. 自检覆盖（60 项，全绿）

```bash
python tests/selftest.py    # 共 60 项：通过 60，失败 0，跳过 0；rc=0
```

- A 端到端 4 项（iris/wine/concrete 同结构 + 脏数据演示，各 10 张图、8/8 自检）
- B 可核验 4 项（图表落盘 / 数字回算 / **同输入两次运行产物一致** / 契约字段齐全）
- C 负向注入 11 项：**行数守恒被破坏能被抓**、**报告数字被改能被抓**、**登记册被改能被抓**、空表、0 字节、列缺失（可救援+不可救援）、类型不符、除零、GBK 编码与编码链失败、数据库连接/查询失败、权限不足
- E 修复回归 37 项：SVG 合法 XML、报告第 8 节列异常、未预期异常降级并进报告、自检失败时状态三处一致、Mann-Whitney 统计量/效应量、效应量 0.0 不丢、浮点边界不误报、丢弃列不选图、超阈值类型不符降级、前导说明行跳过、重复列名唯一化、空表也出报告、空产物契约不谎报 resolved、反向审计抓正文/表格凭空数字、JSONL 与 inf、离群配置透传、datasets/change_records 契约、中文两字列名、Holm 结论、result.json 写失败退出码、检查点字段诚实、异常默认严重级别、describe 过滤 inf/nan、自检不写 `__pycache__`、无表头 `.data` 保留全部行并合成列名、SQLite 自动选表跳过 notes、Wine/Iris/Concrete 英中任务解析、`sources` 根字段与契约别名、图表排除编码分组列并带角色、端到端 Wine SQLite 分组与选表、**显式声明的 `task_data.csv` 不被当说明文件跳过、快照未产出按 soft 未核处理、快照篡改仍 hard fail、`figures[].role` 落盘、复制后源变化被 V8 交叉核对抓住**
- D 包体 4 项（≤50 文件、单文件 ≤500KB、总计 ≤2MB、纯文本且无 `__pycache__`）

### 4. 仍会失败的地方（不粉饰）

- **正态性只是启发式**：没有 scipy，用 |偏度|≤1 且 |峰度|≤2 近似判断，小样本或重尾会误判；已同时给出秩检验结果作稳健对照，并在报告"限制"里写明。
- **目标列可能猜错**：`task.md` 没点名、`case.json` 没声明时，退回"最后一个数值列"（置信度 0.4），报告会标出来；此时应在 `datasets[].target` 显式声明。
- **`.xls/.xlsx` 不读**：需要 pandas/openpyxl，本包为"零第三方依赖"放弃了它，遇到会明确报 `unsupported_format`。
- **契约字段名过于抽象时无法映射**：`output_contract` 里若出现我们别名表覆盖不到的字段（例如 `foo_bar`），会置 `null` 并写进 `contract.unresolved`，**不会编一个值凑数**——这会让"完整性"扣分，但比造假好。
- **超大表（百万行以上）未做流式处理**：当前把全部行读进内存；本机 1030 行耗时 1–2 秒，十万行量级可用，百万行建议先分块。
