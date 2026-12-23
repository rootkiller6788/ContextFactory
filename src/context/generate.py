"""候选生成（**扇出**）：把设计空间一次全部枚举出来。

候选空间 = `来源 × 类型 × 相关度档 × 新鲜度档 × 长度档` 的笛卡尔积，
每格再按 `n_per_cell` 造出若干条（**差异由 `(seed, 坐标)` 决定的子流给出**）。

⚠️ **「扇出」不等于「全组合」**：本项目不是 `6×5×4×4×4 = 1920` 条都造一份，
而是**每格造 `n_per_cell` 条**（默认 2）⇒ 1920 格 → 约 **3840 条候选**。
「每格至少一条」这条由对抗用例 `every_cell_has_at_least_one_candidate` 钉住 ——
否则某格空着，而 `matrix_gap` 类判据看不出来（它只看格数）。
"""

from __future__ import annotations

from typing import Any

from .rng import Rng
from .specs import SourceSpec, Task


def _topics(cfg: dict[str, Any], n: int) -> list[str]:
    return [f"topic-{i:03d}" for i in range(n)]


def candidate_cells(cfg: dict[str, Any]) -> list[tuple[str, str, float, float, int]]:
    """设计空间的**全部格点**（五维笛卡尔积）。顺序确定（按各轴声明序）。"""
    ax = cfg["axes"]
    out: list[tuple[str, str, float, float, int]] = []
    for s in ax["source"]:
        for k in ax["kind"]:
            for r in ax["relevance"]:
                for f in ax["freshness"]:
                    for ln in ax["length"]:
                        out.append((s, k, float(r), float(f), int(ln)))
    return out


def n_per_cell(cfg: dict[str, Any]) -> int:
    return int(cfg.get("_n_per_cell", 2))


