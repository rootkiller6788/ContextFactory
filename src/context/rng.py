"""确定性伪随机：只用一个 64 位 LCG。

为什么不用 `random`：`random` 的实现随 Python 版本变（3.11 起 Mersenne 的
`randbytes` 行为变过），而本项目要求「**同一份配置跑两次逐位相同**」。
自己写一个 12 行的 LCG，跨版本就锁死了。

⚠️ LCG 的质量**足够**因为本项目只用它做两件事：
① 候选生成时的**抖动**（同一档位里造出差异）；② 压缩器的**抽样**。
它**不做**任何统计推断 —— 需要统计的地方（打分、背包）都是确定性的。
"""

from __future__ import annotations

#: Numerical Recipes 的常数（已知不差，且足够快）。
_A = 6364136223846793005
_C = 1442695040888963407
_MASK = (1 << 64) - 1


class Rng:
    """64 位线性同余发生器（LCG）。

    状态只有 64 位，`next_u64()` 走一步，`next_float()` 取高 53 位映射到 [0,1)。
    """

    __slots__ = ("_s",)

    def __init__(self, seed: int) -> None:
        # 种子 0 会让 LCG 退化（某些参数下第一步就回到同一状态），
        # 用常数兜底 —— 这是 LCG 的经典坑。
        s = int(seed) & _MASK
        self._s = s if s else 0x9E3779B97F4A7C15

    def next_u64(self) -> int:
        self._s = (self._s * _A + _C) & _MASK
        return self._s

    def next_float(self) -> float:
        """[0, 1) 上的浮点。用高 53 位（低位的周期短）。"""
        return (self.next_u64() >> 11) * (1.0 / (1 << 53))

    def randint(self, lo: int, hi: int) -> int:
        """闭区间 [lo, hi] 上的整数（`hi <= lo` 时返回 `lo`）。"""
        if hi <= lo:
            return lo
        span = hi - lo + 1
        return lo + int(self.next_u64() % span)

    def choice(self, seq):
        if not seq:
            raise ValueError("choice() 的序列是空的")
        return seq[self.next_u64() % len(seq)]

    def shuffled(self, seq):
        """Fisher-Yates 的原地版（返回新列表，不改入参）。"""
        out = list(seq)
        for i in range(len(out) - 1, 0, -1):
            j = self.next_u64() % (i + 1)
            out[i], out[j] = out[j], out[i]
        return out

    def fork(self, tag: str) -> "Rng":
        """派生一个**子流**：同一 `tag` 永远派生出同一个子流。

        ⚠️ 这是本条项目的核心纪律：**不同阶段不许共用一个 Rng 实例**。
        否则「给打分阶段加一个 `rng.next_float()`」会连带改掉压缩阶段抽到的样本
        ⇒ 一次无关的改动让全套读数漂移，而没有任何地方会提示。
        """
        h = 0xCBF29CE484222325  # FNV-1a offset basis
        for ch in tag.encode("utf-8"):
            h ^= ch
            h = (h * 0x100000001B3) & _MASK
        return Rng(self._s ^ h)


def tensor_rng(seed: int, tag: str) -> Rng:
    """按 `(seed, tag)` 取一个确定性子流 —— 调用点不用自己 `fork`。"""
    return Rng(seed).fork(tag)
