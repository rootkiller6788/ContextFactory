"""打包：Select → Compress → Order → Pack，并对每个 pack 打分。

**两道约束必须同时满足**：
① `Σ tokens ≤ budget.tokens - budget.reserved_tokens`（背包容量）；
② `min_per_source`：每个来源至少一个名额（README §6 说的「控制平面」）。

⚠️ ② 是一个**下界约束**，而 ① 是上界 —— 两者在预算太小时会**不可行**。
本项目把这件事**如实报出来**（`feasible: false` + `reason`），
而不是悄悄放弃 ②（那会让「控制平面调度了三类来源」这句话变成空话）。
"""

from __future__ import annotations

from typing import Any, Sequence

from . import knapsack as K
from .compress import best_compression, compress_one
from .score import score, stage_utility, task_hit, utility_of_pack


def _order_pack(pack: list[dict[str, Any]], cfg: dict[str, Any],
                w: dict[str, float] | None = None) -> list[dict[str, Any]]:
    """排序：`lost in the middle` —— 最相关的放**首尾**，最差的塞中间。

    ⚠️ 这是**位置效应**的建模，不是「排序」这个动作本身。
    一个只按分数降序排的实现，会让「位置」这条信息完全消失。
    """
    if not pack:
        return []
    if not cfg["order"]["lost_in_the_middle"]:
        return sorted(pack, key=lambda c: (-stage_utility(c, cfg, w), c["cid"]))
    ranked = sorted(pack, key=lambda c: (-stage_utility(c, cfg, w), c["cid"]))
    edge = max(1, int(round(len(ranked) * float(cfg["order"]["edge_frac"]))))
    head = ranked[:edge]                       # 最相关的放**最前**
    tail_pool = ranked[edge:2 * edge][::-1]    # 次相关的放**最后**（逆序 ⇒ 最靠后的次强）
    middle = ranked[2 * edge:]                 # 最差的塞中间
    return head + middle + tail_pool


