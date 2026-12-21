# 运行与交付

## 环境

脚本采用 Python 3.10+、python-pptx 1.0.2、PyMuPDF 1.24.3+、Pillow 10+ 和 jsonschema 4.22+。安装范围见根目录 `requirements.txt`。python-pptx 自带基础演示模板及图表工作簿依赖，指定模板时传入实际 PPTX。合成读数和记录随包提供。

在普通环境执行 `python -m pip install -r requirements.txt`。Linux 导出使用已安装的 LibreOffice Impress，可用 `soffice --version` 检查，也可将 `SOFFICE` 指向程序。Windows 可使用已安装的 Microsoft PowerPoint 和 `python -m pip install pywin32`。平台优先使用资源清单中已提供的离线工具、字体和渲染器。若 Python 库缺失，可使用现有 Office 自动化或直接编辑 PPTX 副本的 OOXML；保留同样的材料定位和导出核验。

## 查找论文证据

用实际附件名替换命令中的 `paper.pdf`。每次索引选择一个新的工作目录。省略 `--render-page` 时只提取文字，需要检查的实际页序可用重复参数指定。

```sh
python /skills/weekly-skill/scripts/paper.py /input/paper.pdf /app/work/paper-index --render-page 4
```

`paper.json` 写入原件 SHA-256、从 1 起的 `pdf_page`、可取到的 PDF 页标签和疑似图表标签。配套 `page-NNN.txt` 可搜索。阅读跨栏或公式时对照原页，论文印刷页码与 PDF 页序同时记在定位中。若文字层为空或次序混乱，用案例提供的 OCR 或原页渲染工具确认内容。PDF 需密码时使用获得授权的可读副本。仍无法读取时逐页注明证据缺口。

## 最小示例

从 Skill 根目录运行下列命令。工作目录可写时用 `demo`；在 Harbor 中使用 `/app/work` 和 `/app/output` 下的可写路径，脚本用安装目录中的绝对路径调用。每次 build/render 选用新的输出目录。

```sh
python scripts/deck.py inspect --out layouts.json
python scripts/deck.py build assets/plan.json demo/v1
python scripts/render.py demo/v1/deck.pptx demo/v1/preview
python scripts/deck.py inspect demo/v1/deck.pptx --out objects.json
python scripts/deck.py build assets/edit.json demo/v2 --starting-deck demo/v1/deck.pptx
python scripts/render.py demo/v2/deck.pptx demo/v2/preview --baseline-pdf demo/v1/preview/slides.pdf
```

**示意输出（合成示例）**。输入为[台架记录](../assets/bench.txt)和[三个测点的原始读数](../assets/readings.csv)。[建稿计划](../assets/plan.json)生成三页带备注的汇报。第 2 页的原生柱状图含两个可编辑的数据系列，A 点为 1.20 和 0.84 m/s²。[修订计划](../assets/edit.json)把第 2 页标题中的加垫条件写明。核对新旧 PNG 的差异框、图表工作簿、未修改页及备注。文件名或样例数值不可用于推断正式案例。

| 产物 | 用途 |
|---|---|
| deck.pptx | 可编辑幻灯片、图表工作簿和演讲者备注 |
| plan.used.json | 本版执行规格。源路径已解析，可在原环境重跑；移交时重定位外部材料 |
| evidence.json | 输入标识、讲述对象、逐页时间和主张、来源定位、版式部件、图表行列与对象 ID |
| changes.json | 原稿/新稿哈希、逐页对象与备注差异、原页号和移除页，母版、版式和主题部件前后哈希 |
| run.json | 建稿阶段时间、工具版本、页数和输入计划哈希；后续导出状态见 render.json |
| preview/slides.pdf、slide-NNN.png、render.json | 从 PPTX 导出的 PDF、逐页预览、实测字体、待复查文本、可选的像素差异区域与版本哈希 |

## 正式结果

把运行目录内的成稿、证据和导出件映射到案例指定的输出字段。用于复现的自建转录表、裁图和版本计划也应随结果可取。保留原始来源位置；若复制或重命名最终文件，同步检查 JSON 引用。记录实际执行命令、失败/修复及必要的人工复核范围。已有基本成稿时即可写部分结果，随后补齐渲染、复核和最终状态。

