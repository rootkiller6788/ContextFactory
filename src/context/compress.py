"""去重 / 冲突消解 / 压缩 —— README 流水线的 Deduplicate → Resolve Conflict → Compress。

三条口径必须先钉死，否则三者会互相吃掉对方的成果：

- **去重**：两条候选「说的是同一件事」⇒ 保留 utility 高的。
  相似度用 `token 重叠率`（这里是**合成**的：按 `topic` 与 `kind` 算 Jaccard，
  因为候选没有真文本）。重叠率 > `conflict.overlap_threshold` 才算重复。
- **冲突**：同一 `topic` 且同为 `fact`，但**内容不同**（不同 source）⇒ 这是**矛盾**，
  不是重复。保留 utility 高的，被淘汰的那条记 `lost_to`。
- **压缩**：**只有被选进 pack 的候选才压缩** —— 压缩是「已经入选了但预算不够」时的
  手段，不是「先压缩再选」（后者会让矩阵里出现「压缩率」这个伪设计轴）。

⚠️ **三者的顺序是空间的一部分**：`dedup → conflict → select → compress`。
反过来（先压缩再去重）会让「重复」在压缩后变得不可识别 —— 被压过的两条可能
重叠率从 0.7 掉到 0.3，于是**同一份信息入选两次**。
"""

from __future__ import annotations

from typing import Any, Sequence

from .score import score


def _sig(c: dict[str, Any]) -> set[str]:
    """候选的「内容签名」= 它的合成词袋（`content` 字段）。

    ⚠️ 早先的版本用 `(topic, kind)` 当签名 —— 那是**一个删除器**：
    同一 `(source, kind)` 桶里 128 条候选会被互相全部判成重复，
    去重率 **99.2%**（实测 3840 → 30），而「去重」这个设计轴就没了。
    ⇒ **签名的粒度决定去重的意义**：太粗 ⇒ 全删；太细 ⇒ 一条都不删。
    现在的层次是「同格点 > 同子事实 > 同主题」，阈值切在重复那一层。

    ⚠️ 有 `content` 就用它；没有（比如手工构造的测试行）退回 `(topic, kind)`
    —— 这个回落是**显式**的，不是静默的。
    """
    if "content" in c:
        return set(c["content"])
    return {f"t:{c['topic']}", f"k:{c['kind']}"}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 0.0
    u = len(a | b)
    return len(a & b) / u if u else 0.0


def dedup(cands: Sequence[dict[str, Any]], cfg: dict[str, Any],
          w: dict[str, float] | None = None) -> dict[str, Any]:
    """按签名聚类去重：每簇保留 utility 最高的一条。

    ⚠️ **必须在「同一来源内」去重** —— 跨来源的相同签名是「多源佐证」
    （这是**好**事），不是重复。把跨来源也去重会把「控制平面同时拿到三类来源」
    这件事本身抹掉。
    """
    thr = float(cfg["conflict"]["overlap_threshold"])
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for c in cands:
        # 分桶键 = 来源 + 类型（**不是 topic** —— 不同 topic 的同类信息不是重复）
        key = (c["source"], c["kind"])
        groups.setdefault(key, []).append(c)

    kept: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    for key in sorted(groups):
        bucket = groups[key]
        # 贪心聚类：按效用降序扫，每个「未被吃掉的」点当簇头，
        # 把与它重叠 ≥ 阈值的点吃掉。
        used = [False] * len(bucket)
        order = sorted(range(len(bucket)),
                       key=lambda i: (-score(bucket[i], cfg, w), bucket[i]["cid"]))
        for i in order:
            if used[i]:
                continue
            used[i] = True
            head = bucket[i]
            head_sig = _sig(head)
            for j in order:
                if used[j]:
                    continue
                jac = jaccard(head_sig, _sig(bucket[j]))
                if jac >= thr:
                    used[j] = True
                    removed.append({**bucket[j], "dup_of": head["cid"],
                                    "jaccard": round(jac, 4)})
            kept.append(head)

    assert len(kept) + len(removed) == len(cands), \
        f"去重会计不平：{len(kept)} + {len(removed)} != {len(cands)}"
    kept.sort(key=lambda c: c["cid"])
    removed.sort(key=lambda c: c["cid"])
    return {
        "kept": kept,
        "removed": removed,
        "n_in": len(cands),
        "n_kept": len(kept),
        "n_removed": len(removed),
    }


def resolve_conflicts(cands: Sequence[dict[str, Any]], cfg: dict[str, Any],
                      w: dict[str, float] | None = None) -> dict[str, Any]:
    """冲突消解：同一 `topic` 的多个 `fact` 互相矛盾 ⇒ 保留 utility 最高的。

    ⚠️ 判据要用**真矛盾**（不同来源、同 topic、同为 fact），
    不是「同签名」（那是重复，已经在 `dedup` 里处理掉了）。
    """
    by_topic: dict[str, list[dict[str, Any]]] = {}
    for c in cands:
        if c["kind"] == "fact":
            by_topic.setdefault(c["topic"], []).append(c)

    dropped: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    for topic in sorted(by_topic):
        group = by_topic[topic]
        # 只有一个来源的 topic 不算冲突
        if len({c["source"] for c in group}) < 2:
            continue
        order = sorted(group, key=lambda c: (-score(c, cfg, w), c["cid"]))
        winner = order[0]
        losers = order[1:]
        rows.append({
            "topic": topic,
            "winner": winner["cid"],
            "winner_source": winner["source"],
            "n_contenders": len(group),
            "winner_utility": round(score(winner, cfg, w), 6),
            "losers": [{"cid": c["cid"], "source": c["source"],
                        "utility": round(score(c, cfg, w), 6)} for c in losers],
        })
        for c in losers:
            dropped[c["cid"]] = {"lost_to": winner["cid"], "topic": topic,
                                 "contenders": len(group)}
    kept = [c for c in cands if c["cid"] not in dropped]
    kept.sort(key=lambda c: c["cid"])
    rows.sort(key=lambda r: r["topic"])
    return {
        "kept": kept,
        "dropped": dropped,
        "rows": rows,
        "n_in": len(cands),
        "n_kept": len(kept),
        "n_conflicts": len(rows),
        "n_dropped": len(dropped),
    }


