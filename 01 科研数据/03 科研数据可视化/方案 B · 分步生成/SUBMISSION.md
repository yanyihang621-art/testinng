# SUBMISSION.md —— 科研数据可视化 Skill：research-figure-forge

> 本题作品提交说明。**只写实际做过的验证**，不编造基准分数，不声称未做过的检查。

## 好任务

**要解决的真实问题**：科研数据可视化不是"画张图"，而是一条从原始数据表到可投稿图件的链条 ——
确认数据口径（缺失/异常/重复怎么处理）、判断统计假设、选图型、决定编码（位置/长度/颜色/形状/分面）、
补标注与图注、按目标期刊要求导出。链条上任何一环出错，图看起来仍然"漂亮"，但结论可能已经被改变。

现有 Agent 与工具在这条链上的典型失败，正是本题点名的几类：

- **图型与数据结构不匹配**：把无序分类的比较画成饼图、把时间序列画成并列柱、在无序分类上连线；
- **编码不可读**：配色在灰度打印或色觉障碍读者眼中分不开、类别过多仍硬塞进一张图；
- **标注缺失**：没有单位、误差线不写清是 SD 还是 SEM 还是 CI；
- **导出不可用**：分辨率不足、字体未嵌入、尺寸不符栏宽；
- **过程不可复核**：清洗与统计口径没有记录，换一台机器重跑得到另一张图。

**为什么值得做**：上面每一条都可以变成**可测量**的量。"这张图对不对"不该靠观感 ——
柱高能不能用源数据复算出来、轴上那个单位有没有来源证据、误差线半长是不是真的等于样本标准差、
配色在绿盲模拟下两两差多少 ΔE、PDF 里字体嵌没嵌、标签有没有互相压上、
绘图区在像素上到底有没有画出东西 —— 这些都是能在 CI 里跑的判定。
**这个 Skill 的价值不在于多画几张图，而在于把"图与数据是否一一对应"变成一条会拒绝交付的硬闸门。**

**不适用 / 不处理**：只要文字结论不要图；只做数据清洗；从扫描件/PDF 里提取数据；
判断"这个指标该不该测"这种领域问题。

**但"不支持"不等于"不画"**：饼图、横向柱、堆叠柱、分组柱、双纵轴这类**任务点名要**的图型，
本包会画（地图/网络图/3D 图退到能说明数据的 2D 图），并把代价写进 `result.json.warnings`。
理由写在下面「三条关键设计」第 3 条：交付一张带标注的可用图，比因为不完美而不出图更有用。

## 好作品

### 结构

| 文件 | 职责 |
|---|---|
| `SKILL.md` | 入口（带 `name`/`description` frontmatter）；四条硬规矩、触发条件、四步流程、图型规则表、**48 条核验的判据表（标明哪 16 条是硬伤）+ 条件软检查 `missing_zero_tracking`**、失败模式、边界 |
| `scripts/viz_prep.py` | 第 1 步：找材料（case.json / task.md / 内嵌行 / 路径 / materials 扫描 / SQLite）→ 分隔符嗅探与表头判定 → 列剖面与角色 → **单位证据** → 目标推断 → **图型规则提议**（含被拒备选与 forbidden）→ `plan.json` / `data.json` / `issues.md` |
| `scripts/viz_render.py` | 第 2 步：**12 种图型真画**（bar/grouped_bar/stacked_bar/horizontal_bar/box/violin/hist/line/scatter/heatmap/pie/dual_axis，含常见别名归一）+ **元素回读**成 `drawn.json` + 导出 svg/pdf/png + 图注（唯一来源） |
| `scripts/viz_check.py` | 第 3 步：48 条核验（**16 硬**）+ 数据含真实零时的软检查 `missing_zero_tracking`，**独立重写**一遍均值/标准差/分位/相关/直方图/饼图角度/堆叠底边，逐元素对账；再读 PNG 像素、PNG 头、PDF 字节、SVG 文本 |
| `scripts/viz_assemble.py` | 第 4 步：`result.json`（合同字段镜像到根层 + `case_id`）、`report.md`、`figure_code.py`（可复跑） |
| `scripts/viz_kit.py` | 共用原语：字形覆盖检测、CIELab/ΔE76、Machado 2009 三型色觉模拟、灰度亮度、包围盒重叠、文本体检 |
| `scripts/palette_select.py` | 分类调色板**选择器**：按判据最远优先贪心；附 4 个常见配色的反证实测 |
| `scripts/chart_rules.json` / `unit-scope.json` | 图型规则表 / 单位证据登记表（改表即可适配新任务） |
| `references/*.md` | 图型选择、编码与注释、可读性与导出、诚实性口径 |
| `examples/demo` `examples/wide` | 两份**合成**示例（45 行 3 组含缺失 / 60 行 7 列宽表），非任何固定案例答案 |
| `tests/selftest.py` | 一键自检 **112 条断言**（A–H 原有覆盖 + I 组 13 条第一轮回归 + J 组 5 条空单元格/真实零回归：分列记账、折线断线、柱图零进均值、负向注入仍为软伤、正常样例不启用） |

