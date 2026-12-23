"""门槛（可调）+ 对抗用例（不可调，**配置里没有阈值**）+ 报告相关用例（第二趟）。

两层必须分开命名：
| | 门槛 | 对抗用例 |
|---|---|---|
| 阈值 | 在 `config.acceptance` 里 | **配置里没有** |
| 可调 | 可以调松（达标线） | **不可调** |
| 红了说明 | 这次没达标 | **代码或产物自相矛盾** |
"""

from __future__ import annotations

import re
from typing import Any, Callable

#: 报告相关用例：必须在 `report.*` 写盘之后才能跑（第二趟）。
REPORT_DEPENDENT_CASES: frozenset[str] = frozenset({
    "report_is_a_pure_function_of_the_products",
    "report_mentions_every_declared_section",
    "report_numbers_match_the_products",
    "every_subcommand_help_declares_readwrite",
})

#: 对抗用例的输入集（**显式列出** —— 缺一个就说明这条用例没在真环境里跑过）。
ADVERSARIAL_INPUTS = (
    "sources.json", "tasks.json", "candidates.json", "scored.json",
    "dedup.json", "conflicts.json", "packs.json", "budget.json",
    "compress.json", "order.json", "policy.json", "attribution.json",
    "matrix.json", "frontier.json", "baselines.json", "crosscheck.json",
    "config.json",
)


