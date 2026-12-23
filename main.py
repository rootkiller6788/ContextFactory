"""入口：`python main.py <cmd>`。

只做一件事：把 `src/` 挂到 `sys.path` 之后交给 `context.cli.main`。
"""

from __future__ import annotations

import sys
from pathlib import Path

_PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_PKG_ROOT / "src"))

from context.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
