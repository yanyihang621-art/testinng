# 可读性与发表级导出：口径、阈值与实测方法

## 1. 可辨性：色觉障碍与灰度（阈值只在一处定义）

阈值定义在 `scripts/viz_kit.py`：`CVD_MIN_DELTA_E = 8.0`、`GRAY_MIN_DL = 6.0`，
选择器（`scripts/palette_select.py`）与核验器（`viz_check.colourblind_distinct`）共用同一对常量。

**算的是什么**

1. 系列的**实际分配颜色**（不是调色板的名义值）→ 两两计算：
   - 正常视觉 CIELab ΔE76；
   - 三型色觉障碍（protan / deutan / tritan）模拟后 CIELab ΔE76。模拟用
     **Machado et al. 2009 severity 1.0** 的线性 RGB 三阶矩阵；
   - 灰度相对亮度差 `|ΔL*|`（黑白打印、灰度阅读的可辨性）。
2. 判据：`min(protan, deutan, tritan) ≥ 8` **且** `min|ΔL*| ≥ 6`。

**默认配色是算出来的，不是挑好看的**。`python scripts/palette_select.py --n 8` 从候选池里
按"两项判据里更紧的那一项的相对余量"最远优先贪心选色，输出 8 色：
`#000000 #F0E442 #0072B2 #661100 #F17CB0 #882255 #B276B2 #cccccc`
实测 **最小 ΔE(CVD) = 12.43、最小灰度 ΔL* = 7.07**。

**反证（同一脚本的 `controls`）**：几个常见配色在**同一判据**下全部不合格 ——

| 配色 | 最小 ΔE(CVD) | 最小灰度 \|ΔL*\| | 结论 |
|---|---|---|---|
| matplotlib `tab10` | 4.64 | 1.13 | 不合格 |
| ColorBrewer `Set1` | 3.75 | 0.20 | 不合格 |
| ColorBrewer `Set2` | 2.53 | 0.23 | 不合格 |
| 经典红-绿两色 | 7.31 | 11.05 | 不合格（红绿在绿盲下本就分不开） |

这条反证同时是自检 F7：一个"恒过"的检查函数不可能同时把这四个都判不合格。

**注意**：判据是"**两两**可辨"。组数超过 8 时本包会按顺序循环用色，
此时不保证任意两组可辨 —— 这是已知限制，写在 `result.json` 的 `uncertainty` 里。

## 2. 字形覆盖（豆腐块的真检测）

`viz_kit.choose_font` / `glyph_audit` 用 `matplotlib.ft2font.FT2Font.get_char_index` 对
**每一条要画的文本逐字符**查字形映射表，命中 0 即"这个字画不出来"。
结果写进 `drawn.font.missing_in_texts`，核验项 `font_glyph_coverage` 报出**具体缺哪几个字**。

字体阶梯（按序取第一个能覆盖全部字符的字族）：
`Noto Sans SC → Source Han Sans SC → Microsoft YaHei → SimHei → WenQuanYi Zen Hei →
WenQuanYi Micro Hei → Droid Sans Fallback → Arial Unicode MS → DejaVu Sans`。
**挑不出全覆盖的就返回缺字最少的那个并如实报缺**——渲染出来会真的出现豆腐块，所以宁可失败也不假装。

同时设 `axes.unicode_minus = False`（避免负号变成方框）。

## 3. 版式：重叠、越界、字号

全部在**渲染后**的真实几何上量（`drawn.texts[].bbox_px` 是 `get_window_extent(renderer)` 的屏幕像素包围盒）：

| 检查 | 阈值 | 说明 |
|---|---|---|
| `no_label_overlap` | 两两重叠 / 较小框面积 ≤ 30% | 刻度标签、轴标目、图例文字、注释一起算 |
| `text_inside_canvas` | 包围盒必须在 `[0, 图宽] × [0, 图高]` 内 | 防止标签被画布裁掉 |
| `min_font_size` | ≥ `export.min_font_pt`（默认 6.0 pt） | 物理尺寸下的字号下限 |

**两个曾经踩过的坑，写在这里防止复现**：

- 布局引擎必须在**回读几何之前**设定（本包用 `constrained`）。否则记录的是旧版式的包围盒，
  核验会对着一个并不存在的版式判"出界"。
- 收集文本**不能用 `fig.findobj(Text)` 一把抓**：matplotlib 会留下已超出轴范围的旧刻度 Text
  （例如 y 轴上限 51.7 时仍留着 60 的刻度标签），它会以合法的 `get_window_extent` 报出画布外的位置。
  正确做法是按当前 tick 遍历并过滤 `loc` 在轴范围内。

## 4. 像素层：图上真有东西吗

「文本层全绿、看图才发现错」的防呆。核验读**真实 PNG 字节**：

| 检查 | 怎么量 | 阈值 |
|---|---|---|
| `ink_in_axes` | 取绘图区裁剪，找出现次数最多的颜色当背景，统计与背景差 > 24（三通道和）的像素占比 | ≥ 0.3% |
| `series_colors_present` | 对每个系列色（热图为色标上**数据极值对应的颜色**）数 RGB 容差 30 以内的像素 | 每个 ≥ 5 像素 |

裁剪坐标由 `drawn.axes_px`（显示坐标）按 `PNG 宽 / figure_px 宽` 换算，并用"y 轴翻转"处理
matplotlib 显示坐标与像素坐标的方向差。

## 5. 导出规格

| 检查 | 怎么量 | 判据 |
|---|---|---|
| `png_resolution` | 读 PNG 头部（IHDR 像素尺寸 + pHYs 的 dpi） | 像素 = `round(宽in × dpi)`（±1），且 pHYs dpi ≥ 声明值 |
| `pdf_fonts_embedded` | 在 PDF 字节里数 `/FontFile`、`/FontFile2`、`/FontFile3` | ≥ 1（matplotlib 用 `pdf.fonttype = 42` 嵌入 TrueType 子集） |
| `pdf_no_fullpage_raster` | 数 `/Subtype /Image` 对象 | = 0 记 pass。热图走 `pcolormesh` 矢量网格、色条 solids 也显式关闭 rasterized → 0 个位图对象；只有 numpy 不可用退回 `imshow` 位图时才会 > 0，并如实记 advisory、不声称纯矢量 |
| `svg_text_preserved` | 数 `<text` 元素 | ≥ 1（`svg.fonttype = "none"`：文字保持可编辑，不转路径） |

默认导出：`3.4 in × 2.6 in`（单栏），`300 dpi`，同时出 `svg + pdf + png`。
标签/轴标目长或热图列数多时会自动放大画布（长标签最多到 7.2 in；热图按列数放大但封顶 ~7.2 in，
列名 ≥ 6 列时竖排 90°、超长列名截断加 `…`），并把实际 `width_in`/`height_in` 写回 `spec.export`
（`drawn.canvas_adjusted` 记 true，warning 写明从多少改到多少）。
`result.json` 里给出每个文件的相对路径、字节数与 sha256。

**不声称做的事**：本包只在真实生成的字节上读这些量，**不声称在任何外部软件（Illustrator、
Word、期刊投稿系统）里打开验证过**；需要这种验证时必须在有该软件的机器上另做。