def build_pack(cands: Sequence[dict[str, Any]], cfg: dict[str, Any],
               w: dict[str, float] | None = None,
               *, capacity: int | None = None) -> dict[str, Any]:
    """从（已去重、已消解冲突的）候选里选出一个 pack。"""
    b = cfg["budget"]
    cap = int(capacity if capacity is not None else b["tokens"] - b["reserved_tokens"])
    min_per = int(b["min_per_source"])

    by_source: dict[str, list[dict[str, Any]]] = {}
    for c in cands:
        by_source.setdefault(c["source"], []).append(c)
    # 同一份权重下每条候选的分数**只算一次**（强制座位与候选池都要用）。
    base_score = {id(c): score(c, cfg, w) for c in cands}

    # ---- ① 先满足 min_per_source（每个来源一个「最优 + 最短」座位）--------
    forced: list[dict[str, Any]] = []
    forced_src: list[str] = []
    for s in sorted(by_source):
        pool = by_source[s]
        pick = max(pool, key=lambda c: (base_score[id(c)] / max(1, c["tokens"]),
                                        -c["tokens"], c["cid"]))
        forced.append(pick)
        forced_src.append(s)
    forced_tokens = sum(int(c["tokens"]) for c in forced)

    # 若「每源一件」都超预算 ⇒ 试图压缩这些座位；再不行 ⇒ 不可行
    compress_log: list[dict[str, Any]] = []
    if forced_tokens > cap:
        for i, c in enumerate(forced):
            room = cap - (forced_tokens - int(c["tokens"]))
            res = best_compression(c, cfg, room, w)
            if res["ratio"] < 1.0:
                compress_log.append({"cid": c["cid"], "ratio": res["ratio"],
                                     "reason": res["reason"],
                                     "tokens_saved": int(c["tokens"]) - int(res["item"]["tokens"])})
                forced_tokens -= int(c["tokens"]) - int(res["item"]["tokens"])
                forced[i] = res["item"]
    if forced_tokens > cap:
        return {
            "pack": [], "n": 0, "tokens_used": forced_tokens,
            "capacity": cap, "feasible": False,
            "reason": "min_per_source_unaffordable",
            "sources": [], "compress_log": compress_log,
            "utility_total": 0.0,
        }

    # ---- ② 剩下的容量给背包，但**强制座位不让动** -------------------------
    #
    # ⚠️ **压缩在这个位置真的发生**：不是「先压缩再选」（那会引入「压缩率」
    # 这个伪设计轴），而是「**选不进来的，压缩之后能不能进来**」。
    # 做法是把每条候选的**压缩变体**也放进候选池，和原版**同台竞争**：
    # DP 在「原版」与「压缩版」之间择优 —— 压缩版的 token 更少但效用打折，
    # 于是它只在「省下的容量能换进更多东西」时才被选中。
    # ⇒ 这就是「压缩是净收益吗」这个问题的**机制级**答案，
    # 而不是一个事后统计出来的相关系数。
    forced_ids = {c["cid"] for c in forced}
    rest = [c for c in cands if c["cid"] not in forced_ids]
    ratios = sorted(cfg["compress"]["ratios"])
    min_tokens = int(cfg["compress"]["min_tokens"])
    pool: list[dict[str, Any]] = []
    vals: list[float] = []
    wts: list[int] = []
    for c in rest:
        pool.append(c)                       # 原版
        vals.append(base_score[id(c)])
        wts.append(int(c["tokens"]))
        if int(c["tokens"]) < min_tokens:
            continue                         # 太短，不值得压
        for r in ratios:
            if r >= 1.0:
                continue
            cc = compress_one(c, r, cfg, w)
            if int(cc["tokens"]) >= int(c["tokens"]):
                continue
            pool.append(cc)
            vals.append(score(cc, cfg, w) * float(cc.get("utility_discount", 1.0)))
            wts.append(int(cc["tokens"]))
    sol = K.solve(cfg, vals, wts, capacity=cap - forced_tokens)
    chosen = [pool[i] for i in sol["dp"]["picked"]]

    compressed = [c for c in chosen if c.get("compressed")]
    compress_log = compress_log + [
        {"cid": c["cid"], "ratio": c["ratio"],
         "reason": "chosen_over_original",
         "tokens_saved": int(c["orig_tokens"]) - int(c["tokens"]),
         "utility_discount": c["utility_discount"]}
        for c in compressed]

    pack = forced + chosen
    # ---- ③ 顺序 -----------------------------------------------------------
    pack = _order_pack(pack, cfg, w)
    used = sum(int(c["tokens"]) for c in pack)
    srcs = sorted({c["source"] for c in pack})
    return {
        "pack": pack,
        "n": len(pack),
        "tokens_used": used,
        "capacity": cap,
        "reserved_tokens": int(b["reserved_tokens"]),
        "feasible": used <= cap,
        "reason": None,
        "sources": srcs,
        "source_coverage": len(srcs),
        # ⚠️ 效用必须按**压缩后的折扣**算，否则「压缩版」会被算成免费的
        # ⇒ 背包会退化成「把所有东西都压到最小」。口径统一在 `stage_utility`。
        "utility_total": round(utility_of_pack(pack, cfg, w), 6),
        "forced": sorted(forced_ids),
        "chosen": sorted(c["cid"] for c in chosen),
        "n_compressed": len(compressed),
        "knapsack": sol,
        "compress_log": compress_log,
    }


def evaluate_pack(pack: list[dict[str, Any]], tasks: Sequence[Any],
                  cfg: dict[str, Any]) -> dict[str, Any]:
    """用**评估口径**（`task_hit`）算一个 pack 在任务上的表现。

    ⚠️ 评估口径 ≠ 选择口径（`score`）。两者相同的话「优化」就是平凡满足。
    """
    if not tasks:
        return {"n_tasks": 0, "mean_hit": 0.0, "per_task": []}
    per: list[dict[str, Any]] = []
    for t in tasks:
        best = 0.0
        # 「任务能不能被满足」= pack 里有没有为它服务的信息
        hits = sorted((task_hit(c, t, cfg) for c in pack), reverse=True)
        # 取「与任务 topic 相同的那些」之和，封顶在任务需求上
        got = sum(h for h in hits if h > 0.0)
        want = 1.0
        best = min(1.0, got / want)
        per.append({"task_id": t.task_id, "hit": round(best, 6)})
    mean = sum(r["hit"] for r in per) / len(per)
    return {"n_tasks": len(per), "mean_hit": round(mean, 6), "per_task": per}
