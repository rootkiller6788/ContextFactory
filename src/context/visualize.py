"""图：内联 SVG，**零依赖**。

⚠️ 为什么手写 SVG 而不是引 matplotlib：本项目的硬约束是**零第三方依赖**
（`pyproject.toml` 的 `dependencies = []`）。一张图不值得破例 ——
一旦破例，「零依赖」这条声明就要加一句「除绘图外」，而那种限定条件
在报告里会被读漏。

⚠️ **配色跟随浅色主题**：背景浅、文字深。深色背景配深色文字
在产物里是「一张看起来正常的空图」—— 它不报错，只是什么都看不见。

⚠️ 图里的数字**不是 claim**。图是给人看的，不是给核对用的；
但图的**输入**来自 `out/` 里的产物（由 `visualize.emit_all` 传入），
所以它和报告同源。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from . import emit as E

#: 浅色主题（**不要**改成深色 —— 产物是白底渲染的）。
BG = "#ffffff"
PANEL = "#f6f7f9"
INK = "#1f2328"
MUTED = "#6b7280"
GRID = "#e3e6ea"
AXIS = "#c3c9d2"
C_MAIN = "#2f6fd0"
C_BASE = "#c26a6a"
C_FRONT = "#2f7d5d"
C_WARN = "#c08a2e"
SERIES = ("#2f6fd0", "#2f7d5d", "#8a5cd0", "#c08a2e", "#c26a6a")

FIGURES: dict[str, str] = {
    "budget_curve": "figures/budget_curve.svg",
    "baselines": "figures/baselines.svg",
    "attribution": "figures/attribution.svg",
    "frontier": "figures/frontier.svg",
    "policy_trace": "figures/policy_trace.svg",
}


def _esc(s: Any) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def _svg(w: int, h: int, body: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" '
            f'height="{h}" viewBox="0 0 {w} {h}" '
            f'font-family="system-ui,-apple-system,Segoe UI,sans-serif">'
            f'<rect width="{w}" height="{h}" fill="{BG}"/>{body}</svg>\n')


def _txt(x: float, y: float, s: Any, size: int = 12, fill: str = INK,
         anchor: str = "start", weight: str = "normal") -> str:
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" '
            f'fill="{fill}" text-anchor="{anchor}" font-weight="{weight}">'
            f'{_esc(s)}</text>')


def _panel(x: float, y: float, w: float, h: float, title: str = "") -> str:
    out = (f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" '
           f'rx="6" fill="{PANEL}" stroke="{GRID}"/>')
    if title:
        out += _txt(x + 10, y + 18, title, 12, MUTED, weight="600")
    return out


def _bars(x0: float, y0: float, w: float, h: float,
          items: Sequence[tuple[str, float, str]],
          fmt: str = ".4f", note: str = "") -> str:
    """竖柱图。`items` 是 `(标签, 值, 颜色)`. 标签画在柱下方。"""
    if not items:
        return _txt(x0 + w / 2, y0 + h / 2, "（无数据）", 12, MUTED, "middle")
    mx = max(v for _, v, _ in items) or 1.0
    n = len(items)
    slot = (w - 60) / n
    bw = min(56.0, slot * 0.62)
    out: list[str] = []
    base = y0 + h - 42
    for i, (label, v, color) in enumerate(items):
        cx = x0 + 30 + slot * (i + 0.5)
        bh = (v / mx) * (h - 90)
        out.append(f'<rect x="{cx - bw/2:.1f}" y="{base - bh:.1f}" '
                   f'width="{bw:.1f}" height="{max(0.0, bh):.1f}" '
                   f'fill="{color}" rx="3"/>')
        out.append(_txt(cx, base - bh - 6, format(v, fmt), 11, INK, "middle"))
        out.append(_txt(cx, base + 16, label, 11, INK, "middle"))
    out.append(f'<line x1="{x0+20:.1f}" y1="{base:.1f}" '
               f'x2="{x0+w-20:.1f}" y2="{base:.1f}" stroke="{AXIS}"/>')
    if note:
        out.append(_txt(x0 + w / 2, y0 + h - 6, note, 10, MUTED, "middle"))
    return "".join(out)


def budget_curve_svg(rows: Sequence[dict[str, Any]]) -> str:
    """预算 → 用量 / 容量 / 覆盖（矩阵扫描的预算轴）。"""
    w, h = 960, 300
    body = [_txt(10, 18, "预算扫描：用量逼近容量，覆盖随预算增长后饱和", 14,
                 INK, weight="700")]
    body.append(_panel(20, 30, 920, 250, ""))
    picks = [r for r in rows if r["id"].endswith("wr000")]
    if not picks:
        body.append(_txt(480, 160, "（无数据）", 12, MUTED, "middle"))
        return _svg(w, h, "".join(body))
    util = [(f"b{r['budget']}", r["budget_utilization"], C_MAIN) for r in picks]
    cov = [(f"b{r['budget']}", float(r["source_coverage"]), C_FRONT)
           for r in picks]
    body.append(_txt(50, 52, "预算利用率", 12, MUTED, weight="600"))
    body.append(_bars(30, 58, 450, 200, util, ".3f"))
    body.append(_txt(510, 52, "覆盖来源数", 12, MUTED, weight="600"))
    body.append(_bars(500, 58, 450, 200, cov, ".0f"))
    return _svg(w, h, "".join(body))


def baselines_svg(pk: dict[str, Any], bl: dict[str, Any]) -> str:
    """本方法 vs 三条基线的总效用。"""
    w, h = 960, 280
    body = [_txt(10, 18, "与基线对比：同样的容量约束下，DP 背包的总效用", 14,
                 INK, weight="700")]
    body.append(_panel(20, 30, 920, 230, ""))
    items = [(r["mode"], r["utility_total"], C_BASE) for r in bl["rows"]]
    items.append(("DP 背包", pk["utility_total"], C_MAIN))
    body.append(_bars(30, 40, 900, 210, items, ".4f",
                      note=f"本方法 / 最强基线 = "
                           f"{pk['gain_over_best_baseline']:.4f}×"))
    return _svg(w, h, "".join(body))


def attribution_svg(at: dict[str, Any]) -> str:
    """归因：两条口径（效用份额 vs token 份额）并列。"""
    w, h = 960, 300
    body = [_txt(10, 18, "归因：效用份额与 token 份额**不相等**（预算调度的理由）",
                 14, INK, weight="700")]
    body.append(_panel(20, 30, 920, 250, ""))
    rows = at["rows"]
    if not rows:
        body.append(_txt(480, 160, "（无数据）", 12, MUTED, "middle"))
        return _svg(w, h, "".join(body))
    n = len(rows)
    slot = (900 - 60) / n
    bw = min(30.0, slot * 0.3)
    base = 230.0
    out: list[str] = []
    for i, r in enumerate(rows):
        cx = 30 + 30 + slot * (i + 0.5)
        for val, color, dx in ((r["utility_share"], C_MAIN, -bw * 0.6),
                               (r["token_share"], C_WARN, bw * 0.6)):
            bh = float(val) * 150
            out.append(f'<rect x="{cx+dx-bw/2:.1f}" y="{base-bh:.1f}" '
                       f'width="{bw:.1f}" height="{max(0.0, bh):.1f}" '
                       f'fill="{color}" rx="3"/>')
        out.append(_txt(cx, base + 16, r["source"], 11, INK, "middle"))
        out.append(_txt(cx, base + 30,
                        f"{r['utility_share']:.3f}/{r['token_share']:.3f}",
                        9, MUTED, "middle"))
    out.append(f'<line x1="40" y1="{base}" x2="930" y2="{base}" stroke="{AXIS}"/>')
    out.append(f'<circle cx="60" cy="266" r="4" fill="{C_MAIN}"/>')
    out.append(_txt(70, 270, "效用份额", 11, MUTED))
    out.append(f'<circle cx="180" cy="266" r="4" fill="{C_WARN}"/>')
    out.append(_txt(190, 270, "token 份额", 11, MUTED))
    out.append(_txt(930, 270, f"最大份额差 {at['share_gap']:.4f}", 11, INK,
                    "end"))
    return _svg(w, h, "".join(body))


def frontier_svg(rows: Sequence[dict[str, Any]],
                 front: Sequence[dict[str, Any]]) -> str:
    """前沿的三张 2D 投影（效用 / 用量 / 覆盖）。"""
    w, h = 960, 340

    def scatter(x0: float, y0: float, ww: float, hh: float,
                pts: list[tuple[float, float]], front_pts: list[tuple[float, float]],
                xlab: str, ylab: str) -> str:
        allp = pts + front_pts
        if not allp:
            return _txt(x0 + ww / 2, y0 + hh / 2, "（无数据）", 12, MUTED,
                        "middle")
        xs = [p[0] for p in allp]
        ys = [p[1] for p in allp]
        lo_x, hi_x, lo_y, hi_y = min(xs), max(xs), min(ys), max(ys)
        if hi_x <= lo_x:
            hi_x = lo_x + 1.0
        if hi_y <= lo_y:
            hi_y = lo_y + 1.0
        pad = 30.0
        o: list[str] = []
        for i in range(5):
            gy = y0 + pad + (hh - 2 * pad) * i / 4
            o.append(f'<line x1="{x0+pad:.1f}" y1="{gy:.1f}" '
                     f'x2="{x0+ww-pad:.1f}" y2="{gy:.1f}" stroke="{GRID}"/>')
        o.append(f'<line x1="{x0+pad:.1f}" y1="{y0+hh-pad:.1f}" '
                 f'x2="{x0+ww-pad:.1f}" y2="{y0+hh-pad:.1f}" stroke="{AXIS}"/>')
        o.append(f'<line x1="{x0+pad:.1f}" y1="{y0+pad:.1f}" '
                 f'x2="{x0+pad:.1f}" y2="{y0+hh-pad:.1f}" stroke="{AXIS}"/>')

        def sx(v: float) -> float:
            return x0 + pad + (v - lo_x) / (hi_x - lo_x) * (ww - 2 * pad)

        def sy(v: float) -> float:
            return y0 + hh - pad - (v - lo_y) / (hi_y - lo_y) * (hh - 2 * pad)

        for x, y in pts:
            o.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="3" '
                     f'fill="{C_BASE}"/>')
        for x, y in front_pts:
            o.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="5" '
                     f'fill="{C_FRONT}" stroke="{INK}" stroke-width="1"/>')
        o.append(_txt(x0 + ww - pad, y0 + hh - 10, f"{hi_x:.4g}", 10, MUTED, "end"))
        o.append(_txt(x0 + pad, y0 + hh - 10, f"{lo_x:.4g}", 10, MUTED))
        o.append(_txt(x0 + pad - 4, y0 + pad + 4, f"{hi_y:.4g}", 10, MUTED, "end"))
        o.append(_txt(x0 + pad - 4, y0 + hh - pad, f"{lo_y:.4g}", 10, MUTED, "end"))
        o.append(_txt(x0 + ww / 2, y0 + hh - 10, xlab, 10, MUTED, "middle"))
        o.append(f'<text x="{x0+14:.1f}" y="{y0+hh/2:.1f}" font-size="10" '
                 f'fill="{MUTED}" text-anchor="middle" '
                 f'transform="rotate(-90 {x0+14:.1f} {y0+hh/2:.1f})">'
                 f'{_esc(ylab)}</text>')
        return "".join(o)

    body = [_txt(10, 18, "设计轴扫描前沿（三目标的 2D 投影）", 14, INK, weight="700")]
    pts_u = [(r["tokens_used"], r["utility_total"]) for r in rows]
    pts_c = [(r["tokens_used"], float(r["source_coverage"])) for r in rows]
    pts_b = [(r["budget"], r["utility_total"]) for r in rows]
    f_u = [(r["tokens_used"], r["utility_total"]) for r in front]
    f_c = [(r["tokens_used"], float(r["source_coverage"])) for r in front]
    f_b = [(r["budget"], r["utility_total"]) for r in front]
    body.append(_panel(10, 30, 300, 290, "用量 ↓ vs 效用 ↑"))
    body.append(scatter(10, 30, 300, 290, pts_u, f_u, "tokens used", "utility"))
    body.append(_panel(330, 30, 300, 290, "用量 ↓ vs 覆盖 ↑"))
    body.append(scatter(330, 30, 300, 290, pts_c, f_c, "tokens used", "coverage"))
    body.append(_panel(650, 30, 300, 290, "预算 ↑ vs 效用 ↑"))
    body.append(scatter(650, 30, 300, 290, pts_b, f_b, "budget", "utility"))
    body.append(f'<circle cx="700" cy="18" r="4" fill="{C_BASE}"/>')
    body.append(_txt(710, 22, "全部格点", 11, MUTED))
    body.append(f'<circle cx="790" cy="18" r="5" fill="{C_FRONT}"/>')
    body.append(_txt(800, 22, "前沿", 11, MUTED))
    return _svg(w, h, "".join(body))


def policy_trace_svg(pol: dict[str, Any]) -> str:
    """闭环：每轮的目标值 + 四个权重分量。"""
    w, h = 960, 310
    body = [_txt(10, 18, "闭环轨迹：搜的是权重向量（4 维、和为 1 ⇒ 3 个自由度）",
                 14, INK, weight="700")]
    body.append(_panel(20, 30, 600, 260, "目标（任务命中率）随轮次"))
    body.append(_panel(630, 30, 310, 260, "权重演化"))
    tr = pol["trace"]
    if not tr:
        body.append(_txt(480, 160, "（无数据）", 12, MUTED, "middle"))
        return _svg(w, h, "".join(body))
    obj = [t["objective"] for t in tr]
    lo, hi = min(obj), max(obj)
    if hi - lo < 1e-12:
        hi, lo = lo + 1e-9, lo - 1e-9
    x0, y0, ww, hh, pad = 20, 30, 600, 260, 46.0

    def sx(i: int) -> float:
        n = max(1, len(tr) - 1)
        return x0 + pad + (ww - 2 * pad) * i / n

    def sy(v: float) -> float:
        return y0 + hh - pad - (v - lo) / (hi - lo) * (hh - 2 * pad)

    pts = " ".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(obj))
    body.append(f'<polyline points="{pts}" fill="none" stroke="{C_MAIN}" '
                f'stroke-width="2"/>')
    for i, v in enumerate(obj):
        body.append(f'<circle cx="{sx(i):.1f}" cy="{sy(v):.1f}" r="3.5" '
                    f'fill="{C_MAIN}"/>')
        body.append(_txt(sx(i), y0 + hh - 22, f"r{tr[i]['round']}", 10, MUTED,
                         "middle"))
    body.append(_txt(x0 + pad - 4, sy(hi) + 4, f"{hi:.4f}", 10, MUTED, "end"))
    body.append(_txt(x0 + pad - 4, sy(lo) + 4, f"{lo:.4f}", 10, MUTED, "end"))
    body.append(f'<line x1="{x0+pad:.1f}" y1="{sy(lo):.1f}" '
                f'x2="{x0+ww-pad:.1f}" y2="{sy(lo):.1f}" stroke="{AXIS}"/>')
    body.append(_txt(x0 + ww / 2, y0 + hh - 6,
                     f"增益 {pol['improvement']:+.6f}"
                     f"（相对 {pol['improvement_rel']:+.4f}）", 10, MUTED,
                     "middle"))

    keys = sorted(pol["w_final"])
    bx, by, bw2, bh2 = 640, 56, 290, 210
    for j, k in enumerate(keys):
        vals = [t["w"][k] for t in tr]
        mx = max(vals) or 1.0
        pts2 = []
        for i, v in enumerate(vals):
            px = bx + (bw2 - 20) * i / max(1, len(vals) - 1) + 10
            py = by + bh2 - (v / mx) * (bh2 - 20)
            pts2.append(f"{px:.1f},{py:.1f}")
        color = SERIES[j % len(SERIES)]
        body.append(f'<polyline points="{" ".join(pts2)}" fill="none" '
                    f'stroke="{color}" stroke-width="1.6"/>')
        body.append(f'<circle cx="{bx+8}" cy="{by+8+j*17}" r="4" fill="{color}"/>')
        body.append(_txt(bx + 16, by + 12 + j * 17,
                         f"{k} {pol['w_final'][k]:.3f}", 10, INK))
    return _svg(w, h, "".join(body))


def emit_all(products: dict[str, Any], out_dir: Path) -> dict[str, str]:
    """写出全部图，返回 `名字 → 相对路径`。"""
    fig_dir = out_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    docs = {
        "budget_curve": budget_curve_svg(products["matrix.json"]["rows"]),
        "baselines": baselines_svg(products["packs.json"],
                                   products["baselines.json"]),
        "attribution": attribution_svg(products["attribution.json"]),
        "frontier": frontier_svg(products["matrix.json"]["rows"],
                                 products["frontier.json"]["rows"]),
        "policy_trace": policy_trace_svg(products["policy.json"]),
    }
    for name, svg in docs.items():
        p = out_dir / FIGURES[name]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(svg, encoding="utf-8", newline="\n")
    return dict(FIGURES)