def compress_one(c: dict[str, Any], ratio: float, cfg: dict[str, Any],
                 w: dict[str, float] | None = None) -> dict[str, Any]:
    """压缩一条候选到 `ratio` 比例的 token。

    ⚠️ **压缩不是免费的**：utility 按 `compress.utility_discount·(1-ratio)` 打折。
    一个「压缩后 token 减半、效用不变」的模型会让背包**退化成**
    「把所有东西都压到最小」——那是最优解，但完全不是真实行为。
    """
    cc = cfg["compress"]
    if ratio >= 1.0:
        return {**c, "compressed": False, "orig_tokens": int(c["tokens"]),
                "tokens": int(c["tokens"]), "ratio": 1.0}
    new_tokens = max(1, int(round(int(c["tokens"]) * ratio / 4)) * 4)
    disc = 1.0 - float(cc["utility_discount"]) * (1.0 - ratio)
    return {
        **c,
        "compressed": True,
        "orig_tokens": int(c["tokens"]),
        "tokens": new_tokens,
        "ratio": ratio,
        "utility_before_compress": round(score(c, cfg, w), 6),
        "utility_discount": round(disc, 6),
    }


def best_compression(c: dict[str, Any], cfg: dict[str, Any],
                     capacity: int, w: dict[str, float] | None = None) -> dict[str, Any]:
    """在预算不够时，选**性价比最高**的压缩档（收益/损失的比值）。

    返回 `{"item": …, "ratio": …, "reason": …}`；`ratio=1.0` 表示不该压。
    """
    cc = cfg["compress"]
    if int(c["tokens"]) < int(cc["min_tokens"]):
        return {"item": c, "ratio": 1.0, "reason": "too_short_to_compress"}
    if int(c["tokens"]) <= capacity:
        return {"item": c, "ratio": 1.0, "reason": "fits_without_compression"}
    best = None
    for r in sorted(cc["ratios"], reverse=True):
        cand = compress_one(c, r, cfg, w)
        if int(cand["tokens"]) > capacity:
            continue
        u_before = score(c, cfg, w)
        u_after = score(cand, cfg, w) * cand["utility_discount"]
        cost = u_before - u_after
        gain = int(c["tokens"]) - int(cand["tokens"])
        if gain <= 0:
            continue
        eff = gain / cost if cost > 0 else float("inf")
        if best is None or eff > best[0]:
            best = (eff, r, cand, u_before, u_after, cost, gain)
    if best is None:
        return {"item": c, "ratio": 1.0, "reason": "cannot_fit_even_compressed"}
    eff, r, cand, u_before, u_after, cost, gain = best
    cand = {**cand, "utility_after_compress": round(u_after, 6),
            "tokens_saved": gain, "utility_cost": round(cost, 6)}
    return {"item": cand, "ratio": r, "reason": "compressed",
            "efficiency": round(eff, 4) if eff != float("inf") else None}


def compression_of(c: dict[str, Any], cfg: dict[str, Any],
                   w: dict[str, float] | None = None) -> dict[str, Any]:
    """**「这条候选能不能压」的单一判据** —— 正回答「压缩是净收益吗」。

    与 `pack.build_pack` 里的**同台竞争**是同一个问题的两个视角：
    那里是「压缩版能不能被背包选中」（事后），这里是「压缩值不值」（事前）。
    ⚠️ 两者必须**同口径**：都是 `stage_utility = score × discount`，
    且判据都是「每省下 1 token 的效用损失」。口径分叉的话
    `compress_log` 会记下背包根本没选的压缩，读数就成了幻觉。

    返回 `{"compressible": bool, "ratio": float, "tokens": int,
    "tokens_saved": int, "utility_cost": float, "efficiency": float | None,
    "reason": str}`；`ratio=1.0` 表示不该压。
    """
    cc = cfg["compress"]
    orig = int(c["tokens"])
    if orig < int(cc["min_tokens"]):
        return {"compressible": False, "ratio": 1.0, "tokens": orig,
                "tokens_saved": 0, "utility_cost": 0.0, "efficiency": None,
                "reason": "too_short_to_compress"}
    best = None
    for r in sorted(cc["ratios"], reverse=True):
        if r >= 1.0:
            continue
        cand = compress_one(c, r, cfg, w)
        gain = orig - int(cand["tokens"])
        if gain <= 0:
            continue
        u_before = score(c, cfg, w)
        u_after = score(cand, cfg, w) * cand["utility_discount"]
        cost = u_before - u_after
        # 效用损失 ≤ 0（打折后仍不亏）⇒ 白赚容量，永远该压
        eff = gain / cost if cost > 0 else float("inf")
        if best is None or eff > best[0]:
            best = (eff, r, cand, cost, gain)
    if best is None:
        return {"compressible": False, "ratio": 1.0, "tokens": orig,
                "tokens_saved": 0, "utility_cost": 0.0, "efficiency": None,
                "reason": "no_saving_available"}
    eff, r, cand, cost, gain = best
    return {"compressible": True, "ratio": r, "tokens": int(cand["tokens"]),
            "tokens_saved": gain, "utility_cost": round(cost, 6),
            "efficiency": round(eff, 4) if eff != float("inf") else None,
            "reason": "compressed"}
