"""证明 `verify` 的「版本摘要可重算」这条判据**能红**。

为什么单独写一个
----------------
`prove_cases_can_fail.py` 证的是**对抗用例** —— 那些跑在流水线里、吃
`products` 字典的用例。而「版本摘要可重算」是**只读判据**：它跑在流水线之外，
读的是**盘上**产物（`out/*.json`）。

这不是随手放的位置 —— **它是这类错唯一能被抓住的地方**：流水线内的用例跑的时候，
版本清单本来就是个半成品（第二趟对抗还没跑），拿它去比对必然假红。
所以「算早了」这件事只能在**读盘**这一层验。

⇒ 它不在那张用例表里 ⇒ 必须**另外**证一次，否则它就是一条占位判据
（`SOUL.md`：一条从不触发的保险丝与没有保险丝无法区分）。

五个探针
--------
| # | 输入 | 期望 |
| --- | --- | --- |
| ① | 原封不动的产物 | **绿**（否则判据恒红，同样没用） |
| ② | 改 `version.json` 里印的号 | 红 |
| ③ | 改一份**被摘要覆盖**的产物的内容 | 红 |
| ④ | 从产物里删掉一份被声明的文件 | 红 |
| ⑤ | 把声明的文件列表改错 | 红 |

用法（在项目根）：
    python diagnostics/prove_verify_can_fail.py
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from context import cli as CLI          # noqa: E402


def _load() -> dict:
    return {f.name: json.loads(f.read_text(encoding="utf-8"))
            for f in sorted((ROOT / "out").glob("*.json"))}


def main() -> int:
    if not (ROOT / "out" / "version.json").exists():
        print("❌ out/ 里没有产物 —— 先跑 `python main.py run`")
        return 1

    base = _load()
    rows: list[tuple[str, bool, bool, str]] = []   # (探针, 期望, 实测, 说明)

    ok, note = CLI._version_is_recomputable(base)
    rows.append(("① 原封不动", True, ok, note))

    m = copy.deepcopy(base)
    m["version.json"]["version"] = "v1-000000000000"
    ok2, note2 = CLI._version_is_recomputable(m)
    rows.append(("② 改印出来的号", False, ok2, note2))

    m = copy.deepcopy(base)
    key = "summary.json"
    victim = next(k for k, v in m[key].items() if isinstance(v, int))
    m[key][victim] = int(m[key][victim]) + 1
    ok3, note3 = CLI._version_is_recomputable(m)
    rows.append((f"③ 改 {key}.{victim}", False, ok3, note3))

    m = copy.deepcopy(base)
    dropped = m["version.json"]["versioned_files"][0]
    del m[dropped]
    ok4, note4 = CLI._version_is_recomputable(m)
    rows.append((f"④ 删掉 {dropped}", False, ok4, note4))

    m = copy.deepcopy(base)
    m["version.json"]["versioned_files"] = list(m["version.json"]["versioned_files"])[:-1]
    ok5, note5 = CLI._version_is_recomputable(m)
    rows.append(("⑤ 声明列表改错", False, ok5, note5))

    print(f"{'探针':<28} {'期望':<6} {'实测':<6} 说明")
    print("-" * 88)
    bad = 0
    for desc, want, got, note in rows:
        good = (got is want)
        bad += 0 if good else 1
        print(f"{desc:<28} {'绿' if want else '红':<6} "
              f"{'绿' if got else '红':<6} {'✓' if good else '✗'} {note[:52]}")

    print()
    if bad:
        print(f"❌ {bad} 个探针的行为与期望不符 —— 这条判据**不可信**")
        return 1
    print("✅ 五个探针全部符合期望：这条判据既**能红**、又**不是恒红**")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
