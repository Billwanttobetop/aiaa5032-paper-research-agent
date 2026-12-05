"""检索来源选择：默认 DeepSeek 官方 Search API，可切回 OpenAlex。"""

from __future__ import annotations

import os

from . import deepseek_search, openalex


def name() -> str:
    return (os.getenv("RESEARCH_PROVIDER") or "deepseek").strip().lower()


def search(query: str, per_page: int = 10, ori_question: str = "") -> dict:
    if name() == "openalex":
        return openalex.search(query, per_page=per_page)
    return deepseek_search.search(query, count=per_page, ori_question=ori_question)


def work(work_id: str) -> dict:
    """按 OpenAlex ID 取单篇；DeepSeek 结果由调用方缓存提供。"""
    return openalex.work(work_id)