### 三条关键设计

1. **元素级回读 + 独立复算**。绘图时把柱高、误差线半长、箱统计、直方箱计数、散点坐标、
   相关矩阵、每条文本的屏幕包围盒统统读回来写进 `drawn.json`；核验脚本**另外重写一遍**统计函数
   （不 import 渲染器的），拿 `data.json` 复算对账，差 > 1e-6 即硬伤。
   共用实现会把同一个错误掩盖两次，所以这里是**故意写两遍**。
2. **把"看不懂的图"变成可测量**。字体缺字形用 `FT2Font.get_char_index` 逐字符查（报出缺哪几个字，
   而不是"看起来有方块"）；标签重叠量真实包围盒；绘图区有没有墨在 PNG 像素上数；
   系列颜色真的画出来了没有按 RGB 容差数像素；色觉障碍与灰度的可辨性用 Machado 2009 模拟 +
   CIELab ΔE76 算。**报告"看图才发现"的那类错，这里全部有数值依据。**
3. **案例点名要的图型一律画出来，画不完美就如实标注 —— 但不空手而回。**
   本包不替调用方决定"这图型不值得画"：任务明确要求的图型优先于本包的审美偏好，
   "看不出毛病、但数据对不上"才是硬闸门要拦的问题。
   所以处置分三档（这也是本版最重要的一次口径修正）：
   - **能画就画**：饼图、横向柱、堆叠柱、分组柱、双纵轴、折线落在无序分类上、连续 x 画柱未分箱
     —— 全部出图，代价写进 `warnings`（如"扇区角度不如长度准"、"堆叠段只有底层基线对齐"、
     "双轴交叉不代表相关"、"重复 x 只画点不连线"）；"画得不完美"只降 `partial`，rc 仍是 0。
   - **缺条件就换一条能说明数据的退路**：认不出的图型名、双轴缺第二数值列、饼图全为非正值
     → 退到 line/bar/scatter，并写明「请求了什么 / 实际画了什么 / 为什么」。
   - **只有"没产物"与"图在撒谎"才 blocked**：数据读不出、一行画不出、导出缺失、缺 matplotlib；
     或元素复算不符、行数账不平、图注自相矛盾、堆叠底边不对、饼图角度不对、双轴曲线与数据不符。
   不脑补单位、不编造数字这两条**没有放松**，只是从"拒绝交付"改成"交图 + 进 warnings"。

### 怎么用

```bash
python scripts/viz_prep.py    --input /input --out /app/work
python scripts/viz_render.py  --work /app/work --out /app/output
python scripts/viz_check.py   --work /app/work --out /app/output
python scripts/viz_assemble.py --case /input/case.json --work /app/work --out /app/output
```

需要覆盖规则提议时，在第 1 步与第 2 步之间写 `work/spec.json`（字段见 SKILL.md）。
不需要时直接用规则提议的 `spec`。四步里三步是纯脚本，Agent 只需要写一次 spec。

**最小调用示例（示意输出，不是正式案例结果）**：`examples/demo` 是一份合成的
"三种养护工艺下 28 天抗压强度"45 行表（3 处缺失），task.md 要求对比三组。
跑完整链后：`status=ok`，48 条核验 38 条 pass、10 条 skip（不适用：折线/散点/箱线/直方/热图/饼图/双轴相关项），
产出 `figure.svg|pdf|png`（3.4 英寸 × 300 dpi = 1020×780 px）、`figure_caption.md`、
`figure_code.py`、`result.json`（合同 6 字段全部填内容 + `case_id`）。
图注为："柱高为 Mean strength (MPa) 在各 process 组内的均值，误差线为标准差（SD）
（n = 14/组，合计 42 个观测）；3 行因 strength (MPa) 缺失未纳入（complete-case，未插补）。"

## 好效果

### 实际做过的验证（全部可复跑）

**1. 一键自检：112 条断言全过（rc=0）**

