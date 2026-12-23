"""归因：**只保留一个实现**，放在 `pareto.attribute`。

这个模块存在的唯一理由是**名字**：`attribution.json` 是一等产物，
而它由 `pareto.attribute` 产出。另开一个文件是为了让
`from . import attribution as A` 这条 import 不用去想「归因在哪」。
"""

from __future__ import annotations

from .pareto import attribute  # noqa: F401

__all__ = ["attribute"]
