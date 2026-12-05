"""DeepSeek 官方检索：Search API + Fetch API。

文档：https://api-docs.deepseek.com/guides/search/
- Search: POST /v1/tools/search  {query, count, ori_question, need_content}
- Fetch:  POST /v1/tools/fetch   {url} -> {title, content}

账号级 QPS：Search 100、Fetch 25；按成功请求计费（$0.75 / 1000 次）。
只依赖标准库；密钥从环境变量或 team/.env 读取。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://api.deepseek.com"
SEARCH_PATH = "/v1/tools/search"
FETCH_PATH = "/v1/tools/fetch"
TIMEOUT = 30
MAX_RETRY_WAIT = 5.0
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_DOI = re.compile(r"10\.\d{4,9}/[^\s?#]+")


class SearchError(RuntimeError):
    """与 OpenAlexError 同构，便于上层统一处理限流与重试。"""

    def __init__(self, message, *, code="search_error", http_status=None,
                 retry_after=None, attempts=1):
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.retry_after = retry_after
        self.attempts = attempts


def _load_env() -> None:
    env = Path(__file__).resolve().parents[1] / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def _api_key() -> str:
    _load_env()
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        raise SearchError("未配置 DEEPSEEK_API_KEY，无法使用官方检索", code="auth_error")
    return key


def _retry_after(value) -> float:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 2.0


def _post(path: str, payload: dict) -> tuple[dict, int]:
    key = _api_key()
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last = None
    for attempt in range(1, 3):
        req = urllib.request.Request(
            BASE + path, data=body,
            headers={"Authorization": f"Bearer {key}",
                     "Content-Type": "application/json"}, method="POST")
        try:
            with _OPENER.open(req, timeout=TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8")), attempt
        except urllib.error.HTTPError as exc:
            status = exc.code
            wait = _retry_after(exc.headers.get("Retry-After")) if status == 429 else 1.0
            detail = exc.read().decode("utf-8", "ignore")[:200]
            exc.close()
            last = SearchError(
                f"DeepSeek 检索返回 HTTP {status}",
                code="rate_limited" if status == 429 else "http_error",
                http_status=status, retry_after=wait if status == 429 else None,
                attempts=attempt)
            if status == 429 and attempt == 1 and wait <= MAX_RETRY_WAIT:
                time.sleep(max(wait, 0.5))
                continue
            if status >= 500 and attempt == 1:
                time.sleep(1.0)
                continue
            last.args = (f"{last.args[0]}：{detail[:120]}",)
            raise last from exc
        except Exception as exc:  # 网络 / 解析
            last = SearchError(f"DeepSeek 检索失败：{exc}", attempts=attempt)
            if attempt == 1:
                time.sleep(1.0)
                continue
            raise last from exc
    raise last or SearchError("DeepSeek 检索失败")


def _clean_url(url: str) -> str:
    return (url or "").split("#", 1)[0].strip()


def _work_id(url: str) -> str:
    return "ds-" + hashlib.sha1(_clean_url(url).encode("utf-8")).hexdigest()[:12]


def _year(date: str | None):
    if isinstance(date, str) and len(date) >= 4 and date[:4].isdigit():
        return int(date[:4])
    return None


def normalise(item: dict) -> dict:
    """映射成现有 UI/存储使用的字段结构。"""
    url = _clean_url(item.get("url", ""))
    doi = ""
    match = _DOI.search(item.get("url", ""))
    if match:
        doi = match.group(0)
    return {
        "work_id": _work_id(url),
        "title": (item.get("title") or "").strip(),
        "year": _year(item.get("date")),
        "venue": item.get("site_name") or "",
        "authors": [],
        "doi": doi,
        "cited_by": None,
        "abstract": (item.get("summary") or item.get("snippet") or "").strip()[:1200],
        "oa_url": url,
        "landing": url,
        "authority": item.get("authority"),
        "rerank_score": item.get("rerank_score"),
        "engine": "deepseek",
    }


def search(query: str, count: int = 10, ori_question: str = "",
           need_content: bool = False) -> dict:
    query = (query or "").strip()
    if not 1 <= len(query) <= 128:
        raise SearchError("检索词长度需在 1–128 字之间", code="invalid_query")
    payload = {"query": query, "count": max(1, min(int(count), 50)),
               "need_content": bool(need_content)}
    if ori_question:
        payload["ori_question"] = ori_question[:128]

    data, attempts = _post(SEARCH_PATH, payload)
    seen, results = set(), []
    for item in data.get("results", []):
        record = normalise(item)
        if not record["title"] or not record["oa_url"] or record["work_id"] in seen:
            continue
        seen.add(record["work_id"])
        results.append(record)
    return {"results": results, "total": len(results), "attempts": attempts,
            "engine": "deepseek"}


def fetch(url: str) -> dict:
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise SearchError("只支持 http/https 链接", code="invalid_url")
    data, attempts = _post(FETCH_PATH, {"url": url})
    return {"title": data.get("title") or "", "content": data.get("content") or "",
            "attempts": attempts}
