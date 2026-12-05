"""深度判断：quick（找几篇就停）还是 deep（多轮、多角度）。

优先用模型判断，失败退回关键词规则。判断结果连同理由一起返回，
这样工具端能解释"为什么这次查得深/浅"。
"""

from __future__ import annotations

import json
import re

QUICK_WORDS = ("最新", "最近", "近期", "一篇", "有没有", "找一篇", "recent", "latest", "find one")
DEEP_WORDS = ("综述", "survey", "review", "领域", "现状", "发展", "有哪些工作",
              "landscape", "benchmark", "方向", "对比", "compare")

PROMPT = """判断用户这句话需要多深的文献调研，只输出 JSON，不要解释。

输出格式：
{"depth": "quick" 或 "deep",
 "reason": "一句话理由",
 "search_query": "适合学术搜索的简短英文关键词，不要包含指令或整句问题",
 "sub_queries": ["..."]}

规则：
- quick：目标明确，只要几篇最新的、或明确某一篇；
- deep：要领域综述、全貌、多条技术路线，需要从不同角度检索；
- deep 时给 3 条 sub_queries，彼此角度不同（例如 综述 / 具体方法 / benchmark），
  每条都是可以直接拿去搜的英文短语；quick 时给空数组。

用户问题：{query}
JSON："""


def _rule_depth(query: str) -> dict:
    q = query.lower()
    deep_hits = [w for w in DEEP_WORDS if w.lower() in q]
    quick_hits = [w for w in QUICK_WORDS if w.lower() in q]
    if deep_hits and not quick_hits:
        return {"depth": "deep", "reason": f"出现深度信号：{', '.join(deep_hits[:3])}",
                "sub_queries": []}
    if quick_hits and not deep_hits:
        return {"depth": "quick", "reason": f"出现浅查信号：{', '.join(quick_hits[:3])}",
                "sub_queries": []}
    # 没有信号时看长度：短问题多半是找一篇
    return {"depth": "quick" if len(query) <= 30 else "deep",
            "reason": "无明显信号，按问题长度判断", "sub_queries": []}


def decide(query: str, llm=None, override: str = "auto") -> dict:
    if override in ("quick", "deep"):
        return {"depth": override, "reason": "用户指定", "sub_queries": []}
    if llm is not None and getattr(llm, "available", False):
        try:
            raw = llm.chat([{"role": "user", "content": PROMPT.replace("{query}", query)}],
                           max_tokens=400, temperature=0.0)
            match = re.search(r"\{.*\}", raw, re.S)
            data = json.loads(match.group(0)) if match else {}
            depth = data.get("depth")
            if depth in ("quick", "deep"):
                subs = [s for s in data.get("sub_queries", []) if isinstance(s, str) and s.strip()]
                return {"depth": depth, "reason": str(data.get("reason", ""))[:120],
                        "search_query": str(data.get("search_query", ""))[:300],
                        "sub_queries": subs[:4], "decision_source":"model"}
        except Exception:
            pass
    return _rule_depth(query)
