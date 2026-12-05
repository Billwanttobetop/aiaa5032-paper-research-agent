"""Public entry point for the team's question controller.

正式入口返回**自适应控制器**；固定流程仍保留，用于对照实验和回归测试。
"""

from .adapter import FixedController, build_controller as build_fixed_controller
from .adaptive import AdaptiveController, build_adaptive_controller

build_controller = build_adaptive_controller

__all__ = [
    "build_controller",
    "build_adaptive_controller",
    "build_fixed_controller",
    "AdaptiveController",
    "FixedController",
]
