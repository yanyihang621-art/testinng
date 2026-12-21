# 清洗规则表（优先级、参数、依据）

`scripts/mda_clean.py` 实现。规则**按优先级执行**，同优先级内按列名排序——顺序固定，
所以同一份输入两次运行的结果逐字节一致（`tests/selftest.py` 的 B3 会验这一点）。

**总不变量**：`rows_in == rows_out + 显式丢弃(带原因)`，逐阶段由 `RowLedger` 校验。
丢行只能经 `ledger.drop()`，绕过账本改行列表会被审计抓出并把状态降级为 `partial`。

| 优先级 | 规则 id | 作用 | 默认动作 | 参数 | 依据 |
|---|---|---|---|---|---|
| P0 | `type_coercion` | 数值列里无法解析的单元格 | 转为缺失（只登记，不丢行） | 容忍阈值 `0.15` | 猜值是造假；缺失是事实。失败条数进证据 |
| P1 | `duplicate_exact_row` | 所有列完全相同的行 | **只标记不删除** | `duplicate_policy` | 重复观测可能是合法的重复实验；删除改变 n 与经典参考值 |
| P2 | `duplicate_key` | 声明主键列重复 | 保留首次 | `key_columns` | 同主键多行会让计数与连接失真 |
| P3 | `missing_target` | 目标列缺失的行 | 丢行 | `missing_target` | 无因变量的行无法参与任何以它为目标的比较；填补会制造虚假观测 |
| P4 | `missing_group` | 分组列缺失的行 | 丢行 | `missing_group` | 无法归组 |
| P5 | `constant_column` | 只有 1 个取值的列 | 丢列 | – | 对分组/相关零信息量 |
| P6 | `excess_missing_column` | 缺失率 > 阈值的列 | 丢列 | `max_missing_column_rate=0.5` | 高缺失列的填补值会主导分布 |
| P7 | `impute_median` | 数值列剩余缺失 | 中位数填补（不丢行） | `numeric_impute=median/mean/none` | 中位数对异常值稳健；填补列标记 `imputed` |
| P8 | `outlier_flag` | IQR 围栏 且 MAD-z 双命中 | **只标记**（可 `winsorize`/`drop`） | `outlier_iqr_k=1.5`、`outlier_mad_z=3.5`、`outlier_action` | 单用 IQR 在重尾上误报多；双命中才叫"强异常"；删了会改变分布 |
| P9 | `domain_violation` | 取值域约束（负数质量、非正龄期） | 标记并保留原值 | `domain_rules` | 物理意义违规要人来定，不能自动删 |
| P10 | `text_missing_kept` | 文本列缺失 | 保留 | – | 填文本＝伪造类别 |
| P11 | `derived_group` | 无类别列时派生的分箱分组 | 新增派生列 | `scheme=quartile_bins` / `raw_levels` | 否则全数值表只能给描述统计；边界与方案落盘，原始列不动 |

## 配置项（写进 `case.json` 的 `constraints`）

```json
{
  "duplicate_policy": "flag",          // flag | keep_first | drop_all
  "missing_target": "drop_row",        // drop_row | keep
  "missing_group": "drop_row",         // drop_row | keep
  "max_missing_column_rate": 0.5,
  "numeric_impute": "median",          // median | mean | none
  "outlier_action": "flag",            // flag | winsorize | drop
  "outlier_iqr_k": 1.5,
  "outlier_mad_z": 3.5,
  "required_columns": ["petal_length"],
  "domain_rules": {"age": {"min": 0, "exclusive_min": true},
                   "compressive_strength": {"min": 0}}
}
```

## 每步对行数与分布的影响怎么记录

每个阶段在 `results/ledger.json` 里留下：

- `rows_in` / `rows_out` / `dropped[]`（原因、条数、示例）/ `conserved`
- `distribution_before` / `distribution_after`：每列（上限 40）的 `n / mean / median / sd / min / max`

所以"清洗改变了分布吗"是**可回答**的：直接比同一列的前后快照，而不是让人相信一句"已清洗"。

## 典型数据的实际影响（本机实测）

| 数据集 | 输入行 | 输出行 | 显式丢弃 | 触发规则 |
|---|---:|---:|---:|---|
| Iris（150） | 150 | 150 | 0 | `duplicate_exact_row` 标记 1 条重复；`outlier_flag` 标记 sepal_width 离群 |
| Wine（178） | 178 | 178 | 0 | `outlier_flag`（多列）、`derived_group` 未触发（有 class） |
| Concrete（1030） | 1030 | 1030 | 0 | `outlier_flag`（slag 278 条、water 9 条等）；`derived_group` 用 age 分 4 箱 |
| 脏数据演示（92） | 92 | 88 | 4 | `missing_target` 丢 3 行、`missing_group` 丢 1 行、`type_coercion` 2 条、`impute_median` 2 格 |

注意 Iris 那条重复记录**没有被删**：删掉会让 setosa 组从 50 变成 49，经典参考均值随之偏移。
需要去重时在约束里显式写 `"duplicate_policy": "drop_all"`——决定权交给人，但选择必须留痕。
