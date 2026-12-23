"""序列化 / 摘要 / 产物读写。

三条铁律（工作区长期约定）：
① **所有写盘点加 `newline="\\n"`** —— Windows 上 `Path.write_text` 会把 `\\n`
   翻成 `\\r\\n`，于是「盘上文件的字节数」比渲染出来的文本多「行数」那么多字节；
② **`sort_keys=True`** —— 否则 `set` 迭代顺序会让两次 `run` 的产物不同；
③ **「版本摘要」只覆盖确定性产物** —— 显式列 `VERSIONED_FILES`，
   排除 `version.json`（自指 + 时间戳）、`timings.json`（耗时）、`report.*`（视图）。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

#: 参与版本摘要的产物（**顺序即列表顺序**，不要用 set）。
VERSIONED_FILES: tuple[str, ...] = (
    "sources.json",
    "candidates.json",
    "scored.json",
    "dedup.json",
    "conflicts.json",
    "packs.json",
    "budget.json",
    "compress.json",
    "order.json",
    "policy.json",
    "attribution.json",
    "matrix.json",
    "frontier.json",
    "baselines.json",
    "acceptance.json",
    "adversarial.json",
    "expectations.json",
    "config.json",
    "summary.json",
)

#: 不参与版本摘要的产物 —— 每一项都有**显式的理由**。
EXCLUDED: dict[str, str] = {
    "version.json": "自指（含自己的摘要）+ 时间戳",
    "timings.json": "实测耗时，随机器变",
    "report.md": "视图（可从其余产物重建）",
    "report.html": "视图",
}


def dumps(obj: Any) -> str:
    """本项目的唯一序列化口径：`indent=1` + `sort_keys=True` + 末尾一个换行。"""
    return json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def digest_of(obj: Any) -> str:
    """一个对象的短摘要（16 位十六进制）。

    ⚠️ 摘要走**压缩后的字节**（`separators` 去空格 + `sort_keys`），
    这样「加一个空格」不会改摘要，而「改一个数」一定改。
    """
    blob = json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_product(out_dir: Path, name: str, obj: Any) -> Path:
    """写一个产物。**`newline="\\n"` 是铁律**（见模块文档）。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / name
    p.write_text(dumps(obj), encoding="utf-8", newline="\n")
    return p


def read_products(out_dir: Path) -> dict[str, Any]:
    """读回 `out/` 里所有 `.json`（**按文件名排序**，保证遍历顺序确定）。"""
    out: dict[str, Any] = {}
    for p in sorted(out_dir.glob("*.json")):
        out[p.name] = json.loads(p.read_text(encoding="utf-8"))
    return out


def version_manifest(products: dict[str, Any]) -> dict[str, Any]:
    """只对 `VERSIONED_FILES` 里的产物求摘要。

    ⚠️ 缺一个文件就要**显式报出来** —— 静默跳过会让「版本没变」与
    「产物根本没生成」看起来一样。
    """
    missing = [n for n in VERSIONED_FILES if n not in products]
    if missing:
        raise KeyError(f"版本摘要缺这些产物：{missing}")
    lines = [f"{n}\0{digest_of(products[n])}" for n in VERSIONED_FILES]
    root = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:12]
    return {
        "version": f"v1-{root}",
        "n_versioned": len(VERSIONED_FILES),
        "versioned_files": list(VERSIONED_FILES),
        "excluded": EXCLUDED,
    }
