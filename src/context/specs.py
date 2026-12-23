"""规格：来源目录（`SourceSpec`）与任务集（`Task`）的加载。

两者都是**只读输入**，放 `data/`；结论放 `out/`。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SourceSpec:
    """一个上下文来源。`trust` 由 `config.source_trust` 按 `trust_key` 注入。"""

    name: str
    n_items: int
    avg_latency_ms: float
    cost_per_1k_tokens: float
    description: str = ""

    def tokens(self, avg_len: int) -> int:
        return int(self.n_items * avg_len)


@dataclass(frozen=True)
class Task:
    """一个评估任务：需要哪一类信息、多少 token、主题是什么。"""

    task_id: str
    topic: str
    want_kind: str
    need_tokens: int
    #: 该任务「真正有用」的候选在四维上的理想画像（用于算 hit）。
    ideal_relevance: float
    ideal_freshness: float


def load_sources(cfg: dict[str, Any], root: Path) -> list[SourceSpec]:
    rel = cfg["paths"]["sources"]
    p = Path(rel)
    if not p.is_absolute():
        p = (root / p).resolve()
    if p.is_dir():
        p = p / "sources.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    out = [SourceSpec(
        name=s["name"],
        n_items=int(s["n_items"]),
        avg_latency_ms=float(s["avg_latency_ms"]),
        cost_per_1k_tokens=float(s["cost_per_1k_tokens"]),
        description=s.get("description", ""),
    ) for s in data["sources"]]
    declared = set(cfg["axes"]["source"])
    known = {s.name for s in out}
    if known != declared:
        raise KeyError(f"data 里的来源 {sorted(known)} 与 axes.source "
                       f"{sorted(declared)} 不一致")
    return out


def load_tasks(cfg: dict[str, Any], root: Path) -> list[Task]:
    rel = cfg["paths"]["tasks"]
    p = Path(rel)
    if not p.is_absolute():
        p = (root / p).resolve()
    # 任务集是**合成**的（由 seed 决定），不是磁盘上的静态文件 ——
    # 但允许磁盘覆盖（放 `data/tasks.json` 就优先用它）。
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8"))
        rows = data["tasks"]
    else:
        from .generate import synth_tasks
        rows = synth_tasks(cfg)
    return [Task(
        task_id=t["task_id"],
        topic=t["topic"],
        want_kind=t["want_kind"],
        need_tokens=int(t["need_tokens"]),
        ideal_relevance=float(t["ideal_relevance"]),
        ideal_freshness=float(t["ideal_freshness"]),
    ) for t in rows]
