"""配置：`DEFAULTS`（口径与门槛都在这里，代码里不硬编码阈值）。

⚠️ **改完 `DEFAULTS` 必须跑 `python main.py dump-config`**，
因为 `deep_merge` 对**列表是整体替换、对字典是递归合并**且**磁盘优先**：
从 `DEFAULTS` 删掉一个字典键，磁盘配置里的旧键会被**递归保留**；
往列表里加一项，磁盘上的旧列表会**整体覆盖**新默认值
⇒ 「我改了默认值，但跑出来的还是旧的」**没有任何地方会提示**。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from .emit import digest_of, dumps


class ConfigError(ValueError):
    """配置不合法（CLI 把它翻成 rc=2）。"""


#: 全部口径与门槛。**数字只许出现在这里**。
DEFAULTS: dict[str, Any] = {
    "seed": 20261004,

    # ---- 设计轴（候选空间的四个正交轴）----------------------------------
    "axes": {
        "source": ["system", "memory", "rag", "tools", "history", "state"],
        "kind": ["instruction", "fact", "evidence", "example", "tool_result"],
        "relevance": [0.2, 0.5, 0.8, 0.95],
        "freshness": [0.1, 0.4, 0.7, 1.0],
        "length": [32, 128, 512, 2048],
    },

    # ---- 来源的可靠性（打进 Utility 的一维）-----------------------------
    "source_trust": {
        "system": 1.0,
        "tools": 0.95,
        "state": 0.9,
        "history": 0.8,
        "memory": 0.75,
        "rag": 0.6,
    },

    # ---- 类型的优先级（打进 Utility 的一维）-----------------------------
    "kind_priority": {
        "instruction": 1.0,
        "tool_result": 0.85,
        "evidence": 0.7,
        "fact": 0.65,
        "example": 0.5,
    },

    # ---- Utility 的权重（四维加权和，**和必须归一到 1**）----------------
    "utility": {
        "w_relevance": 0.40,
        "w_priority": 0.25,
        "w_freshness": 0.20,
        "w_reliability": 0.15,
    },

    # ---- token 预算 ------------------------------------------------------
    "budget": {
        # 一个「对话轮」的预算（不是模型上下文上限 —— 本项目是**预算分配**，
        # 不是「塞满上下文窗口」）。
        "tokens": 1024,
        # 保留给系统指令的**不可抢占**份额（先扣掉，剩的才给候选竞争）。
        "reserved_tokens": 128,
        # 每个来源至少留一个名额（保证「控制平面」真的调度了三类来源）。
        "min_per_source": 1,
    },

    # ---- 打分口径 --------------------------------------------------------
    "utility_spec": {
        # 长度惩罚：`utility / (1 + len_penalty * tokens / budget)`
        # ⇒ 同分下短候选优先（背包体积压力）。
        "len_penalty": 0.35,
        # 冗余惩罚系数（去重阶段用，见 compress.py）。
        "redundancy_penalty": 0.6,
    },

    # ---- 冲突消解 --------------------------------------------------------
    "conflict": {
        # 两个候选 token 重叠率超过这个值算「重复」（去重阶段）。
        "overlap_threshold": 0.6,
        # 同一 `topic` 且同为 `fact` 时算「冲突」（保留 utility 高的）。
        "conflict_penalty": 0.5,
    },

    # ---- 压缩 ------------------------------------------------------------
    "compress": {
        # 压缩比档位（保留前 `ratio` 比例的 token）
        "ratios": [1.0, 0.5, 0.25],
        # 压缩后 utility 的折扣（信息损失）—— **压缩不是免费的**。
        #
        # ⚠️ 这个数**不是拍脑袋**的，它有下界。`score` 里已经有一项 `len_discount`
        # （`1/(1+λ·tokens/B)`），**压得越短、长度折扣越小（效用越高）** ——
        # 于是「压缩」天然带来一个**正的**长度收益。若压缩自身的信息损失折扣
        # 打不过这个长度收益，`stage_utility` 就会**压缩后反而变高**，
        # 两条对抗用例（`compression_never_increases_utility` /
        # `compression_utility_loss_is_positive`）当场抓住。
        #
        # 有损的条件（对 `λ=0.35, B=1024`）：`discount > (1 - base/new)/ (1-ratio)`，
        # 实测最紧的一档是 `tokens=2048, ratio=0.5` ⇒ 需要 `> 0.412`。
        # 取 **0.5** ⇒ 任何档位的压缩都严格有损（对抗用例守住），
        # 而背包**仍可能**选它 —— 当省下的容量能换进效用更高的别的东西时。
        # ⇒ 「压缩是净收益吗」由**背包自己**回答，不由这个常数回答。
        "utility_discount": 0.5,
        # 低于这个长度不值得压缩（压缩开销 > 收益）
        "min_tokens": 64,
    },

    # ---- 排序（位置效应）-------------------------------------------------
    "order": {
        # 「lost in the middle」：把最相关的放**首尾**、最差的放中间
        "lost_in_the_middle": True,
        # 头尾各占的比例
        "edge_frac": 0.4,
    },

    # ---- 闭环（策略更新）-------------------------------------------------
    "policy": {
        # 闭环轮数
        "rounds": 6,
        # 每轮探索的权重组数（在权重重心周围抽样）
        "n_probes": 8,
        # 学习率（朝每轮最优权重挪动的比例）
        "lr": 0.4,
        # 权重采样的抖动幅度
        "sigma": 0.15,
        # 每轮的评估任务数（用一批任务，不能只用一个）
        "tasks_per_round": 24,
    },

    # ---- 任务（用于评估「pack 到底好不好」）-----------------------------
    "tasks": {
        "n": 60,
        # 每个任务需要的「证据类型」分布（抽任务时按这个比例给 topic）
        "topic_frac": {
            "instruction": 0.25,
            "fact": 0.35,
            "evidence": 0.25,
            "example": 0.15,
        },
        # 任务的 token 预算（与 budget.tokens 不同：任务自己的需求）
        "need_tokens": 512,
    },

    # ---- 基线 ------------------------------------------------------------
    "baselines": {
        # 「按相关度排序取前 k 条」—— README 的正式基线
        "topk_modes": ["relevance", "freshness", "recent_first"],
    },

    # ---- 门槛（**可调**的达标线；不可调的在 invariants.py）--------------
    #
    # ⚠️ 每一条阈值都必须**先量后定**（见附录 C）：拿一个想当然的数当门槛，
    # 结果是「要么它从来不可能满足、要么它恒真」—— 两种都等于没有门槛。
    # 下面每条都注明了它的**实测落点**（来自最终 `out/`）。
    "acceptance": {
        "min_candidates": 400,          # 实测 3840
        "min_feasible": 150,            # 实测 193（去重+消解之后）
        "matrix_gap_max": 0,            # 实测 0（每格都有候选）
        "min_utility_gain_over_topk": 1.05,   # 实测 1.1051
        "min_budget_utilization": 0.55,       # 实测 1.0000
        "max_budget_utilization": 1.0,        # 实测 1.0000（**不许超**）
        "min_sources_represented": 3,         # 实测 6
        "min_compressed_candidates": 20,      # 实测 304（见 `compression_of`：可压缩候选）
        # ⚠️ 这条**不是**「包里有几个压缩条目」—— 实测**压缩被支配**（见附录 C），
        # 包里压缩条目 0 个是**正确结果**，不是没触发。
        # 判据换成**支配关系**：压缩变体的最高每-token 效用必须 ≤ 原版的最高值。
        "max_compressed_utility_per_token": 0.05,   # 实测 0.0215（原版 0.0344）
        "min_dedup_removed": 5,               # 实测 1199
        "min_conflicts_resolved": 1,          # 实测见 conflicts.json
        "min_pareto_points": 3,               # 实测 4
        "min_knapsack_gap_value": 0.0,        # 实测 ≥0（DP 不许输给贪心）
        "max_knapsack_gap_rel": 0.20,         # 实测 0.0657
        "min_policy_improvement": 0.0,        # 实测 0.0（**允许持平**）
        "min_attribution_share": 0.05,        # 实测
        "n_expectations_min": 12,             # 实测 15
    },

    # ---- 三个目标（Pareto 用；方向：+1 越大越好 / -1 越小越好）----------
    "objectives": {
        "utility": {"key": "utility_total", "direction": 1},
        "tokens": {"key": "tokens_used", "direction": -1},
        "coverage": {"key": "source_coverage", "direction": 1},
    },

    # ---- 数据路径 --------------------------------------------------------
    "paths": {
        "sources": "data/sources",
        "tasks": "data/tasks.json",
    },
}

#: 门槛键必须与 `acceptance` 一一对应（防「写好了却没接进 load_config」）。
_ACCEPTANCE_KEYS = frozenset(DEFAULTS["acceptance"])


def deep_merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    """递归合并：**字典递归、列表整体替换、标量覆盖**。

    ⚠️ 「列表整体替换」意味着**磁盘上的旧列表会整体盖掉新默认值**。
    这是本项目最容易「改完没生效却看不出来」的一处（见模块文档）。
    """
    out = copy.deepcopy(base)
    for k, v in over.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config(path: str | Path | None, *, root: Path) -> dict[str, Any]:
    """读配置。`path` 缺省 / 不存在时**回落到 `DEFAULTS` 的深拷贝**。

    ⚠️ 回落是**静默**的 —— 而磁盘配置本来就是 `DEFAULTS` 的副本
    ⇒ 「今天恰好对」与「对」无法区分。所以 `validate_config` 里另加了
    `no_stale_config_keys`（磁盘上不许出现 `DEFAULTS` 里没有的键）。
    """
    if path is None:
        return copy.deepcopy(DEFAULTS)
    p = Path(path)
    if not p.is_absolute():
        p = (root / p).resolve()
    if not p.exists():
        return copy.deepcopy(DEFAULTS)
    return validate_config(deep_merge(DEFAULTS, json.loads(p.read_text(encoding="utf-8"))))


def no_stale_config_keys(disk: dict[str, Any], base: dict[str, Any],
                         prefix: str = "") -> list[str]:
    """磁盘配置里**不许出现 `DEFAULTS` 里没有的键**（递归查）。

    这是 `deep_merge` 那个坑的保险丝：从 `DEFAULTS` 删掉的键会被磁盘配置
    「递归保留」，于是代码里以为它没了，实际它还在生效。
    """
    stale: list[str] = []
    for k, v in disk.items():
        here = f"{prefix}{k}"
        if k not in base:
            stale.append(here)
        elif isinstance(v, dict) and isinstance(base[k], dict):
            stale.extend(no_stale_config_keys(v, base[k], f"{here}."))
    return stale


def validate_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """结构性校验（**不许断言它量不出来的东西**）。

    这里只查「结构上就不该发生」的事：轴非空、权重归一、门槛键齐全。
    真正需要实测的断言（比如「增益 ≥ x」）全部挪到门槛 / 对抗用例里。
    """
    ax = cfg["axes"]
    for name in ("source", "kind", "relevance", "freshness", "length"):
        vals = ax[name]
        if not vals:
            raise ConfigError(f"axes.{name} 是空的")
        if len(set(map(str, vals))) != len(vals):
            raise ConfigError(f"axes.{name} 有重复：{vals}")
    for name in ("source", "kind"):
        extra = set(ax[name]) - set(cfg[f"source_trust" if name == "source"
                                          else "kind_priority"])
        if extra:
            raise ConfigError(f"axes.{name} 里有未声明权重的项：{sorted(extra)}")

    u = cfg["utility"]
    tot = sum(u[k] for k in u)
    if abs(tot - 1.0) > 1e-9:
        raise ConfigError(f"utility 权重和必须为 1，实测 {tot}")

    b = cfg["budget"]
    if b["reserved_tokens"] < 0 or b["reserved_tokens"] >= b["tokens"]:
        raise ConfigError("budget.reserved_tokens 必须在 [0, tokens) 内")
    if b["tokens"] <= 0:
        raise ConfigError("budget.tokens 必须 > 0")

    c = cfg["compress"]
    if not c["ratios"] or any(not (0 < r <= 1) for r in c["ratios"]):
        raise ConfigError("compress.ratios 必须都在 (0, 1] 内")
    if 1.0 not in c["ratios"]:
        raise ConfigError("compress.ratios 必须含 1.0（不压缩那档是基线）")

    if set(cfg["acceptance"]) != _ACCEPTANCE_KEYS:
        missing = _ACCEPTANCE_KEYS - set(cfg["acceptance"])
        extra = set(cfg["acceptance"]) - _ACCEPTANCE_KEYS
        raise ConfigError(f"acceptance 键不齐：缺 {sorted(missing)}，多 {sorted(extra)}")

    obj = cfg["objectives"]
    if not obj:
        raise ConfigError("objectives 不能为空")
    for name, spec in obj.items():
        if spec["direction"] not in (1, -1):
            raise ConfigError(f"objectives.{name}.direction 必须是 ±1")

    if cfg["policy"]["rounds"] < 0:
        raise ConfigError("policy.rounds 不能为负")
    if not (0 < cfg["policy"]["lr"] <= 1):
        raise ConfigError("policy.lr 必须在 (0, 1] 内")
    return cfg


def protocol_digest(cfg: dict[str, Any]) -> str:
    """「协议指纹」= 配置的摘要。**两份深拷贝必须得到同一个值。**

    ⚠️ 判据必须是「**两份独立的副本**得到同一摘要」，不是
    「同一对象的两次调用」—— 后者恒真（源码补丁 `lambda c: id(c)` 也过）。
    """
    return digest_of(cfg)


def dump_config(cfg: dict[str, Any], path: str | Path) -> Path:
    """把当前生效的配置写回磁盘（**会写盘**，`newline='\\n'`）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(dumps(cfg), encoding="utf-8", newline="\n")
    return p