```bash
python tests/selftest.py            # 不带 --json 就不落盘，包内不留测试输出
```

分组：A 预处理 / B 正常路径 / C 元素级负向注入（三条硬检查的注入）/ D spec 负向注入 /
E 降级路径 / F 原语真值 / G 诚实性 / H 案例强制图型、别名、退路、反向断言与依赖降级 /
I 第一轮回归 13 条（无引号长表头、无表头 Iris/Wine/Concrete 目录命名、任务点名的目标列与分布图、
关系任务 y=目标列、热图排除编码分组列、热图 pcolormesh 矢量+尺寸≤7.2in+图注对称 ±max|r|、
列表式合同与 `caseId`、JSON Schema 嵌套合同、声明 SQLite 路径与指定表、跳过 notes 文件、显式 case 键保留）。
另有 `tests/check_skill_md.py` 14 条：判据表里点名的每个检查名都必须真的存在于
`viz_check.py`，`HARD` 里的每条硬检查都必须被判据表点名（两边不许各说一套），
并扫描文档里不许残留应试/打分口吻。

**2. 负向注入：证明检查真的会失败，不是恒 pass**（每条都期望 rc=2 且**指名的那条检查**出现在失败清单里）

| 注入 | 期望被抓 | 实测 |
|---|---|---|
| 柱高 +5 | `bar_heights_recompute`（**硬**） | 抓到，status=blocked |
| 误差线半长 +1 | `errorbar_lengths_recompute`（**硬**） | 抓到，blocked |
| 直方箱计数 +3 | `hist_counts_recompute`（**硬**） | 抓到，blocked |
| 箱线中位数 +3 | `box_stats_recompute`（**硬**） | 抓到，blocked |
| 相关矩阵一格 +0.5 | `heatmap_matrix_recompute`（**硬**） | 抓到，blocked |
| 散点 x 坐标 +100 | `scatter_coords_recompute`（**硬**） | 抓到，blocked |
| 图注 n → 987654 | `caption_numbers_traceable`（软，降 partial） | 抓到，**仍出图** |
| 单独改掉 `figure_caption.md` | `caption_consistent`（**硬**） | 抓到，blocked |
| 文本塞 U+FFFD 与 `••` | `text_sanity`（软） | 抓到，**仍出图** |
| 系列色改红/绿 | `colourblind_distinct`（软） | 抓到，**仍出图** |
| 截断基线无理由 | `baseline_not_truncated`（软） | 抓到，**仍出图** |
| **截断基线但写了理由** | **必须放行**（反向断言） | 放行，status=ok |
| 凭空写 `kN/m^2` | `units_scope_honest`（软） | 抓到，**仍出图** |
| 塞字体没有的 U+1F600 | `font_glyph_coverage`（软） | 抓到，**仍出图** |
| 案例强制 `pie` / `horizontal_bar` / `stacked_bar` / `dual_axis` | **必须真出图 + 元素可回读** | 四型全部 svg+pdf+png 落盘，status=ok |
| 图型写别名 `HBar` | 归一成 `horizontal_bar` | 归一成功并出图 |
| 认不出的图型 `sankey_diagram` | 退路出图 + `chart_unsupported` | 退到 bar，warnings 写明请求与实际 |
| 图注动手写成没有 n | `n_and_method_in_caption`（软） | 抓到，**图仍在** |
| **数据文件读不出** | **仍然 blocked**（反向断言） | prep rc=2、无图 |
| **柱高与数据不符（假图）** | **仍然 blocked**（反向断言） | check rc=2、`failed_hard` 指名 |

**3. 降级路径（实测的 rc 与 reason）**：输入目录为空 → `no_data`（并列出扫过哪些目录）；
只有表头 → `no_data`；没有可用数值列 → `no_numeric_column`（附逐列原因）；
含非法字节的 CSV → 结构读得出、**坏单元格绝不被编造成数字**；缺中间产物 → `missing_data`；
输出目录不存在 → 自动创建；8 个长中文类别名挤在 3.4 英寸画布上 → 重叠被真的量出来、
**仍然出图**并写进 warnings；缺 matplotlib → `dependency_missing`（rc=2，且 `environment`
里带依赖体检结果）；缺 numpy/PIL → 像素层核验显式 `skip` 并写进 `uncertainty`，**不当作通过**。

