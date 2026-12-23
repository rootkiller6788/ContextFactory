"""Pareto 前沿（三个目标：效用 / 用量 / 覆盖）与归因。

README 的「不要只输出 best」在这里同样成立：**给定预算下会有一个前沿**，
因为「多塞一条」与「多覆盖一个来源」是两件事，它们在预算上互相挤。
"""

from __future__ import annotations

from typing import Any, Sequence


def dominates(a: dict[str, float], b: dict[str, float],
              objs: dict[str, dict[str, Any]]) -> bool:
    """`a` 支配 `b`：每一项都不差，且至少一项严格更好。

    ⚠️ `a` / `b` 是按**目标名**索引的（不是按原始字段名）——
    名字 → 字段名的映射只在 `_vector_of` 一处做，避免散在调用点。
    """
    better = False
    for name, spec in objs.items():
        d = int(spec["direction"])
        va, vb = a[name] * d, b[name] * d
        if va < vb:
            return False
        if va > vb:
            better = True
    return better


def _vector_of(row: dict[str, Any], objs: dict[str, dict[str, Any]]) -> dict[str, float]:
    """把一行产物映射成「目标名 → 数值」。**名字映射的唯一出口。**"""
    out: dict[str, float] = {}
    for name, spec in objs.items():
        key = spec.get("key", name)
        if key not in row:
            raise KeyError(f"目标 {name} 的字段 {key} 不在这一行里："
                           f"{sorted(row)}")
        out[name] = float(row[key])
    return out


def pareto_front(rows: Sequence[dict[str, Any]], cfg: dict[str, Any]) -> dict[str, Any]:
    """`rows` 每项必须含 `objectives` 里每个目标的 `key` 字段。"""
    objs = cfg["objectives"]
    vecs = [_vector_of(r, objs) for r in rows]
    front_idx: list[int] = []
    for i in range(len(rows)):
        if not any(dominates(vecs[j], vecs[i], objs)
                   for j in range(len(rows)) if j != i):
            front_idx.append(i)
    by_key: dict[tuple, dict[str, Any]] = {}
    for i in front_idx:
        key = tuple(vecs[i][k] for k in sorted(objs))
        by_key.setdefault(key, rows[i])
    return {
        "front": [rows[i] for i in front_idx],
        "front_ids": [rows[i]["id"] for i in front_idx],
        "n_front": len(front_idx),
        "n_front_distinct": len(by_key),
        "n_total": len(rows),
    }


def _shares(values: dict[str, float], total: float) -> dict[str, float]:
    """把一组数归一成**份额**，并保证**舍入后精确求和为 1.0**。

    ⚠️ 逐项 `round(x/total, 6)` 会漂移：6 个来源各舍一次，实测和是 **0.999999**
    （对抗用例 `attribution_shares_sum_to_one` 当场抓住）。
    这是**舍入**，不是会计错误 —— 但把它当「差 1e-6」放过去，
    就等于承认「份额之和」这个数字不可信。
    改用**最大余数法**：先按舍入后的值求和，把差额补给**余数最大**的那一项
    （差额最多几 ulp，视觉上看不出来，但和是**精确**的）。
    """
    import math
    if total <= 0:
        return {k: 0.0 for k in values}
    raw = {k: v / total for k, v in values.items()}
    scaled = {k: round(v, 6) for k, v in raw.items()}
    drift = round(1.0 - sum(scaled.values()), 6)
    if drift and scaled:
        # 把差额补到｜raw-scaled｜最大（即被舍掉最多）的那一项上
        k = max(scaled, key=lambda k: (raw[k] - scaled[k], k))
        scaled[k] = round(scaled[k] + drift, 6)
    return scaled


def attribute(pack: Sequence[dict[str, Any]], cfg: dict[str, Any],
              w: dict[str, float] | None = None) -> dict[str, Any]:
    """归因：**每个来源贡献了总效用的多少**。

    ⚠️ 两条口径都要报（README §8「各部分贡献可归因」）：
    ① 按 **utility 份额**（谁贡献的效用多）；
    ② 按 **token 份额**（谁占的预算多）。
    两者**不相等** —— 而「不相等」正是「预算调度」这件事存在的理由。
    """
    from .score import stage_utility
    by_src_u: dict[str, float] = {}
    by_src_t: dict[str, int] = {}
    for c in pack:
        by_src_u[c["source"]] = by_src_u.get(c["source"], 0.0) + stage_utility(c, cfg, w)
        by_src_t[c["source"]] = by_src_t.get(c["source"], 0) + int(c["tokens"])
    tot_u = sum(by_src_u.values()) or 1.0
    tot_t = sum(by_src_t.values()) or 1
    srcs = sorted(set(by_src_u) | set(by_src_t))
    u_share = _shares({s: by_src_u.get(s, 0.0) for s in srcs}, tot_u)
    t_share = _shares({s: float(by_src_t.get(s, 0)) for s in srcs}, float(tot_t))
    rows = []
    for s in srcs:
        rows.append({
            "source": s,
            "utility": round(by_src_u.get(s, 0.0), 6),
            "tokens": by_src_t.get(s, 0),
            "utility_share": u_share[s],
            "token_share": t_share[s],
        })
    rows.sort(key=lambda r: (-r["utility_share"], r["source"]))
    return {
        "rows": rows,
        "utility_total": round(tot_u, 6),
        "tokens_total": tot_t,
        "max_utility_share": max((r["utility_share"] for r in rows), default=0.0),
        "n_sources": len(rows),
        "share_gap": round(max((abs(r["utility_share"] - r["token_share"]) for r in rows),
                               default=0.0), 6),
    }
