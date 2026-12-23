"""报告渲染：**纯函数，只吃「产物字典」**。

⚠️ 这是工作区铁律里最贵的一条：

```
report.render(products) -> (markdown, html)
```

一行不读世界 / 配置 / 真值 / 运行期对象。买到两样东西：
① `visualize` 能从 `out/` 重建报告（不必重跑流水线）；
② 「**产物足以重造报告**」成为一条**可断言的不变量**
   （`report_is_a_pure_function_of_the_products`：同一份产物两次渲染逐位相同）。

⚠️ **报告里的每个数字都必须从产物现取**，不许硬编码。
报告是唯一**无法从内部**发现自己错了的产物 —— 代码错了会崩，
指标错了会被对抗用例抓到，但报告里一个硬编码的数字错了，
读者看不出任何异常：它量级合理、格式正常、和上下文自洽。
而改一次配置，那个数字就变成谎话。

⚠️ `report` **不引用 `adversarial.json` 的用例结论**，只列**用例名**。
理由：有一条对抗用例（`report_mentions_every_declared_section`）要读
报告本身，两者若互为前提，顺序上无解。破法是报告只依赖**数据类产物**。
"""

from __future__ import annotations

from typing import Any

#: 报告必须出现的**小节标题**（对抗用例逐条核）。
SECTIONS: tuple[str, ...] = (
    "## 1. 规模",
    "## 2. 预算与打包",
    "## 3. 与基线对比",
    "## 4. 去重 / 冲突 / 压缩",
    "## 5. 顺序与位置效应",
    "## 6. 闭环（搜权重）",
    "## 7. 归因",
    "## 8. 设计空间扫描与前沿",
    "## 9. 三层互校",
    "## 10. 门槛与对抗用例",
    "## 11. 设计期望 vs 实测",
)


def _f(v: Any, fmt: str = ".4f") -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "Y" if v else "n"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return format(v, fmt)
    return str(v)


def _thousands(n: Any) -> str:
    return f"{int(n):,}" if isinstance(n, (int, float)) else str(n)


