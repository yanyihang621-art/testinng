# SUBMISSION — 学术 PPT 生成与编辑（ppt-6ad93034）

## 好任务
在既定模板上从研究材料生成汇报稿，或在起始稿上按指令局部编辑（改错数字、换受众/语言、压缩扩写、插页删页重排、插入论文原图），并留下逐页差异、版本与回退记录。真实痛点：改一页顺手改坏母版和后续页、数字按印象取整、插入占位图、导出后溢出裁图、多轮迭代后说不清哪版是交付版。

不处理：不做论文精读与综述、不做数据可视化算法、不做文字润色、不开发 PPT 软件本身。

## 好作品
- 入口 `SKILL.md`：编号工作流（每步给出确切命令与产物路径）、时间闸门、Validation 清单、Failure modes 表。
- `scripts/pptkit.py`：本作品原创的标准库实现脚本（PPTX 读写、渲染、检查、核对、差异）。
- `references/`：命令表与规则文档；`examples/`：虚构最小示例（标注 EXAMPLE）；`tests/selftest.py`：不依赖二进制样例的自测。

关键流程：1) 读 case/workorder，确定模式（生成/编辑/改编）、页数、受众、必须保留的页；2) `material`、`inspect` 模板与起始稿、`extract` 起始稿为可编辑计划并导出媒体，v0 归档；3) partial result；4) edit_plan.md 逐页写角色、来源、动作与理由；5) plan.json：保留页用 `{"keep": k}`（可带 set/replace/notes），新页用模板版式；6) build(--base)→render→check→verify→diff 串跑，每次重建存 versions/v<k>.pptx 并写 change_log.md；7) 合同完整 result.json。

方法上的改进：`--base` 编辑模式：保留页保持原几何与图片，只改指定文字/备注，支持复制、重排、删除；`diff` 输出逐页 new/edited/unchanged/moved/deleted、文字差异、版式与格式指标变化；`verify` 防止数字被改写（每个数字回查源文定位），时长计划核对到要求分钟数；`figcrop-all` 一次裁出论文全部图表；版本文件 + 变更日志可逐版回退。

## 好效果
在本地模拟评测环境（python:3.11 + LibreOffice + poppler + tesseract，无 python-pptx；DeepSeek-v4.1-flash，64 次/900 秒/16k）中做了“中期检查起始稿编辑”对照：按论文 Table 2 改正第 4 页错误数字（24.03% → 25.03%）、删除第 6 页、在第 4 页后插入使用论文 Figure 6 原图的 CIFAR-10 页、新增有论文依据的“局限与讨论”页、第 1/2 页仅改备注、全部补讲稿。本 Skill 的 Agent 429 秒完成，check 全部通过，逐页 diff 精确显示 1 页改数字、2 页新增、1 页删除、其余只改备注，保留了 v0..vN 版本文件与变更日志。另一大模型（qwen3.8-max）盲评：基础 Agent 85 分、本 Skill 87 分；评审指出本 Skill 的时长计划未精确等于 8 分钟、result.json 中检查结果未内联，均已在 1.0.0 中修复（verify 核对时长、result 内联 compliance_checks/content_map）。

限制：以上为自建案例上的对照，不代表平台正式案例分数；评审为大模型盲评，存在波动。
