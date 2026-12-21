"""mda_stats -- 描述统计与推断统计（纯标准库实现）。

题面「统计分析与假设校验」方向落地：
1. 描述统计：n / 均值 / 标准差 / SEM / 中位数 / 四分位 / 偏度 / 峰度 / CV。
2. 前提校验：分布形态启发式（偏度+峰度+n）、方差齐性（Brown-Forsythe 版 Levene）、
   样本量。**明确标注这是启发式而非 Shapiro-Wilk**，并给出该限制。
3. 方法选择：按前提自动选 Welch t / Student t / Mann-Whitney U / 单因素 ANOVA /
   Kruskal-Wallis，并把"为什么选它"写进 rationale。
4. 效应量与多重比较：Cohen's d、eta²、Holm 校正。
5. 所有函数的返回值都带 inputs 与 formula，供 verify 回算。

无 scipy：t / F / χ² 分布用正则化不完全 Beta 与不完全 Gamma 自行实现。
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# --------------------------------------------------------------------------- #
# 特殊函数
# --------------------------------------------------------------------------- #
_EPS = 3.0e-14
_FPMIN = 1.0e-300


def _betacf(a: float, b: float, x: float) -> float:
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < _FPMIN:
        d = _FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < _FPMIN:
            d = _FPMIN
        c = 1.0 + aa / c
        if abs(c) < _FPMIN:
            c = _FPMIN
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < _FPMIN:
            d = _FPMIN
        c = 1.0 + aa / c
        if abs(c) < _FPMIN:
            c = _FPMIN
        d = 1.0 / d
        de = d * c
        h *= de
        if abs(de - 1.0) < _EPS:
            break
    return h


def betainc_reg(a: float, b: float, x: float) -> float:
    """正则化不完全 Beta 函数 I_x(a,b)。"""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = (math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
             + a * math.log(x) + b * math.log(1.0 - x))
    bt = math.exp(lbeta)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def t_sf_two_sided(t: float, df: float) -> float:
    """双侧 p 值。"""
    if df <= 0:
        return float("nan")
    x = df / (df + t * t)
    return betainc_reg(df / 2.0, 0.5, x)


def f_sf(f: float, df1: float, df2: float) -> float:
    """F 分布上尾概率。"""
    if f <= 0:
        return 1.0
    if df1 <= 0 or df2 <= 0:
        return float("nan")
    x = df2 / (df2 + df1 * f)
    return betainc_reg(df2 / 2.0, df1 / 2.0, x)


def _gser(a: float, x: float) -> float:
    gln = math.lgamma(a)
    ap = a
    total = 1.0 / a
    delta = total
    for _ in range(500):
        ap += 1.0
        delta *= x / ap
        total += delta
        if abs(delta) < abs(total) * _EPS:
            break
    return total * math.exp(-x + a * math.log(x) - gln)


def _gcf(a: float, x: float) -> float:
    gln = math.lgamma(a)
    b = x + 1.0 - a
    c = 1.0 / _FPMIN
    d = 1.0 / b
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < _FPMIN:
            d = _FPMIN
        c = b + an / c
        if abs(c) < _FPMIN:
            c = _FPMIN
        d = 1.0 / d
        de = d * c
        h *= de
        if abs(de - 1.0) < _EPS:
            break
    return math.exp(-x + a * math.log(x) - gln) * h


def gammainc_lower_reg(a: float, x: float) -> float:
    if x <= 0:
        return 0.0
    if x < a + 1.0:
        return _gser(a, x)
    return 1.0 - _gcf(a, x)


def chi2_sf(x: float, df: float) -> float:
    if df <= 0 or x <= 0:
        return 1.0
    return 1.0 - gammainc_lower_reg(df / 2.0, x / 2.0)


def t_ppf(p: float, df: float) -> float:
    """t 分布分位数（二分法，用于置信区间）。"""
    if not (0.0 < p < 1.0):
        return float("nan")
    lo, hi = -200.0, 200.0
    target = 2.0 * (1.0 - p) if p > 0.5 else 2.0 * p
    for _ in range(200):
        mid = (lo + hi) / 2.0
        sf = t_sf_two_sided(mid, df)
        if sf > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


# --------------------------------------------------------------------------- #
# 描述统计
# --------------------------------------------------------------------------- #
def _mean(v: Sequence[float]) -> float:
    return sum(v) / len(v)


def _var(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    m = _mean(v)
    return sum((x - m) ** 2 for x in v) / (len(v) - 1)


def _median(v: Sequence[float]) -> float:
    s = sorted(v)
    n = len(s)
    if n == 0:
        return float("nan")
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def quantile(values: Sequence[float], q: float) -> float:
    s = sorted(values)
    if not s:
        return float("nan")
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * q
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(s) - 1)
    frac = pos - lo
    return s[lo] * (1 - frac) + s[hi] * frac


def describe(values: Sequence[Optional[float]], decimals: int = 6) -> dict:
    v = [float(x) for x in values
         if isinstance(x, (int, float)) and math.isfinite(float(x))]
    n = len(v)
    n_missing = len(values) - n
    if n == 0:
        return {"n": 0, "n_missing": n_missing, "status": "empty",
                "note": "列内没有可用的数值，描述统计不适用"}
    m = _mean(v)
    sd = math.sqrt(_var(v))
    out = {
        "n": n,
        "n_missing": n_missing,
        "mean": round(m, decimals),
        "sd": round(sd, decimals),
        "sem": round(sd / math.sqrt(n), decimals) if n > 1 else None,
        "median": round(_median(v), decimals),
        "q1": round(quantile(v, 0.25), decimals),
        "q3": round(quantile(v, 0.75), decimals),
        "min": round(min(v), decimals),
        "max": round(max(v), decimals),
        "ci95_mean": None,
    }
    out["iqr"] = round(out["q3"] - out["q1"], decimals)
    out["cv"] = round(sd / m, decimals) if m else None
    if n > 1:
        half = t_ppf(0.975, n - 1) * sd / math.sqrt(n)
        out["ci95_mean"] = [round(m - half, decimals), round(m + half, decimals)]
    if n > 2 and sd > 0:
        m3 = sum((x - m) ** 3 for x in v) / n
        m4 = sum((x - m) ** 4 for x in v) / n
        out["skew"] = round(m3 / (sd ** 3), decimals)
        out["kurtosis_excess"] = round(m4 / (sd ** 4) - 3.0, decimals)
    else:
        out["skew"] = None
        out["kurtosis_excess"] = None
    return out


def normality_heuristic(desc: dict, alpha: float = 0.05) -> dict:
    """分布形态启发式判定。

    不使用 Shapiro-Wilk（无 scipy），改用 |偏度| 与 |超额峰度| 的经验阈值。
    这是**近似**判断，结果里明确写出来，避免把启发式当正式检验。
    """
    n = desc.get("n", 0)
    if n < 3:
        return {"method": "skew_kurt_heuristic", "adequate": False,
                "reason": f"n={n} < 3，无法评估分布形态", "is_normal_like": False}
    skew = desc.get("skew") or 0.0
    kurt = desc.get("kurtosis_excess") or 0.0
    skew_ok = abs(skew) <= 1.0
    kurt_ok = abs(kurt) <= 2.0
    n_ok = n >= 8
    ok = skew_ok and kurt_ok
    return {
        "method": "skew_kurt_heuristic",
        "skew": skew, "kurtosis_excess": kurt, "n": n,
        "thresholds": {"abs_skew": 1.0, "abs_kurtosis": 2.0, "min_n": 8},
        "skew_ok": skew_ok, "kurt_ok": kurt_ok, "n_ok": n_ok,
        "is_normal_like": ok,
        "adequate": ok and n_ok,
        "caveat": "启发式（偏度/峰度阈值）替代正式正态性检验；小样本或重尾时可能误判",
    }


def levene_bf(groups: Sequence[Sequence[float]]) -> dict:
    """Brown-Forsythe 版 Levene（以组中位数为中心，对重尾稳健）。"""
    groups = [list(g) for g in groups if len(g) > 0]
    k = len(groups)
    if k < 2:
        return {"statistic": None, "p": None,
                "note": "少于 2 组，方差齐性不适用"}
    z = [[abs(x - _median(g)) for x in g] for g in groups]
    ns = [len(g) for g in z]
    if any(n < 2 for n in ns):
        return {"statistic": None, "p": None, "note": "存在 n<2 的组，无法检验"}
    zbar_all = sum(sum(g) for g in z) / sum(ns)
    zbar = [_mean(g) for g in z]
    ssb = sum(n * (zb - zbar_all) ** 2 for n, zb in zip(ns, zbar))
    ssw = sum(sum((v - zb) ** 2 for v in g) for g, zb in zip(z, zbar))
    df1, df2 = k - 1, sum(ns) - k
    if ssw == 0 or df2 <= 0:
        return {"statistic": None, "p": None,
                "note": "组内离散度为 0，无法计算（可能各组恒定）"}
    f = (ssb / df1) / (ssw / df2)
    p = f_sf(f, df1, df2)
    return {"method": "Brown-Forsythe (median-centered Levene)",
            "statistic": round(f, 6), "df1": df1, "df2": df2,
            "p": round(p, 8), "equal_variance": p >= 0.05,
            "alpha": 0.05}


# --------------------------------------------------------------------------- #
# 检验
# --------------------------------------------------------------------------- #
def _ranks(values: Sequence[float]) -> Tuple[List[float], int]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    ties = 0
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        if j > i:
            ties += (j - i + 1) ** 3 - (j - i + 1)
        i = j + 1
    return ranks, ties


def welch_t(a: Sequence[float], b: Sequence[float]) -> dict:
    n1, n2 = len(a), len(b)
    m1, m2 = _mean(a), _mean(b)
    v1, v2 = _var(a), _var(b)
    se = math.sqrt(v1 / n1 + v2 / n2)
    if se == 0:
        return {"test": "Welch t", "statistic": None, "p": None,
                "reason": "两组方差均为 0（完全恒定），标准误为 0，t 不可定义"}
    t = (m1 - m2) / se
    df = (v1 / n1 + v2 / n2) ** 2 / ((v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))
    p = t_sf_two_sided(t, df)
    half = t_ppf(0.975, df) * se
    d = (m1 - m2) / math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / (n1 + n2 - 2)) \
        if (v1 or v2) else float("nan")
    return {
        "test": "Welch t", "statistic": round(t, 6), "df": round(df, 4),
        "p": round(p, 8), "mean_diff": round(m1 - m2, 6),
        "ci95_diff": [round(m1 - m2 - half, 6), round(m1 - m2 + half, 6)],
        "cohens_d": (round(d, 6) if d == d else None),
        "formula": "t = (m1-m2)/sqrt(v1/n1+v2/n2); df 用 Welch-Satterthwaite",
        "inputs": {"n1": n1, "n2": n2, "m1": round(m1, 6), "m2": round(m2, 6),
                   "v1": round(v1, 6), "v2": round(v2, 6)},
    }


def student_t(a: Sequence[float], b: Sequence[float]) -> dict:
    n1, n2 = len(a), len(b)
    m1, m2 = _mean(a), _mean(b)
    v1, v2 = _var(a), _var(b)
    sp2 = ((n1 - 1) * v1 + (n2 - 1) * v2) / (n1 + n2 - 2)
    se = math.sqrt(sp2 * (1 / n1 + 1 / n2))
    if se == 0:
        return {"test": "Student t", "statistic": None, "p": None,
                "reason": "合并标准误为 0，t 不可定义"}
    t = (m1 - m2) / se
    df = n1 + n2 - 2
    p = t_sf_two_sided(t, df)
    half = t_ppf(0.975, df) * se
    d = (m1 - m2) / math.sqrt(sp2) if sp2 else float("nan")
    return {
        "test": "Student t", "statistic": round(t, 6), "df": df,
        "p": round(p, 8), "mean_diff": round(m1 - m2, 6),
        "ci95_diff": [round(m1 - m2 - half, 6), round(m1 - m2 + half, 6)],
        "cohens_d": (round(d, 6) if d == d else None),
        "formula": "t = (m1-m2)/sqrt(sp2*(1/n1+1/n2))",
        "inputs": {"n1": n1, "n2": n2, "m1": round(m1, 6), "m2": round(m2, 6),
                   "pooled_var": round(sp2, 6)},
    }


def mann_whitney(a: Sequence[float], b: Sequence[float]) -> dict:
    n1, n2 = len(a), len(b)
    allv = list(a) + list(b)
    ranks, ties = _ranks(allv)
    r1 = sum(ranks[:n1])
    u1 = r1 - n1 * (n1 + 1) / 2.0
    u2 = n1 * n2 - u1
    u = min(u1, u2)
    n = n1 + n2
    mu = n1 * n2 / 2.0
    sigma2 = n1 * n2 / 12.0 * ((n + 1) - ties / float(n * (n - 1))) if n > 1 else 0.0
    if sigma2 <= 0:
        return {"test": "Mann-Whitney U", "u": round(u, 6), "p": None,
                "reason": "秩方差为 0（全并列），无法做正态近似"}
    z = (u - mu) / math.sqrt(sigma2)
    p = 2.0 * (1.0 - 0.5 * (1.0 + math.erf(abs(z) / math.sqrt(2.0))))
    # 秩二列相关效应量
    rbc = 1.0 - 2.0 * u / (n1 * n2)
    return {
        "test": "Mann-Whitney U (normal approximation, tie-corrected)",
        "statistic": round(u, 6), "statistic_kind": "U",
        "u": round(u, 6), "u1": round(u1, 6), "z": round(z, 6),
        "p": round(p, 8), "effect_rbc": round(rbc, 6),
        "rank_mean_a": round(r1 / n1, 6),
        "rank_mean_b": round((sum(ranks) - r1) / n2, 6),
        "formula": "z = (U - n1*n2/2)/sqrt(n1*n2/12*((n+1) - sum(t^3-t)/(n(n-1))))",
        "inputs": {"n1": n1, "n2": n2, "ties_term": ties},
    }


def anova_oneway(groups: Sequence[Sequence[float]]) -> dict:
    groups = [list(g) for g in groups if len(g) > 0]
    k = len(groups)
    ns = [len(g) for g in groups]
    n = sum(ns)
    if k < 2 or n - k <= 0:
        return {"test": "One-way ANOVA", "p": None,
                "reason": "组数或自由度不足"}
    grand = sum(sum(g) for g in groups) / n
    ssb = sum(len(g) * (_mean(g) - grand) ** 2 for g in groups)
    ssw = sum(sum((x - _mean(g)) ** 2 for x in g) for g in groups)
    df1, df2 = k - 1, n - k
    if ssw == 0:
        return {"test": "One-way ANOVA", "statistic": None, "p": None,
                "reason": "组内平方和为 0（各组完全恒定），F 不可定义",
                "note": "零方差是除零风险点，此处显式拒绝而不是返回 inf"}
    f = (ssb / df1) / (ssw / df2)
    p = f_sf(f, df1, df2)
    eta2 = ssb / (ssb + ssw) if (ssb + ssw) else 0.0
    return {
        "test": "One-way ANOVA", "statistic": round(f, 6), "df1": df1, "df2": df2,
        "p": round(p, 8), "eta_squared": round(eta2, 6),
        "ss_between": round(ssb, 6), "ss_within": round(ssw, 6),
        "formula": "F = (SSB/(k-1))/(SSW/(n-k)); eta^2 = SSB/(SSB+SSW)",
        "inputs": {"k": k, "n": n, "group_n": ns},
    }


def kruskal_wallis(groups: Sequence[Sequence[float]]) -> dict:
    groups = [list(g) for g in groups if len(g) > 0]
    k = len(groups)
    if k < 2:
        return {"test": "Kruskal-Wallis", "p": None, "reason": "组数不足"}
    allv: List[float] = []
    for g in groups:
        allv.extend(g)
    n = len(allv)
    ranks, ties = _ranks(allv)
    idx = 0
    rsums = []
    for g in groups:
        rsums.append(sum(ranks[idx: idx + len(g)]))
        idx += len(g)
    h = 12.0 / (n * (n + 1)) * sum(r ** 2 / len(g) for r, g in zip(rsums, groups)) - 3 * (n + 1)
    corr = 1.0 - ties / float(n ** 3 - n) if n > 1 else 1.0
    if corr <= 0:
        return {"test": "Kruskal-Wallis", "statistic": round(h, 6), "p": None,
                "reason": "并列过多导致校正因子为 0，p 不可定义"}
    h_corr = h / corr
    p = chi2_sf(h_corr, k - 1)
    return {
        "test": "Kruskal-Wallis", "statistic": round(h_corr, 6), "df": k - 1,
        "p": round(p, 8), "epsilon_squared": round((h_corr - k + 1) / (n - k), 6)
        if n > k else None,
        "formula": "H 用秩和，除以并列校正因子 1 - sum(t^3-t)/(n^3-n)",
        "inputs": {"k": k, "n": n, "group_n": [len(g) for g in groups]},
    }


def holm_adjust(pvals: Sequence[float]) -> List[float]:
    """Holm-Bonferroni 校正。返回与输入同序的校正后 p 值。"""
    m = len(pvals)
    idx = sorted(range(m), key=lambda i: pvals[i])
    adjusted = [1.0] * m
    running = 0.0
    for rank, i in enumerate(idx):
        val = min(1.0, (m - rank) * pvals[i])
        running = max(running, val)
        adjusted[i] = round(running, 8)
    return adjusted


def compare_groups(rows: List[dict], value_col: str, group_col: str,
                   alpha: float = 0.05) -> dict:
    """分组比较：前提校验 -> 选检验 -> 效应量 -> 结论（含"为什么选它"）。"""
    if value_col == group_col:
        return {"value": value_col, "group": group_col, "status": "not_applicable",
                "reason": "目标列与分组列相同，比较无意义（已拒绝而不是自比自）",
                "test": None, "p": None}
    buckets: Dict[str, List[float]] = {}
    for r in rows:
        gval = r.get(group_col)
        v = r.get(value_col)
        if gval is None or not isinstance(v, (int, float)):
            continue
        buckets.setdefault(str(gval), []).append(float(v))
    levels = sorted(buckets.keys())
    groups = [buckets[g] for g in levels]
    ns = [len(g) for g in groups]
    base = {
        "value": value_col, "group": group_col,
        "levels": levels, "n_levels": len(levels),
        "group_n": ns, "group_means": {
            g: round(_mean(v), 6) for g, v in zip(levels, groups) if v},
        "alpha": alpha,
    }
    if len(groups) < 2:
        base.update({"status": "not_applicable",
                     "reason": f"分组列 {group_col} 只有 {len(groups)} 个有效水平，无法比较",
                     "test": None, "p": None})
        return base
    descs = {g: describe(v) for g, v in zip(levels, groups)}
    norms = {g: normality_heuristic(descs[g]) for g in levels}
    lev = levene_bf(groups)
    all_normal = all(n["is_normal_like"] for n in norms.values())
    min_n = min(ns)
    assumptions = {
        "per_group": norms,
        "variance": lev,
        "all_normal_like": all_normal,
        "min_group_n": min_n,
        "normality_summary": {
            "n_normal_like": sum(1 for v in norms.values() if v.get("is_normal_like")),
            "n_levels": len(norms),
        },
        "caveat": "正态性为偏度/峰度启发式判断，非正式检验；小样本结论需谨慎",
    }
    if len(groups) == 2:
        if all_normal and min_n >= 8:
            if lev.get("equal_variance"):
                res = student_t(groups[0], groups[1])
                why = ("两组近似对称、样本量≥8 且 Levene 未拒绝方差齐性 → Student t")
            else:
                res = welch_t(groups[0], groups[1])
                why = ("两组近似对称但 Levene 拒绝方差齐性 → Welch t（不假设等方差）")
        else:
            res = mann_whitney(groups[0], groups[1])
            why = ("分布偏离正态或样本量不足 → Mann-Whitney U（秩检验，不依赖正态）")
    else:
        if all_normal and lev.get("equal_variance") and min_n >= 8:
            res = anova_oneway(groups)
            why = "多组、近似正态、方差齐 → 单因素 ANOVA"
        else:
            res = kruskal_wallis(groups)
            why = "多组且正态/方差前提不满足 → Kruskal-Wallis（秩检验）"
    p = res.get("p")
    # 效应量：显式按 is not None 取第一个可用项（0.0 是合法值，不能用 `or` 链吞掉）
    eff_val, eff_kind = None, None
    for key, kind in (("cohens_d", "cohens_d"), ("eta_squared", "eta_squared"),
                      ("effect_rbc", "rank_biserial"), ("epsilon_squared", "epsilon_squared")):
        if res.get(key) is not None:
            eff_val, eff_kind = res.get(key), kind
            break
    base.update({
        "status": "ok" if p is not None else "undefined",
        "test": res.get("test"),
        "statistic": res.get("statistic"),
        "p": p,
        "p_raw": p,
        "significant_raw": (p is not None and p < alpha),
        "effect_size": eff_val,
        "effect_kind": eff_kind,
        "assumptions": assumptions,
        "decision": why,
        "detail": {k: v for k, v in res.items() if k not in ("inputs",)},
        "note": res.get("reason") or res.get("note"),
    })
    if p is None:
        base["status"] = "undefined"
    return base


def pearson(xs: Sequence[float], ys: Sequence[float]) -> dict:
    n = len(xs)
    if n < 3:
        return {"n": n, "r": None, "p": None, "note": "n<3 不计算相关"}
    mx, my = _mean(xs), _mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx == 0 or syy == 0:
        return {"n": n, "r": None, "p": None,
                "note": "某变量方差为 0（恒定列），相关系数不可定义：除零已被拦截"}
    r = sxy / math.sqrt(sxx * syy)
    r = max(-1.0, min(1.0, r))
    if abs(r) >= 1.0:
        p = 0.0
    else:
        t = r * math.sqrt((n - 2) / (1 - r * r))
        p = t_sf_two_sided(t, n - 2)
    return {"n": n, "r": round(r, 6), "p": round(p, 8),
            "formula": "r = sxy / sqrt(sxx*syy)",
            "inputs": {"sxx": round(sxx, 6), "syy": round(syy, 6), "sxy": round(sxy, 6)}}


def spearman(xs: Sequence[float], ys: Sequence[float]) -> dict:
    n = len(xs)
    if n < 3:
        return {"n": n, "rho": None, "note": "n<3 不计算相关"}
    rx, _ = _ranks(list(xs))
    ry, _ = _ranks(list(ys))
    pr = pearson(rx, ry)
    return {"n": n, "rho": pr["r"], "p": pr["p"], "formula": "秩上的 Pearson 相关"}


def correlation_matrix(rows: List[dict], columns: Sequence[str],
                       alpha: float = 0.05) -> dict:
    pairs = []
    matrix = {c: {c2: None for c2 in columns} for c in columns}
    for i, a in enumerate(columns):
        matrix[a][a] = 1.0
        for b in columns[i + 1:]:
            xs, ys = [], []
            for r in rows:
                x, y = r.get(a), r.get(b)
                if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                    xs.append(float(x))
                    ys.append(float(y))
            pr = pearson(xs, ys)
            matrix[a][b] = matrix[b][a] = pr.get("r")
            if pr.get("r") is not None:
                pairs.append({"x": a, "y": b, "n": pr["n"], "r": pr["r"],
                              "p": pr["p"], "spearman_rho": spearman(xs, ys).get("rho")})
    if pairs:
        adj = holm_adjust([p["p"] for p in pairs])
        for p, a in zip(pairs, adj):
            p["p_holm"] = a
            p["significant_holm"] = a < alpha
        pairs.sort(key=lambda d: -abs(d["r"]))
    return {"columns": list(columns), "matrix": matrix, "pairs": pairs,
            "n_pairs": len(pairs),
            "multiple_comparison": "Holm-Bonferroni（族内全部两两相关）"}