def _table(headers: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(headers) + " |",
           "| " + " | ".join("---" for _ in headers) + " |"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return out


def render(products: dict[str, Any]) -> tuple[str, str]:
    """`products` → `(markdown, html)`。**纯函数**。"""
    L: list[str] = []
    s = products["summary.json"]
    acc = products["acceptance.json"]
    adv = products["adversarial.json"]
    exp = products["expectations.json"]
    pk = products["packs.json"]
    bl = products["baselines.json"]
    dd = products["dedup.json"]
    cf = products["conflicts.json"]
    cp = products["compress.json"]
    o = products["order.json"]
    pol = products["policy.json"]
    at = products["attribution.json"]
    mx = products["matrix.json"]
    fr = products["frontier.json"]
    cc = products["crosscheck.json"]
    cand = products["candidates.json"]
    cfgdoc = products["config.json"]

    L.append("# ContextFactory —— 本次运行报告")
    L.append("")
    L.append(f"> 配置指纹 `{cfgdoc['protocol_digest']}`；"
             f"候选空间 {cand['n_cells']} 格 × 每格 {cand['n_per_cell']} 条。")
    L.append("")

    # ---- 1. 规模 -------------------------------------------------------
    L.append(SECTIONS[0])
    L.append("")
    L += _table(["项", "值"], [
        ["来源数", _f(s["n_sources"])],
        ["任务数", _f(s["n_tasks"])],
        ["候选总数", _thousands(s["n_candidates"])],
        ["设计空间格数", _thousands(s["n_cells"])],
        ["有候选的格数", _thousands(s["n_cells_present"])],
        ["设计空间缺口", _f(s["matrix_gap"])],
        ["候选 token 总量", _thousands(s["tokens_total"])],
        ["（同一口径）" + "候选 token 总量 / 预算",
         _f(s["tokens_total"] / s["budget_tokens"], ".1f") + "×"],
    ])
    L.append("")

    # ---- 2. 预算与打包 -------------------------------------------------
    L.append(SECTIONS[1])
    L.append("")
    L += _table(["项", "值"], [
        ["预算 tokens", _f(s["budget_tokens"])],
        ["容量（扣掉 reserved）", _f(s["capacity"])],
        ["入选条数", _f(s["n_pack"])],
        ["实际用量", _f(s["tokens_used"])],
        ["预算利用率", _f(s["budget_utilization"])],
        ["覆盖来源数", _f(s["source_coverage"])],
        ["pack 总效用", _f(s["utility_total"])],
        ["平均任务命中率", _f(s["mean_hit"])],
        ["可行", "Y" if pk["feasible"] else f"n（{pk['reason']}）"],
    ])
    L.append("")
    if pk["pack"]:
        u_by_id = {r["cid"]: r["utility"] for r in products["scored.json"]["rows"]}
        L.append("入选候选（按最终顺序，**前 12 条**）：")
        L.append("")
        L += _table(
            ["#", "cid", "来源", "类型", "tokens", "效用"],
            [[str(i), c["cid"], c["source"], c["kind"], str(c["tokens"]),
              _f(u_by_id.get(c["cid"], 0.0))]
             for i, c in enumerate(pk["pack"][:12])])
        L.append("")

    # ---- 3. 与基线对比 -------------------------------------------------
    L.append(SECTIONS[2])
    L.append("")
    L += _table(["基线", "条数", "tokens", "覆盖来源", "总效用"],
                [[r["mode"], str(r["n"]), str(r["tokens_used"]),
                  str(r["source_coverage"]), _f(r["utility_total"])]
                 for r in bl["rows"]]
                + [["**本方法（DP 背包）**", str(pk["n"]), str(pk["tokens_used"]),
                    str(pk["source_coverage"]), _f(pk["utility_total"])]])
    L.append("")
    L.append(f"最强基线 `{s['best_baseline']}` 效用 {_f(s['best_baseline_utility'])}；"
             f"本方法 / 最强基线 = **{_f(s['gain_over_best_baseline'])}×**。")
    L.append("")

    # ---- 4. 去重 / 冲突 / 压缩 -----------------------------------------
    L.append(SECTIONS[3])
    L.append("")
    L += _table(["阶段", "入", "出", "删/改"], [
        ["去重（同来源内）", _f(dd["n_in"]), _f(dd["n_kept"]),
         f"-{dd['n_removed']}"],
        ["冲突消解（同 topic 的 fact）", _f(cf["n_in"]), _f(cf["n_kept"]),
         f"-{cf['n_dropped']}（{cf['n_conflicts']} 个 topic）"],
        ["压缩（pack 内触发）", _f(cp["n_rows"]), _f(cp["n_fits_after_compress"]),
         f"打折 {_f(cp['discount'], '.2f')}"],
    ])
    L.append("")
    L.append(f"压缩会计：对 {cp['n_rows']} 条候选 × 各压缩档算过，"
             f"效用损失区间 [{_f(cp['loss_min'], '.6f')}, {_f(cp['loss_max'], '.6f')}]；"
             f"pack 里实际压缩了 {cp['n_compressed_in_pack']} 条。")
    L.append("")
    L.append("⚠️ **顺序是空间的一部分**：`dedup → conflict → select → compress`。"
             "先压缩再去重会让「重复」在压缩后变得不可识别。")
    L.append("")

    # ---- 5. 顺序与位置效应 ---------------------------------------------
    L.append(SECTIONS[4])
    L.append("")
    if o.get("n", 0) == 0:
        L.append("（空 pack）")
    else:
        L += _table(["段", "条数", "平均效用"],
                    [[seg, _f(o["position_mix"][seg]["n"]),
                      _f(o["position_mix"][seg]["mean_utility"])]
                     for seg in ("head", "middle", "tail")])
        L.append("")
        L.append(f"头尾各 {o['edge']} 条（`edge_frac={_f(products['config.json']['config']['order']['edge_frac'], '.2f')}`）。"
                 "⚠️ 这是**建模**出来的位置效应（`modeled: true`），不是实测。")
    L.append("")

    # ---- 6. 闭环 -------------------------------------------------------
    L.append(SECTIONS[5])
    L.append("")
    L.append(f"轮数 {pol['n_rounds']}，每轮探 {pol['n_probes_total'] // max(1, pol['n_rounds'])} 组权重，"
             f"每轮评估 {pol['n_tasks_per_round']} 个任务。")
    L.append("")
    L += _table(["轮", "目标（任务命中）", "tokens", "条数", "阶段"],
                [[f"{t['round']}", _f(t["objective"]), f"{t['tokens_used']}",
                  f"{t['n']}", t["phase"]] for t in pol["trace"]])
    L.append("")
    L.append(f"**增益 {pol['improvement']:+.6f}（相对 {pol['improvement_rel']:+.4f}）** —— "
             f"权重只有 4 维且和为 1（3 个自由度），探索空间近似凸 ⇒ "
             f"如实报「赢不多」比调参做大更有价值。")
    L.append("")

    # ---- 7. 归因 -------------------------------------------------------
    L.append(SECTIONS[6])
    L.append("")
    L += _table(["来源", "效用", "效用份额", "tokens", "token 份额"],
                [[r["source"], _f(r["utility"]), _f(r["utility_share"]),
                  str(r["tokens"]), _f(r["token_share"])] for r in at["rows"]])
    L.append("")
    L.append(f"最大效用份额 {_f(at['max_utility_share'])}；"
             f"**两条口径的最大差 {_f(at['share_gap'])}** —— 它们不相等，"
             f"这正是「预算调度」存在的理由。")
    L.append("")

    # ---- 8. 设计空间扫描与前沿 -----------------------------------------
    L.append(SECTIONS[7])
    L.append("")
    L.append(f"{mx['n']} 个格点（{mx['n_budgets']} 档预算 × {mx['n_weight_ratios']} 档权重扰动）；"
             f"前沿 {fr['n_front']} 个点，去重后 {fr['n_front_distinct']} 个。")
    L.append("")
    L += _table(["预算", "容量", "relevance 权重份额", "效用", "tokens", "覆盖"],
                [[str(r["budget"]), str(r["capacity"]),
                  _f(r["w_relevance_share"]), _f(r["utility_total"]),
                  str(r["tokens_used"]), str(r["source_coverage"])]
                 for r in mx["rows"] if r["id"].endswith("wr000")])
    L.append("")

    # ---- 9. 三层互校 ---------------------------------------------------
    L.append(SECTIONS[8])
    L.append("")
    L += _table(["层", "检了什么", "读数"], [
        ["① 打分", "`utility_weighted` vs `utility_accumulate`",
         f"{cc['score']['n_checked']} 条，最大相对差 {_f(cc['score']['max_rel_err'], '.2e')}"],
        ["② 背包", "`greedy ≤ dp ≤ bound`",
         f"{cc['knapsack']['n_checked']} 个子背包，越序 {cc['knapsack']['n_out_of_order']}"],
        ["③ 打包", "产物效用 vs 从产物重算",
         f"重算 {_f(cc['pack']['recomputed'])} / 报出 {_f(cc['pack']['as_built'])}，"
         f"相对差 {_f(cc['pack']['rel_err'], '.2e')}"],
    ])
    L.append("")
    L.append(f"三层一致：**{'是' if cc['all_agree'] else '否'}**。")
    L.append("")

    # ---- 10. 门槛与对抗用例 --------------------------------------------
    L.append(SECTIONS[9])
    L.append("")
    L.append(f"门槛 **{acc['n_passed']} / {acc['n']}**；"
             f"对抗用例 **{adv['n_held']} / {adv['n_cases']}**。")
    L.append("")
    L += _table(["门槛键", "说明", "方向", "阈值", "实测", "过"],
                [[r["key"], r["label"], r["op"], _f(r["limit"]),
                  _f(r["observed"]), "✓" if r["passed"] else "✗"]
                 for r in acc["rows"]])
    L.append("")
    L.append("对抗用例（**阈值不可配置** —— 红了要修代码，不是拔保险丝）：")
    L.append("")
    L += _table(["用例", "结果"], [[c["name"], "✓" if c["held"] else "✗"]
                                   for c in adv["cases"]])
    L.append("")

    # ---- 11. 设计期望 vs 实测 ------------------------------------------
    L.append(SECTIONS[10])
    L.append("")
    L.append(f"**{exp['n_held']} 成立 / {exp['n_refuted']} 被推翻 / "
             f"{exp['n_unmeasurable']} 测不出**（共 {exp['n']} 条）。"
             "被推翻的那几条是产出，不是失败。")
    L.append("")
    L += _table(["#", "期望", "判定", "读数"], [
        [r["id"], r["title"],
         {"holds": "成立", "refuted": "**被推翻**",
          "unmeasurable": "测不出"}[r["verdict"]],
        r["detail"]]
        for r in exp["rows"]])

    md = "\n".join(L) + "\n"
    return md, _to_html(md)


def _to_html(md: str) -> str:
    """极简 markdown → HTML（**零依赖**，只支持本报告用到的语法）。"""
    import html as _html

    out: list[str] = ["<!DOCTYPE html>",
                      '<html lang="zh-CN"><head><meta charset="utf-8">',
                      "<title>ContextFactory 运行报告</title>",
                      "<style>",
                      "body{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;",
                      "max-width:1080px;margin:32px auto;padding:0 20px;",
                      "color:#1f2328;background:#fff;line-height:1.6}",
                      "h1{font-size:22px;border-bottom:2px solid #e3e6ea;padding-bottom:8px}",
                      "h2{font-size:17px;margin-top:28px;color:#243b53}",
                      "table{border-collapse:collapse;width:100%;margin:10px 0;font-size:13px}",
                      "th,td{border:1px solid #e3e6ea;padding:5px 9px;text-align:left}",
                      "th{background:#f6f7f9;font-weight:600}",
                      "code{background:#f6f7f9;padding:1px 5px;border-radius:3px;font-size:12px}",
                      "blockquote{color:#57606a;border-left:3px solid #d0d7de;",
                      "margin:0;padding-left:12px}",
                      "strong{color:#0b4f6c}",
                      "</style></head><body>"]
    for line in md.split("\n"):
        s = line.rstrip()
        if not s:
            continue
        if s.startswith("# "):
            out.append(f"<h1>{_html.escape(s[2:])}</h1>")
        elif s.startswith("## "):
            out.append(f"<h2>{_html.escape(s[3:])}</h2>")
        elif s.startswith("> "):
            out.append(f"<blockquote>{_inline(s[2:])}</blockquote>")
        elif s.startswith("|"):
            out.append(f"<div class='mrow'>{_inline(s)}</div>")
        else:
            out.append(f"<p>{_inline(s)}</p>")
    out.append("</body></html>\n")
    # 表格：把连续的 `|` 行收成 `<table>`
    html = "\n".join(out)
    return _wrap_tables(html)


def _inline(s: str) -> str:
    import html as _html
    import re
    s = _html.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"`(.+?)`", r"<code>\1</code>", s)
    return s


def _wrap_tables(html: str) -> str:
    """把连续的 `|` 行包成 `<table>`（第一行作表头，第二行是分隔行 ⇒ 丢掉）。"""
    lines = html.split("\n")
    out: list[str] = []
    buf: list[str] = []
    for ln in lines:
        if ln.startswith("<div class='mrow'>"):
            buf.append(ln)
            continue
        if buf:
            out.extend(_flush_table(buf))
            buf = []
        out.append(ln)
    if buf:
        out.extend(_flush_table(buf))
    return "\n".join(out)


def _flush_table(buf: list[str]) -> list[str]:
    cells = []
    for ln in buf:
        inner = ln[len("<div class='mrow'>"):-len("</div>")]
        parts = [p.strip() for p in inner.strip("|").split("|")]
        cells.append(parts)
    if not cells:
        return []
    head, *rest = cells
    if rest and all(set(p) <= set("-: ") for p in rest[0]):
        rest = rest[1:]
    rows = ["<table><thead><tr>"
            + "".join(f"<th>{c}</th>" for c in head) + "</tr></thead><tbody>"]
    for r in rest:
        rows.append("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>")
    rows.append("</tbody></table>")
    return rows
