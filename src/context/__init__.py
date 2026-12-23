"""ContextFactory：上下文选择 / 压缩 / 预算优化。

形状：**扇出-收拢型·第六形态（预算约束下的选择空间）**。

被优化的对象是 `Model(x | C)` 里的 **C**。候选从
`来源 × 类型 × 相关度档 × 新鲜度档 × 长度档` 的笛卡尔积展开，
逐候选打分（Utility），收拢成**给定 token 预算 B 下的一个 Context Pack**。

与第三形态（量化设计空间）同形状，核心新增是**一个背包约束**
（`Σ tokens(c_i) ≤ B`）——README §5 说的「从 Prompt 拼接器升级成 Context Budget Optimizer」。
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