下面仅演示一种宽松契约下的摘要。实际生成时读取输入契约的键名、类型、枚举、路径和嵌套结构。

```json
{"case_id":"demo-vibration","status":"partial","main_result":"已生成三页，待逐页复核。","presentation":"v1/deck.pptx","page_evidence":"v1/evidence.json","version_record":"v1/changes.json","uncertainty":["只有一次配对比较"]}
```

```sh
python /skills/weekly-skill/scripts/deck.py check-result /input/case.json /app/output/result.json
```

检查器读取当前案例的 `output_contract`，按 `$schema` 选择 Draft 4、6、7、2019-09 或 2020-12。省略草案时按 2020-12 解释。正式契约使用条目清单时，也可读取 `fields`、`required_fields` 和字段名列表。缺少 jsonschema 的离线环境会使用随包的基础检查器。

退出码 0 表示已执行的检查通过。退出码 1 表示发现确定错误，输出包含字段路径，例如标题长度、数值下限或日期格式不合要求。检查器启用对应草案在本机支持的 format 校验。退出码 2 表示仍有未能核验的约束，例如自定义格式、文字性条款或无法解析的外部引用。带确定错误和待核验项时返回 1。按 stderr 的具体原因核对原始契约，打开结果中引用的文件后再报告完成。

## 接入案例指定的渲染器

先查看实际的 `environment/resources.yaml`，确认转换器如何从 PPTX 生成 PDF。如果清单列出 LibreOffice 或 Windows PowerPoint，可直接使用对应的内置选项。其他有命令行入口的本地转换器，用工作目录里的 JSON 文件提供可执行路径与参数。按平台工具的使用说明填写命令，每个参数各占一个数组元素。下面用 LibreOffice 的真实参数演示配置格式。

```json
{"name":"LibreOffice Impress","argv":["soffice","--headless","--convert-to","pdf:impress_pdf_Export","--outdir","{outdir}","{input}"]}
```

```sh
python scripts/render.py demo/v1/deck.pptx demo/custom-preview --renderer-config office.json
```

`{input}` 替换为本次 PPTX 的绝对路径。转换器接受输出文件参数时用 `{output}`，接受目录参数时用 `{outdir}`，并在该目录生成与 PPTX 同名的 PDF。脚本在新的临时目录运行导出，检查进程返回值、PDF 格式和页数，再生成 PNG 与字体报告。报告记录配置文件哈希。多轮使用同一配置时，可将 `PPT_RENDERER_CONFIG` 设为配置文件路径，默认的 `auto` 会优先使用它。清单仅列出资源名时，先通过工具帮助确认参数。

## 现场恢复

- 缺图或原表时，先查补充材料和实际附件。若仍缺，保留可核实的陈述，标注缺项及其对页级结论的影响。有曲线图但没有数值表，可引用面板并保留坐标、单位、图注和限制。
- 目标槽不存在、旧文字不符、页数超限时，`build` 会报错并指出相关字段或页码。重新 inspect 当前模板或旧稿，调整计划。版式的固定标识、字体和位置优先保留；超量细节移到备注。
- 图表数据非有限数值、缺列或行不齐时回查源表。需要纠正单位、拆分单位列或标注缺测时，在工作区生成转录表，记录原表位置和转换并引用两份文件。
- PDF 与 PPTX 的页数不符时检查隐藏页与导出范围。PowerPoint 自动化或 LibreOffice 不可用时，在平台清单中选择可用的 Office 转换器，重新打开 PDF 并导出逐页 PNG。仍失败时保留 PPTX 和建稿记录，将导出错误写入部分结果。
- 用重复的 `--expect-font` 指定必需字体。核查字体别名、缺字与替换，允许替代时记录所用字体及换行变化。PDF 文字转曲、图内文字或复杂排版可能触发提取误报；以实际预览和可编辑对象共同复核。
- 回退时从原模板或旧版本重新生成到新目录。遇到多版混用，先用 PPTX 哈希匹配导出报告；像素差异只在相同页序、页面尺寸及渲染设置下直接比较。
