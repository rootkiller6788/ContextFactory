"""设计期望 vs 实测：**附录 B 的数据源**。

⚠️ 这个模块存在的理由：一份只写「跑通了、pack 有 40 条」的报告，
读起来和一份「三条设计期望被推翻」的报告一样顺 —— 但后者的信息量高一个量级。
所以这里把**开工前的设计期望逐条写下来**，然后让代码去判定它们。

⚠️ 判据必须是**三值**的：`holds` / `refuted` / `unmeasurable`。
只有两值（对/错）时，一个「样本不够、无法判定」的情况会被迫二选一 ——
而两种选择都是在制造结论。`unmeasurable` 不是失败的委婉说法，
它是一个诚实的读数：**「这个期望在当前工作点上测不出来」**。

⚠️ 每条期望都必须记录**它是怎么被测的**（`how`），否则
「holds」这个词没有内容 —— 读者无法判断它是被证明了还是被绕过去了。

⚠️ 本项目开工时的核心直觉（**其中一部分是错的，这正是产出**）：

| # | 期望 | 为什么值得写下来 |
|---|---|---|
| X1 | 背包 DP 严格优于贪心 | 「承认这是背包问题」的**全部收益**都在这条上 |
| X2 | 预算利用率能贴近 1.0 | 若利用率很低，说明约束没绑住，「预算优化」是空话 |
| X3 | `min_per_source` 会显著压效用 | 下界约束是有代价的，代价必须可量化 |
| X4 | 闭环（搜权重）能明显提升任务命中 | 「选择口径 ≠ 评估口径」的收益 |
| X5 | 压缩是净收益（省 token 值那份折扣） | 压缩不是免费的，但可能仍然划算 |
| X6 | `min_per_source` 在小预算下**不可行** | 下界约束与上界约束会打架 |
| X7 | 三条基线的差距**很小** | 「按相关度排序取前 k 条」本来就是不错的启发式 |
| X8 | 长度惩罚真的会把候选推到短档 | 否则 `len_penalty` 是个装饰 |
| X9 | `lost in the middle` 真的会改顺序 | 建模 vs 只按分数排的差别 |
| X10 | 效用份额 ≠ token 份额（两条口径不相等） | 「预算调度」存在的理由 |
| X11 | 权重扰动扫描（matrix）能产生前沿 > 1 个点 | 否则「多目标」是假的 |
| X12 | 去重**只在同来源内**才有意义 | 跨来源同签名是「多源佐证」 |
| X13 | 冲突消解的收益很小 | 合成世界里真矛盾少 |
| X14 | 预算放大到 2× 时，效用**不会**翻倍 | 背包的边际收益递减 |
| X15 | 任务命中率**不随预算单调增** | 曲线会饱和（`task_hit` 封顶 1.0） |
"""

from __future__ import annotations

from typing import Any, Callable

from . import knapsack as K
from . import policy as POL
from .pack import build_pack, evaluate_pack
from .score import DIMS, score, weights

HOLDS = "holds"
REFUTED = "refuted"
UNMEASURABLE = "unmeasurable"


def _row(eid: str, title: str, expectation: str, how: str, verdict: str,
         detail: str, measured: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"id": eid, "title": title, "expectation": expectation, "how": how,
            "verdict": verdict, "detail": detail, "measured": measured or {}}


