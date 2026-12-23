"""命令行。

⚠️ **只读子命令不得写任何文件。** 判据是「跑完一串只读子命令之后，
`out/` 逐位不变」—— 这条在 README 的验收清单里。所以只读命令一律走
`emit.read_products` / 直接打印，不碰任何 `write_*`。

子命令一览：

| 命令 | 读什么 | 干什么 |
| --- | --- | --- |
| `run` | 配置 | 跑完整条流水线，落盘 `out/` |
| `check` | `out/*` | 按**当前配置**重跑门槛与对抗用例（**不写盘**） |
| `visualize` | `out/*` | **从产物重建报告**并与盘上的 `report.md` 对比 |
| `verify` | `out/*` | 核「两层核对」的结论：门槛全过 + 对抗全过 + 三层互校一致 |
| `show` | `out/*` | 打印某一份产物（默认 `summary.json`） |
| `dump-config` | 配置 | 把**当前生效**的配置写回 `configs/default.json` |

`visualize` 是本项目「产物足以重造报告」这句话的**证据**：
它不信任盘上的 `report.md`，而是拿产物**重渲染一遍**再对比。
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import config as C
from . import emit as E
from . import invariants as INV
from . import report as R
from .config import ConfigError, dump_config, load_config, validate_config
from .pipeline import run_pipeline

#: 项目根（`src/context/cli.py` 往上三级）。
_PKG_ROOT = Path(__file__).resolve().parents[2]

#: `--seed` 的覆盖值（`_load` 读它）。放模块级是因为 `--seed` 是**运行期覆盖**，
#: 不该写进 `configs/default.json`（那是口径文件，不是命令行状态的转储）。
_SEED_OVERRIDE: dict[str, int] = {}


def _apply_seed(cfg: dict[str, Any]) -> dict[str, Any]:
    if _SEED_OVERRIDE.get("v") is not None:
        cfg = {**cfg, "seed": _SEED_OVERRIDE["v"]}
    return validate_config(cfg)


def _anchor_args(args: argparse.Namespace) -> None:
    """把**所有参与路径解析的参数**锚到项目根。

    ⚠️ 判据不是「调用点写没写 `root=`」，而是**「这个参数有没有参与路径解析」**。
    ⚠️ **同一 CLI 里所有路径开关的锚定约定必须一致** —— 只在 `--config` 上锚、
    漏了 `--out`，会得到一个「配置从项目根读、产物写到 cwd」的荒谬组合，
    而它在 cwd 恰好是项目根时完全看不出来。
    """
    for name, default in (("config", "configs/default.json"), ("out", "out")):
        cur = getattr(args, name, None)
        if cur is None:
            setattr(args, name, str(_PKG_ROOT / default))
            continue
        p = Path(cur)
        if not p.is_absolute():
            setattr(args, name, str((_PKG_ROOT / p).resolve()))


def _emit_json(obj: Any) -> None:
    """`--json` 时的唯一输出口（**真 stdout**，绕开 `_quiet_prose`）。"""
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=1,
                                sort_keys=True) + "\n")


def _quiet_prose(on: bool) -> None:
    """`--json` 时把命令里的 `print` 吞掉，保证 stdout 只有一段 JSON。"""
    if on:
        import builtins
        builtins.print = lambda *a, **k: None  # type: ignore[assignment]


def _load(args: argparse.Namespace) -> dict[str, Any]:
    """读配置 + 应用 `--seed` 覆盖 + 结构校验。"""
    return _apply_seed(load_config(getattr(args, "config", None), root=_PKG_ROOT))


def _products(out_dir: str | Path) -> dict[str, Any]:
    p = Path(out_dir)
    if not p.exists():
        raise FileNotFoundError(f"{p} 不存在 —— 先跑 `run`")
    return E.read_products(p)


# ------------------------------------------------------------------ 子命令
def cmd_run(args: argparse.Namespace) -> int:
    cfg = _load(args)
    run = run_pipeline(cfg, args.out, write=True, root=_PKG_ROOT)
    prods = run.products
    s = prods["summary.json"]
    acc = prods["acceptance.json"]
    adv = prods["adversarial.json"]
    exp = prods["expectations.json"]
    if args.json:
        _emit_json({"summary": s, "acceptance": {"n": acc["n"],
                                                 "n_passed": acc["n_passed"]},
                    "adversarial": {"n_cases": adv["n_cases"],
                                    "n_held": adv["n_held"]},
                    "expectations": {"n": exp["n"], "n_held": exp["n_held"],
                                     "n_refuted": exp["n_refuted"]},
                    "out_dir": str(run.out_dir)})
    else:
        print(f"来源 {s['n_sources']}，任务 {s['n_tasks']}，"
              f"候选 {s['n_candidates']}（{s['n_cells']} 格 × "
              f"{prods['candidates.json']['n_per_cell']} 条）")
        print(f"预算 {s['budget_tokens']}（容量 {s['capacity']}）："
              f"入选 {s['n_pack']} 条，用量 {s['tokens_used']}，"
              f"利用率 {s['budget_utilization']:.4f}")
        print(f"效用 {s['utility_total']:.4f} vs 最强基线 "
              f"{s['best_baseline']} {s['best_baseline_utility']:.4f} "
              f"⇒ {s['gain_over_best_baseline']:.4f}×")
        print(f"平均任务命中 {s['mean_hit']:.4f}；"
              f"闭环增益 {s['policy_improvement']:+.6f}")
        print(f"门槛 {acc['n_passed']}/{acc['n']}，"
              f"对抗用例 {adv['n_held']}/{adv['n_cases']}，"
              f"期望 {exp['n_held']} 成立 / {exp['n_refuted']} 被推翻 / "
              f"{exp['n_unmeasurable']} 测不出")
        for r in acc["rows"]:
            if not r["passed"]:
                print(f"  [门槛未过] {r['key']}: {r['observed']} "
                      f"(阈值 {r['op']} {r['limit']})")
        for c in adv["cases"]:
            if not c["held"]:
                print(f"  [用例失败] {c['name']}: {c['detail']}")
        print(f"产物已落盘：{run.out_dir}")
    ok = (acc["n_failed"] == 0 and adv["n_violated"] == 0)
    return 0 if ok else 1


def cmd_check(args: argparse.Namespace) -> int:
    """按**当前配置**重跑门槛与对抗用例，**不写盘**。

    ⚠️ 它刻意**不重跑流水线**：读数已经在 `out/` 里，而重跑一次全量要几秒到几十秒
    （`policy` 那一节最贵）—— `check` 的用途恰恰是「改完阈值立刻看门槛过不过」。
    但它**会用当前配置**重跑门槛与对抗用例 —— 否则改了阈值之后，`check`
    会拿旧阈值下的结论去回答新阈值的问题，那是口径不一致
    （判据与声明指的不是同一个对象）。
    """
    cfg = _load(args)
    try:
        prods = _products(args.out)
    except FileNotFoundError as e:
        print(f"{e}")
        return 1
    acc = INV.run_acceptance(prods, cfg)
    adv = INV.run_adversarial(prods, cfg, None, None)
    if args.json:
        _emit_json({"acceptance": acc, "adversarial": adv})
    else:
        print(f"门槛 {acc['n_passed']}/{acc['n']}"
              f"（按当前配置重判，未写盘）")
        for r in acc["rows"]:
            print(f"  {'✓' if r['passed'] else '✗'} {r['key']:<32} "
                  f"{r['observed']} ({r['op']} {r['limit']})")
        print(f"\n对抗用例 {adv['n_held']}/{adv['n_cases']}"
              f"（按当前配置重跑，未写盘）")
        for c in adv["cases"]:
            if not c["held"]:
                print(f"  ✗ {c['name']}: {c['detail']}")
    return 0 if (acc["n_failed"] == 0 and adv["n_violated"] == 0) else 1


def cmd_visualize(args: argparse.Namespace) -> int:
    """**从产物重建报告**，并与盘上的 `report.md` 对比。

    这就是「渲染器只吃产物字典」的验收：如果报告里有一个硬编码的数字，
    或渲染时读了运行期对象，这里的对比就会红。
    """
    try:
        prods = _products(args.out)
    except FileNotFoundError as e:
        print(f"{e}")
        return 1
    md, html = R.render(prods)
    on_disk = Path(args.out) / "report.md"
    same = on_disk.exists() and on_disk.read_text(encoding="utf-8") == md
    if args.json:
        _emit_json({"rebuilt_md_chars": len(md),
                    "rebuilt_html_chars": len(html),
                    "report_md_exists": on_disk.exists(),
                    "identical_to_disk": bool(same),
                    "n_sections": len(R.SECTIONS)})
    else:
        print(f"从产物重渲染：markdown {len(md)} 字符，HTML {len(html)} 字符")
        print(f"与盘上 report.md 逐位相同：{'是' if same else '**否**'}")
        if not same:
            print("  ⇒ 报告里有东西不是产物的纯函数"
                  "（硬编码数字 / 读了运行期对象 / 盘上文件过期）")
    if args.write:
        p = Path(args.out)
        (p / "report.md").write_text(md, encoding="utf-8", newline="\n")
        (p / "report.html").write_text(html, encoding="utf-8", newline="\n")
        print(f"（已按 `--write` 重新落盘 {p / 'report.md'} 与 report.html）")
    return 0 if same else 1


def _version_is_recomputable(prods: dict[str, Any]) -> tuple[bool, str]:
    """版本号必须**能从盘上产物重算**。

    ⚠️ 只核「声明了几份文件」（`n_versioned == len(VERSIONED_FILES)`）是抓不到
    **「版本清单算早了」**那类错的 —— 而这类错在输出里与「一切正常」长得一样：
    盘上每份产物都在、条数也对，只有号不对（附录 C.419）。

    ⚠️ 这条判据**不是恒真**：它比的是「盘上印的号」与「按**盘上**产物重算的号」。
    产物是在**不同时刻**写盘的（`adversarial.json` / `summary.json` 晚于其余），
    所以只要版本清单算在了它们定稿之前，两个号就会不同。
    """
    v = prods.get("version.json")
    if not isinstance(v, dict):
        return False, "没有 version.json"
    declared = list(v.get("versioned_files", []))
    if declared != list(E.VERSIONED_FILES):
        return False, f"声明的文件列表与 VERSIONED_FILES 不符（{len(declared)} vs {len(E.VERSIONED_FILES)}）"
    try:
        want = E.version_manifest(prods)["version"]
    except KeyError as e:
        return False, f"版本摘要缺产物：{e}"
    got = v.get("version")
    return got == want, f"盘上 {got} / 重算 {want}"


def cmd_verify(args: argparse.Namespace) -> int:
    """核「两层核对」的**全部**结论是否都过，并核三层互校 + **盘上产物是否跟得上源码**。

    ⚠️⚠️ 最后那条（`products_match_source`）是**被真事故逼出来的**（同族见
    L8-memoryfactory 的附录 C）：本项目盘上的 `out/` 曾经**比源码旧**
    （源码改过、没重跑），而「门槛全过 / 对抗全过 / 互校一致 / 版本可重算」
    **四条全绿** —— 它们**全是拿盘上跟自己比**（陈旧照样自洽）。
    ⇒ 只有把**当前源码真跑一遍**再对版本号，才能发现「盘上的东西不是这份代码产的」。
    ⚠️ 本项目只能 `write=True` 跑进一个**临时目录**：终稿 `version.json` 在
    `if write:` 块里才算（第二趟对抗要改 `adversarial.json`）⇒ `write=False`
    拿到的是**第一趟**的临时清单，拿它比会**恒红**。
    """
    try:
        prods = _products(args.out)
    except FileNotFoundError as e:
        print(f"{e}")
        return 1
    acc = prods["acceptance.json"]
    adv = prods["adversarial.json"]
    cc = prods["crosscheck.json"]
    exp = prods["expectations.json"]
    ver_ok, ver_note = _version_is_recomputable(prods)
    #: 盘上版本 vs **现算**版本 —— 不同只有一个原因：源码改过而没重跑。
    cfg = _load(args)
    with tempfile.TemporaryDirectory() as _td:
        fresh = run_pipeline(cfg, _td, write=True, root=_PKG_ROOT)
        fresh_ver = fresh.products["version.json"]["version"]
    recorded_ver = prods["version.json"]["version"]
    fresh_ok = fresh_ver == recorded_ver
    checks = {
        "门槛全过": acc["n_failed"] == 0,
        "对抗用例全过": adv["n_violated"] == 0,
        "三层互校一致": bool(cc["all_agree"]),
        "期望表完整": (exp["n_held"] + exp["n_refuted"] + exp["n_unmeasurable"]
                       == exp["n"] == len(exp["rows"])),
        "pack 不超容量": prods["packs.json"]["tokens_used"]
        <= prods["packs.json"]["capacity"],
        "版本摘要可重算": ver_ok,
        "盘上产物跟得上源码": fresh_ok,
    }
    ok = all(checks.values())
    if args.json:
        _emit_json({"ok": ok, "checks": checks,
                    "version": {"note": ver_note, "recorded": recorded_ver,
                                "fresh": fresh_ver},
                    "acceptance": {"n": acc["n"], "n_passed": acc["n_passed"]},
                    "adversarial": {"n_cases": adv["n_cases"],
                                    "n_held": adv["n_held"]}})
    else:
        for k, v in checks.items():
            print(f"  {'✓' if v else '✗'} {k}")
        if not ver_ok:
            print(f"      ⇒ {ver_note}")
            print("      ⇒ 版本清单算早了：它覆盖的产物在它之后才定稿")
        if not fresh_ok:
            print(f"      ⇒ 盘上 {recorded_ver} / 现算 {fresh_ver}"
                  "：**源码改过但没重跑 `run`**，盘上是旧的")
        print(f"\n总判定：**{'通过' if ok else '未通过'}**")
    return 0 if ok else 1


def cmd_show(args: argparse.Namespace) -> int:
    """打印某一份产物（默认 `summary.json`）。"""
    name = args.target or "summary.json"
    if not name.endswith(".json"):
        name += ".json"
    p = Path(args.out) / name
    if not p.exists():
        print(f"{p} 不存在 —— 现有产物："
              + ", ".join(sorted(x.name for x in Path(args.out).glob("*.json"))))
        return 1
    doc = json.loads(p.read_text(encoding="utf-8"))
    if args.json or True:
        _emit_json(doc)
    return 0


def cmd_dump_config(args: argparse.Namespace) -> int:
    """把**当前生效**的配置写回 `configs/default.json`。

    ⚠️ 为什么必须跑一次：`deep_merge` 对**列表是整体替换、对字典是递归合并**
    且**磁盘优先** ⇒ 从 `DEFAULTS` 删掉一个字典键，磁盘配置里的旧键会被
    **递归保留**；往列表里加一项，磁盘上的旧列表会**整体覆盖**新默认值。
    ⇒ 「我改了默认值，但跑出来的还是旧的」**没有任何地方会提示**。
    """
    cfg = _load(args)
    target = Path(args.target) if args.target else (_PKG_ROOT / "configs/default.json")
    if not target.is_absolute():
        target = (_PKG_ROOT / target).resolve()
    before = target.read_bytes() if target.exists() else b""
    dump_config(cfg, target)
    after = target.read_bytes()
    changed = before != after
    stale = C.no_stale_config_keys(cfg, C.DEFAULTS)
    if args.json:
        _emit_json({"path": str(target), "bytes": len(after),
                    "changed": changed, "stale_keys": stale})
    else:
        print(f"已写回 {target}（{len(after)} 字节，"
              f"{'内容有变' if changed else '内容未变'}）")
        if stale:
            print(f"  ⚠️ 磁盘上多出这些 DEFAULTS 里没有的键：{stale}")
    return 0


#: 每个子命令的**读写属性**，用两个显式标记之一写明：`会写盘` / `只读`。
#:
#: 为什么必须写 `description=` 而不是只写 `help=`：argparse 只把 `help=` 印在
#: **父级**的 `--help` 里；子命令自己的 `--help` 只印 usage + options，
#: 于是「这个命令写不写盘」在它自己的帮助里读不到。
#: 而 README 的 A.3 契约表要被 `diagnostics/check_readme.py` **逐条机器核**，
#: 判据就是这两个标记 —— 两边必须用同一套词。
#:
#: ⚠️ 为什么不能靠「跑一遍看文件变没变」核：`dump-config` 写回的是**同一份内容**
#: ⇒ **哈希能证明「没变」，不能证明「没写」。**
_SUBCMD_DESC: dict[str, str] = {
    "run": "跑完整条流水线（候选 → 打分 → 去重 → 背包 → 打包 → 闭环 → 报告）。"
           "**会写盘**：落盘 out/",
    "check": "按**当前配置**重跑 16 条门槛与 66 条对抗用例（读产物、不重跑流水线）。"
             "**只读**：不写任何文件",
    "visualize": "从 out/ 的产物**重建报告**并与盘上的 report.md 逐位对比"
                 "（`--write` 才会重写）。**只读**：默认不写任何文件",
    "verify": "核两层核对的结论（门槛 / 对抗用例 / 三层互校 / 版本摘要）。"
              "**只读**：不写任何文件",
    "show": "打印某一份产物（默认 summary.json，stdout 只有一段 JSON）。"
            "**只读**：不写任何文件",
    "dump-config": "把**当前生效**的配置写回 configs/default.json"
                   "（改完 DEFAULTS 必须跑一次）。**会写盘**",
}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="main.py",
        description="ContextFactory —— 预算约束下的上下文选择（扇出-收拢·第六形态）")
    sub = p.add_subparsers(dest="cmd", required=True)

    def _add(name: str, fn, help_: str) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help_, description=_SUBCMD_DESC[name])
        sp.add_argument("--config", default=argparse.SUPPRESS,
                        help="配置文件（缺省 configs/default.json，锚项目根）")
        sp.add_argument("--out", default=argparse.SUPPRESS,
                        help="产物目录（缺省 out/，锚项目根）")
        sp.add_argument("--json", action="store_true",
                        help="stdout 只输出一段 JSON")
        sp.set_defaults(fn=fn)
        return sp

    r = _add("run", cmd_run, "跑完整条流水线（会写盘）")
    r.add_argument("--seed", type=int, default=argparse.SUPPRESS,
                   help="覆盖配置里的 seed")

    _add("check", cmd_check, "按当前配置重跑门槛与对抗用例（只读）")
    v = _add("visualize", cmd_visualize, "从产物重建报告并对比（只读）")
    v.add_argument("--write", action="store_true",
                   help="按下重建的报告重新落盘（默认只对比）")
    _add("verify", cmd_verify, "核两层核对的结论（只读）")
    s = _add("show", cmd_show, "打印某一份产物（只读）")
    s.add_argument("target", nargs="?", default=None,
                   help="产物文件名（默认 summary.json）")

    d = _add("dump-config", cmd_dump_config, "把当前配置写回磁盘（会写盘）")
    d.add_argument("--target", default=None,
                   help="写回路径（缺省 configs/default.json）")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _anchor_args(args)
    # `--seed` 覆盖：写进 cfg 之前先落成脚本可读的东西
    if getattr(args, "seed", None) is not None:
        _SEED_OVERRIDE["v"] = args.seed
    _quiet_prose(args.json)
    try:
        return int(args.fn(args))
    except ConfigError as e:
        print(f"配置错误：{e}", file=sys.stderr)
        return 2
    except FileNotFoundError as e:
        print(f"{e}", file=sys.stderr)
        return 1



if __name__ == "__main__":
    raise SystemExit(main())
