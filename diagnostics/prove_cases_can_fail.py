"""证明**每一条**对抗用例都能红（变异测试）。

⚠️ 为什么必须有这个脚本：一条恒真的判据与一条真的判据在产物里长得**一模一样**
（都是 `held: true`）。光看报告分不出「这里验过了」与「这里什么都没验」。
唯一可靠的发现手段是：**逐条造一个能让它红的输入**。

四段式（前一段打不动才进下一段）：
  ① **通用变异** —— 与内容无关的破坏（改数 / 截半 / 反转 / 翻面 / 删产物）。
     只作用在该用例**真的读过**的产物上（探针 dict 记下访问键）：
     不限定靶的话，变异池里每条用例只试得动几十条，
     **打不中靶会被误判成「用例恒真」**。
  ② **变异配置对象** —— 一批用例读的是 `cfg` 不读产物（轴、目录、指纹、
     门槛），只动产物它们**永远**打不动。
  ③ **打源码补丁** —— 读纯函数本身的用例（`score` / `utility_of_pack` /
     `protocol_digest`），产物与配置里没有能让它们红的靶。
  ④ **定向变异** —— 前三段打不动的给一条手工构造的、写清「对应哪种真缺陷」的破坏。

结论落 `diagnostics/mutation.json` 供 `check_readme.py` 引用。
"""

from __future__ import annotations

import copy
import json
import pathlib
import random
import re
import sys
import time
from typing import Any, Callable

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from context import invariants as INV          # noqa: E402
from context.config import load_config          # noqa: E402
from context import specs as SP                 # noqa: E402

MAX_MUT = 24          # 每条用例每个类别最多试多少个通用变异
SEED = 20261004

#: 单条用例的总时间预算（秒）。超了就直接判「没能打红」并**如实标注**，
#: 而不是让整个脚本跑爆 —— 一个跑不完的核对脚本等于没有核对。
#: ⚠️ 被时间裁掉的用例必须在 mutation.json 里可区分（`timeout: true`），
#: 否则「跑不完」会被误读成「恒真」。
CASE_TIME_BUDGET_S = 45.0

_KNOWN_PRODUCTS: tuple[str, ...] = tuple(sorted(
    p.name for p in (ROOT / "out").glob("*.json")))


# --------------------------------------------------------------------- 探针
class Probe(dict):
    """记下**被读过**的键路径的 dict。

    ⚠️ **所有层的子探针共享同一个 `touched` 列表**（用 `register()` 传进来）。
    第一版每层 `Probe(v)` 都新建一个 `self.touched = []` ⇒ 记录散在
    N 个子实例里，而外面只看**根实例**的那一份 ⇒ 每个用例都只有 1 条记录，
    通用变异找不到靶 ⇒ 全部判成「打不中」，而「打不中」会被误读成
    **「用例恒真」**。踩这个坑花的力气比写这个脚本还多 ——
    「探针记到的东西」本身就是一个必须核对的对象。
    """

    def __init__(self, *a, touched: list[str] | None = None, path: str = "", **kw):
        super().__init__(*a, **kw)
        self.touched: list[str] = touched if touched is not None else []
        self.path: str = path

    def _note(self, key):
        self.touched.append(f"{self.path}.{key}" if self.path else str(key))

    def __getitem__(self, k):
        self._note(k)
        v = super().__getitem__(k)
        return _wrap_probe(v, f"{self.path}.{k}" if self.path else str(k), self.touched)

    def get(self, k, default=None):
        self._note(k)
        v = super().get(k, default)
        return _wrap_probe(v, f"{self.path}.{k}" if self.path else str(k), self.touched)

    def items(self):
        out = []
        for k in list(super().__iter__()):
            self._note(k)
            v = super().__getitem__(k)
            out.append((k, _wrap_probe(v, f"{self.path}.{k}" if self.path else str(k),
                                       self.touched)))
        return out

    def values(self):
        return [v for _, v in self.items()]


def _wrap_probe(v, path, touched):
    if isinstance(v, dict) and not isinstance(v, Probe):
        return Probe(v, touched=touched, path=path)
    if isinstance(v, list):
        return [_wrap_probe(x, f"{path}[{i}]", touched) for i, x in enumerate(v)]
    return v