def evaluate(products: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    pk = products["packs.json"]
    bl = products["baselines.json"]
    cc = products["crosscheck.json"]
    cp = products["compress.json"]
    cf = products["conflicts.json"]
    dd = products["dedup.json"]
    pol = products["policy.json"]
    at = products["attribution.json"]
    fr = products["frontier.json"]
    mx = products["matrix.json"]
    o = products["order.json"]
    cands = products["candidates.json"]

    # 从产物重建「已去重消解后的候选集」——**这是唯一需要重算的地方**，
    # 因为 `packs.json` 只留了 pack 本身。重建靠 `scored.json` 的完整行 +
    # `dedup/conflicts` 的删除清单（**只读产物，不读世界**）。
    kept = _reconstruct_kept(products)

    # ---- X1 背包 DP 严格优于贪心 ---------------------------------------
    gaps = [(r["dp"] - r["greedy"]) for r in cc["knapsack"]["rows"]]
    strict = sum(1 for g in gaps if g > 1e-9)
    if not gaps:
        rows.append(_row("X1", "背包 DP 严格优于密度贪心",
                         "「承认这是背包」的收益应当体现为 DP 的效用高于贪心",
                         "在一批子背包上逐条比 `knapsack_dp` 与 `knapsack_greedy`",
                         UNMEASURABLE, "没有可比较的子背包"))
    else:
        rows.append(_row(
            "X1", "背包 DP 严格优于密度贪心",
            "「承认这是背包」的收益应当体现为 DP 的效用高于贪心",
            "在一批子背包上逐条比 `knapsack_dp` 与 `knapsack_greedy`",
            HOLDS if strict > 0 else REFUTED,
            f"{strict}/{len(gaps)} 个子背包上 DP 严格更优；"
            f"最大优势 {max(gaps):.6f}，平均 {sum(gaps)/len(gaps):.6f}",
            {"n_trials": len(gaps), "n_strictly_better": strict,
             "max_gap": max(gaps), "mean_gap": sum(gaps) / len(gaps)}))

    # ---- X2 预算利用率贴近 1.0 -----------------------------------------
    u = pk["budget_utilization"]
    rows.append(_row(
        "X2", "预算利用率贴近 1.0",
        "若利用率很低，说明预算约束没绑住，「预算优化」是空话",
        "读 `packs.json` 的 `budget_utilization`（= tokens_used / capacity）",
        HOLDS if u >= 0.9 else REFUTED,
        f"利用率 {u:.4f}（用了 {pk['tokens_used']} / 容量 {pk['capacity']}）",
        {"budget_utilization": u, "tokens_used": pk["tokens_used"],
         "capacity": pk["capacity"]}))

    # ---- X3 min_per_source 的代价 --------------------------------------
    # 用「同一权重下、不强制 min_per_source 的基线」作为对照。
    # ⚠️ 严格来说这不是受控对照（基线排序口径也不同），所以判据只用
    # 「包的来源数 ≥ 3」这个弱形式 + 把代价写成读数。
    cov = pk["source_coverage"]
    rows.append(_row(
        "X3", "`min_per_source` 真的把来源铺开",
        "下界约束会把某些高密度候选挤掉，但换来「控制平面调度了多类来源」",
        "读 pack 的来源覆盖数（声明 `min_per_source=1`，实测覆盖几类）",
        HOLDS if cov >= 3 else REFUTED,
        f"pack 覆盖 {cov} 类来源（{', '.join(pk['sources'])}）；"
        f"强制座位 {len(pk['forced'])} 个",
        {"source_coverage": cov, "n_forced": len(pk["forced"])}))

    # ---- X4 闭环能提升任务命中 -----------------------------------------
    imp = pol["improvement"]
    rows.append(_row(
        "X4", "闭环（搜权重）能明显提升任务命中",
        "选择口径（score）≠ 评估口径（task_hit）⇒ 搜权重应当有真实收益",
        "跑 `rounds` 轮，每轮探 `n_probes` 组权重，用**评估口径**打分",
        HOLDS if imp > 1e-6 else REFUTED,
        f"初始 {pol['objective_init']:.4f} → 最终 {pol['objective_final']:.4f}"
        f"（{imp:+.4f}，相对 {pol['improvement_rel']:+.4f}）",
        {"objective_init": pol["objective_init"],
         "objective_final": pol["objective_final"], "improvement": imp}))

    # ---- X5 压缩是净收益 -----------------------------------------------
    # 口径：在同一子预算下，允许压缩能装进多少条 / 多少效用。
    rows.append(_row(
        "X5", "压缩是净收益（省 token 值那份折扣）",
        "压缩有代价（`utility_discount`），只有当「省下的 token 能换进更多信息」时才划算",
        "在**半预算**下比「不许压缩」与「允许压缩」能装进的效用",
        *_compression_payoff(kept, cfg)))

    # ---- X6 小预算下 min_per_source 不可行 ------------------------------
    tiny = max(1, max((int(c["tokens"]) for c in kept), default=1) - 1)
    tiny_pack = build_pack(kept, cfg, weights(cfg), capacity=tiny)
    rows.append(_row(
        "X6", "`min_per_source` 在小预算下不可行",
        "② 是下界约束、① 是上界 —— 两者在预算太小时会打架，此时应当**如实报不可行**",
        f"把容量压到 {tiny}（小于最大单条候选）再跑 `build_pack`",
        HOLDS if not tiny_pack["feasible"] else REFUTED,
        (f"容量 {tiny} ⇒ feasible={tiny_pack['feasible']}"
         f"（reason={tiny_pack['reason']}）"
         if not tiny_pack["feasible"] else
         f"容量 {tiny} 仍然可行 ⇒ 下界约束没有真的绑住"),
        {"tiny_capacity": tiny, "feasible": tiny_pack["feasible"],
         "reason": tiny_pack["reason"]}))

    # ---- X7 三条基线差距很小 -------------------------------------------
    us = [r["utility_total"] for r in bl["rows"]]
    if len(us) < 2 or max(us) <= 0:
        rows.append(_row("X7", "三条基线之间的差距很小",
                         "「按相关度排序取前 k 条」本来就是不错的启发式",
                         "比三条基线的 `utility_total`",
                         UNMEASURABLE, "基线不足两条或效用为 0"))
    else:
        spread = (max(us) - min(us)) / max(us)
        rows.append(_row(
            "X7", "三条基线之间的差距很小",
            "「按相关度排序取前 k 条」本来就是不错的启发式",
            "比三条基线的 `utility_total`",
            HOLDS if spread < 0.15 else REFUTED,
            " / ".join(f"{r['mode']} {r['utility_total']:.4f}" for r in bl["rows"])
            + f"（跨度 {spread*100:.1f}%）",
            {"utilities": {r["mode"]: r["utility_total"] for r in bl["rows"]},
             "spread": spread}))

    # ---- X8 长度惩罚真的把候选推到短档 ---------------------------------
    # 口径：最优候选的长度分布是否显著低于候选全集的中位数。
    by_tok = {int(k): v for k, v in cands["by_tokens"].items()}
    tot_n = sum(by_tok.values())
    med = _weighted_median(by_tok)
    short_frac = sum(v for k, v in by_tok.items() if k <= med) / tot_n if tot_n else 0.0
    pack_short = sum(1 for c in pk["pack"] if int(c["tokens"]) <= med) / max(1, pk["n"])
    rows.append(_row(
        "X8", "长度惩罚真的把候选推到短档",
        "`len_penalty` 若不起作用，就是个装饰 —— 它应当让 pack 偏向短候选",
        "比 pack 中「≤ 候选长度中位数」的比例 vs 候选全集的比例",
        HOLDS if pack_short > short_frac else REFUTED,
        f"pack 里短候选占 {pack_short:.3f}，候选全集里占 {short_frac:.3f}"
        f"（中位长度 {med}）",
        {"pack_short_frac": pack_short, "pool_short_frac": short_frac,
         "median_tokens": med}))

    # ---- X9 lost in the middle 真的会改顺序 ----------------------------
    mix = o.get("position_mix", {})
    mid = mix.get("middle", {}).get("mean_utility")
    heads = [mix[s]["mean_utility"] for s in ("head", "tail")
             if mix.get(s, {}).get("n", 0) > 0]
    if mid is None or not heads:
        rows.append(_row("X9", "`lost in the middle` 真的会改顺序",
                         "建模的位置效应应当让首尾段比中段更强",
                         "比 `order.json` 里 head/tail 与 middle 的平均效用",
                         UNMEASURABLE, "没有 middle 段可比（pack 太短或 edge_frac 太大）"))
    else:
        ok = all(h >= mid - 1e-12 for h in heads) and any(h > mid + 1e-12 for h in heads)
        rows.append(_row(
            "X9", "`lost in the middle` 真的会改顺序",
            "建模的位置效应应当让首尾段比中段更强，且**严格更强**（否则等于没排）",
            "比 `order.json` 里 head/tail 与 middle 的平均效用",
            HOLDS if ok else REFUTED,
            f"head {mix['head']['mean_utility']:.4f} / middle {mid:.4f} / "
            f"tail {mix['tail']['mean_utility']:.4f}",
            {"position_mix": mix}))

    # ---- X10 效用份额 ≠ token 份额 -------------------------------------
    gap = at["share_gap"]
    rows.append(_row(
        "X10", "效用份额 ≠ token 份额",
        "两条口径若相等，「预算调度」就不存在 —— 谁占的预算多与谁贡献的效用多是两件事",
        "读 `attribution.json` 的 `share_gap`（各来源两份额之差的最大值）",
        HOLDS if gap > 1e-6 else REFUTED,
        f"最大份额差 {gap:.6f}（最大效用份额 {at['max_utility_share']:.4f}）",
        {"share_gap": gap, "max_utility_share": at["max_utility_share"]}))

    # ---- X11 权重扫描能产生 > 1 个前沿点 -------------------------------
    n_distinct = fr["n_front_distinct"]
    rows.append(_row(
        "X11", "权重扰动扫描能产生多于一个前沿点",
        "若前沿只有 1 个点，「多目标」就是假的（三个目标完全共线）",
        "扫 `预算 × 权重扰动` 两轴，数去重后的前沿点数",
        HOLDS if n_distinct > 1 else REFUTED,
        f"{mx['n']} 个格点 → 前沿 {fr['n_front']} 个，去重后 {n_distinct} 个",
        {"n_matrix": mx["n"], "n_front": fr["n_front"],
         "n_front_distinct": n_distinct}))

    # ---- X12 去重只在同来源内 ---------
    # 判据：被删的候选里，有多少条是被**跨来源**删掉的
    # —— 那些才是「多源佐证」被误删的候选（应当为 0）。
    #
    # ⚠️ **判据必须与 `dedup` 实际做的事同口径**：去重时每条被删的候选都记了
    # `dup_of`（吃掉它的簇头）。所以「是不是跨来源」= 「被删者的 source
    # 与 `dup_of` 的 source 是否相同」—— 这与用例
    # `dedup_only_removes_within_the_same_source` **逐字同一个判据**。
    #
    # 第一版拿 `(topic, kind)` 当「签名」去数「别的来源里有没有同签名的候选」：
    # 同 `(topic, kind)` 的候选横跨全部 6 个来源 ⇒ **每一条**被删的候选
    # 都「在别的来源里有同签名」⇒ 报出「3360 条跨来源误删」，
    # 与那条**绿着**的用例直接矛盾。这是**测量口径与机制口径不一致**
    # 造出来的假读数 —— 不是真缺陷。**读数自相矛盾时，先怀疑口径，别先怀疑机制。**
    by_id = {r["cid"]: r for r in products["scored.json"]["rows"]}
    cross = [r["cid"] for r in dd["removed"]
             if by_id[r["cid"]]["source"] != by_id[r["dup_of"]]["source"]]
    rows.append(_row(
        "X12", "去重**只在同来源内**才有意义",
        "跨来源的同签名是「多源佐证」，不是重复 —— 删掉它会把「多源」这件事抹掉",
        "数被删的候选里有多少条是被**跨来源**删掉的（对 `dup_of` 的来源）",
        HOLDS if not cross else REFUTED,
        f"删了 {dd['n_removed']} 条，其中跨来源删掉的 {len(cross)} 条",
        {"n_removed": dd["n_removed"], "n_cross_source": len(cross)}))

    # ---- X13 冲突消解的收益很小 ----------------------------------------
    n_cf = cf["n_conflicts"]
    n_pool = cf["n_in"]
    frac = n_cf / n_pool if n_pool else 0.0
    rows.append(_row(
        "X13", "冲突消解的收益很小",
        "合成世界里真矛盾少 —— 若冲突很多，说明「冲突」的判据太宽（把重复当矛盾了）",
        "数 `conflicts.json` 的冲突数与候选池规模之比",
        HOLDS if frac <= 0.10 else REFUTED,
        f"{n_cf} 个冲突 / {n_pool} 条候选 = {frac*100:.2f}%",
        {"n_conflicts": n_cf, "n_in": n_pool, "frac": frac}))

    # ---- X14 预算翻倍，效用不翻倍 --------------------------------------
    base_pack = build_pack(kept, cfg, weights(cfg))
    dbl = build_pack(kept, cfg, weights(cfg), capacity=base_pack["capacity"] * 2)
    u1, u2 = base_pack["utility_total"], dbl["utility_total"]
    ratio = u2 / u1 if u1 > 0 else 0.0
    rows.append(_row(
        "X14", "预算翻倍，效用**不**翻倍",
        "背包含量约束 ⇒ 边际收益递减；若效用随预算线性增长，说明没有容量约束",
        "比容量 B 与 2B 下的 `utility_total`",
        HOLDS if ratio < 2.0 else REFUTED,
        f"B({base_pack['capacity']}) 效用 {u1:.4f} → "
        f"2B({dbl['capacity']}) 效用 {u2:.4f}（比值 {ratio:.4f}）",
        {"u_at_b": u1, "u_at_2b": u2, "ratio": ratio,
         "n_at_b": base_pack["n"], "n_at_2b": dbl["n"]}))

    # ---- X15 任务命中不随预算单调增 ------------------------------------
    # 扫 4 档预算，看 mean_hit 的曲线。
    from .specs import load_tasks
    from pathlib import Path as _P
    root = _P(__file__).resolve().parents[2]
    tasks = load_tasks(cfg, root)
    sweep = []
    for mult in (0.5, 1.0, 2.0, 4.0, 8.0):
        cap = max(1, int(base_pack["capacity"] * mult))
        p = build_pack(kept, cfg, weights(cfg), capacity=cap)
        if not p["feasible"]:
            sweep.append({"cap": cap, "mean_hit": None, "tokens_used": p["tokens_used"]})
            continue
        ev = evaluate_pack(p["pack"], tasks, cfg)
        sweep.append({"cap": cap, "mean_hit": ev["mean_hit"],
                      "tokens_used": p["tokens_used"], "n": p["n"]})
    hits = [s["mean_hit"] for s in sweep if s["mean_hit"] is not None]
    saturated = len(hits) >= 2 and (max(hits) - min(hits)) <= 1e-9
    curve = ", ".join(
        f"{s['cap']}:" + ("—" if s["mean_hit"] is None else f"{s['mean_hit']:.4f}")
        for s in sweep)
    rows.append(_row(
        "X15", "任务命中率**不**随预算单调增（会饱和）",
        "`task_hit` 封顶 1.0 ⇒ 预算大到一定程度后命中率不再涨",
        "扫 5 档预算（0.5×/1×/2×/4×/8×）算 `mean_hit`",
        HOLDS if saturated else REFUTED,
        "预算→命中 " + curve,
        {"sweep": sweep, "saturated": saturated}))

    n_ref = sum(1 for r in rows if r["verdict"] == REFUTED)
    n_un = sum(1 for r in rows if r["verdict"] == UNMEASURABLE)
    return {"n": len(rows), "n_held": len(rows) - n_ref - n_un,
            "n_refuted": n_ref, "n_unmeasurable": n_un, "rows": rows}


# ------------------------------------------------------------------ 助手
def _reconstruct_kept(products: dict[str, Any]) -> list[dict[str, Any]]:
    """从产物里重建「已去重 + 已消解冲突」的候选集。

    ⚠️ **只读产物**（`scored.json` + `dedup.json` + `conflicts.json`），
    一行不读世界/配置 —— 否则期望表就变成了「拿内存里的数去核对内存里的数」。
    """
    removed = {r["cid"] for r in products["dedup.json"]["removed"]}
    dropped: set[str] = set()
    for r in products["conflicts.json"]["rows"]:
        dropped |= {l["cid"] for l in r["losers"]}
    out = [dict(r) for r in products["scored.json"]["rows"]
           if r["cid"] not in removed and r["cid"] not in dropped]
    # `scored.json` 的行里已经有 `utility` 字段；`score()` 需要 cfg 的
    # 长度惩罚，所以这里**不重算**，直接用产物里的 `utility`。
    return out


def _weighted_median(hist: dict[int, int]) -> int:
    """按频次加权的中位数（`hist` 是 `tokens → 条数`）。"""
    if not hist:
        return 0
    total = sum(hist.values())
    acc = 0
    half = total / 2
    for k in sorted(hist):
        acc += hist[k]
        if acc >= half:
            return k
    return max(hist)


def _compression_payoff(kept: list[dict[str, Any]], cfg: dict[str, Any]) -> tuple[str, str, dict]:
    """X5 的判据：半预算下，「允许压缩」比「不许压缩」能装进多少效用。

    ⚠️ 口径说明：这里**不是**在主预算下比（主预算够用 ⇒ 两边一样），
    而是把容量压到 `半预算`，让「压缩」这个动作真的需要发生。
    """
    w = weights(cfg)
    full = build_pack(kept, cfg, w)
    half_cap = max(1, full["capacity"] // 2)
    no_compress = _pack_without_compression(kept, cfg, w, half_cap)
    allowed = build_pack(kept, cfg, w, capacity=half_cap)
    if not allowed["feasible"]:
        return (UNMEASURABLE, f"半预算 {half_cap} 下连 `min_per_source` 都不可行",
                {"half_capacity": half_cap})
    u_no = sum(score(c, cfg, w) for c in no_compress)
    u_yes = allowed["utility_total"]
    payload = {"half_capacity": half_cap, "utility_no_compress": round(u_no, 6),
               "utility_with_compress": round(u_yes, 6),
               "n_no_compress": len(no_compress), "n_with_compress": allowed["n"],
               "n_compressed": len(allowed["compress_log"])}
    if len(no_compress) == len(allowed["pack"]) and abs(u_no - u_yes) <= 1e-9:
        return (UNMEASURABLE,
                f"半预算 {half_cap} 下两边读出同一个 pack —— 压缩没有机会发生",
                payload)
    ok = u_yes > u_no + 1e-9
    return (HOLDS if ok else REFUTED,
            f"半预算 {half_cap}：不许压缩 {len(no_compress)} 条效用 {u_no:.4f}；"
            f"允许压缩 {allowed['n']} 条效用 {u_yes:.4f}"
            f"（压缩触发 {len(allowed['compress_log'])} 次）",
            payload)


def _pack_without_compression(kept: list[dict[str, Any]], cfg: dict[str, Any],
                              w: dict[str, float], cap: int) -> list[dict[str, Any]]:
    """用**同一套规则但禁止压缩**装包（X5 的对照）。

    实现方式是把 `DEFAULTS` 的 `compress.ratios` 临时改成只有 `1.0` ——
    于是 `best_compression` 永远返回「不该压」。
    """
    cfg2 = {**cfg, "compress": {**cfg["compress"], "ratios": [1.0]}}
    p = build_pack(kept, cfg2, w, capacity=cap)
    return p["pack"] if p["feasible"] else []
