"""回归测试：在 `streamlit run app/web/app.py` 的 sys.path 形态下，`app` 必须解析为包。

历史 bug：streamlit 会把脚本所在目录 `app/web` 插到 `sys.path` 最前，而该目录下存在
同名 `app.py`，于是 `import app` 命中单文件模块，抛
`ModuleNotFoundError: No module named 'app.web'; 'app' is not a package`，
前端表现为永久「Running...」+ 白屏（Python 3.15 打印该异常时还会二次崩溃）。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENTRY = PROJECT_ROOT / "app" / "web" / "app.py"

_CHILD = """
import importlib
import sys

sys.path.insert(0, r"{script_dir}")  # 模拟 streamlit 插入脚本目录
sys.path.insert(1, r"{root}")        # 模拟 `python -m streamlit` 带上 cwd
importlib.import_module("app.web.app")

import app  # noqa: E402

print("PACKAGE" if hasattr(app, "__path__") else "MODULE")
"""


def test_entry_imports_under_streamlit_path_layout() -> None:
    code = _CHILD.format(script_dir=ENTRY.parent, root=PROJECT_ROOT)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert proc.returncode == 0, f"入口导入失败：\n{proc.stderr}"
    assert "PACKAGE" in proc.stdout, f"app 被解析成单文件模块：\n{proc.stdout}\n{proc.stderr}"