# ----------------------------------------------------------------- 收集数字
def walk_json_nums(obj, path="", out=None):
    if out is None:
        out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            walk_json_nums(v, f"{path}.{k}" if path else k, out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            walk_json_nums(v, f"{path}[{i}]", out)
    elif isinstance(obj, bool):
        # ⚠️ `bool` 必须排在 `int` 前面：`True` 也是 `int` 的实例。
        pass
    elif isinstance(obj, int):
        out.append((path, obj))
    elif isinstance(obj, float):
        out.append((path, obj))
    return out


def _tokens(path: str) -> list[str]:
    """把 `candidates.json.rows[0].tokens` 切成
    `["candidates.json", "rows", "[0]", "tokens"]`。

    ⚠️ 产物名本身含点（`candidates.json`）⇒ 不能无脑按 `.` 切。
    先按**已知产物名**剥前缀，再切剩下的。
    """
    for name in _KNOWN_PRODUCTS:
        if path == name:
            return [name]
        if path.startswith(name + "."):
            rest = path[len(name) + 1:]
            toks = [name]
            for chunk in rest.split("."):
                if not chunk:
                    continue
                base, *rest_chunks = re.split(r"(\[[0-9]+\])", chunk)
                if base:
                    toks.append(base)
                toks.extend(x for x in rest_chunks if x)
            return toks
    return path.split(".")


def _step(cur, tok):
    try:
        if tok.startswith("[") and tok.endswith("]"):
            i = int(tok[1:-1])
            if not isinstance(cur, list) or i >= len(cur):
                return None
            return cur[i]
        if not isinstance(cur, dict) or tok not in cur:
            return None
        return cur[tok]
    except Exception:                                    # noqa: BLE001
        return None


def set_by_path(root, path, value):
    toks = _tokens(path)
    if not toks:
        return False
    cur = root
    for tok in toks[1:-1]:
        cur = _step(cur, tok)
        if cur is None:
            return False
    last = toks[-1]
    if last.startswith("[") and last.endswith("]"):
        i = int(last[1:-1])
        if not isinstance(cur, list) or i >= len(cur):
            return False
        cur[i] = value
        return True
    if not isinstance(cur, dict) or last not in cur:
        return False
    cur[last] = value
    return True


def get_by_path(root, path):
    cur = root
    for tok in _tokens(path)[1:]:
        cur = _step(cur, tok)
        if cur is None:
            return None
    return cur


# --------------------------------------------------------------- 通用变异池
def generic_mutations(products: dict[str, Any], touched: set[str],
                      rng: random.Random) -> list[tuple[str, str, Any]]:
    """与内容无关的破坏，**返回「配方」而不是「已深拷贝的产物」**。

    ⚠️ 返回配方（`(kind, 路径或产物名, 新值)`）而不是成品，是因为
    **深拷贝整个产物集是 0.12 s / 次**，而池子有几百条 × 66 条用例
    ⇒ 直接生成成品要 ~2000 s（实测跑爆了 1200 s 的超时）。
    改成配方后，只有**真正轮到测试**的那条才深拷贝一次；
    命中就 `break`，平均每条用例只拷贝几条。

    顺序有讲究：**内容变异排在「删产物」之前**。
    删产物只能证明「用例读了这份产物」，证明不了它在看**值** ——
    一个把产物读了却不检查内容的用例，删产物也照样红。
    """
    recipes: list[tuple[str, str, Any]] = []
    # ⚠️ 产物名含点（`candidates.json`）⇒ 不能按 `.` 切一层就取；
    #    必须先匹配**已知产物名**，否则靶集恒空、变异池恒 0，
    #    而「池为 0」会被静默当成「变异都没打中」，最后误报成「用例恒真」。
    touched_files = {name for name in products
                     if any(t == name or t.startswith(name + ".")
                            for t in touched)}

    # ---- ① 内容：按路径改数 -------------------------------------------
    # ⚠️ **每个产物单独抽样**（不是全局取前 N 条）。全局取的话，
    # `candidates.json`（2641 行 × 十几个数）会把池子全占满 ⇒ 每条变异都要
    # 深拷贝那份最大的产物（实测 11 s 才能试到能红的那条）。按产物均分，
    # 小产物（`dedup.json` / `conflicts.json`）也能拿到名额，
    # 而它们恰好是「会计类」用例的真正靶。
    pool: list[tuple[str, str, Any]] = []
    per_file = max(4, MAX_MUT // max(1, len(touched_files)))
    for name in sorted(touched_files):
        local: list[tuple[str, str, Any]] = []
        for p, v in walk_json_nums(products[name], name):
            if isinstance(v, int) and not isinstance(v, bool):
                local.append((name, p, 0 if v else 1))
                local.append((name, p, v * 2 + 1))
            else:
                local.append((name, p, 0.0 if v else 1.0))
                local.append((name, p, -abs(v) - 1.0))
        rng.shuffle(local)
        pool.extend(local[:per_file])
    rng.shuffle(pool)
    for name, p, val in pool[:MAX_MUT]:
        recipes.append(("set", f"{name}\x00{p}", val))

    # ---- ② 截断 / 反转列表 ---------------------------------------------
    # ⚠️ 同理：**每个产物抽样**，且截断/反转优先选**短列表**（深拷贝便宜，
    # 且「截掉一半」对短列表的语义破坏更明显）。
    lists: list[tuple[str, str, int]] = []

    def collect_lists(obj, name, path=""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                collect_lists(v, name, f"{path}.{k}" if path else k)
        elif isinstance(obj, list) and obj:
            lists.append((name, path, len(obj)))
            for i, v in enumerate(obj):
                collect_lists(v, name, f"{path}[{i}]")

    per_file_lists: list[tuple[str, str, int]] = []
    by_file: dict[str, list[tuple[str, str, int]]] = {}
    for name in sorted(touched_files):
        collect_lists(products[name], name)
    rng.shuffle(lists)
    for tup in lists:
        by_file.setdefault(tup[0], []).append(tup)
    for name in sorted(by_file):
        rng.shuffle(by_file[name])
        per_file_lists.extend(by_file[name][:per_file])
    for name, p, n in per_file_lists:
        if n < 2:
            continue
        recipes.append(("trunc", f"{name}\x00{p}", None))
        recipes.append(("reverse", f"{name}\x00{p}", None))

    # ---- ③ 布尔翻面 ----------------------------------------------------
    bools: list[tuple[str, str, bool]] = []

    def collect_bools(obj, name, path=""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                collect_bools(v, name, f"{path}.{k}" if path else k)
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                collect_bools(v, name, f"{path}[{i}]")
        elif isinstance(obj, bool):
            bools.append((name, path, obj))

    for name in sorted(touched_files):
        collect_bools(products[name], name)
    rng.shuffle(bools)
    per_file_bools: list[tuple[str, str, bool]] = []
    bf: dict[str, list[tuple[str, str, bool]]] = {}
    for tup in bools:
        bf.setdefault(tup[0], []).append(tup)
    for name in sorted(bf):
        rng.shuffle(bf[name])
        per_file_bools.extend(bf[name][:per_file])
    for name, p, v in per_file_bools[:MAX_MUT]:
        recipes.append(("flip", f"{name}\x00{p}", not v))

    # ---- ④ 删产物（**排最后**）-----------------------------------------
    for name in sorted(touched_files):
        recipes.append(("del", name, None))

    return recipes[:MAX_MUT * 4]


def apply_recipe(products: dict[str, Any], rid: str, target: str,
                 value: Any) -> dict[str, Any] | None:
    """把一条配方作用到产物上。

    ⚠️ **只深拷贝被这条配方动到的那一份产物**，其余**按引用共享**。
    全量深拷贝是 0.098 s（`candidates.json` + `scored.json` 各 ~2 MB），
    每条用例 75 条配方 ⇒ ~7 s/用例 ⇒ 66 条用例 ~460 s + 慢用例，实测跑爆超时。
    共享未动产物是**安全**的：变异只改 `target` 指的那一份，用例读其余产物时
    拿到的就是真值 —— 而「读真值」正是它应该做的。
    ⚠️ 例外是 `del`：它**要求键在**（用例要能证明「产物不在位」会被抓到），
    所以 `del` 走 `dict(products)` 浅拷贝 + `pop`（浅拷贝只复制顶层键，O(1)）。
    """
    if rid == "del":
        m = dict(products)
        m.pop(target, None)
        return m
    name, _, path = target.partition("\x00")
    if name not in products:
        return None
    base = products[name]
    m = dict(products)                       # 浅拷贝顶层：未动产物按引用共享
    if rid == "set":
        m[name] = copy.deepcopy(base)
        return m if set_by_path(m[name], path, value) else None
    if rid == "flip":
        m[name] = copy.deepcopy(base)
        return m if set_by_path(m[name], path, value) else None
    if rid == "trunc":
        m[name] = copy.deepcopy(base)
        arr = get_by_path(m[name], path)
        if isinstance(arr, list) and len(arr) >= 2:
            del arr[len(arr) // 2:]
            return m
        return None
    if rid == "reverse":
        m[name] = copy.deepcopy(base)
        arr = get_by_path(m[name], path)
        if isinstance(arr, list) and len(arr) >= 2:
            arr.reverse()
            return m
        return None
    return None


# --------------------------------------------------------------- 定向变异
def cfg_mutations(cfg: dict[str, Any]) -> list[tuple[str, dict]]:
    """**变异配置对象**。

    ⚠️ 有一批用例根本不读产物 `p`，读的是 `cfg`（配置）——
    比如「每根轴非空无重复」「每个来源可选」「指纹是口径的函数」「权重和为 1」。
    只变异 `p` 的话，这些用例**永远**打不动，然后被误判成「恒真」。
    靶必须覆盖**用例真的读过的每一个入参**，不只是产物。

    ⚠️ 这里是**无条件**生成的，不用 `touched` 去筛：探针只包了 `p`，
    读 `cfg` 的用例 `touched` 是空的 ⇒ 用空靶集筛 ⇒ 一条变异都生成不出来。
    """
    muts: list[tuple[str, dict]] = []
    for axis in (cfg.get("axes") or {}):
        m = copy.deepcopy(cfg)
        m["axes"][axis] = []
        muts.append((f"清空轴 cfg.axes.{axis}", m))
        m2 = copy.deepcopy(cfg)
        v = list(m2["axes"][axis])
        if v:
            m2["axes"][axis] = v + [v[0]]
            muts.append((f"给 cfg.axes.{axis} 塞一个重复值", m2))

    # 来源信任表：加一个轴里没有的键 / 删掉轴里有的键
    for axis, catalog in (("source", "source_trust"), ("kind", "kind_priority")):
        if axis in (cfg.get("axes") or {}) and isinstance(cfg.get(catalog), dict):
            m = copy.deepcopy(cfg)
            m[catalog]["幽灵条目"] = 0.5
            muts.append((f"往 cfg.{catalog} 加一个轴里没有的键", m))
            m2 = copy.deepcopy(cfg)
            live = m2["axes"][axis][0]
            if live in m2[catalog]:
                del m2[catalog][live]
            muts.append((f"从 cfg.{catalog} 删掉轴里有的 `{live}`", m2))

    # 效用权重：让和不为 1
    if isinstance(cfg.get("utility"), dict):
        m = copy.deepcopy(cfg)
        m["utility"]["w_relevance"] = float(m["utility"].get("w_relevance", 0.4)) + 0.5
        muts.append(("把 cfg.utility.w_relevance 抬高 0.5（看权重和是否还守 1）", m))

    # 指纹：改一个**不参与**协议的字段 —— 看指纹会不会被无关字段带走
    m = copy.deepcopy(cfg)
    m["seed"] = int(m.get("seed", 0)) + 1
    muts.append(("改 cfg.seed（看指纹是否被无关字段带走）", m))

    # 预算：把 min_per_source 抬到超出轴数（看是否如实报不可行）
    if isinstance(cfg.get("budget"), dict):
        m = copy.deepcopy(cfg)
        m["budget"]["min_per_source"] = len(cfg.get("axes", {}).get("source", [])) + 5
        muts.append(("把 cfg.budget.min_per_source 抬到来源数之上", m))
        m2 = copy.deepcopy(cfg)
        m2["budget"]["reserved_tokens"] = int(m2["budget"]["tokens"]) + 1
        muts.append(("把 reserved_tokens 抬到超过 tokens（容量变负）", m2))

    # 压缩折扣：压到 0（= 压缩免费 ⇒ 该被"压缩不该免费"的判据抓住）
    if isinstance(cfg.get("compress"), dict):
        m = copy.deepcopy(cfg)
        m["compress"]["utility_discount"] = 0.0
        muts.append(("把 cfg.compress.utility_discount 压到 0（= 压缩免费）", m))

    # ⚠️ **幽灵门槛键**：`every_acceptance_threshold_is_wired` 的目标就是
    # 「配置里有一个键，但源码里没人读它」。往 `acceptance` 里塞一个
    # 源码中不存在的键 —— 这条用例**只能**被这种变异打红（它读的是 `cfg` 的键集，
    # 产物里没有任何东西是它的靶）。
    if isinstance(cfg.get("acceptance"), dict):
        m = copy.deepcopy(cfg)
        m["acceptance"]["幽灵门槛_没人读我"] = 1
        muts.append(("往 cfg.acceptance 塞一个源码里没人读的键", m))

    return muts


def src_patches() -> list[tuple[str, Callable[[], Any]]]:
    """**打源码补丁**：把某个纯函数 / 外部依赖改坏，看用例是否红。

    ⚠️ 有一批用例读的是**源码里的纯函数**（两种打分实现互校、背包三算法互校、
    协议指纹），产物里没有任何东西能让它们红 —— 唯一的靶就是**函数本身**。
    `gen()` 是生成器：`next` 一次装补丁，`next` 第二次还原（`finally` 保证）。
    """
    import subprocess as _sp

    from context import score as S
    from context import config as CF
    from context import knapsack as K
    from context import report as R
    from context import cli as CLI

    def _swap(mod, name, bad):
        def gen():
            orig = getattr(mod, name)
            setattr(mod, name, bad)
            yield
            setattr(mod, name, orig)
        return gen

    def _swap_subprocess_run():
        """让 `subprocess.run` 假装 CLI 的 `--help` **没印标记**。

        ⚠️ `every_subcommand_help_declares_readwrite` 唯一的靶是**真的子进程输出**
        （它 `subprocess.run(["python","main.py",cmd,"--help"])`）——
        产物、配置、纯函数都不是它的输入。而**跑一次真子进程要 ~2 s**（6 个子命令）
        ⇒ 在 20 s 预算里连 10 条变异都试不完，实测被时间裁掉。
        所以这里**换掉 `subprocess.run` 本身**：返回一份「标记被删掉」的假 help。
        这对应一种真缺陷：**有人改了子命令的 `description=`，忘了带标记**。
        """
        def gen():
            orig = _sp.run

            class _Res:
                def __init__(self, out):
                    self.returncode = 0
                    self.stdout = out
                    self.stderr = ""

            def fake_run(cmd, *a, **k):
                # 只替换 `--help` 调用；其它子进程（如果有）走原路
                if isinstance(cmd, (list, tuple)) and "--help" in cmd:
                    real = orig(cmd, *a, **k)
                    # 把标记词从输出里抠掉（模拟「忘了写标记」）
                    out = (real.stdout or "").replace("会写盘", "").replace("只读", "")
                    return _Res(out)
                return orig(cmd, *a, **k)

            _sp.run = fake_run
            yield
            _sp.run = orig
        return gen

    return [
        # ---- 打分：让两条独立实现分叉 ----
        ("让 utility_accumulate 与 weighted 差一个常数（= 两条独立实现漂移）",
         _swap(S, "utility_accumulate",
               lambda c, cfg: S.utility_weighted(c, cfg) + 1e-6)),
        # ---- 四维单调性：给某一维负权重 ----
        ("把 utility_weighted 改成「reliability 的权重取负」"
         "（= 某一维抬高反而降效用）",
         _swap(S, "utility_weighted",
               lambda c, cfg: (cfg["utility"]["w_relevance"] * float(c["relevance"])
                               + cfg["utility"]["w_priority"] * float(c["priority"])
                               + cfg["utility"]["w_freshness"] * float(c["freshness"])
                               - cfg["utility"]["w_reliability"] * float(c["reliability"]))
               * S.len_discount(int(c["tokens"]), cfg))),
        # ---- 长度折扣：反单调（越短反而越低）----
        ("让长度折扣随 token 变大而**变大**（= 反单调，与『越短越划算』相反）",
         _swap(S, "len_discount",
               lambda tokens, cfg: 1.0 + 0.35 * (tokens / float(cfg["budget"]["tokens"])))),
        # ---- 背包：让上界不成立 ----
        ("把分数上界压到 DP 之下（= 上界不成立）",
         _swap(K, "knapsack_bound", lambda items, capacity: -1e9)),
        # ---- 指纹：每次都不一样 ----
        ("让协议指纹每次都不一样（= 指纹不是口径的函数）",
         _swap(CF, "protocol_digest", lambda cfg: f"unstable-{id(cfg)}")),
        # ---- 报告：掺一个**非确定性**（= 渲染器读了运行期状态）----
        ("让 report.render 每次输出不一样（= 渲染器不是产物的纯函数）",
         _swap(R, "render", lambda p: (_nondet_md(), _nondet_html()))),
        # ---- 子命令 help 标记 ----
        ("让 CLI 的 `--help` 丢掉 `会写盘`/`只读` 标记（= 有人改了 description 忘了带）",
         _swap_subprocess_run()),
    ]


_NONDET_COUNTER = {"n": 0}


def _nondet_md() -> str:
    _NONDET_COUNTER["n"] += 1
    return f"# 报告（第 {_NONDET_COUNTER['n']} 次渲染）\n" + "\n".join(
        f"## {s}" for s in ("概览",)) + "\n"


def _nondet_html() -> str:
    return f"<html>{_NONDET_COUNTER['n']}</html>"


def _swap_class(cls, name, bad):
    def gen():
        orig = getattr(cls, name)
        setattr(cls, name, bad)
        yield
        setattr(cls, name, orig)
    return gen


def targeted_mutations(products, cfg, sources, tasks):
    """前三段打不动的用例，给一条手工构造的破坏（每条写清对应哪种真缺陷）。"""
    T: dict[str, list[tuple[str, Callable[[], Any]]]] = {}

    def add(name, why, fn):
        T.setdefault(name, []).append((why, fn))

    def mut(fn):
        def inner():
            m = copy.deepcopy(products)
            fn(m)
            return m
        return inner

    # ---- 版本清单与实际产物一致 ----
    def _drop_version_file(m):
        v = m["version.json"]
        if v["versioned_files"]:
            v["versioned_files"] = v["versioned_files"][:-1]
    add("version_digest_covers_every_declared_file",
        "版本清单里删掉一个文件（= 声明的文件集与实际产物漂移）",
        mut(_drop_version_file))

    # ---- 去重会计 ----
    def _break_dedup_accounting(m):
        d = m["dedup.json"]
        d["n_removed"] = max(0, d["n_removed"] - 1)
    add("dedup_and_conflict_preserve_total_accounting",
        "把去重删掉的条数改小 1（= 进/出会计不平）",
        mut(_break_dedup_accounting))

    # ---- 冲突：来源数 ----
    def _break_conflict_sources(m):
        for r in m["conflicts.json"]["rows"]:
            r["n_contenders"] = 1
            return
    add("conflicts_have_at_least_two_contenders",
        "把一条冲突的竞争者数改成 1（= 同来源的『冲突』不算冲突）",
        mut(_break_conflict_sources))

    # ---- 压缩：无损（应被抓住）----
    def _make_lossless(m):
        for r in m["compress.json"]["rows"]:
            r["utility_loss"] = 0.0
            r["utility_after"] = r["utility_before"]
            return
    add("compression_utility_loss_is_positive",
        "把一条压缩的效用损失改成 0（= 伪装成无损压缩）",
        mut(_make_lossless))
    add("compression_never_increases_utility",
        "把压缩后的效用改到高于压缩前（= 压缩反而变好）",
        mut(_make_lossless))

    def _break_ratio_tokens(m):
        for r in m["compress.json"]["rows"]:
            r["tokens_after"] = r["tokens_before"] + 4
            return
    add("compression_reduces_tokens",
        "把压缩后的 token 改成比压缩前还多（= 压缩没减体积）",
        mut(_break_ratio_tokens))

    def _break_cheaper_ratio(m):
        by: dict[str, list] = {}
        for r in m["compress.json"]["rows"]:
            by.setdefault(r["cid"], []).append(r)
        for cid, rs in by.items():
            if len(rs) >= 2:
                rs[0]["tokens_after"] = rs[-1]["tokens_after"] + 8
                return
    add("a_cheaper_ratio_never_keeps_more_tokens",
        "让低比率档反而保留更多 token（= 压缩档位单调性破了）",
        mut(_break_cheaper_ratio))

    # ---- 背包：DP 输给贪心 ----
    def _break_greedy(m):
        for r in m["crosscheck.json"]["knapsack"]["rows"]:
            r["greedy"] = r["dp"] + 1.0
            return
    add("greedy_never_beats_dp",
        "把一条贪心读数抬到 DP 之上（= 贪心打败了最优解，不可能）",
        mut(_break_greedy))

    def _break_bound(m):
        for r in m["crosscheck.json"]["knapsack"]["rows"]:
            r["bound"] = r["dp"] - 1.0
            return
    add("dp_never_exceeds_the_fractional_bound",
        "把分数上界压到 DP 之下（= 上界不成立）",
        mut(_break_bound))

    # ---- 阈值被引用 ----
    def _break_wired(m):
        pass   # 由源码补丁覆盖（这条读 cfg 的键集），这里留空以显式声明无产物靶
    add("every_acceptance_threshold_is_wired",
        "删掉一个门槛键的引用（= 写了门槛却没人读；此条靠源码补丁/配置变异打）",
        mut(_break_wired))

    # ---- 期望条数 ----
    def _break_exp_counts(m):
        e = m["expectations.json"]
        e["n"] = e.get("n", 0) + 1
    add("expectations_counts_add_up",
        "把期望总条数 +1（= 计数与明细对不上）",
        mut(_break_exp_counts))

    # ---- 汇总与来源一致 ----
    def _break_summary(m):
        s = m["summary.json"]
        s["n_candidates"] = s["n_candidates"] + 1
    add("summary_counts_match_their_sources",
        "把 summary 的候选数 +1（= 汇总与产物对不上）",
        mut(_break_summary))

    def _break_summary_acc(m):
        m["summary.json"]["acceptance"]["n"] = m["acceptance.json"]["n"] + 1
    add("summary_reports_the_acceptance_and_adversarial_counts",
        "把 summary 里的门槛总数改错（= 汇总的核对计数与 acceptance.json 不一致）",
        mut(_break_summary_acc))

    # ---- 增益 ----
    def _break_gain(m):
        pk = m["packs.json"]
        pk["gain_over_best_baseline"] = float(pk["gain_over_best_baseline"]) * 2.0
    add("the_gain_over_baseline_is_consistent",
        "把「相对最强基线的增益」乘 2（= 报出来的增益与效用/基线对不上）",
        mut(_break_gain))

    # ---- 归因份额 ----
    def _break_attr_sum(m):
        rows = m["attribution.json"]["rows"]
        if rows:
            rows[0]["utility_share"] = round(rows[0]["utility_share"] + 0.01, 6)
    add("attribution_shares_sum_to_one",
        "把一条来源的效用份额加 0.01（= 份额不再和为 1）",
        mut(_break_attr_sum))

    # ---- 报告：塞一个渲染器不认识的章节数 ----
    def _break_report_sections(m):
        m["summary.json"] = copy.deepcopy(m.get("summary.json") or {})
        m["summary.json"].setdefault("n_cells", 0)
    add("report_is_a_pure_function_of_the_products",
        "往 summary 里塞一个渲染器不认识的键（= 报告输入超出产物集）",
        mut(_break_report_sections))

    # ---- 时间键：塞一个实测耗时 ----
    def _inject_elapsed(m):
        m["candidates.json"]["rows"][0]["wall_clock_s"] = 1.23
    add("no_undeclared_time_key_in_the_versioned_products",
        "往候选里塞一个 `wall_clock_s`（= 实测耗时混进模型读数）",
        mut(_inject_elapsed))

    # ---- 输入完整性 ----
    def _break_inputs(m):
        m.pop("packs.json", None)
    add("adversarial_cases_all_ran_with_their_inputs_present",
        "删掉 packs.json（= 对抗层该读的产物不在位）",
        mut(_break_inputs))

    def _break_inputs_decl(m):
        adv = m["adversarial.json"]
        if adv["inputs_present"]:
            adv["inputs_present"] = adv["inputs_present"][:-1]
    add("adversarial_cases_all_ran_with_their_inputs_present",
        "把 inputs_present 里删掉一个（= 声明的输入集与实际不符）",
        mut(_break_inputs_decl))

    # ---- 期望 id 唯一 ----
    def _dup_exp_id(m):
        rows = m["expectations.json"]["rows"]
        if len(rows) >= 2:
            rows[1]["id"] = rows[0]["id"]
    add("expectations_have_unique_ids",
        "把两条期望的 id 改成一样（= 期望清单有重号）",
        mut(_dup_exp_id))

    # ---- 报告小节齐全 ----
    def _break_report_sections(m):
        # 让渲染器认不出 summary：删掉一个渲染器要读的键 ⇒ 小节缺失
        s = m["summary.json"]
        for k in ("n_candidates", "capacity", "tokens_used"):
            s.pop(k, None)
    add("report_mentions_every_declared_section",
        "删掉 summary 里渲染器要读的键（= 报告缺小节）",
        mut(_break_report_sections))

    # ---- 报告数字来自产物 ----
    def _break_report_numbers(m):
        # 报告的数字取自 summary；把 summary 的关键数字改到与 pack 不符
        m["summary.json"]["tokens_used"] = int(m["summary.json"]["tokens_used"]) + 7
    add("report_numbers_match_the_products",
        "把 summary 的 tokens_used +7（= 报告印的数字与产物对不上）",
        mut(_break_report_numbers))

    # ---- 门槛被引用（读 cfg 与源码）----
    def _break_wired_ghost(m):
        pass   # 见 cfg_mutations 的 `幽灵门槛键`
    add("every_acceptance_threshold_is_wired",
        "加一个源码里没人读的门槛键（= 写了门槛却没人读；见 cfg 变异）",
        mut(_break_wired_ghost))

    return T


# --------------------------------------------------------------------- 主流程
def main() -> int:
    cfg = load_config(ROOT / "configs" / "default.json", root=ROOT)

    products: dict[str, Any] = {}
    for f in sorted((ROOT / "out").glob("*.json")):
        products[f.name] = json.loads(f.read_text(encoding="utf-8"))

    sources = SP.load_sources(cfg, ROOT)
    tasks = SP.load_tasks(cfg, ROOT)
    specs = (sources, tasks)

    # ---- 基线：每条必须先是绿的 ----------------------------------------
    base = INV.run_adversarial(products, cfg, *specs)
    red = [r["name"] for r in base["cases"] if not r["held"]]
    if red:
        print("❌ 基线就有红的用例，先把它们修绿：")
        for r in base["cases"]:
            if not r["held"]:
                print(f"   - {r['name']}: {r['detail'][:110]}")
        return 1
    print(f"✅ 基线 {base['n_held']}/{base['n_cases']} 全绿，开始逐条变异")

    rng = random.Random(SEED)
    INV._register()
    by_name = {n: fn for n, fn in INV._CASES}
    targeted = targeted_mutations(products, cfg, sources, tasks)
    src = src_patches()

    results = []
    n_generic = n_target = n_unproven = n_timeout = 0
    for name in sorted(by_name):
        fn = by_name[name]
        deadline = time.monotonic() + CASE_TIME_BUDGET_S

        # ---- 探针：记下这条用例真正读过的键 ----------------------------
        probe = Probe(products)
        try:
            fn(probe, cfg, specs, [])
        except Exception:                                # noqa: BLE001
            pass
        touched = set(probe.touched)

        killer = None
        kind = None
        timed_out = False

        # ---- ① 通用变异（只动产物；**惰性深拷贝**）--------------------
        for rid, target, val in generic_mutations(products, touched, rng):
            if time.monotonic() > deadline:
                timed_out = True
                break
            mutated = apply_recipe(products, rid, target, val)
            if mutated is None:
                continue
            try:
                held, _ = fn(mutated, cfg, specs, [])
            except Exception:                            # noqa: BLE001
                held = False
            if not held:
                label = target.replace("\x00", ":") if rid != "del" else target
                killer, kind = f"{rid} {label} -> {val!r}", "generic"
                break

        # ---- ② 变异**配置对象** ----------------------------------------
        # ⚠️ 给每一段自己的**子预算**：`every_subcommand_help_declares_readwrite`
        # 跑一次要 1.75 s（6 个子进程），cfg 变异里它一条都不吃（它不读 cfg），
        # 但会**白烧 45 s** 把总预算耗光 ⇒ 真正能打红它的源码补丁（③）永远轮不到。
        # 子预算保证每一段都有机会。
        stage_deadline = min(deadline, time.monotonic() + CASE_TIME_BUDGET_S / 3)
        if killer is None and not timed_out:
            for desc, alt in cfg_mutations(cfg):
                if time.monotonic() > stage_deadline:
                    break
                try:
                    held, _ = fn(products, alt, specs, [])
                except Exception:                        # noqa: BLE001
                    held = False
                if not held:
                    killer, kind = desc, "cfg"
                    break

        # ---- ③ 打源码补丁（纯函数）------------------------------------
        stage_deadline = min(deadline, time.monotonic() + CASE_TIME_BUDGET_S / 3)
        if killer is None and not timed_out:
            for why, gen in src:
                if time.monotonic() > stage_deadline:
                    break
                g = gen()
                try:
                    next(g)
                    try:
                        held, _ = fn(products, cfg, specs, [])
                    except Exception:                    # noqa: BLE001
                        held = False
                finally:
                    try:
                        next(g)
                    except StopIteration:
                        pass
                if not held:
                    killer, kind = why, "source"
                    break

        # ---- ③′ 若前两段都没打红，回到 ② 用剩余预算继续试 ---------------
        # ⚠️ **只在④之前、且剩余预算还够跑几条时**才重试 —— 否则它会
        # 把剩余预算全烧在一个**根本不读 cfg** 的用例上（实测：
        # `every_subcommand_help_declares_readwrite` 跑一次 1.75 s，
        # 重试 10 条就 17 s，把 ④ 的定向变异挤没了）。
        # 判据用「剩余预算 > 单条成本的 3 倍」的粗估 —— 宁可少试，不可卡死。
        if killer is None and not timed_out:
            remaining = deadline - time.monotonic()
            if remaining > 3.0:
                for desc, alt in cfg_mutations(cfg):
                    if time.monotonic() > deadline:
                        break
                    try:
                        held, _ = fn(products, alt, specs, [])
                    except Exception:                    # noqa: BLE001
                        held = False
                    if not held:
                        killer, kind = desc, "cfg"
                        break

        # ---- ④ 定向变异 -----------------------------------------------
        if killer is None and not timed_out:
            for why, make in targeted.get(name, []):
                mutated = make()
                try:
                    held, _ = fn(mutated, cfg, specs, [])
                except Exception:                        # noqa: BLE001
                    held = False
                if not held:
                    killer, kind = why, "targeted"
                    break

        if killer is None and timed_out:
            n_timeout += 1
            print(f"  ⏱ {name:56s} 超出 {CASE_TIME_BUDGET_S:.0f}s 预算，未能证明")
        elif killer is None:
            n_unproven += 1
            print(f"  ❓ {name:56s} 通用与定向变异都没能打红")
        elif kind in ("generic", "cfg"):
            n_generic += 1
        else:
            n_target += 1
        results.append({"name": name, "killer": killer, "kind": kind,
                        "timeout": timed_out})

    print()
    print("=" * 78)
    unproven = [r for r in results if r["killer"] is None]
    timeouts = [r for r in results if r["timeout"]]
    if unproven:
        print(f"❌ {len(unproven)} 条用例**没能被证明能红**"
              f"（其中 {len(timeouts)} 条是被时间预算裁掉的）：")
        for r in unproven:
            tag = "⏱" if r["timeout"] else "❓"
            print(f"   {tag} {r['name']}")
        print("   ⇒ 它们可能恒真，也可能只是变异没打中靶 / 没跑完 —— 必须分清。")
    else:
        print(f"✅ 全部 {len(results)} 条用例都能红"
              f"（通用/配置变异 {n_generic} 条 / 定向与源码 {n_target} 条）")

    (ROOT / "diagnostics" / "mutation.json").write_text(
        json.dumps({"n_cases": len(results),
                    "n_proven": len(results) - len(unproven),
                    "n_generic": n_generic, "n_targeted": n_target,
                    "n_timeout": len(timeouts),
                    "seed": SEED, "max_mut": MAX_MUT,
                    "case_time_budget_s": CASE_TIME_BUDGET_S,
                    "results": results}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8", newline="\n")
    print("结论已落 diagnostics/mutation.json")
    return 0 if not unproven else 1


if __name__ == "__main__":
    raise SystemExit(main())
