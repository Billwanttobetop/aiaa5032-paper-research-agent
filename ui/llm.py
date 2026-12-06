"""模型客户端：OpenAI 兼容接口，只用标准库。

配置来自环境变量或仓库根目录的 .env：
    DEEPSEEK_BASE_URL   默认 https://api.deepseek.com
    DEEPSEEK_MODEL      默认 deepseek-chat
    DEEPSEEK_API_KEY    没有就降级为"未配置"

两个用途：
- chat()：网页里的直接对话；
- extract_fields()：把上传论文的正文抽成卡片字段（JSON）。
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from paper_agent.tracing import trace_step, publish_trace

ROOT = Path(__file__).resolve().parents[1]

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

SYSTEM_CHAT = ("你是论文阅读助手。回答要清楚、完整、准确；涉及数字时说明它属于哪张表、哪个设置。"
               "根据问题复杂度给足说明：先回答结论，再解释依据、具体差异、限制与下一步。不要只给一两句话，也不为凑篇幅重复或补造事实。"
               "默认使用简体中文回答，包括解释、比较、总结和待查项。论文标题先给中文译名，再保留原标题；方法名和必要术语可保留。"
               "区分中文转述与原文引句，保留证据编号和页码。不得补造来源或改变不确定性。除非用户明确要求，不切换成英文回答。"
               "不知道就直说，不要编造。")

EXTRACT_PROMPT = """从下面的论文片段中抽取结构化信息，只输出一个 JSON 对象，不要解释。

字段：
- title: 论文标题（字符串）
- year: 年份（整数或 null）
- research_problem: 研究问题
- method: 方法
- datasets: 数据集列表（字符串数组）
- metrics: 指标列表（字符串数组）
- main_results: 主要结果（保留数字）

**最重要的要求**：research_problem、method、main_results 的值必须是原文中**连续出现的一段文字**
（逐字复制，可以从一句话中间截取，但不得改写、翻译或总结）。原文是英文就填英文。
datasets / metrics 里的每一项也必须是原文出现过的名字。
抽不到就填 null 或空数组。

论文片段：
---
{text}
---

JSON："""


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def public_output_line(content):
    """Show the latest public text, rather than a closing JSON bracket."""
    texts=[]
    def walk(value):
        if isinstance(value,dict):
            for key,item in value.items():
                if key in ('text','query','reason','search_query') and isinstance(item,str):
                    texts.append(item)
                elif isinstance(item,(list,dict)):
                    walk(item)
        elif isinstance(value,list):
            for item in value:walk(item)
    try:walk(json.loads(content))
    except (ValueError,TypeError):pass
    lines=texts or [line.strip() for line in content.splitlines() if re.search(r'[\w\u3400-\u9fff]',line)]
    return (lines[-1][-180:] if lines else '本次模型输出已返回')


class LLM:
    def __init__(self, base_url: str, api_key: str, model: str,
                 timeout: int = 30) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def chat(self, messages: list[dict], max_tokens: int = 1200,
             temperature: float = 0.2) -> str:
        if not self.available:
            raise RuntimeError("模型未配置：请在 team/.env 里填 DEEPSEEK_API_KEY")
        trace = []
        with trace_step(trace, "LLM.generate", model=self.model) as event:
            event["outputs"] = {"model":self.model,"latest_line":"等待模型输出…"}
            payload = json.dumps({"model": self.model,"messages": messages,
                                  "temperature": temperature,"max_tokens": max_tokens,
                                  "stream": True, "stream_options":{"include_usage":True}}).encode("utf-8")
            req = urllib.request.Request(f"{self.base_url}/chat/completions", data=payload,
                headers={"Content-Type":"application/json","Authorization":f"Bearer {self.api_key}"},
                method="POST")
            with _OPENER.open(req, timeout=self.timeout) as resp:
                if "text/event-stream" not in resp.headers.get("Content-Type", ""):
                    data = json.loads(resp.read().decode("utf-8"))
                    content = data["choices"][0]["message"]["content"].strip()
                    event["outputs"].update(latest_line=public_output_line(content), usage=data.get("usage"))
                    return content
                parts = []
                latest = ""
                published = 0
                for raw in resp:
                    line = raw.decode("utf-8").strip()
                    if not line.startswith("data:"): continue
                    text = line[5:].strip()
                    if text == "[DONE]": break
                    item = json.loads(text)
                    if item.get("usage"): event["outputs"]["usage"] = item["usage"]
                    for choice in item.get("choices", []):
                        # Only public answer text is rendered. Provider reasoning fields are ignored.
                        chunk = choice.get("delta", {}).get("content") or ""
                        if not chunk: continue
                        parts.append(chunk)
                        lines = (latest + chunk).split("\n")
                        visible = next((line.strip() for line in reversed(lines) if line.strip()), "")
                        latest = lines[-1][-180:]
                        if visible and re.search(r'[\w\u3400-\u9fff]',visible):
                            event["outputs"]["latest_line"] = visible[-180:]
                    if time.monotonic() - published > .15:
                        publish_trace(trace)
                        published = time.monotonic()
                content = "".join(parts).strip()
                if not content: raise RuntimeError("模型未返回文本内容")
                event["outputs"]["latest_line"] = public_output_line(content)
                publish_trace(trace)
                return content

    def extract_fields(self, text: str) -> dict:
        raw = self.chat([{"role": "user", "content": EXTRACT_PROMPT.format(text=text[:12000])}],
                        max_tokens=800, temperature=0.0)
        match = re.search(r"\{.*\}", raw, re.S)
        if not match:
            return {}
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}


def build_llm() -> LLM:
    _load_dotenv()
    return LLM(
        base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        api_key=os.environ.get("DEEPSEEK_API_KEY", "").strip(),
        model=os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
    )
