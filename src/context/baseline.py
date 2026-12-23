"""基线：README §8 的验收基线 —— **按相关度排序取前 k 条**。

必须有三条，且**它们之间必须真的有差异**（否则「我们的方法更好」这句话
只是在跟一个稻草人比）：

- `relevance`   —— 按 `relevance` 降序；
- `freshness`   —— 按 `freshness` 降序；
- `recent_first` —— 按 `(source=history 优先, freshness)` 降序（朴素做法）。

⚠️ 基线也必须**满足同一个预算约束**（否则「更好」是拿超预算换来的）。
且基线**不受 `min_per_source` 约束** —— 那正是它们会输的原因之一，
也是本项目要如实报出来的机制。
"""

from __future__ import annotations

from typing import Any, Sequence

from .score import stage_utility, score


def _baseline_order(cands: Sequence[dict[str, Any]], mode: str) -> list[dict[str, Any]]:
    if mode == "relevance":
        return sorted(cands, key=lambda c: (-float(c["relevance"]), -float(c["freshness"]),
                                            c["cid"]))
    if mode == "freshness":
        return sorted(cands, key=lambda c: (-float(c["freshness"]), -float(c["relevance"]),
                                            c["cid"]))
    if mode == "recent_first":
        return sorted(cands, key=lambda c: (c["source"] != "history",
                                            -float(c["freshness"]),
                                            -float(c["relevance"]), c["cid"]))
    raise ValueError(f"未知的基线模式：{mode}")


def run_baseline(cands: Sequence[dict[str, Any]], mode: str, cfg: dict[str, Any],
                 w: dict[str, float] | None = None,
                 *, capacity: int | None = None) -> dict[str, Any]:
    """「排序 + 取到装不下为止」。**这是 README 明说要打败的基线。**"""
    b = cfg["budget"]
    cap = int(capacity if capacity is not None else b["tokens"] - b["reserved_tokens"])
    order = _baseline_order(cands, mode)
    pack: list[dict[str, Any]] = []
    used = 0
    for c in order:
        t = int(c["tokens"])
        if used + t <= cap:
            pack.append(c)
            used += t
    srcs = sorted({c["source"] for c in pack})
    return {
        "mode": mode,
        "pack": pack,
        "n": len(pack),
        "tokens_used": used,
        "capacity": cap,
        "source_coverage": len(srcs),
        "sources": srcs,
        "utility_total": round(sum(stage_utility(c, cfg, w) for c in pack), 6),
    }


def all_baselines(cands: Sequence[dict[str, Any]], cfg: dict[str, Any],
                  w: dict[str, float] | None = None,
                  *, capacity: int | None = None) -> dict[str, Any]:
    rows = [run_baseline(cands, m, cfg, w, capacity=capacity)
            for m in cfg["baselines"]["topk_modes"]]
    best = max(rows, key=lambda r: (r["utility_total"], r["mode"]))
    return {
        "rows": rows,
        "n_modes": len(rows),
        "best_mode": best["mode"],
        "best_utility": best["utility_total"],
        "best_coverage": best["source_coverage"],
    }