**4. 图型覆盖**：bar / grouped_bar / stacked_bar / horizontal_bar / box / violin / hist /
line / scatter / heatmap / pie / dual_axis 都能出 svg+pdf+png，
其中六种有 `status=ok` 的正常路径断言，另四型（饼/横/堆/双轴）有"案例强制"断言 + 元素回读断言。
散点与折线额外逐点核对坐标（硬检查）；饼图核角度与比例、堆叠核底边、
双轴核两条曲线逐点值（各一条硬检查）。
对带字画的图，改动后**逐张看过 PNG**（见第 6 条）。

**5. 可读性（实测数值，不是声称）**

- 字形：Noto Sans SC 逐字符覆盖全部待画文本（demo 柱图 11 条 / wide 热图 15 条），缺字 0；注入 emoji 后**报出具体缺字**进 warnings。
- 默认 8 色分类配色（由 `palette_select.py` 算出）：`#000000 #F0E442 #0072B2 #661100
  #F17CB0 #882255 #B276B2 #cccccc`，**最小 ΔE(CVD) = 12.43、最小灰度 |ΔL*| = 7.07**（阈值 8 / 6）。
- **反证**：同样判据下 matplotlib `tab10` 4.64 / ColorBrewer `Set1` 3.75 / `Set2` 2.53 /
  经典红绿 7.31 —— **四个常见配色全部不合格**，证明判据不是恒过。
- 版式（demo 柱图实测）：11 条文本两两重叠对数 **0**；最小字号 6.4 pt（下限 6.0）；文本越界 0 条。
- 像素（实测）：demo 柱图绘图区非背景像素占比 **40.89%**（阈值 0.3%）；
  `examples/wide` 热图（5 列）绘图区 **80.16%**，色标两数据端点色像素 **43,501 / 109,746** 个。
- 导出（实测）：demo PNG `1020×780` px = 3.4×2.6 in × 300 dpi（头部 pHYs dpi 299.9994，±1 内）；
  demo PDF `/FontFile*` 1 个、`/FontDescriptor` 2 个（字体确实嵌入），SVG `<text>` 11 个（文字未转路径）；
  热图（examples/wide）PNG `1065×960` px = 3.55×3.20 in × 300 dpi，PDF 位图 XObject **0 个**
  （`pcolormesh` 矢量路径 + 色条 solids 关闭 rasterized），`pdf_no_fullpage_raster` pass；SVG `<text>` 20 个。

**6. 看图核验（人工）**：柱图、箱线图、相关热图，以及本轮新增的饼图、横向柱、堆叠柱、双轴图，
都渲染成 PNG 后逐张看过。这一轮**真的抓到了两处"文本层绿、看图才不对"的问题**，都已经改掉：

- 堆叠柱在没有分组列时退化成一堆同位置的柱子（只剩最后一根可见）—— 现在明确退回普通柱并写 warning；
- 横向柱的轴标目是反的（x 轴上写着分类名、y 轴上写着数值单位）—— 现在按 orientation 交换轴标。

改完又逐张复核：饼图三扇区角度与均值成比例、横向柱基线为 0 且类别在纵轴、双轴两条曲线各有独立
刻度且标签分色、堆叠柱退化成普通柱后三根柱高与数据相符。这条是上一份作品真实踩过的坑，
所以本轮把"改完必须看图"写进了验收流程（自动检查抓不到"版式颠倒"这类错）。

本轮改动热图渲染与角色选择后又逐张看过：Wine 13×13 热图（2121×1920 px，
7.07×6.40 in）列名竖排在画布内、13 列不再互压、无 Class 列；去引号 Concrete 柱图（14 档龄期，
3.40×3.92 in，长 y 轴标目完整不越界）；Iris bezdek 柱图（3 个物种 × 花瓣长度，4.86×6.37 in）；
以及 `examples/wide` 5 列热图（3.55×3.20 in）。四张均 `status=ok`、无 advisory。

**7. 空单元格 vs 真实零（R4，J 组 5 条）**

- 输入同时含空单元格、缺失哨兵 `NA` 与真实零 `0`：`plan.quality.missing_zero_tracking`
  逐列记 `empty_cells=2`、`missing_sentinels=1`、`missing_total=3`、`real_zero=4`；
  `data.json` 保留原始空/0，不把 0 当缺失。
- 折线图在缺失处断线留白（`line_gaps=3`），真实零在 `y=0` 保留实心点（`zero_points_drawn=4`），
  图注和 `result.json.missing_zero_tracking` 都写出分开计数；软检查
  `missing_zero_tracking` 独立复算通过。
- 柱图聚合保留真实零：A=(0,10)/2=5（不是 (10)/1=10 也不是把缺失当 0），B=(0)/1=0，
  缺失 2 行只做 complete-case 丢弃。
