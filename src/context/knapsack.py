"""预算求解：把 README §5 的背包问题真的解一遍。

```
max  Σ_i Utility(c_i)
s.t. Σ_i Tokens(c_i) ≤ B
```

**三条实现，必须逐条互校**（这是本项目最硬的那条不变量）：

1. `knapsack_dp`      —— 精确 DP（把 token 数**放大到整数格点**再 DP）；
2. `knapsack_greedy`  —— 按 `utility/tokens` 密度贪心 + 一次「补位」改进；
3. `knapsack_bound`   —— 分数背包的**上界**（松弛掉整数约束）。

`knapsack_dp` 是**最优**，所以 `greedy ≤ dp ≤ bound` 必须恒成立，
且 `dp` 的值必须 **≥ 任意**可行解 —— 这由对抗用例逐条钉住。

⚠️ **DP 的格点化是必要的近似**：token 数是整数，但候选有几千条、
预算只有 1024 ⇒ 直接按 token 做 DP 是 1024 格、几千件，完全可行。
所以这里**不格点化**（`scale=1`）—— **`knapsack_dp` 是精确的**。
（留 `scale` 参数是为了让对抗用例能造一个「格点化版本」来对质。）
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

#: DP 的哨兵：**不可达**（不是 0 —— 0 是一个合法效用）。
_NEG = float("-inf")


def knapsack_dp(items: Sequence[tuple[float, int]], capacity: int,
                 scale: int = 1) -> tuple[float, list[int]]:
    """精确 0/1 背包：返回 `(最优效用, 选中下标列表)`。

    `items` 是 `(value, weight)`；`capacity` 是预算（token）。
    `scale` 把重量按 `ceil(w/scale)` 格点化（默认 1 ⇒ **不损失精度**）。

    ⚠️ 用 **1 维滚动数组 + 选择记录**，不用二维表 ——
    二维表在 1024×4000 时是 400 万格，对象开销会让纯 Python 卡住。
    """
    if capacity < 0:
        raise ValueError("capacity 不能为负")
    if scale < 1:
        raise ValueError("scale 必须 >= 1")
    n = len(items)
    if n == 0 or capacity == 0:
        return 0.0, []

    # 格点化后的重量（**向上取整**：宁可高估体积，也不许超预算）
    wt = []
    for _, w in items:
        if w < 0:
            raise ValueError("重量不能为负")
        wt.append((w + scale - 1) // scale)
    cap = capacity // scale

    # **按所有重量的最大公约数缩放容量轴**（精确，不是近似）：
    # 可达容量永远落在 g 的倍数上，其余格点恒为 `_NEG`。
    # 本项目 token 全是 4 的倍数（长度抖动按 4 对齐、压缩也按 4 取整），
    # 缩放后 DP 的容量轴短 4 倍（默认 896 → 224），结果逐位不变。
    g = cap
    for w in wt:
        if w > 0:
            g = math.gcd(g, w)
            if g == 1:
                break
    if g > 1:
        wt = [w // g for w in wt]
        cap //= g

    dp = [_NEG] * (cap + 1)
    dp[0] = 0.0
    # `pick[i][c]` = 第 i 件是否被选（**逆序遍历**时记下）。
    # 用 `bytearray`（每格 1 字节）而不是 `list[bool]`（每格一个指针），
    # 且单件超预算的行走 `None` —— 它们永远不会被选。
    pick: list[bytearray | None] = [
        None if wt[i] > cap else bytearray(cap + 1) for i in range(n)]

    for i, (val, _) in enumerate(items):
        row = pick[i]
        if row is None:
            continue                     # 单件超预算 ⇒ 永远选不上
        wi = wt[i]
        # ⚠️ 必须**从大到小**遍历容量（0/1 背包，不是无限背包）
        for c in range(cap, wi - 1, -1):
            prev = dp[c - wi]
            if prev is _NEG:
                continue
            cand = prev + val
            if cand > dp[c]:
                dp[c] = cand
                row[c] = 1

    best_c = max(range(cap + 1), key=dp.__getitem__)
    best = dp[best_c]
    if best is _NEG:
        return 0.0, []
    # 回溯
    chosen: list[int] = []
    c = best_c
    for i in range(n - 1, -1, -1):
        row = pick[i]
        if row is not None and row[c]:
            chosen.append(i)
            c -= wt[i]
    chosen.reverse()
    return float(best), chosen


def knapsack_greedy(items: Sequence[tuple[float, int]], capacity: int) -> tuple[float, list[int]]:
    """密度贪心（`value/weight` 降序）+ 一次「补位」。

    密度用 `value / max(weight, 1)` —— 0 重量的项**排在无穷前**
    （它们是白拿的），但不能用 `value/0` 崩。
    """
    if capacity < 0:
        raise ValueError("capacity 不能为负")
    dens = [_density(it) for it in items]
    idx = list(range(len(items)))
    idx.sort(key=lambda i: (-dens[i], i))   # tie-break 用下标 ⇒ 确定
    used = 0
    total = 0.0
    chosen: list[int] = []
    for i in idx:
        v, w = items[i]
        if used + w <= capacity:
            chosen.append(i)
            used += w
            total += v
    # 一次补位：剩下的空间里还能塞进哪个「没选、放得下」的最大件
    remaining = capacity - used
    if remaining > 0:
        picked = set(chosen)
        rest = [i for i in idx if i not in picked and items[i][1] <= remaining]
        if rest:
            j = max(rest, key=lambda i: (items[i][0], -i))
            chosen.append(j)
            total += items[j][0]
    chosen.sort()
    return float(total), chosen


def knapsack_bound(items: Sequence[tuple[float, int]], capacity: int) -> float:
    """分数背包上界（松弛掉整数约束）—— `dp ≤ bound` 必须恒成立。"""
    if capacity <= 0:
        return 0.0
    dens = [_density(it) for it in items]
    order = sorted(range(len(items)), key=lambda i: (-dens[i], i))
    left = capacity
    total = 0.0
    for i in order:
        v, w = items[i]
        if w <= left:
            total += v
            left -= w
        else:
            if w > 0:
                total += v * (left / w)   # 可以切一块
                left = 0
            break
    return float(total)


def _density(item: tuple[float, int]) -> float:
    v, w = item
    if w <= 0:
        return float("inf") if v > 0 else 0.0
    return v / w


def solve(cfg: dict[str, Any], values: Iterable[float],
          weights: Iterable[int], capacity: int | None = None) -> dict[str, Any]:
    """对外的求解入口：跑三条实现并把互校结果一起交出去。

    `capacity` 缺省 = `budget.tokens - budget.reserved_tokens`。
    """
    b = cfg["budget"]
    cap = int(capacity if capacity is not None else b["tokens"] - b["reserved_tokens"])
    items = [(float(v), int(w)) for v, w in zip(values, weights)]

    dp_val, dp_pick = knapsack_dp(items, cap)
    gr_val, gr_pick = knapsack_greedy(items, cap)
    bd_val = knapsack_bound(items, cap)

    dp_w = sum(items[i][1] for i in dp_pick)
    gr_w = sum(items[i][1] for i in gr_pick)
    return {
        "capacity": cap,
        "n_items": len(items),
        "dp": {"value": dp_val, "picked": dp_pick, "weight": dp_w,
               "n_picked": len(dp_pick)},
        "greedy": {"value": gr_val, "picked": gr_pick, "weight": gr_w,
                   "n_picked": len(gr_pick)},
        "bound": bd_val,
        # 互校：三个偏差
        "greedy_rel_gap": (dp_val - gr_val) / dp_val if dp_val > 0 else 0.0,
        "dp_to_bound_gap": (bd_val - dp_val) / bd_val if bd_val > 0 else 0.0,
        "dp_over_capacity": dp_w > cap,
        "greedy_over_capacity": gr_w > cap,
    }
