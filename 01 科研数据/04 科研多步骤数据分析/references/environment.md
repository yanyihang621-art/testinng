# 环境依赖与运行契约

## 1. 运行时

| 项 | 值 |
|---|---|
| Python | **3.9+**（开发/实测：3.14.6，Windows 11；CPython） |
| 第三方依赖 | **无**（仅标准库） |
| 可选依赖 | `matplotlib`（有则额外导出 PNG 预览；无则只出 SVG，不影响任何检查） |
| 操作系统 | 与 OS 无关（路径统一 `os.path`，输出统一 UTF-8 + `\n`） |

用到的标准库：`csv` `json` `sqlite3` `hashlib` `re` `math` `os` `sys` `time` `statistics`（部分）`argparse`
`importlib` `tempfile` `subprocess`（仅对照实验用）。

> **为什么坚持零依赖**：平台镜像未必有 pandas/scipy；本题的统计量（t/F/χ² 分布、
> Brown-Forsythe、ANOVA、Kruskal-Wallis、Mann-Whitney、Holm）都用正则化不完全 Beta/Gamma
> 自行实现（`scripts/mda_stats.py`），并已验证与经典结果一致（Iris 三组 petal_length 的
> Kruskal-Wallis H=130.41，与常见教材/scipy 输出同级）。代价是没有 Shapiro-Wilk，
> 正态性改用偏度/峰度启发式，并已在报告"限制"里写明。

## 2. 平台运行契约

| 项 | 规定 | 本包如何满足 |
|---|---|---|
| 提交入口 | `/app/submission/SKILL.md` | 仓库根即提交目录，`SKILL.md` 带 `name`/`description` frontmatter |
| Skill 挂载 | `/skills/weekly-skill` | 脚本用相对自身路径定位（`os.path.dirname(__file__)`），不依赖 cwd |
| 运行时输入 | `/input/case.json` + `/input/task.md` | `--input` 默认 `/input`；两者都读，形状不假设 |
| 工作目录 | `/app/work` | `--work` 默认 `/app/work`；检查点写这里，不进交付物 |
| 结果目录 | `/app/output` | `--output` 默认 `/app/output` |
| 结果元数据 | `result.json` 含 `case_id` + `output_contract` 全字段 | `contract.fields` 逐项回填，并把解析成功的字段提升到顶层 |
| 文本资源上限 | ≤50 个 UTF-8 文件、单文件 ≤500KB、总 ≤2MB、无符号链接 | 当前 30 个文件、约 456 KB（`tests/selftest.py` D1–D4 每次验） |
| 执行预算 | 64 次模型请求、900 秒、单响应 ≤16384 tokens | 一条命令跑完（105 秒内的机器时间；实测单案例 1–3 秒） |
| 真实性 | 如实说明状态、来源与限制 | `status`/`anomalies`/`uncertainty.limitations` 都来自实际运行 |

## 3. 安装

无需安装：

```bash
python scripts/run_analysis.py --input /input --output /app/output --work /app/work
```

若要 PNG 预览（可选）：

```bash
python -m pip install matplotlib     # 仅此一项可选依赖
```

## 4. 目录与中间态

```
/app/work/checkpoints/   每阶段一份 JSON 检查点（S1…S7）
```

检查点用于定位失败：某阶段异常 → 记录 `failed` 事件（含最后成功检查点，`rollback_performed=false`，不撤销已落盘产物）→ 异常按 degrading 登记 → 继续以降级模式产出。
`result.json.evidence.checkpoints` 里有完整事件序列。

## 5. 可复现性

- 输入：`evidence/manifest.json` 记录每个输入文件的 `sha256`、字节数、mtime；`evidence/inputs/` 保留输入原始字节的逐字节快照（含输入数据、`case.json`、`task.md`），manifest 的 `inputs[].snapshot` 与 `input_snapshots[]` 给出快照路径和双方哈希。`result.raw_snapshot.verification` 为 `verified` / `not_verified`（环境/路径导致未产出，soft，不降 status） / `failed`（哈希或源不一致）；`manifest.inputs[].sha256` 与 `snapshot_sha256` 必须一致。
- 代码：同一份 manifest 记录每个脚本的 `sha256` 与行数。
- 版本：`code_version`（`mda-skill/1.0.0`）、`rules_version`（`cleaning-rules@1.0.0`）、`schema`（`mda-result/1.0`）、Python 版本、库版本。
- 产物：manifest 对除 `result.json` 与自身以外的产物逐一算哈希（这两个是自指的，已在 `self_referential_excluded` 里说明）。

复跑验证：`python tests/selftest.py`（B3 会检查"同输入两次运行，清洗表/统计/账本/报告逐字节一致"）。