- 负向注入：把 `drawn.missing_zero_tracking.used_columns.value.real_zero` 改大 1，
  检查指名报 `missing_zero_tracking`，但它是软伤（`rc=0`、`status=partial`、不 blocked），
  没有新增硬门槛。
- 无真实零的 `examples/demo`/`examples/wide` 不启用该字段，既有产物结构保持原样。
- `tests/selftest.py` J1–J5 固定以上行为；正常样例前后对比（剔除 SVG/PDF 内时间戳元数据）
  输出内容与 PNG/caption/code/verification 同字节。

**8. 真实 UCI 快照上的实跑（第一轮修复后；数据不进包）**

本轮在 4 个真实快照文件上跑完整四步（输入副本未打包）：
Concrete `concrete_data.csv`（1030 行 × 10 列，含 `Sample ID`，带引号表头；另造一份去掉引号的变体）、
Iris `bezdekIris.data`（150×5，无表头）、
Wine `wine.data`（178×14，无表头）、
`case_wine/input`（声明 wine.sqlite + wine.csv + `caseId` + 列表合同）、
`iris_sqlite/input`（iris.db，`value_key`/`group_key`/`table_name`）。
另外，示例中的 `concrete1030.csv` 与 `wine178.csv` 是**同结构合成数据**
（非 UCI 原始观测记录），`iris150.csv` 与 bezdek 首行一致；它们只用于验证列名/行数/量纲登记与自动选图，
数值本身不用于声称真实统计结论。

| 输入 | 修复后实测（行×列 / 目标 / 角色 / 图型） | 检查 | PDF 位图对象 |
|---|---|---|---|
| Concrete 1030 真实快照（quoted） | 1030×10；相关任务 goal=correlation → heatmap 9 个测量列（Sample ID 排除），roles y=抗压强度、x=Cement，5.31×4.80 in | 37 pass / 0 fail，ok | 0（pcolormesh 矢量） |
| Concrete 1030 去引号表头变体 | 表头 11 格 vs 数据 10 列 → 括号配平合并回 `Concrete compressive strength(MPa, megapascals)`，1030×10；对比任务 → bar x=Age (day)（14 档）、y=抗压强度均值，3.40×3.92 in | 38 pass / 0 fail，ok | 0 |
| Concrete cases3（合成同结构，1030×9） | 对比任务 → bar x=Age、y=抗压强度均值，roles y 不被放到 x | 38 pass / 0 fail，ok | 0 |
| Iris 150 bezdek 真实快照 | 无表头首行 4/5 数值 → 不丢首行，150×5，按目录命名 `sepal_length…species`；对比任务 → bar x=species、y=petal_length；分布任务 → hist x=petal_length、y=None | 38 pass / 0 fail（hist 37/46），ok | 0 |
| Wine 178 真实快照 | 无表头全数值 → 178×14，按目录命名（首列 `Class`、末列 `Proline`）；相关任务 → heatmap 13 个测量列（`Class`={1,2,3} 作编码分组列排除），7.07×6.40 in；对比任务 → bar x=Class、y=Alcohol | 37 pass / 0 fail（heatmap；bar 38/48），ok | 0 |
| Wine cases3（合成同结构，178×14，含表头） | 相关任务 → heatmap 13 个测量列（排除 Class）、7.07×6.40 in | 37 pass / 0 fail，ok | 0 |
| wine.sqlite 声明路径 + 列表合同 | 选声明 `wine.sqlite` 的表 `wine`（178×14，非目录里的 wine.csv）；`caseId` → `wine-178-sqlite`；10 个列表合同字段全部镜像到根层、`missing_information=[]` | ok | 0 |
| iris.db（`value_key`/`group_key`/`table_name`） | 选表 `iris`（150×5），x=class、y=petal_length（不再错选 sepal_length），`case_id=t-iris-sqlite` | 38 pass / 0 fail，ok | 0 |

第一轮修复前，这些输入上实测到的缺陷（均已在 `tests/selftest.py` I 组写成回归断言）：
去引号 Concrete 表头被当单列解析 → `no_numeric_column` rc=2；无表头 Iris 丢首行成 149 行；
无表头 Wine 成 `column_1..14` 且 family=null；Wine 热图 14 列含 `Class`、13.18×8.60 in、PDF 2 个位图对象；
相关任务目标列被放到 x；单指标分布任务被画成 x=物种、y=首列；wine.sqlite 被目录里的 wine.csv 抢走、
`case_id=null`、列表合同 `contract_fields=[]`。

