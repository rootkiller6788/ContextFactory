"""闭环：`Execute → Evaluate → Update Policy ↺`（README 流水线的最后一条反馈边）。

搜的是 `utility` 的**权重向量** `w`（不是候选、不是预算）。
**选择口径（`score`）与评估口径（`task_hit`）不同** —— 这正是闭环有意义的唯一理由。

⚠️ 本项目**故意让闭环赢不多**（见附录 B 的「期望被推翻」）：
权重只有 4 维、且和必须为 1（3 个自由度），而 `task_hit` 与加权和的
相关性结构是**线性**的 ⇒ 探索空间几乎是凸的，随机搜索很快饱和。
如实报出「增益很小」比调参把它做大更有价值。
"""

from __future__ import annotations

from typing import Any, Sequence

from .pack import build_pack, evaluate_pack
from .rng import Rng
from .score import weights


def normalize(w: dict[str, float]) -> dict[str, float]:
    """把权重投影回单纯形（和 = 1）。**负数截断到 0**（负权重没有意义）。"""
    w2 = {k: max(0.0, float(v)) for k, v in w.items()}
    tot = sum(w2.values())
    if tot <= 0:
        n = len(w2) or 1
        return {k: 1.0 / n for k in w2}
    return {k: v / tot for k, v in w2.items()}


def perturb(w: dict[str, float], sigma: float, rng: Rng) -> dict[str, float]:
    """在重心周围抽一个权重向量（每个维度加高斯样的均匀抖动再归一）。"""
    return normalize({k: v + (rng.next_float() * 2 - 1) * sigma for k, v in w.items()})


def _eval_weights(w: dict[str, float], cands: Sequence[dict[str, Any]],
                  tasks: Sequence[Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """用一组权重选 pack，并用**评估口径**打分。"""
    pak = build_pack(cands, cfg, w)
    if not pak["feasible"]:
        return {"objective": float("-inf"), "pack": pak, "eval": None}
    ev = evaluate_pack(pak["pack"], tasks, cfg)
    # 目标 = 任务命中率（真值），**不是** utility_total（proxy）
    return {"objective": ev["mean_hit"], "pack": pak, "eval": ev}


def run_loop(cands: Sequence[dict[str, Any]], tasks: Sequence[Any],
             cfg: dict[str, Any]) -> dict[str, Any]:
    """跑闭环。每轮：在当前权重周围探 `n_probes` 组 → 取最优 → 朝它挪 `lr`。"""
    pol = cfg["policy"]
    rounds = int(pol["rounds"])
    lr = float(pol["lr"])
    sigma = float(pol["sigma"])
    n_probes = int(pol["n_probes"])
    rng_r = Rng(int(cfg["seed"])).fork("policy")

    # 每轮用**同一批任务**（否则「权重变好」混进「任务变简单」）
    n_t = min(len(tasks), int(pol["tasks_per_round"]))
    task_sub = list(tasks[:n_t])

    w0 = normalize(weights(cfg))
    cur = dict(w0)
    cur_res = _eval_weights(cur, cands, task_sub, cfg)

    trace: list[dict[str, Any]] = [{
        "round": 0,
        "w": {k: round(v, 6) for k, v in sorted(cur.items())},
        "objective": cur_res["objective"],
        "tokens_used": cur_res["pack"]["tokens_used"],
        "n": cur_res["pack"]["n"],
        "phase": "init",
    }]
    for r in range(1, rounds + 1):
        probes: list[dict[str, Any]] = []
        # 探针 0 是**当前权重自己** ⇒ 保底「不比现状差」
        for p in range(n_probes):
            wp = dict(cur) if p == 0 else perturb(cur, sigma, rng_r)
            res = _eval_weights(wp, cands, task_sub, cfg)
            probes.append({"w": wp, "objective": res["objective"], "pack": res["pack"],
                           "eval": res["eval"]})
        best = max(probes, key=lambda x: (x["objective"],
                                          tuple(-x["w"][k] for k in sorted(x["w"]))))
        # 朝最优挪 lr
        cur = normalize({k: cur[k] + lr * (best["w"][k] - cur[k]) for k in cur})
        cur_res = _eval_weights(cur, cands, task_sub, cfg)
        trace.append({
            "round": r,
            "w": {k: round(v, 6) for k, v in sorted(cur.items())},
            "objective": cur_res["objective"],
            "best_probe": best["objective"],
            "tokens_used": cur_res["pack"]["tokens_used"],
            "n": cur_res["pack"]["n"],
            "phase": "closed_loop",
        })
    final = trace[-1]["objective"]
    init = trace[0]["objective"]
    return {
        "w0": {k: round(v, 6) for k, v in sorted(w0.items())},
        "w_final": trace[-1]["w"],
        "objective_init": init,
        "objective_final": final,
        "improvement": round(final - init, 6),
        "improvement_rel": round((final - init) / init, 6) if init > 0 else 0.0,
        "n_rounds": rounds,
        "n_probes_total": rounds * n_probes,
        "trace": trace,
        "n_tasks_per_round": n_t,
    }
