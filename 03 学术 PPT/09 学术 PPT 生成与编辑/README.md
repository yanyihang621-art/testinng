# 学术 PPT 生成与编辑 Skill：`academic-pptx-generate-edit`

赛题：学术 PPT 生成与编辑（`ppt-6ad93034`）。入口 [`SKILL.md`](SKILL.md)，脚本 `scripts/pptkit.py`。

## 用途
在既定模板上从研究材料生成汇报稿，或在起始稿上按指令局部编辑（改错数字、换受众/语言、压缩扩写、插页删页重排、插入论文原图），并留下逐页差异、版本与回退记录。真实痛点：改一页顺手改坏母版和后续页、数字按印象取整、插入占位图、导出后溢出裁图、多轮迭代后说不清哪版是交付版。

不处理：不做论文精读与综述、不做数据可视化算法、不做文字润色、不开发 PPT 软件本身。

## 依赖
- Python 3.8+ 标准库即可运行核心流程（无需 python-pptx / pip）。LibreOffice（导出 PDF，可选，缺失时输出明确标注的纯文本预览 PDF）、poppler（pdftotext/pdftoppm/pdfinfo/pdffonts）、Pillow（裁图与缩略图）。
- 实际可用的工具会被检测并写入输出记录。

## 工作流程
1) 读 case/workorder，确定模式（生成/编辑/改编）、页数、受众、必须保留的页；2) `material`、`inspect` 模板与起始稿、`extract` 起始稿为可编辑计划并导出媒体，v0 归档；3) partial result；4) edit_plan.md 逐页写角色、来源、动作与理由；5) plan.json：保留页用 `{"keep": k}`（可带 set/replace/notes），新页用模板版式；6) build(--base)→render→check→verify→diff 串跑，每次重建存 versions/v<k>.pptx 并写 change_log.md；7) 合同完整 result.json。

## 命令
见 `references/` 下的命令表与规则文档；最小示例见 `examples/`（内容为虚构 EXAMPLE），自测 `python3 tests/selftest.py`。

## 输出
`/app/output/result.json`（保留 case.json 的全部 output_contract 字段与 case_id，状态如实）以及题目要求的成品文件、检查记录、来源映射与复跑脚本。

## 限制
所有自动判断（溢出估算、OCR 定位、颜色吸附、裁图框）都是启发式，均写入记录供人工复核；无法完成的项目列入 exceptions，不伪造。

## 维护
版本 1.0.0（2026-12）。MIT 许可。