原有 H7–H10 四条回归（小整数类别列不当 ID、数值轴档位按数值排序、"相关关系"→correlation、
热图部分覆盖必须写 N/M）继续有效；本轮新增 I1–I13（13 条）。

**9. 依赖降级的真跑（用 PYTHONPATH 注入同名 stub 包）**

| 场景 | 实测 |
|---|---|
| stub 掉 `matplotlib` | render `rc=2`、`reason=dependency_missing`、`environment.available.matplotlib=false`；check 与 assemble 也 rc=2 且不再产出图 —— **这是真的没有产物，不是瑕疵** |
| stub 掉 `PIL` | 本环境的 matplotlib 在 import 阶段就要 PIL，于是**连带失败**并走同一个 `dependency_missing` 分支（记录里 matplotlib 与 PIL 都标 false）；说明"PIL 缺失但照常出图"这条降级分支在**这个环境里到不了**，见已知限制第 9 条 |
| `probe_deps` 报 numpy/PIL 缺失（单元级注入，H11） | 像素层三条检查（`ink_in_axes`/`series_colors_present`/`png_resolution`）**显式 skip**，detail 写明 dependency_missing；状态不被判 blocked，也不静默 pass |

### 仍会失败 / 已知限制（诚实栏）

1. **仍不支持的图型**：地图、网络图、3D 图、桑基图、ECDF/QQ 图、Spearman 秩相关热图
   —— 请求这些会**退到一条能说明数据的 2D 图并写明请求/实际**，但确实画不出原图型本身。
   双纵轴/堆叠柱/饼图/横向柱已支持，但饼图与双轴的固有缺陷只能靠标注提醒，不能消除。
2. **组数 > 8 时配色只在 8 色内循环**，此时不保证任意两组两两可辨（判据是两两的）。
3. **不复算显著性检验的 p 值**：`annotation.significance` 的 p 由调用方给定，
   包内只核"有检验名、p 合法"，并在 `uncertainty` 里写明未复算。同理**不做 p 值自动生成**。
4. **不做真值逐值比对**：包内不含任何真值副本，不声称"数值与原件逐值一致"，
   核对的是结构层（列名/行数）与"图元素↔输入数据"的一致性。
5. **正则项覆盖有限**：`line_on_ordered_x` 只区分 time/ordinal/numeric 与无序分类；
   若数据里存在真正有序但未标注的分类列，需要调用方给出 `encoding.x.level_order`。
6. **字体依赖运行环境**：环境里没有覆盖全部字符的字体时，会如实报出**缺哪几个字**并判硬伤，
   而不是渲染出豆腐块混过去 —— 这是有意的选择，但意味着某些环境需要先装字体。
7. **单位登记表是有限的**：只登记了三族公开数据集的量纲与常见列名单位写法；
   未登记且列名没写单位的列，一律按"来源未声明量纲"处理（不猜）。
8. 本作品**未做**与基线 Agent 的正式对照实验：平台会提供对照，本包不提供白板也不编造分数。
9. **PIL 缺失的"照常出图"分支在本环境不可达**：matplotlib 自己 import 时就要求 PIL，
   所以真把 PIL 拿掉会连带让 matplotlib 失败（实测 stubbed PIL → `dependency_missing`）。
   包内这段 skip 逻辑只用单元级注入（H11）验证过，没有真正在"缺 PIL 但 matplotlib 可用"的环境里跑过。
10. **热图色标是按数据对称的 `[-vmax, +vmax]`（`vmax = max|r|`），不是固定 ±1**：0 恒定居中，
    但跨图同尺度只对同一 vmax 成立；当矩阵最大 |r| 很小时色标会放大对比度，图注会写出实际区间与
    `±max|r|`。旧文档写的"色标固定 ±1"与代码不符，已改正。热图最多画 13 个测量列，
    超出的列写进 `heatmap_coverage` 与图注（不静默丢），画布封顶 ~7.2 in。
11. **数值轴的档位排序只在"全部档位都能解析成数"时生效**，混入文本档位就保持原序（宁可不动）。
12. **图上"答的是不是那个问题"仍然靠人**：之前三份数据里有三处（Y 列选错、目标判错、列被吃掉）
    是靠看图发现的。包内能做的只有回归断言（H7–H10 与本轮 I1–I13）+ `warnings` 记账，
    以及有限的中英别名表与「任务文本点名 → 目标/分组」规则；做不到自动判定"语义正确"。
