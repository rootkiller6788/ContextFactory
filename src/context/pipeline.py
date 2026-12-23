"""流水线：把各段串起来，**只暴露产物字典**。

⚠️ **渲染器只吃产物字典，不吃运行期对象** —— 这是工作区铁律：
`report.render(products)` 一行不读世界/配置/真值，于是
`visualize` 能从 `out/` 重建报告，且「产物足以重造报告」成为一条可断言的不变量。

**两趟对抗**：一部分对抗用例依赖报告（比如「渲染器读了什么」），
必须在产物写盘之后才能跑 ⇒ `run_pipeline` 分两趟，第二趟的用例列在
`invariants.REPORT_DEPENDENT_CASES`。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from . import attribution as A
from . import baseline as B
from . import compress as C
from . import emit as E
from . import invariants as INV
from . import knapsack as K
from . import pareto as P
from . import policy as POL
from . import report as R
from . import visualize as V
from .config import protocol_digest
from .generate import candidate_cells, make_candidates, synth_tasks
from .pack import build_pack, evaluate_pack
from .score import (score, stage_utility, utility_accumulate, utility_of_pack,
                    utility_weighted, weights)
from .specs import load_sources, load_tasks


def _timed(store: dict[str, float], key: str, fn, *a, **kw):
    t0 = time.perf_counter()
    out = fn(*a, **kw)
    store[key] = time.perf_counter() - t0
    return out


def build_sources_and_tasks(cfg: dict[str, Any], root: Path) -> dict[str, Any]:
    sources = load_sources(cfg, root)
    tasks = load_tasks(cfg, root)
    return {
        "sources.json": {
            "n": len(sources),
            "rows": [{"name": s.name, "n_items": s.n_items,
                      "avg_latency_ms": s.avg_latency_ms,
                      "cost_per_1k_tokens": s.cost_per_1k_tokens,
                      "trust": cfg["source_trust"][s.name],
                      "kind_priority_keys": None,
                      "description": s.description} for s in sources],
        },
        "tasks.json": {
            "n": len(tasks),
            "rows": [{"task_id": t.task_id, "topic": t.topic,
                      "want_kind": t.want_kind, "need_tokens": t.need_tokens,
                      "ideal_relevance": t.ideal_relevance,
                      "ideal_freshness": t.ideal_freshness} for t in tasks],
        },
    }


def build_candidates(cfg: dict[str, Any], sources) -> dict[str, Any]:
    rows = make_candidates(cfg, sources, [])
    cells = candidate_cells(cfg)
    seen = {(c["cell"]["source"], c["cell"]["kind"], c["cell"]["relevance"],
             c["cell"]["freshness"], c["cell"]["length"]) for c in rows}
    by_source: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    by_len: dict[int, int] = {}
    for c in rows:
        by_source[c["source"]] = by_source.get(c["source"], 0) + 1
        by_kind[c["kind"]] = by_kind.get(c["kind"], 0) + 1
        by_len[c["tokens"]] = by_len.get(c["tokens"], 0) + 1
    return {
        "candidates.json": {
            "n": len(rows),
            "n_cells": len(cells),
            "n_cells_present": len(seen),
            "n_per_cell": len(rows) // len(cells) if cells else 0,
            "by_source": {k: by_source[k] for k in sorted(by_source)},
            "by_kind": {k: by_kind[k] for k in sorted(by_kind)},
            "by_tokens": {str(k): by_len[k] for k in sorted(by_len)},
            "tokens_min": min((c["tokens"] for c in rows), default=0),
            "tokens_max": max((c["tokens"] for c in rows), default=0),
            "tokens_total": sum(c["tokens"] for c in rows),
            "rows": rows,
        },
    }


def build_scored(cfg: dict[str, Any], cands: list[dict[str, Any]]) -> dict[str, Any]:
    w = weights(cfg)
    rows = []
    max_rel = 0.0
    for c in cands:
        ua = utility_weighted(c, cfg)
        ub = utility_accumulate(c, cfg)
        rel = abs(ua - ub) / max(abs(ua), 1e-12)
        max_rel = max(max_rel, rel)
        rows.append({**c, "utility": round(ua, 6), "utility_alt": round(ub, 6)})
    rows.sort(key=lambda c: c["cid"])
    us = sorted(c["utility"] for c in rows)
    return {
        "scored.json": {
            "n": len(rows),
            "weights": {k: round(v, 6) for k, v in sorted(w.items())},
            "utility_min": us[0] if us else 0.0,
            "utility_max": us[-1] if us else 0.0,
            "utility_mean": round(sum(us) / len(us), 6) if us else 0.0,
            "crosscheck_max_rel": max_rel,
            "rows": rows,
        },
    }


def build_dedup_conflict(cfg: dict[str, Any],
                         scored: list[dict[str, Any]]) -> dict[str, Any]:
    dd = C.dedup(scored, cfg)
    cf = C.resolve_conflicts(dd["kept"], cfg)
    return {
        "dedup.json": {
            "n_in": dd["n_in"], "n_kept": dd["n_kept"],
            "n_removed": dd["n_removed"],
            "removed": [{"cid": r["cid"], "dup_of": r["dup_of"],
                         "jaccard": r["jaccard"], "source": r["source"]}
                        for r in dd["removed"]],
        },
        "conflicts.json": {
            "n_in": cf["n_in"], "n_kept": cf["n_kept"],
            "n_conflicts": cf["n_conflicts"], "n_dropped": cf["n_dropped"],
            "rows": cf["rows"],
        },
        "_kept": cf["kept"],
    }


def build_pack_and_baselines(cfg: dict[str, Any], kept: list[dict[str, Any]],
                             tasks) -> dict[str, Any]:
    w = weights(cfg)
    pk = build_pack(kept, cfg, w)
    bl = B.all_baselines(kept, cfg, w)
    ev = evaluate_pack(pk["pack"], tasks, cfg) if pk["feasible"] else \
        {"n_tasks": 0, "mean_hit": 0.0, "per_task": []}
    cap = pk["capacity"]
    gain = pk["utility_total"] / bl["best_utility"] if bl["best_utility"] > 0 else 0.0
    util_rate = pk["tokens_used"] / cap if cap > 0 else 0.0
    return {
        "packs.json": {
            "**placeholder**": True,
            "pack": pk["pack"],
            "n": pk["n"],
            "tokens_used": pk["tokens_used"],
            "capacity": cap,
            "reserved_tokens": pk.get("reserved_tokens", 0),
            "feasible": pk["feasible"],
            "reason": pk["reason"],
            "sources": pk["sources"],
            "source_coverage": pk["source_coverage"],
            "utility_total": pk["utility_total"],
            "forced": pk["forced"],
            "chosen": pk["chosen"],
            "compress_log": pk["compress_log"],
            "n_compressed": pk.get("n_compressed", 0),
            "eval": ev,
            "budget_utilization": round(util_rate, 6),
            "gain_over_best_baseline": round(gain, 6),
            "_rows": [{"id": c["cid"], "utility": round(score(c, cfg, w), 6),
                       "tokens": int(c["tokens"]), "source": c["source"]}
                      for c in pk["pack"]],
        },
        "baselines.json": {k: v for k, v in bl.items() if k != "rows"} | {
            "rows": [{k: v for k, v in r.items() if k != "pack"} for r in bl["rows"]],
            "_packs": {r["mode"]: r["pack"] for r in bl["rows"]},
        },
        "_pk": pk, "_bl": bl,
    }


def build_compress(cfg: dict[str, Any], kept: list[dict[str, Any]],
                   pk: dict[str, Any]) -> dict[str, Any]:
    """压缩敏感性：把「这条能不能压、压了值不值」逐条算出来。

    ⚠️ 这是**归因**不是**主判据**（主判据是 `pack.json` 里真实入选的压缩条目）。
    这一节回答的是两个问题：① **可压缩面有多大**；② **预算砍一半会怎样**。
    """
    w = weights(cfg)
    cap = pk["capacity"]
    # ⚠️ **两个口径分开报**（这一节最容易混淆，必须写清楚）：
    # ① `candidates`：**能不能压** —— 每条候选经 `compression_of` 得到的**单一判据**
    #    （最佳压缩档、省下的 token、效用损失、性价比）。这是「可压缩面」。
    # ② `rows`：**压了放不放得下** —— 在**当前**容量下，压完超不超 ——
    #    这是敏感性分析，不是实际发生的事。
    # ③ `chosen`：**实际被选中的压缩版** —— 来自 `pk["compress_log"]`，
    #    即「原版与压缩版同台竞争、压缩版赢了」的那些。
    # 只报 ① 会让人以为 pack 里全是压过的；只报 ③ 就没有可压缩面的读数。
    candidates = []
    best_compressed_per_token = 0.0
    for c in kept:
        v = C.compression_of(c, cfg, w)
        if not v["compressible"]:
            continue
        eff_pt = (score(c, cfg, w) * (1.0 - float(cfg["compress"]["utility_discount"])
                                      * (1.0 - v["ratio"]))) / max(1, v["tokens"])
        best_compressed_per_token = max(best_compressed_per_token, eff_pt)
        candidates.append({
            "cid": c["cid"], "source": c["source"], "kind": c["kind"],
            "tokens_before": int(c["tokens"]), "tokens_after": v["tokens"],
            "ratio": v["ratio"], "tokens_saved": v["tokens_saved"],
            "utility_cost": v["utility_cost"], "efficiency": v["efficiency"],
            "utility_per_token": round(eff_pt, 8),
        })
    candidates.sort(key=lambda r: r["cid"])
    best_original_per_token = max(
        (score(c, cfg, w) / max(1, int(c["tokens"])) for c in kept), default=0.0)
    rows = []
    for c in kept:
        if int(c["tokens"]) < int(cfg["compress"]["min_tokens"]):
            continue
        for r in sorted(cfg["compress"]["ratios"]):
            if r >= 1.0:
                continue
            cc = C.compress_one(c, r, cfg, w)
            u_before = score(c, cfg, w)
            u_after = score(cc, cfg, w) * cc["utility_discount"]
            rows.append({
                "cid": c["cid"], "ratio": r,
                "tokens_before": int(c["tokens"]), "tokens_after": int(cc["tokens"]),
                "utility_before": round(u_before, 6),
                "utility_after": round(u_after, 6),
                "utility_loss": round(u_before - u_after, 6),
                "fits_after": int(cc["tokens"]) <= cap,
            })
    rows.sort(key=lambda r: (r["cid"], r["ratio"]))
    losses = [r["utility_loss"] for r in rows]
    chosen = [{k: v for k, v in e.items()} for e in pk["compress_log"]]
    by_id = {c["cid"]: c for c in pk["pack"]}
    for e in chosen:
        c = by_id.get(e["cid"])
        if c is not None:
            e["tokens_in_pack"] = int(c["tokens"])
            e["source"] = c["source"]
    effs = [r["efficiency"] for r in candidates if r["efficiency"] is not None]
    return {
        "compress.json": {
            # ⚠️ `n_rows` = **可压缩候选数**（不是「候选 × 档」的展开行数）。
            # 展开行数是 `n_sensitivity_rows` —— 两个数差 `len(ratios)-1` 倍，
            # 混用会让「可压缩面」看起来大好几十倍。
            "n_rows": len(candidates),
            "n_sensitivity_rows": len(rows),
            "n_compressed_in_pack": pk.get("n_compressed", 0),
            "n_fits_after_compress": sum(1 for r in rows if r["fits_after"]),
            "loss_min": round(min(losses), 6) if losses else 0.0,
            "loss_max": round(max(losses), 6) if losses else 0.0,
            "loss_mean": round(sum(losses) / len(losses), 6) if losses else 0.0,
            # ⚠️ `efficiency` 的量纲是 **token / 效用**（省下 1 token 的代价有多大），
            # 所以数值很大、且**长尾**（cost→0 时爆掉）。只报 `mean` 会被一条
            # 极端值拉飞（实测 mean 17394 vs median 1918）⇒ 一律报**中位数**，
            # 名字里也**不许**再叫 `eff_mean`（那会让人以为是效率分数）。
            "tokens_per_utility_cost_median":
                sorted(effs)[len(effs) // 2] if effs else 0.0,
            "tokens_per_utility_cost_min": min(effs) if effs else 0.0,
            "tokens_per_utility_cost_max": max(effs) if effs else 0.0,
            # ⚠️ **压缩被支配的量化证据**：压缩变体里**每 token 效用最高**的那个，
            # 仍低于**未压缩候选**里每 token 效用最高的那个。
            # ⇒ 背包永远优先用「本来就短的候选」，而不是「把长的压短」。
            # 这正是「压缩是净收益吗」的答案：在当前预算/损失模型下 —— **不是**。
            "best_compressed_utility_per_token": round(best_compressed_per_token, 8),
            "best_original_utility_per_token": round(best_original_per_token, 8),
            "compression_is_dominated": bool(
                best_compressed_per_token <= best_original_per_token),
            "ratios": list(cfg["compress"]["ratios"]),
            "discount": cfg["compress"]["utility_discount"],
            "min_tokens": cfg["compress"]["min_tokens"],
            "chosen": sorted(chosen, key=lambda e: e["cid"]),
            "candidates": candidates,
            "rows": rows,
        },
    }


def build_order(cfg: dict[str, Any], pk: dict[str, Any]) -> dict[str, Any]:
    """顺序（位置效应）：报出「首/中/尾」各段的效用分布。

    ⚠️ **这不是主判据**：位置效应是**建模**出来的，不是实测的。
    这一节只在报告里如实标注 `modeled: true`。
    """
    w = weights(cfg)
    pack = pk["pack"]
    n = len(pack)
    if n == 0:
        return {"order.json": {"n": 0, "modeled": True, "rows": [],
                               "position_mix": {}}}
    edge = max(1, int(round(n * float(cfg["order"]["edge_frac"]))))
    rows = []
    for i, c in enumerate(pack):
        if i < edge:
            seg = "head"
        elif i >= n - edge:
            seg = "tail"
        else:
            seg = "middle"
        rows.append({"pos": i, "cid": c["cid"], "seg": seg,
                     "utility": round(score(c, cfg, w), 6),
                     "tokens": int(c["tokens"])})
    mix: dict[str, dict[str, float]] = {}
    for seg in ("head", "middle", "tail"):
        seg_rows = [r for r in rows if r["seg"] == seg]
        mix[seg] = {
            "n": len(seg_rows),
            "mean_utility": round(sum(r["utility"] for r in seg_rows) / len(seg_rows), 6)
            if seg_rows else 0.0,
        }
    return {"order.json": {"n": n, "modeled": True, "edge": edge,
                           "rows": rows, "position_mix": mix}}


def build_policy(cfg: dict[str, Any], kept: list[dict[str, Any]], tasks) -> dict[str, Any]:
    loop = POL.run_loop(kept, tasks, cfg)
    return {"policy.json": loop}


def build_attribution(cfg: dict[str, Any], pk: dict[str, Any]) -> dict[str, Any]:
    w = weights(cfg)
    at = A.attribute(pk["pack"], cfg, w)
    return {"attribution.json": at}


def build_budget(cfg: dict[str, Any], pk: dict[str, Any],
                 kept: list[dict[str, Any]]) -> dict[str, Any]:
    """预算会计：**两道约束**各自的读数，以及边际收益曲线。

    ⚠️ `budget.json` 是本项目「约束是两道」这句话的落地点：
    ① 上界 `Σ tokens ≤ budget.tokens - reserved_tokens`（背包容量）；
    ② 下界 `min_per_source`（每来源至少一个名额）。
    只报 ① 会让 ② 变成一句口号；②在预算太小时会**不可行**，必须如实报出来。
    """
    w = weights(cfg)
    b = cfg["budget"]
    cap = pk["capacity"]
    # 边际收益：容量按 0.25× 递增到 4×，看效用与条数怎么长
    margins = []
    base_cap = max(1, cap)
    for mult in (0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0):
        c = max(1, int(base_cap * mult))
        p = build_pack(kept, cfg, w, capacity=c)
        margins.append({
            "capacity": c,
            "mult": mult,
            "feasible": p["feasible"],
            "reason": p["reason"],
            "n": p["n"],
            "tokens_used": p["tokens_used"],
            "utility_total": p["utility_total"],
            "source_coverage": p["source_coverage"],
            "utilization": round(p["tokens_used"] / c, 6) if c else 0.0,
        })
    feasible = [m for m in margins if m["feasible"]]
    first_infeasible = next((m["capacity"] for m in margins
                             if not m["feasible"]), None)
    return {"budget.json": {
        "declared_tokens": int(b["tokens"]),
        "reserved_tokens": int(b["reserved_tokens"]),
        "capacity": cap,
        "min_per_source": int(b["min_per_source"]),
        "upper_bound_slack": cap - pk["tokens_used"],
        "lower_bound_satisfied": pk["source_coverage"] >= len(cfg["axes"]["source"]),
        "n_forced_seats": len(pk["forced"]),
        "n_optional": len(pk["chosen"]),
        "smallest_infeasible_capacity": first_infeasible,
        "utility_per_1k_tokens": round(
            pk["utility_total"] / (pk["tokens_used"] / 1000.0), 6)
        if pk["tokens_used"] else 0.0,
        "marginal": margins,
        "n_marginal_feasible": len(feasible),
    }}


def build_matrix_frontier(cfg: dict[str, Any], kept: list[dict[str, Any]]) -> dict[str, Any]:
    """**设计轴扫描矩阵**：对 `budget × weights 扰动` 各来一个 pack。

    这是「扇出-收拢」里的收拢点：把「预算档 × 权重档」的 pack 放在一张表里，
    看 frontier 长什么样。
    """
    w0 = weights(cfg)
    budgets = [256, 512, 1024, 2048]
    rows = []
    for ratio in (0.0, 0.25, 0.5, 0.75, 1.0):
        # 权重扰动档：0 = 均匀，1 = 只用 relevance
        w = POL.normalize({k: (1 - ratio) / len(w0) + ratio * (1.0 if k == "relevance" else 0.0)
                           for k in w0})
        for b in budgets:
            cap = int(b * (1 - cfg["budget"]["reserved_tokens"] / cfg["budget"]["tokens"]))
            pk = build_pack(kept, cfg, w, capacity=cap)
            rows.append({
                "id": f"b{b}|wr{int(ratio*100):03d}",
                "budget": b,
                "capacity": cap,
                "w_relevance_share": round(w["relevance"], 6),
                "utility_total": pk["utility_total"],
                "tokens_used": pk["tokens_used"],
                "source_coverage": pk["source_coverage"],
                "n": pk["n"],
                "feasible": pk["feasible"],
                "budget_utilization": round(pk["tokens_used"] / cap, 6) if cap else 0.0,
            })
    rows.sort(key=lambda r: r["id"])
    fr = P.pareto_front(rows, cfg)
    return {
        "matrix.json": {
            "n": len(rows),
            "n_budgets": len(budgets),
            "n_weight_ratios": 5,
            "budgets": budgets,
            "rows": rows,
        },
        "frontier.json": {k: v for k, v in fr.items() if k != "front"} | {
            "rows": fr["front"],
        },
    }


def build_crosscheck(cfg: dict[str, Any], cands: list[dict[str, Any]],
                     kept: list[dict[str, Any]], pk: dict[str, Any]) -> dict[str, Any]:
    """三层互校（**这是本项目的「真值」那条线**）：

    ① **打分**：`utility_weighted` vs `utility_accumulate`；
    ② **背包**：`dp` vs `greedy` vs `bound`（`greedy ≤ dp ≤ bound` 必须成立）；
    ③ **打包**：`build_pack` 的效用 vs 从产物重算的效用。
    """
    w = weights(cfg)
    # ① 打分
    n_s, max_rel_s = 0, 0.0
    for c in cands:
        a, b = utility_weighted(c, cfg), utility_accumulate(c, cfg)
        r = abs(a - b) / max(abs(a), 1e-12)
        max_rel_s = max(max_rel_s, r)
        n_s += 1
    # ② 背包（三条实现，在一批**子背包**上逐条对质）
    krows = []
    bad = 0
    for trial in range(12):
        cap = 128 + trial * 97
        items = [(score(c, cfg, w), int(c["tokens"])) for c in kept[: 60 + trial * 7]]
        dp, _ = K.knapsack_dp(items, cap)
        gr, _ = K.knapsack_greedy(items, cap)
        bd = K.knapsack_bound(items, cap)
        ok = (gr <= dp + 1e-9) and (dp <= bd + 1e-9)
        if not ok:
            bad += 1
        krows.append({"capacity": cap, "n_items": len(items),
                      "dp": round(dp, 6), "greedy": round(gr, 6),
                      "bound": round(bd, 6),
                      "greedy_gap_rel": round((dp - gr) / dp, 8) if dp > 0 else 0.0,
                      "bound_gap_rel": round((bd - dp) / bd, 8) if bd > 0 else 0.0,
                      "ordered": ok})
    # ③ 打包
    u_recompute = round(utility_of_pack(pk["pack"], cfg, w), 6)
    pack_rel = abs(u_recompute - pk["utility_total"]) / max(abs(u_recompute), 1e-12)
    return {
        "crosscheck.json": {
            "score": {"n_checked": n_s, "max_rel_err": max_rel_s},
            "knapsack": {"n_checked": len(krows), "n_out_of_order": bad,
                         "rows": krows},
            "pack": {"recomputed": u_recompute,
                     "as_built": pk["utility_total"],
                     "rel_err": pack_rel},
            "all_agree": max_rel_s <= 1e-12 and bad == 0 and pack_rel <= 1e-12,
        },
    }


def build_acceptance(cfg: dict[str, Any], products: dict[str, Any]) -> dict[str, Any]:
    return {"acceptance.json": INV.run_acceptance(products, cfg)}


def build_expectations(cfg: dict[str, Any], products: dict[str, Any]) -> dict[str, Any]:
    from . import expectations as EXP
    return {"expectations.json": EXP.evaluate(products, cfg)}


def build_adversarial(cfg: dict[str, Any], products: dict[str, Any],
                      sources, tasks, *, only: set[str] | None = None,
                      exclude: set[str] | None = None,
                      merge: bool = False) -> dict[str, Any]:
    prev = products.get("adversarial.json")
    res = INV.run_adversarial(products, cfg, sources, tasks,
                              only=only, exclude=exclude)
    if merge and prev:
        res = INV.merge_adversarial(prev, res)
    return {"adversarial.json": res}


def summarize(cfg: dict[str, Any], products: dict[str, Any]) -> dict[str, Any]:
    cand = products["candidates.json"]
    pk = products["packs.json"]
    bl = products["baselines.json"]
    acc = products["acceptance.json"]
    # ⚠️ 第一版摘要跑在对抗层**之前** ⇒ 这两份可能还不存在。
    # 用 `{}` 兜底并让计数为 0，**不是**静默：下一行注释说明它是「占位」。
    adv = products.get("adversarial.json") or {"n_cases": 0, "n_held": 0,
                                               "n_violated": 0}
    exp = products["expectations.json"]
    dd = products["dedup.json"]
    cf = products["conflicts.json"]
    cp = products["compress.json"]
    fr = products["frontier.json"]
    cc = products["crosscheck.json"]
    pol = products["policy.json"]
    at = products["attribution.json"]
    mx = products["matrix.json"]
    bg = products["budget.json"]
    return {"summary.json": {
        "n_sources": products["sources.json"]["n"],
        "n_tasks": products["tasks.json"]["n"],
        "n_candidates": cand["n"],
        "n_cells": cand["n_cells"],
        "n_cells_present": cand["n_cells_present"],
        "matrix_gap": cand["n_cells"] - cand["n_cells_present"],
        "tokens_total": cand["tokens_total"],
        "budget_tokens": cfg["budget"]["tokens"],
        "capacity": pk["capacity"],
        "n_kept_dedup": dd["n_kept"],
        "n_dedup_removed": dd["n_removed"],
        "n_after_conflict": cf["n_kept"],
        "n_conflicts": cf["n_conflicts"],
        "n_pack": pk["n"],
        "tokens_used": pk["tokens_used"],
        "budget_utilization": pk["budget_utilization"],
        "utility_total": pk["utility_total"],
        "source_coverage": pk["source_coverage"],
        "gain_over_best_baseline": pk["gain_over_best_baseline"],
        "best_baseline": bl["best_mode"],
        "best_baseline_utility": bl["best_utility"],
        "n_compressed": cp["n_compressed_in_pack"],
        "n_compressible": cp["n_rows"],
        "n_compress_rows": cp["n_sensitivity_rows"],
        "mean_hit": pk["eval"]["mean_hit"],
        "policy_improvement": pol["improvement"],
        "policy_improvement_rel": pol["improvement_rel"],
        "max_attr_share": at["max_utility_share"],
        "n_frontier": fr["n_front"],
        "n_frontier_distinct": fr["n_front_distinct"],
        "n_matrix": mx["n"],
        "budget_slack": bg["upper_bound_slack"],
        "utility_per_1k_tokens": bg["utility_per_1k_tokens"],
        "crosscheck": cc,
        "acceptance": {"n": acc["n"], "n_passed": acc["n_passed"],
                       "n_failed": acc["n_failed"]},
        "adversarial": {"n_cases": adv["n_cases"], "n_held": adv["n_held"],
                        "n_violated": adv["n_violated"]},
        "expectations": {"n": exp["n"], "n_held": exp["n_held"],
                         "n_refuted": exp["n_refuted"],
                         "n_unmeasurable": exp["n_unmeasurable"]},
    }}


def run_pipeline(cfg: dict[str, Any], out_dir: str | Path, *, write: bool = True,
                 root: Path | None = None) -> Any:
    """跑完整流水线。返回一个**轻量运行对象**（`out_dir` + `products`）。"""
    root = root or Path(__file__).resolve().parents[2]
    out = Path(out_dir)
    if not out.is_absolute():
        out = (root / out).resolve()
    tim: dict[str, float] = {}

    products: dict[str, Any] = {}
    st = _timed(tim, "sources", build_sources_and_tasks, cfg, root)
    products.update(st)
    sources = load_sources(cfg, root)
    tasks = load_tasks(cfg, root)

    products.update(_timed(tim, "candidates", build_candidates, cfg, sources))
    cands = products["candidates.json"]["rows"]

    products.update(_timed(tim, "scored", build_scored, cfg, cands))
    scored = products["scored.json"]["rows"]

    dc = _timed(tim, "dedup_conflict", build_dedup_conflict, cfg, scored)
    kept = dc.pop("_kept")
    products.update(dc)

    pb = _timed(tim, "pack", build_pack_and_baselines, cfg, kept, tasks)
    pk, bl = pb.pop("_pk"), pb.pop("_bl")
    products.update(pb)

    products.update(_timed(tim, "compress", build_compress, cfg, kept, pk))
    products.update(_timed(tim, "order", build_order, cfg, pk))
    products.update(_timed(tim, "policy", build_policy, cfg, kept, tasks))
    products.update(_timed(tim, "attribution", build_attribution, cfg, pk))
    products.update(_timed(tim, "budget", build_budget, cfg, pk, kept))
    products.update(_timed(tim, "matrix", build_matrix_frontier, cfg, kept))
    products.update(_timed(tim, "crosscheck", build_crosscheck, cfg, cands, kept, pk))

    products["config.json"] = {"protocol_digest": protocol_digest(cfg),
                               "config": cfg}
    # ⚠️ 顺序是**有讲究的**（踩过）：
    # `expectations` 读 `frontier/matrix/crosscheck/policy/...` ⇒ 必须最后；
    # `acceptance` 读 `expectations`（有一条门槛是「期望条数 ≥ N」）⇒ 在它之后；
    # `adversarial` 读 `summary.json`（有用例核「摘要与各产物一致」）⇒
    # 摘要必须在它之前算出来，但摘要**依赖** acceptance/adversarial 的计数
    # ⇒ 这里先算一版「不带核对计数」的摘要，供对抗用例读，最后再覆写一次。
    products.update(_timed(tim, "expectations", build_expectations, cfg, products))
    products.update(_timed(tim, "acceptance", build_acceptance, cfg, products))

    # ⚠️ **两版摘要 / 两版版本清单**：
    # 对抗用例里有用例要核 `summary.json` 与 `version.json` 的**自洽性**
    # （`summary_counts_match_their_sources`、`version_digest_covers_every_declared_file`），
    # 所以这两份产物必须在对抗用例跑之前就存在。而它们又**依赖**对抗用例的计数
    # ⇒ 先算一版「给对抗层读的」，对抗跑完再覆写一版「最终的」。
    # ⚠️ 第一版**不带** version.json：它要求 19 份产物齐全，而对抗层还没跑
    # ⇒ 用 `None` 占位，让「没有 version.json」这件事在对抗层里是**显式**的
    # （用例会回一句「没有 version.json」，而不是崩在 `KeyError`）。
    products["version.json"] = None
    products.update(summarize(cfg, products))

    # 第一趟对抗（不含报告相关用例）
    products.update(_timed(tim, "adversarial", build_adversarial, cfg, products,
                           sources, tasks, exclude=INV.REPORT_DEPENDENT_CASES))

    products.update(summarize(cfg, products))
    # ① 给对抗层读的**临时**版本清单（第二趟对抗里的用例要读它）。
    #    ⚠️ 它**不是终稿** —— 第二趟对抗还会改 `adversarial.json`，而摘要依赖它
    #    ⇒ 终稿必须等这两份都定稿之后再算（见 `if write:` 块里的 ②）。
    #    ⚠️ 这里**曾经直接当成终稿写盘** ⇒ 版本号不覆盖盘上的
    #    `adversarial.json` / `summary.json`（附录 C.419）。
    products["version.json"] = E.version_manifest(products)

    if write:
        for name, obj in products.items():
            if obj is None:
                continue          # 占位（第一版的 version.json）
            E.write_product(out, name, obj)
        # 图（视图；不参与版本摘要）
        V.emit_all(products, out)
        # ⚠️ **报告必须在「第二趟对抗」之后写** —— 两趟的顺序见下：
        #   ① 第一趟对抗：跑**不依赖报告**的用例（报告还没生成）；
        #   ② 写一版 report（此时对抗计数**只是第一趟的**）；
        #   ③ 第二趟对抗：跑**依赖报告**的用例（要读盘上的 report.md）；
        #   ④ **重写** report —— 否则报告里印的对抗计数永远是第一趟的，
        #      与 `adversarial.json` 最终值不一致（盘上 report.md 会**恒定过期**）。
        # 这正是 `visualize`（从产物重渲染并逐位对比）能抓住的那类错：
        # 它不是「渲染器读了运行期对象」，而是**写的时机错了**。
        md, html = R.render(products)
        (out / "report.md").write_text(md, encoding="utf-8", newline="\n")
        (out / "report.html").write_text(html, encoding="utf-8", newline="\n")
        # 第二趟对抗（需要 `report.*` 已在盘上）
        adv2 = _timed(tim, "adversarial_report", build_adversarial, cfg, products,
                      sources, tasks, only=INV.REPORT_DEPENDENT_CASES,
                      merge=True)
        products.update(adv2)
        # ⚠️ 第二趟对抗改了 `adversarial.json`，而摘要**依赖它** ⇒ 摘要也要重算，
        #    并且要**回写内存**。原来这里只把新摘要写盘、不回写 `products`
        #    ⇒ 内存与盘上就此分叉：`products["summary.json"]` 停在第一趟的计数，
        #    盘上是全量（渲染器读内存 ⇒ 报告与盘上产物不同源）。
        products.update(summarize(cfg, products))
        # ② **终稿**版本清单：`adversarial.json` 与 `summary.json` 到这里才定稿，
        #    而这两份都在 `VERSIONED_FILES` 里 ⇒ 版本号只能在这里算。
        products["version.json"] = E.version_manifest(products)
        E.write_product(out, "adversarial.json", products["adversarial.json"])
        E.write_product(out, "summary.json", products["summary.json"])
        E.write_product(out, "version.json", products["version.json"])
        # ④ 用**最终**对抗结果重渲染报告（此时计数已是全量）
        md, html = R.render(products)
        (out / "report.md").write_text(md, encoding="utf-8", newline="\n")
        (out / "report.html").write_text(html, encoding="utf-8", newline="\n")

    products["timings.json"] = {"timings": {k: round(v, 6) for k, v in sorted(tim.items())},
                                "total_wall_s": round(sum(tim.values()), 6)}
    if write:
        E.write_product(out, "timings.json", products["timings.json"])

    class Run:
        def __init__(self, out_dir: Path, products: dict[str, Any]) -> None:
            self.out_dir = out_dir
            self.products = products

    return Run(out, products)
