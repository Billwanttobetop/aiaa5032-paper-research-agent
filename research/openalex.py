"""OpenAlex 客户端：关键词检索 + 结果结构化。

不需要 API key；带上 mailto 属于礼貌用法，便于对方统计。
只依赖标准库。
"""

from __future__ import annotations

import json
import os
import threading
import time
from email.utils import parsedate_to_datetime
import urllib.parse
import urllib.request
from urllib.error import HTTPError
from paper_agent.tracing import trace_step

BASE = "https://api.openalex.org/works"
MAILTO = os.getenv("OPENALEX_MAILTO", "").strip()
TIMEOUT = 20
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_REQUEST_LOCK = threading.Lock()
_LAST_START = 0.0
_COOLDOWN_UNTIL = 0.0
MIN_INTERVAL = 1.1
MAX_RETRY_WAIT = 5.0


class OpenAlexError(RuntimeError):
    def __init__(self, message, *, code="search_error", http_status=None, retry_after=None, attempts=1):
        super().__init__(message)
        self.code,self.http_status,self.retry_after,self.attempts=code,http_status,retry_after,attempts


def _retry_after(value):
    try: return max(0.0,float(value))
    except (TypeError, ValueError):
        try: return max(0.0,parsedate_to_datetime(value).timestamp()-time.time())
        except (TypeError,ValueError,OverflowError): return 2.0


def _request_json(url):
    """Serialize requests and retry one brief rate limit; long cooldowns stop promptly."""
    global _LAST_START,_COOLDOWN_UNTIL
    with _REQUEST_LOCK:
        for attempt in range(1,3):
            cooldown=max(0.0,_COOLDOWN_UNTIL-time.monotonic())
            if cooldown>MAX_RETRY_WAIT:
                raise OpenAlexError("OpenAlex 暂时限流，等待后再试",code="rate_limited",
                                    http_status=429,retry_after=round(cooldown),attempts=attempt-1)
            delay=max(0.0,_LAST_START+MIN_INTERVAL-time.monotonic(),cooldown)
            if delay: time.sleep(delay)
            _LAST_START=time.monotonic()
            req=urllib.request.Request(url,headers={"User-Agent":"paper-research/1.0"})
            try:
                with _OPENER.open(req,timeout=TIMEOUT) as resp:
                    return json.loads(resp.read().decode("utf-8")),attempt
            except HTTPError as exc:
                status=exc.code
                wait=_retry_after(exc.headers.get("Retry-After")) if status==429 else None
                exc.close()
                if status==429:
                    _COOLDOWN_UNTIL=time.monotonic()+max(wait,MIN_INTERVAL)
                    if attempt==1 and wait<=MAX_RETRY_WAIT:
                        with trace_step([],"D.retry_search",http_status=429,next_attempt=2,wait_seconds=wait) as event:
                            event["outputs"]={"reason":"搜索接口限流，按等待时间退避；本轮最多再试一次"}
                            time.sleep(max(wait,MIN_INTERVAL))
                        continue
                raise OpenAlexError("OpenAlex 暂时限流（HTTP 429）" if status==429 else f"OpenAlex 返回 HTTP {status}",
                                    code="rate_limited" if status==429 else "http_error",http_status=status,
                                    retry_after=wait,attempts=attempt) from exc
            except Exception as exc:
                raise OpenAlexError(f"OpenAlex 检索失败：{exc}",attempts=attempt) from exc


def _abstract(inverted: dict | None) -> str:
    """OpenAlex 的摘要是倒排索引，这里还原成文本。"""
    if not inverted:
        return ""
    pairs = []
    for word, positions in inverted.items():
        for pos in positions:
            pairs.append((pos, word))
    pairs.sort()
    return " ".join(word for _, word in pairs)


def _authors(work: dict) -> list[str]:
    names = []
    for item in work.get("authorships") or []:
        name = (item.get("author") or {}).get("display_name")
        if name:
            names.append(name)
    return names[:8]


def _venue(work: dict) -> str:
    loc = work.get("primary_location") or {}
    source = loc.get("source") or {}
    return source.get("display_name") or ""


def normalise(work: dict) -> dict:
    oa = work.get("open_access") or {}
    best = work.get("best_oa_location") or {}
    return {
        "work_id": (work.get("id") or "").rsplit("/", 1)[-1],
        "title": work.get("display_name") or work.get("title") or "",
        "year": work.get("publication_year"),
        "venue": _venue(work),
        "authors": _authors(work),
        "doi": (work.get("doi") or "").replace("https://doi.org/", ""),
        "cited_by": work.get("cited_by_count"),
        "abstract": _abstract(work.get("abstract_inverted_index"))[:1200],
        "oa_url": oa.get("oa_url") or best.get("pdf_url") or "",
        "landing": (work.get("primary_location") or {}).get("landing_page_url") or "",
    }


def work(work_id: str) -> dict:
    """按 OpenAlex ID 取单篇（W123...）。"""
    url = f"{BASE}/{work_id}"
    if MAILTO: url+="?"+urllib.parse.urlencode({"mailto":MAILTO})
    data,_ = _request_json(url)
    return normalise(data)


def search(query: str, per_page: int = 10, sort: str | None = None) -> dict:
    """一次检索。返回 {results, total}，失败抛 RuntimeError。"""
    params = {"search": query, "per-page": str(per_page)}
    if MAILTO: params["mailto"]=MAILTO
    if sort:
        params["sort"] = sort
    url = BASE + "?" + urllib.parse.urlencode(params)
    data,attempts = _request_json(url)
    return {
        "total": data.get("meta", {}).get("count", 0),
        "results": [normalise(w) for w in data.get("results", [])],
        "attempts":attempts,
    }
