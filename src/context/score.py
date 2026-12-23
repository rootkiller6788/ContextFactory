"""打分：`Utility_i = f(Relevance, Priority, Freshness, Reliability)`。

README §5 的式子。**两条独立实现互校**（这是本项目的「语义无关真值」那条线）：

- `utility_weighted`   —— 按权重直接加权和（闭式）；
- `utility_accumulate` —— 把四维拆成独立的贡献项，逐项累加（**另一条路径**）。

两条路径若走的是同一段代码，互校就没有意义；这里的区别是
`utility_weighted` 先算加权和再套长度惩罚，`utility_accumulate` 先对每一维
单独套惩罚再合并（**这两者只有在惩罚是逐维线性时才相等** —— 正是要验的那件事）。
"""

from __future__ import annotations

from typing import Any

#: 四个维度的键名（与 `config.utility` 的权重键一一对应）。
DIMS = ("relevance", "priority", "freshness", "reliability")


def weights(cfg: dict[str, Any]) -> dict[str, float]:
    """从配置取出权重（**键名映射**在这里做一次，别散在调用点）。"""
    u = cfg["utility"]
    return {
        "relevance": u["w_relevance"],
        "priority": u["w_priority"],
        "freshness": u["w_freshness"],
        "reliability": u["w_reliability"],
    }


def len_discount(tokens: int, cfg: dict[str, Any]) -> float:
    """长度折扣：`1 / (1 + λ·tokens/B)`。

    ⚠️ 这是**惩罚**不是「归一化」——它表达的是「同样有用的一段话，
    占的预算越多越不划算」。所以它进 `utility` 而不是进约束。
    """
    b = float(cfg["budget"]["tokens"])
    lam = float(cfg["utility_spec"]["len_penalty"])
    return 1.0 / (1.0 + lam * (tokens / b))


def utility_weighted(c: dict[str, Any], cfg: dict[str, Any]) -> float:
    """实现 A：加权和 → 再套长度折扣。"""
    w = weights(cfg)
    s = sum(w[d] * float(c[d]) for d in DIMS)
    return s * len_discount(int(c["tokens"]), cfg)


def utility_accumulate(c: dict[str, Any], cfg: dict[str, Any]) -> float:
    """实现 B：**逐维**先折算再累加（不同的运算顺序）。

    数学上 A 与 B 相等 ⟺ 长度折扣是标量因子（它确实是）。
    用不同的**运算顺序**实现，可以抓住「某一维在 A 里忘了乘 / 多乘」这类错。
    """
    w = weights(cfg)
    disc = len_discount(int(c["tokens"]), cfg)
    acc = 0.0
    for d in DIMS:
        acc += (w[d] * float(c[d])) * disc
    return acc


def score(c: dict[str, Any], cfg: dict[str, Any], w: dict[str, float] | None = None) -> float:
    """用**给定权重**打分（闭环会用探索出来的权重）。

    `w is None` 时用配置里的权重。这是唯一对外入口 ——
    `utility_weighted` / `utility_accumulate` 只在互校里用。

    ⚠️ 这是全流水线调用最热的函数（每次装包近两千次）：这里把
    `weights(cfg)` 的建字典与 `len_discount` 的函数调用**就地展开**，
    运算顺序与原式逐项一致（`a + b + c + d` 左结合）。
    """
    if w is None:
        u = cfg["utility"]
        s = (u["w_relevance"] * float(c["relevance"])
             + u["w_priority"] * float(c["priority"])
             + u["w_freshness"] * float(c["freshness"])
             + u["w_reliability"] * float(c["reliability"]))
    else:
        s = (w["relevance"] * float(c["relevance"])
             + w["priority"] * float(c["priority"])
             + w["freshness"] * float(c["freshness"])
             + w["reliability"] * float(c["reliability"]))
    tokens = int(c["tokens"])
    b = float(cfg["budget"]["tokens"])
    lam = float(cfg["utility_spec"]["len_penalty"])
    return s * (1.0 / (1.0 + lam * (tokens / b)))


def utility_of_pack(pack: list[dict[str, Any]], cfg: dict[str, Any],
                    w: dict[str, float] | None = None) -> float:
    """一个 pack 的总效用（**和**，不是均值 —— 背包的目标函数）。

    ⚠️ **这是「一条候选在 pack 里值多少」的唯一口径**：
    压缩过的候选要乘它的 `utility_discount`（信息损失）。
    少了这一乘，背包会退化成「把所有东西都压到最小」—— 那是最优解，
    但完全不是真实行为。⇒ 别在调用点各写一遍这个乘法。
    """
    return sum(stage_utility(c, cfg, w) for c in pack)


def stage_utility(c: dict[str, Any], cfg: dict[str, Any],
                  w: dict[str, float] | None = None) -> float:
    """一条候选**入库后**的效用 = `score(c) × 压缩折扣`。"""
    return score(c, cfg, w) * float(c.get("utility_discount", 1.0))


def task_hit(c: dict[str, Any], task: Any, cfg: dict[str, Any]) -> float:
    """候选对某任务实际有多大用（评估用）。

    ⚠️ 这是**评估口径**，与 `score`（选择口径）**不是同一个函数** ——
    这正是「闭环能被优化」的前提：选择用 proxy，评估用真值。
    如果两者是同一个函数，那么「优化」就是**平凡**的（选出来的必然最好）。
    """
    hit = 0.0
    if c["topic"] == task.topic:
        hit += 0.5
    if c["kind"] == task.want_kind:
        hit += 0.3
    # 与任务理想画像的接近程度
    d_rel = 1.0 - abs(float(c["relevance"]) - float(task.ideal_relevance))
    d_fresh = 1.0 - abs(float(c["freshness"]) - float(task.ideal_freshness))
    hit += 0.15 * max(0.0, d_rel) + 0.05 * max(0.0, d_fresh)
    return hit