def make_candidates(cfg: dict[str, Any], sources: list[SourceSpec],
                    tasks: list[Task]) -> list[dict[str, Any]]:
    """造候选。**每个候选是产物级字典**（渲染器只吃产物，不吃运行期对象）。"""
    rng = Rng(int(cfg["seed"])).fork("candidates")
    n_topics = max(1, len(tasks) // 3)
    topics = _topics(cfg, n_topics)
    n_per = n_per_cell(cfg)
    trust = cfg["source_trust"]
    prio = cfg["kind_priority"]
    by_name = {s.name: s for s in sources}

    rows: list[dict[str, Any]] = []
    idx = 0
    for s_name, k_name, rel, fresh, length in candidate_cells(cfg):
        for j in range(n_per):
            sub = rng.fork(f"{s_name}|{k_name}|{rel}|{fresh}|{length}|{j}")
            src = by_name[s_name]
            # 抖动：**只在格点内**抖，不跨档（否则「档位」这个轴失去意义）。
            jrel = _clip(rel + (sub.next_float() - 0.5) * 0.05)
            jfresh = _clip(fresh + (sub.next_float() - 0.5) * 0.05)
            # 长度抖动 ±12%（四舍五入到 4 的倍数，避免「长度档」被噪声抹平）
            jlen = max(4, int(round(length * (1 + (sub.next_float() - 0.5) * 0.24) / 4)) * 4)
            topic = topics[int(sub.next_u64() % n_topics)]
            # **合成内容负载**：一段候选「说的是什么」，用词袋表示。
            # ⚠️ 没有它，去重只能拿 `(topic, kind)` 当签名 ——
            # 那会让同一 `(source, kind)` 桶里 128 条候选互相全部判成重复，
            # 去重率 99.2%（实测），「去重」这个设计轴就成了一个删除器。
            # 词袋的**公共部分**由主题决定（同主题的候选确实重叠），
            # **私有部分**由 `(格点, j)` 决定（同主题的不同表述）。
            bag = _content_bag(topic, k_name, rel, fresh, length, j)
            rows.append({
                "cid": f"c{idx:05d}",
                "source": s_name,
                "kind": k_name,
                "topic": topic,
                "relevance": round(jrel, 4),
                "freshness": round(jfresh, 4),
                "tokens": jlen,
                "reliability": trust[s_name],
                "priority": prio[k_name],
                "latency_ms": src.avg_latency_ms,
                "cost": round(src.cost_per_1k_tokens * jlen / 1000.0, 6),
                "content": sorted(bag),
                # 长度档（**格点坐标**，与抖动后的 tokens 不同 —— 两个都留，
                # 因为「档位」是设计轴、「tokens」是实际体积，混了就核不动矩阵）
                "cell": {"source": s_name, "kind": k_name, "relevance": rel,
                         "freshness": fresh, "length": length},
            })
            idx += 1
    return rows


def _content_bag(topic: str, kind: str, rel: float, fresh: float,
                 length: int, j: int) -> set[str]:
    """一条候选的**合成词袋**（去重时算 Jaccard 用的就是它）。

    设计要点（**每一部分都有名字**）：

    - `topic:<t>`：主题标签 —— 同主题共享，这是「重叠」的主要来源；
    - `kind:<k>`：类型标签 —— 同类型共享；
    - `sub:<t>/<n>`：主题下的**子事实**（`n ∈ 0..3`）—— 这是关键：
      同一主题下**只有 4 个子事实**，所以 5 条同主题候选必然有重复；
    - 长度档／格点／私有标签：让**同主题、不同格点**的候选只在 `topic` 与
      `sub` 上重叠 —— 保留「多源佐证」这条设计轴（见下）。

    ⚠️ **`src`（表述）标签的粒度 = 长度的粒度**，这一条差点把 `length` 轴整根删掉。
    早先的写法是把 `length` 直接塞进 `src` 标签，而 `length ∈ {32,128,512,2048}`
    在**字符串上不会碰撞**：于是**不同长度档的候选只在 `topic`/`kind`/`sub` 上重叠**，
    Jaccard 恰好是 `3/8 = 0.375 < 0.6` ⇒ 不判重复。同主题的候选于是横跨全部 4 个长度档，
    去重只削掉**最低档（32）内部**的重复（实测 kept 240 条**全部**是 `length=32`），
    `length ∈ {128,512,2048}` 一条不剩 ⇒ `min_tokens=64` 的压缩**永不触发**，
    「压缩」这条设计轴与长度轴一起静默消失（`compress_log` 长度 0）。

    修法：把长度**折进 `sub`**（`length // 128`，4 档 → `0,1,4,16`），
    `src` 标签只留「表述」维（相关度档 + 私有标签）——
    ⇒ 同**主题 + 同长度档**的候选现在重叠到 `4/8 = 0.5`… `5/7 ≈ 0.71`，
    最高档（2048）对低档（32）的重叠落到 `3/7 ≈ 0.43 < 0.6` ⇒ 不判重复。
    于是：**高相关/长文段胜过矮相关/短碎片**（符合直觉），
    每个长度档都留下候选，压缩有了可压的对象。
    """
    # `length // 128`：4 档（32/128/512/2048）→ 0/1/4/16，粒度够粗才不会让
    # 「同主题」在长度维上被误判成完全无关。
    sub = (int(rel * 100) + int(fresh * 100) + length // 128 + j) % 4
    return {
        f"topic:{topic}",
        f"kind:{kind}",
        f"sub:{topic}/{sub}",
        f"src:{int(rel*100)}/{j}",
        f"len:{length // 128}",
    }


def _clip(x: float) -> float:
    return round(min(1.0, max(0.0, x)), 4)


def synth_tasks(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """合成任务集（`data/tasks.json` 不存在时用它）。

    任务的 `want_kind` 按 `config.tasks.topic_frac` 的分布给，
    而 `topic` 与候选的 topic 空间**对齐**（同一个 `topic-XXX` 命名）。
    """
    rng = Rng(int(cfg["seed"])).fork("tasks")
    n = int(cfg["tasks"]["n"])
    frac = cfg["tasks"]["topic_frac"]
    kinds = sorted(frac)              # 排序保证确定
    weights = [frac[k] for k in kinds]
    n_topics = max(1, n // 3)
    need = int(cfg["tasks"]["need_tokens"])
    rows: list[dict[str, Any]] = []
    for i in range(n):
        sub = rng.fork(f"task-{i}")
        # 轮盘赌选类型（weights 之和按配置应当为 1；不归一也不会崩）
        x = sub.next_float() * sum(weights)
        acc = 0.0
        kind = kinds[-1]
        for k, w in zip(kinds, weights):
            acc += w
            if x <= acc:
                kind = k
                break
        topic = f"topic-{int(sub.next_u64() % n_topics):03d}"
        rows.append({
            "task_id": f"t{i:03d}",
            "topic": topic,
            "want_kind": kind,
            "need_tokens": need,
            "ideal_relevance": round(0.75 + sub.next_float() * 0.25, 4),
            "ideal_freshness": round(0.5 + sub.next_float() * 0.5, 4),
        })
    return rows
