"""Launch the single team application from the final-project folder.

用法：
    .venv/bin/python run.py           # 推荐：干净的 3.12 环境
    python3 run.py                    # 系统环境需为 3.10–3.13

`.deps` 只在“非虚拟环境 + Python 3.12”时加入搜索路径，避免遮蔽
venv 或系统里已正确安装的依赖。
"""
from pathlib import Path
import os
import runpy
import sys

if not ((3, 10) <= sys.version_info[:2] <= (3, 13)):
    raise SystemExit(
        f"需要 Python 3.10–3.13，当前是 {sys.version.split()[0]}。\n"
        "推荐使用项目根目录的虚拟环境：.venv/bin/python run.py"
    )

root = Path(__file__).resolve().parent
team = root / "team" if (root / "team" / "ui").is_dir() else root
os.chdir(team)
sys.path.insert(0, str(team))

in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
if (team / ".deps").exists() and not in_venv and sys.version_info[:2] == (3, 12):
    sys.path.insert(0, str(team / ".deps"))

runpy.run_module("ui.server", run_name="__main__")