# ----------------------------------------------------------------- 门槛
def run_acceptance(products: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    acc = cfg["acceptance"]

    def dig(path: str, default=None):
        cur: Any = products
        for part in path.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return default
        return cur

    checks: list[tuple[str, str, str, float, float]] = []

    def add(key: str, label: str, op: str, limit: float, observed: float) -> None:
        checks.append((key, label, op, float(limit), float(observed)))

    cand = products["candidates.json"]
    pk = products["packs.json"]
    bl = products["baselines.json"]
    dd = products["dedup.json"]
    cf = products["conflicts.json"]
    cp = products["compress.json"]
    fr = products["frontier.json"]
    cc = products["crosscheck.json"]
    pol = products["policy.json"]
    at = products["attribution.json"]
    exp = products.get("expectations.json", {})

    add("min_candidates", "候选总数", ">=", acc["min_candidates"], cand["n"])
    add("matrix_gap_max", "设计空间缺口（每格至少一条）", "<=",
        acc["matrix_gap_max"], cand["n_cells"] - cand["n_cells_present"])
    add("min_feasible", "去重+消解后还剩多少候选", ">=",
        acc["min_feasible"], cf["n_kept"])
    add("min_utility_gain_over_topk", "效用 / 最强基线", ">=",
        acc["min_utility_gain_over_topk"], pk["gain_over_best_baseline"])
    add("min_budget_utilization", "预算利用率下限", ">=",
        acc["min_budget_utilization"], pk["budget_utilization"])
    add("max_budget_utilization", "预算利用率上限（不许超）", "<=",
        acc["max_budget_utilization"], pk["budget_utilization"])
    add("min_sources_represented", "覆盖的来源数", ">=",
        acc["min_sources_represented"], pk["source_coverage"])
    add("min_compressed_candidates", "可压缩候选数", ">=",
        acc["min_compressed_candidates"], cp["n_rows"])
    # ⚠️ 这里**不**断言「包里有压缩条目」—— 那是一条**机制声称**，
    # 而实测（见 compress.json / 附录 B）是 **压缩被支配**：
    # 压缩变体里每 token 效用最高的那个（0.0215）**低于**未压缩候选里最高的（0.0344），
    # 因为 `score` 的长度折扣已经偏向短候选，压缩再叠加信息损失 ⇒ 永远不划算。
    # ⇒ 断言换成**「支配关系」这个可证伪的量**：`best_compressed_per_token <= best_original_per_token`。
    add("max_compressed_utility_per_token", "压缩变体的最高每-token 效用（应被原版支配）", "<=",
        acc["max_compressed_utility_per_token"], cp["best_compressed_utility_per_token"])
    add("min_dedup_removed", "去重删掉的候选数", ">=",
        acc["min_dedup_removed"], dd["n_removed"])
    add("min_conflicts_resolved", "消解的冲突数", ">=",
        acc["min_conflicts_resolved"], cf["n_conflicts"])
    add("min_pareto_points", "前沿点数（去重后）", ">=",
        acc["min_pareto_points"], fr["n_front_distinct"])
    add("max_knapsack_gap_rel", "DP 与分数上界的相对差", "<=",
        acc["max_knapsack_gap_rel"],
        max((r["bound_gap_rel"] for r in cc["knapsack"]["rows"]), default=0.0))
    add("min_knapsack_gap_value", "DP 不低于贪心的最小优势", ">=",
        acc["min_knapsack_gap_value"],
        min((r["dp"] - r["greedy"] for r in cc["knapsack"]["rows"]), default=0.0))
    add("min_policy_improvement", "闭环相对初始权重的增益", ">=",
        acc["min_policy_improvement"], pol["improvement"])
    add("min_attribution_share", "最大来源的效用份额", ">=",
        acc["min_attribution_share"], at["max_utility_share"])
    add("n_expectations_min", "期望条数", ">=",
        acc["n_expectations_min"], exp.get("n", 0))

    rows = []
    for key, label, op, limit, obs in checks:
        ok = (obs >= limit) if op == ">=" else (obs <= limit)
        rows.append({"key": key, "label": label, "op": op, "limit": limit,
                     "observed": obs, "passed": bool(ok)})
    n_pass = sum(1 for r in rows if r["passed"])
    return {"n": len(rows), "n_passed": n_pass, "n_failed": len(rows) - n_pass,
            "rows": rows}


# ----------------------------------------------------------------- 对抗
Case = Callable[[dict[str, Any], dict[str, Any], tuple, list], tuple[bool, str]]


def _c(name: str) -> Callable[[Case], Case]:
    def deco(fn: Case) -> Case:
        fn._case_name = name  # type: ignore[attr-defined]
        return fn
    return deco


def _all_candidates(products: dict[str, Any]) -> list[dict[str, Any]]:
    return products["candidates.json"]["rows"]


# ---- 配置层
@_c("config_round_trips_through_disk")
def _c1(p, cfg, specs, tasks):
    from .config import dump_config, load_config
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "c.json"
        dump_config(cfg, f)
        back = load_config(f, root=Path(td))
    ok = json_eq(back, cfg)
    return ok, "落盘再读回应当逐位相同" if ok else "配置往返丢东西了"


@_c("protocol_digest_is_stable")
def _c2(p, cfg, specs, tasks):
    import copy
    from .config import dump_config, load_config, protocol_digest
    import tempfile
    from pathlib import Path
    a = protocol_digest(copy.deepcopy(cfg))
    b = protocol_digest(copy.deepcopy(cfg))
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "c.json"
        dump_config(cfg, f)
        c = protocol_digest(load_config(f, root=Path(td)))
    ok = a == b == c
    return ok, f"{a} / {b} / {c}"


@_c("protocol_digest_changes_when_the_axes_change")
def _c3(p, cfg, specs, tasks):
    import copy
    from .config import protocol_digest
    a = protocol_digest(copy.deepcopy(cfg))
    c2 = copy.deepcopy(cfg)
    c2["axes"]["length"] = [x + 1 for x in c2["axes"]["length"]]
    b = protocol_digest(c2)
    ok = a != b
    return ok, "改轴必须改指纹" if ok else "改轴指纹不变 ⇒ 指纹没读配置"


@_c("axes_are_non_empty_and_have_no_duplicates")
def _c4(p, cfg, specs, tasks):
    ax = cfg["axes"]
    bad = [k for k in ax if not ax[k] or len(set(map(str, ax[k]))) != len(ax[k])]
    return not bad, f"空的/有重复的轴：{bad}"


@_c("every_source_axis_has_a_declared_trust")
def _c5(p, cfg, specs, tasks):
    extra = sorted(set(cfg["axes"]["source"]) - set(cfg["source_trust"]))
    return not extra, f"未声明 trust 的来源：{extra}"


@_c("every_kind_axis_has_a_declared_priority")
def _c6(p, cfg, specs, tasks):
    extra = sorted(set(cfg["axes"]["kind"]) - set(cfg["kind_priority"]))
    return not extra, f"未声明 priority 的类型：{extra}"


@_c("utility_weights_sum_to_one")
def _c7(p, cfg, specs, tasks):
    tot = sum(cfg["utility"].values())
    return abs(tot - 1.0) <= 1e-9, f"权重和 = {tot}"


@_c("no_stale_config_keys_on_disk")
def _c8(p, cfg, specs, tasks):
    from .config import DEFAULTS, no_stale_config_keys
    stale = no_stale_config_keys(cfg, DEFAULTS)
    return not stale, f"磁盘上多出来的键：{stale}"


@_c("every_acceptance_threshold_is_wired")
def _c9(p, cfg, specs, tasks):
    """门槛的键必须**真的被 `run_acceptance` 读到**。

    手法：`ast` 扫源码，确认每个键名以**字符串字面量**出现在那里。
    防的是「写好了门槛却没人读」—— 那与没有这条门槛在输出里完全一样。
    """
    import ast
    from pathlib import Path as _P
    src = (_P(__file__)).read_text(encoding="utf-8")
    tree = ast.parse(src)
    lits = {n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and not isinstance(n, ast.Expr)}
    missing = sorted(k for k in cfg["acceptance"] if k not in lits)
    return not missing, f"没被任何字面量引用的门槛键：{missing}"


# ---- 候选层
@_c("every_cell_has_at_least_one_candidate")
def _c10(p, cfg, specs, tasks):
    c = p["candidates.json"]
    ok = c["n_cells"] == c["n_cells_present"]
    return ok, f"{c['n_cells_present']}/{c['n_cells']} 格有候选"


@_c("candidates_have_unique_ids")
def _c11(p, cfg, specs, tasks):
    rows = _all_candidates(p)
    ids = [r["cid"] for r in rows]
    ok = len(set(ids)) == len(ids)
    return ok, f"{len(ids)} 条候选，{len(set(ids))} 个不同 id"


@_c("candidate_tokens_match_their_cell")
def _c12(p, cfg, specs, tasks):
    """候选的 `tokens` 必须落在它**格点**的抖动窗口内（档位轴没被噪声抹平）。"""
    bad = []
    for r in _all_candidates(p):
        base = r["cell"]["length"]
        lo, hi = base * 0.88 - 4, base * 1.12 + 4
        if not (lo <= r["tokens"] <= hi):
            bad.append((r["cid"], r["tokens"], base))
    return not bad, f"越出档位窗口的候选：{bad[:5]}"


@_c("candidate_dimensions_are_in_range")
def _c13(p, cfg, specs, tasks):
    bad = [r["cid"] for r in _all_candidates(p)
           if not (0 <= r["relevance"] <= 1 and 0 <= r["freshness"] <= 1
                   and r["tokens"] > 0 and 0 <= r["reliability"] <= 1)]
    return not bad, f"越界候选：{bad[:5]}"


@_c("candidate_reliability_matches_the_source_trust")
def _c14(p, cfg, specs, tasks):
    bad = [r["cid"] for r in _all_candidates(p)
           if abs(r["reliability"] - cfg["source_trust"][r["source"]]) > 1e-9]
    return not bad, f"可靠性对不上来源的候选：{bad[:5]}"


@_c("the_fanout_is_a_full_cartesian_product")
def _c15(p, cfg, specs, tasks):
    from .generate import candidate_cells
    cells = candidate_cells(cfg)
    expect = 1
    for k in ("source", "kind", "relevance", "freshness", "length"):
        expect *= len(cfg["axes"][k])
    ok = len(cells) == expect == p["candidates.json"]["n_cells"]
    return ok, f"笛卡尔积 {len(cells)}，应 {expect}"


# ---- 打分层
@_c("utility_implementations_agree")
def _c16(p, cfg, specs, tasks):
    rel = p["scored.json"]["crosscheck_max_rel"]
    return rel <= 1e-12, f"两条打分实现最大相对差 {rel:.3e}"


@_c("utility_is_monotone_in_each_dimension")
def _c17(p, cfg, specs, tasks):
    """四维**每一个**单独抬高，utility 都不许降。"""
    from copy import deepcopy
    from .score import utility_weighted
    base = {"cid": "x", "source": "rag", "kind": "fact", "topic": "t",
            "relevance": 0.5, "freshness": 0.5, "tokens": 100,
            "reliability": 0.5, "priority": 0.5}
    u0 = utility_weighted(base, cfg)
    bad = []
    for d in ("relevance", "freshness", "reliability", "priority"):
        c = deepcopy(base)
        c[d] = 0.9
        if utility_weighted(c, cfg) < u0 - 1e-12:
            bad.append(d)
    return not bad, f"抬高后效用反而降的维度：{bad}"


@_c("utility_decreases_with_tokens")
def _c18(p, cfg, specs, tasks):
    from .score import utility_weighted
    a = {"cid": "x", "source": "rag", "kind": "fact", "topic": "t",
         "relevance": 0.5, "freshness": 0.5, "tokens": 100,
         "reliability": 0.5, "priority": 0.5}
    b = {**a, "tokens": 1000}
    ok = utility_weighted(b, cfg) < utility_weighted(a, cfg)
    return ok, "token 多 ⇒ 效用应当更低（长度折扣）"


@_c("utility_is_in_the_unit_interval")
def _c19(p, cfg, specs, tasks):
    us = [r["utility"] for r in p["scored.json"]["rows"]]
    ok = all(0.0 <= u <= 1.0 for u in us)
    return ok, f"utility 范围 [{min(us):.4f}, {max(us):.4f}]"


@_c("scored_rows_are_sorted_and_cover_every_candidate")
def _c20(p, cfg, specs, tasks):
    s = p["scored.json"]["rows"]
    c = _all_candidates(p)
    ids_s = [r["cid"] for r in s]
    ok = (len(s) == len(c) and ids_s == sorted(ids_s)
          and set(ids_s) == {r["cid"] for r in c})
    return ok, f"{len(s)} 行 vs {len(c)} 候选"


# ---- 去重 / 冲突层
@_c("dedup_never_increases_the_candidate_count")
def _c21(p, cfg, specs, tasks):
    d = p["dedup.json"]
    ok = d["n_kept"] <= d["n_in"] and d["n_removed"] == d["n_in"] - d["n_kept"]
    return ok, f"{d['n_in']} → {d['n_kept']}（删 {d['n_removed']}）"


@_c("dedup_only_removes_within_the_same_source")
def _c22(p, cfg, specs, tasks):
    """**跨来源的相同签名是「多源佐证」，不是重复。**"""
    from .score import score as _s
    d = p["dedup.json"]
    removed = {r["cid"] for r in d["removed"]}
    by_id = {r["cid"]: r for r in p["scored.json"]["rows"]}
    bad = [r["cid"] for r in d["removed"]
           if by_id[r["cid"]]["source"] != by_id[r["dup_of"]]["source"]]
    return not bad, f"跨来源去重的：{bad[:5]}"


@_c("dedup_keeps_the_higher_utility_of_a_pair")
def _c23(p, cfg, specs, tasks):
    by_id = {r["cid"]: r for r in p["scored.json"]["rows"]}
    bad = [r["cid"] for r in p["dedup.json"]["removed"]
           if by_id[r["cid"]]["utility"] > by_id[r["dup_of"]]["utility"] + 1e-12]
    return not bad, f"删掉了一条效用更高的：{bad[:5]}"


@_c("conflicts_have_at_least_two_contenders")
def _c24(p, cfg, specs, tasks):
    bad = [r["topic"] for r in p["conflicts.json"]["rows"] if r["n_contenders"] < 2]
    return not bad, f"不足两个争者的「冲突」：{bad}"


@_c("conflict_rows_keep_only_the_best")
def _c25(p, cfg, specs, tasks):
    bad = []
    for r in p["conflicts.json"]["rows"]:
        us = [l["utility"] for l in r["losers"]]
        if us and max(us) > r["winner_utility"] + 1e-12:
            bad.append(r["topic"])
    return not bad, f"赢家不是效用最高的：{bad}"


@_c("conflict_drops_only_facts_in_shared_topics")
def _c26(p, cfg, specs, tasks):
    by_id = {r["cid"]: r for r in p["scored.json"]["rows"]}
    dropped = set()
    for r in p["conflicts.json"]["rows"]:
        dropped |= {l["cid"] for l in r["losers"]}
    bad = [cid for cid in dropped if by_id[cid]["kind"] != "fact"]
    return not bad, f"被当作冲突删掉但类型不是 fact 的：{bad[:5]}"


@_c("dedup_and_conflict_preserve_total_accounting")
def _c27(p, cfg, specs, tasks):
    c = p["candidates.json"]["n"]
    d = p["dedup.json"]
    cf = p["conflicts.json"]
    ok = (d["n_in"] == c and d["n_in"] - d["n_removed"] == d["n_kept"]
          and cf["n_in"] == d["n_kept"]
          and cf["n_in"] - cf["n_dropped"] == cf["n_kept"])
    return ok, f"候选 {c} → 去重后 {d['n_kept']} → 消解后 {cf['n_kept']}"


# ---- 背包 / 打包层
@_c("greedy_never_beats_dp")
def _c28(p, cfg, specs, tasks):
    bad = [r for r in p["crosscheck.json"]["knapsack"]["rows"]
           if r["greedy"] > r["dp"] + 1e-9]
    return not bad, f"贪心超过 DP 的：{len(bad)} 条"


@_c("dp_never_exceeds_the_fractional_bound")
def _c29(p, cfg, specs, tasks):
    bad = [r for r in p["crosscheck.json"]["knapsack"]["rows"]
           if r["dp"] > r["bound"] + 1e-9]
    return not bad, f"DP 超过上界的：{len(bad)} 条"


@_c("pack_never_exceeds_its_capacity")
def _c30(p, cfg, specs, tasks):
    pk = p["packs.json"]
    ok = pk["tokens_used"] <= pk["capacity"]
    return ok, f"用了 {pk['tokens_used']} / 容量 {pk['capacity']}"


@_c("pack_has_no_duplicate_candidates")
def _c31(p, cfg, specs, tasks):
    ids = [c["cid"] for c in p["packs.json"]["pack"]]
    ok = len(set(ids)) == len(ids)
    return ok, f"{len(ids)} 条，{len(set(ids))} 个不同 id"


@_c("pack_covers_every_source_at_least_once")
def _c32(p, cfg, specs, tasks):
    pk = p["packs.json"]
    declared = set(cfg["axes"]["source"])
    got = set(pk["sources"])
    ok = declared <= got
    return ok, f"覆盖 {sorted(got)}（声明 {sorted(declared)}）"


@_c("pack_utility_equals_the_sum_of_its_parts")
def _c33(p, cfg, specs, tasks):
    rel = p["crosscheck.json"]["pack"]["rel_err"]
    return rel <= 1e-12, f"重算相对差 {rel:.3e}"


@_c("every_packed_candidate_is_feasible_and_kept")
def _c34(p, cfg, specs, tasks):
    """pack 里的每一条都必须是「去重 + 消解冲突」之后**幸存**的候选。"""
    dropped = set()
    for r in p["conflicts.json"]["rows"]:
        dropped |= {l["cid"] for l in r["losers"]}
    removed = {r["cid"] for r in p["dedup.json"]["removed"]}
    bad = [c["cid"] for c in p["packs.json"]["pack"]
           if c["cid"] in dropped or c["cid"] in removed]
    return not bad, f"pack 里有被删掉的候选：{bad[:5]}"


@_c("baselines_respect_the_same_capacity")
def _c35(p, cfg, specs, tasks):
    pk = p["packs.json"]
    bad = [r["mode"] for r in p["baselines.json"]["rows"]
           if r["tokens_used"] > pk["capacity"]]
    return not bad, f"超预算的基线：{bad}"


@_c("baseline_modes_are_all_declared")
def _c36(p, cfg, specs, tasks):
    modes = {r["mode"] for r in p["baselines.json"]["rows"]}
    ok = modes == set(cfg["baselines"]["topk_modes"])
    return ok, f"跑了的 {sorted(modes)} vs 声明的 {sorted(cfg['baselines']['topk_modes'])}"


@_c("the_best_baseline_is_really_the_best")
def _c37(p, cfg, specs, tasks):
    rows = p["baselines.json"]["rows"]
    if not rows:
        return True, "没有基线"
    best = max(r["utility_total"] for r in rows)
    ok = abs(best - p["baselines.json"]["best_utility"]) <= 1e-9
    return ok, f"最高 {best} vs 报出的 {p['baselines.json']['best_utility']}"


@_c("the_gain_over_baseline_is_consistent")
def _c38(p, cfg, specs, tasks):
    """增益必须等于 `pack 效用 / 最强基线效用`。

    ⚠️ 容差按**写出口的舍入精度**取（两者都 round 到 6 位）——
    取 `1e-9` 会把「算对了」判成红（实测撞过）。
    """
    pk, bl = p["packs.json"], p["baselines.json"]
    if bl["best_utility"] <= 0:
        return True, "基线效用为 0，跳过"
    expect = pk["utility_total"] / bl["best_utility"]
    ok = abs(expect - pk["gain_over_best_baseline"]) <= 5e-7
    return ok, f"重算 {expect:.9f} vs 报出 {pk['gain_over_best_baseline']:.9f}"


@_c("budget_utilization_matches_tokens_over_capacity")
def _c39(p, cfg, specs, tasks):
    """利用率必须等于 `tokens_used / capacity`。

    ⚠️ 两边都是**产物里已经四舍五入过的值**（`budget_utilization` 是 6 位小数），
    所以容差要按**舍入精度**取（`5e-7`），不能取 `1e-9` —— 后者会把
    「两边算对了」判成红（实测撞过：重算 0.888393 vs 报出 0.888393 被判不等）。
    """
    pk = p["packs.json"]
    if pk["capacity"] <= 0:
        return True, "容量 0，跳过"
    expect = pk["tokens_used"] / pk["capacity"]
    ok = abs(expect - pk["budget_utilization"]) <= 5e-7
    return ok, f"重算 {expect:.9f} vs 报出 {pk['budget_utilization']:.9f}"


# ---- 压缩层
@_c("compression_reduces_tokens")
def _c40(p, cfg, specs, tasks):
    bad = [r["cid"] for r in p["compress.json"]["rows"]
           if r["tokens_after"] >= r["tokens_before"]]
    return not bad, f"压缩后没变短的：{bad[:5]}"


@_c("compression_never_increases_utility")
def _c41(p, cfg, specs, tasks):
    bad = [r["cid"] for r in p["compress.json"]["rows"]
           if r["utility_after"] > r["utility_before"] + 1e-12]
    return not bad, f"压缩反而提升效用的：{bad[:5]}"


@_c("compression_utility_loss_is_positive")
def _c42(p, cfg, specs, tasks):
    bad = [r["cid"] for r in p["compress.json"]["rows"]
           if r["utility_loss"] <= 0]
    return not bad, f"无损压缩（不该存在）：{bad[:5]}"


@_c("a_cheaper_ratio_never_keeps_more_tokens")
def _c43(p, cfg, specs, tasks):
    by: dict[str, list[dict]] = {}
    for r in p["compress.json"]["rows"]:
        by.setdefault(r["cid"], []).append(r)
    bad = []
    for cid, rs in by.items():
        rs = sorted(rs, key=lambda r: r["ratio"])
        for a, b in zip(rs, rs[1:]):
            if b["tokens_after"] < a["tokens_after"]:
                bad.append(cid)
                break
    return not bad, f"比率更高却更短的：{bad[:5]}"


# ---- 顺序层
@_c("order_is_a_permutation_of_the_pack")
def _c44(p, cfg, specs, tasks):
    pk = p["packs.json"]
    o = p["order.json"]
    a = sorted(c["cid"] for c in pk["pack"])
    b = sorted(r["cid"] for r in o["rows"])
    ok = a == b and o["n"] == pk["n"]
    return ok, f"顺序表 {len(o['rows'])} 条 vs pack {len(pk['pack'])} 条"


@_c("order_keeps_exactly_the_declared_edge_segments")
def _c45(p, cfg, specs, tasks):
    o = p["order.json"]
    if o["n"] == 0:
        return True, "空 pack"
    n_head = sum(1 for r in o["rows"] if r["seg"] == "head")
    ok = n_head == o["edge"]
    return ok, f"head 段 {n_head} 条 vs 声明 {o['edge']}"


@_c("order_respects_lost_in_the_middle")
def _c46(p, cfg, specs, tasks):
    """head/tail 的平均效用必须都 **不低于** middle（否则「两头强中间弱」没实现）。"""
    mix = p["order.json"]["position_mix"]
    if not mix or mix.get("middle", {}).get("n", 0) == 0:
        return True, "没有 middle 段可比较"
    m = mix["middle"]["mean_utility"]
    bad = [seg for seg in ("head", "tail")
           if mix[seg]["n"] > 0 and mix[seg]["mean_utility"] < m - 1e-12]
    return not bad, f"比 middle 还弱的段：{bad}"


# ---- 闭环 / 归因层
@_c("policy_weights_stay_on_the_simplex")
def _c47(p, cfg, specs, tasks):
    """闭环每一轮的权重都必须在单纯形上（非负、和为 1）。

    ⚠️ 容差必须收**两次舍入**：`run_loop` 把权重 round 到 6 位小数写进 trace，
    4 个分量的舍入误差最多叠加 `2e-6`。取 `1e-6` 会把「算子对了」判成红
    （实测第 6 轮 1.000001 被判越界）。⇒ 容差要**从写出口的精度推**，
    不能拍一个「看起来很小」的数。
    """
    tol = 1e-5          # 4 个分量 × round(6) ⇒ 最坏 2e-6，留 5× 余量
    bad = []
    for t in p["policy.json"]["trace"]:
        tot = sum(t["w"].values())
        if abs(tot - 1.0) > tol or any(v < -1e-9 for v in t["w"].values()):
            bad.append((t["round"], round(tot, 9)))
    return not bad, f"越出单纯形的轮次：{bad}"


@_c("policy_trace_is_monotone_in_the_objective")
def _c48(p, cfg, specs, tasks):
    """闭环的**已提交**目标值不许下降（探针可以差，提交的点必须不差）。"""
    tr = p["policy.json"]["trace"]
    bad = [b["round"] for a, b in zip(tr, tr[1:])
           if b["objective"] < a["objective"] - 1e-12 and b["phase"] == "closed_loop"]
    return not bad, f"目标下降的轮次：{bad}"


@_c("policy_improvement_is_consistent")
def _c49(p, cfg, specs, tasks):
    pol = p["policy.json"]
    exp = pol["objective_final"] - pol["objective_init"]
    ok = abs(exp - pol["improvement"]) <= 1e-9
    return ok, f"重算 {exp:.6f} vs 报出 {pol['improvement']:.6f}"


@_c("attribution_shares_sum_to_one")
def _c50(p, cfg, specs, tasks):
    at = p["attribution.json"]
    s_u = sum(r["utility_share"] for r in at["rows"])
    s_t = sum(r["token_share"] for r in at["rows"])
    ok = abs(s_u - 1.0) <= 1e-6 and abs(s_t - 1.0) <= 1e-6
    return ok, f"效用份额和 {s_u:.6f}；token 份额和 {s_t:.6f}"


@_c("attribution_totals_match_the_pack")
def _c51(p, cfg, specs, tasks):
    at, pk = p["attribution.json"], p["packs.json"]
    ok = (abs(at["utility_total"] - pk["utility_total"]) <= 1e-6
          and at["tokens_total"] == pk["tokens_used"])
    return ok, f"归因 {at['tokens_total']} tok vs pack {pk['tokens_used']} tok"


@_c("attribution_covers_exactly_the_pack_sources")
def _c52(p, cfg, specs, tasks):
    at, pk = p["attribution.json"], p["packs.json"]
    ok = sorted(r["source"] for r in at["rows"]) == sorted(pk["sources"])
    return ok, f"归因 {sorted(r['source'] for r in at['rows'])} vs pack {sorted(pk['sources'])}"


# ---- 矩阵 / 前沿层
@_c("matrix_frontier_contains_no_dominated_point")
def _c53(p, cfg, specs, tasks):
    from .pareto import dominates, _vector_of
    fr = p["frontier.json"]
    objs = cfg["objectives"]
    bad = []
    allrows = [_vector_of(r, objs) for r in p["matrix.json"]["rows"]]
    for r in fr["rows"]:
        a = _vector_of(r, objs)
        if any(dominates(b, a, objs) for b in allrows):
            bad.append(r["id"])
    return not bad, f"前沿里被支配的点：{bad[:5]}"


@_c("matrix_every_row_is_feasible_or_flagged")
def _c54(p, cfg, specs, tasks):
    bad = [r["id"] for r in p["matrix.json"]["rows"]
           if not r["feasible"] and r["n"] == 0]
    return not bad, f"不可行且为空的格：{bad[:5]}"


@_c("frontier_counts_are_consistent")
def _c55(p, cfg, specs, tasks):
    fr = p["frontier.json"]
    ok = (fr["n_front"] == len(fr["rows"]) and fr["n_total"] >= fr["n_front"]
          and fr["n_front_distinct"] <= fr["n_front"])
    return ok, f"n_total {fr['n_total']} ≥ n_front {fr['n_front']} ≥ distinct {fr['n_front_distinct']}"


# ---- 摘要 / 版本层
@_c("version_digest_covers_every_declared_file")
def _c56(p, cfg, specs, tasks):
    from .emit import VERSIONED_FILES
    v = p.get("version.json")
    if v is None:
        # 第一趟（对抗层自己跑时）版本清单是占位的 —— **不要**用「缺文件」
        # 去报它，那会把「还没轮到」误报成「漏了」。
        return True, "第一趟（版本清单还没算，占位 None）"
    missing = [n for n in VERSIONED_FILES if n not in v["versioned_files"]]
    return not missing, f"版本摘要漏掉的产物：{missing}"


@_c("no_undeclared_time_key_in_the_versioned_products")
def _c57(p, cfg, specs, tasks):
    """产物里不许出现**未声明**的时间键。

    ⚠️ 白名单必须同时收**时间**（`_ms`/`_s`/`_seconds`）与**速率**（`_per_s`）——
    `_s` 后缀对 `tokens_per_s` 是**多义**的，只收前者会去咬吞吐读数（那是目标轴，
    不是失真）。口径层产物（`config.json` / `sources.json`）里的时间键是**参数**
    （延迟、开销），整体豁免。

    ⚠️ `timings.json` **整体豁免** —— 它**就是**耗时产物（`VERSIONED_FILES` 里
    明确排除的那一类），逐键白名单没有意义：它里面出现任何时间键都是**定义**，
    不是漏网。反过来说，如果白名单只收具体键名，那么**每次**给 timings 加一个
    新阶段就会红一次 —— 那种红会把「真的混进了未声明的时间读数」这条信号淹掉。
    """
    exempt = {"config.json", "sources.json", "timings.json"}
    time_pat = re.compile(r"(^|_)(ms|us|seconds|sec|s|ms_total)$")
    #: 显式点名的时间类**参数**（不是读数）。用全名是为了让「新出现的 `_ms` 键」
    #: 仍然会被抓住 —— 后缀白名单会让它静默通过。
    allowed = {"avg_latency_ms", "latency_ms"}
    bad = []
    for name, doc in p.items():
        if name in exempt:
            continue
        for path, key in _walk_keys(doc):
            k = key.lower()
            if k in allowed:
                continue
            if time_pat.search(k) and "per_s" not in k:
                bad.append(f"{name}:{path}.{key}")
    return not bad, f"未声明的时间键：{sorted(set(bad))[:5]}"


@_c("summary_counts_match_their_sources")
def _c58(p, cfg, specs, tasks):
    s = p["summary.json"]
    ok = (s["n_candidates"] == p["candidates.json"]["n"]
          and s["n_pack"] == p["packs.json"]["n"]
          and s["budget_utilization"] == p["packs.json"]["budget_utilization"]
          and s["n_kept_dedup"] == p["dedup.json"]["n_kept"]
          and s["n_after_conflict"] == p["conflicts.json"]["n_kept"])
    return ok, "摘要与各产物的计数必须一致"


@_c("summary_reports_the_acceptance_and_adversarial_counts")
def _c59(p, cfg, specs, tasks):
    s = p["summary.json"]
    adv = p.get("adversarial.json")
    if adv is None:
        return True, "第一趟（对抗层自己还没落盘）"
    ok = (s["acceptance"]["n"] == p["acceptance.json"]["n"]
          and s["adversarial"]["n_cases"] == adv["n_cases"])
    return ok, "摘要里的计数必须与产物一致"


@_c("adversarial_cases_all_ran_with_their_inputs_present")
def _c60(p, cfg, specs, tasks):
    """对抗层必须**声明它读到了哪些输入**，且声明与 `ADVERSARIAL_INPUTS` 对得上。

    ⚠️ 第一趟（对抗层自己）跑的时候 `adversarial.json` 还没生成 ⇒
    这条用例在第一趟里**必然**看不到它。所以判据是
    「除了自己之外的输入都齐了」，并把这一点**显式写出来**
    —— 而不是让 `KeyError` 把它变成一个红。
    """
    adv = p.get("adversarial.json")
    if adv is None:
        return True, "第一趟（对抗层自己还没落盘）—— 这条在第二趟里才有内容"
    have = set(adv.get("inputs_present", []))
    required = [n for n in ADVERSARIAL_INPUTS if n != "adversarial.json"]
    missing = [n for n in required if n not in have]
    return not missing, f"对抗层缺这些输入：{missing}"


@_c("expectations_have_unique_ids")
def _c61(p, cfg, specs, tasks):
    exp = p.get("expectations.json")
    if not exp:
        return True, "期望产物还没生成（第一趟）"
    ids = [r["id"] for r in exp["rows"]]
    ok = len(set(ids)) == len(ids)
    return ok, f"{len(ids)} 条期望，{len(set(ids))} 个 id"


@_c("expectations_counts_add_up")
def _c62(p, cfg, specs, tasks):
    exp = p.get("expectations.json")
    if not exp:
        return True, "期望产物还没生成（第一趟）"
    ok = exp["n_held"] + exp["n_refuted"] + exp["n_unmeasurable"] == exp["n"] == len(exp["rows"])
    return ok, f"{exp['n_held']}+{exp['n_refuted']}+{exp['n_unmeasurable']} vs {exp['n']}"


# ---- 报告相关（第二趟）
@_c("report_is_a_pure_function_of_the_products")
def _c63(p, cfg, specs, tasks):
    """**渲染器只许吃产物字典** —— 给它同一份产物必得同一份报告。"""
    from . import report as R
    md1, h1 = R.render(p)
    md2, h2 = R.render(p)
    ok = md1 == md2 and h1 == h2
    return ok, "同一份产物两次渲染必须逐位相同"


@_c("report_mentions_every_declared_section")
def _c64(p, cfg, specs, tasks):
    from . import report as R
    md, _ = R.render(p)
    missing = [s for s in R.SECTIONS if s not in md]
    return not missing, f"报告缺这些小节的标题：{missing}"


@_c("report_numbers_match_the_products")
def _c65(p, cfg, specs, tasks):
    """报告里的**关键数字**必须能从产物现取（不许硬编码）。"""
    from . import report as R
    md, _ = R.render(p)
    s = p["summary.json"]
    needles = [f"{s['n_candidates']}", f"{s['capacity']}",
               f"{s['tokens_used']}"]
    missing = [x for x in needles if x not in md]
    # 允许千分位逗号写法
    if missing:
        alt = [x for x in missing if any(f"{int(x):,}" in md for x in [x])]
        missing = [x for x in missing if x not in alt]
    return not missing, f"报告里没出现的产物数字：{missing}"


@_c("every_subcommand_help_declares_readwrite")
def _c66(p, cfg, specs, tasks):
    """每个子命令的 `--help` 里必须**恰好出现一个**显式标记 `会写盘`/`只读`。

    ⚠️ **这条外部脚本核不出来**（`check_readme.py` 是拿 `--help` 去核 README，
    两边一起缺标记就等于两边一起漂移）⇒ 必须在流水线里另钉一条。
    """
    import subprocess
    import sys
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path as _P
    root = _P(__file__).resolve().parents[2]
    cmds = ["run", "check", "visualize", "verify", "show", "dump-config"]

    def _help(cmd: str):
        return subprocess.run([sys.executable, "main.py", cmd, "--help"],
                              cwd=root, capture_output=True, text=True,
                              encoding="utf-8")

    # 6 个子进程互相独立，并发跑（结果仍按 `cmds` 顺序取）：
    # 串行时每个 Python 启动约 0.1s，这一条用例就成了整个对抗层的一半耗时。
    with ThreadPoolExecutor(max_workers=len(cmds)) as pool:
        procs = list(pool.map(_help, cmds))
    bad = []
    for cmd, proc in zip(cmds, procs):
        if proc.returncode != 0:
            bad.append(f"{cmd}:rc={proc.returncode}")
            continue
        lines = [ln.strip() for ln in proc.stdout.splitlines()]
        i = next((k for k, ln in enumerate(lines) if ln.startswith("usage:")), 0)
        while i < len(lines) and lines[i]:
            i += 1
        start = i + 1
        end = next((k for k, ln in enumerate(lines)
                    if k >= start and ln.startswith("options:")), len(lines))
        desc = " ".join(ln for ln in lines[start:end] if ln)
        n = ("会写盘" in desc) + ("只读" in desc)
        if n != 1:
            bad.append(f"{cmd}:{n}个标记")
    return not bad, f"标记不符的子命令：{bad}"


# ----------------------------------------------------------------- 执行器
_CASES: list[tuple[str, Case]] = []


def _register() -> None:
    if _CASES:
        return
    g = dict(globals())
    for v in g.values():
        n = getattr(v, "_case_name", None)
        if n and callable(v):
            _CASES.append((n, v))
    _CASES.sort(key=lambda x: x[0])


def _walk_keys(node, prefix=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield prefix, k
            yield from _walk_keys(v, f"{prefix}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk_keys(v, f"{prefix}[{i}]")


def json_eq(a: Any, b: Any) -> bool:
    import json
    return json.dumps(a, sort_keys=True, ensure_ascii=False) == \
        json.dumps(b, sort_keys=True, ensure_ascii=False)


def run_adversarial(products: dict[str, Any], cfg: dict[str, Any], sources, tasks,
                    *, only: set[str] | None = None,
                    exclude: set[str] | None = None) -> dict[str, Any]:
    _register()
    present = sorted(n for n in ADVERSARIAL_INPUTS if n in products)
    cases = []
    for name, fn in _CASES:
        if only is not None and name not in only:
            continue
        if exclude is not None and name in exclude:
            continue
        try:
            held, detail = fn(products, cfg, (sources, tasks), [])
        except Exception as e:                       # ⚠️ 用例自己抛异常也算失败
            held, detail = False, f"用例抛异常：{type(e).__name__}: {e}"
        cases.append({"name": name, "held": bool(held), "detail": str(detail)[:400]})
    n_held = sum(1 for c in cases if c["held"])
    return {"n_cases": len(cases), "n_held": n_held,
            "n_violated": len(cases) - n_held,
            "inputs_present": present, "cases": cases}


def merge_adversarial(prev: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """把第二趟的用例合并进第一趟的结论（按名字去重，新的覆盖旧的）。"""
    by = {c["name"]: c for c in prev["cases"]}
    for c in new["cases"]:
        by[c["name"]] = c
    cases = [by[k] for k in sorted(by)]
    n_held = sum(1 for c in cases if c["held"])
    inputs = sorted(set(prev.get("inputs_present", [])) | set(new.get("inputs_present", [])))
    return {"n_cases": len(cases), "n_held": n_held,
            "n_violated": len(cases) - n_held,
            "inputs_present": inputs, "cases": cases}
