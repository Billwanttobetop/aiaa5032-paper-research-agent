"""Replay by default. Paid preparation explicitly reuses C's client and cost ledger."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from module_c.model import ModelClient, ModelError

PROMPTS = {
    "translate": "Translate the question to English without answering. Preserve method and dataset names, numbers and intent. Return JSON with one string field query.",
    "rewrite": "Write one alternative English search query. Keep method names, datasets, numbers and comparison intent. Add no conclusions or answers. Return JSON with one string field query.",
}


class Variants:
    def __init__(self, path=None, client=None, batch=None):
        self.path = Path(path) if path else None
        self.client = client
        self.batch = batch or os.getenv("AIAA_B_BATCH", "unconfigured")
        self.memory = {}

    def get(self, task, text):
        try:
            return self._get(task, text)
        except (sqlite3.Error, OSError, json.JSONDecodeError) as exc:
            return None, {"task":task, "status":"cache_error", "reason":type(exc).__name__, "calls":[]}

    def _get(self, task, text):
        prompt = PROMPTS[task]
        signature = [self.batch, task, prompt, text]
        key = hashlib.sha256(json.dumps(signature).encode()).hexdigest()
        if key in self.memory:
            return self.memory[key], {"task": task, "status": "cached", "calls": []}
        if self.path is None or (not self.path.exists() and self.client is None):
            return None, {"task": task, "status": "cache_miss", "calls": []}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS variants (key TEXT PRIMARY KEY, value TEXT)")
            db.execute("BEGIN IMMEDIATE")
            if self.client is not None:
                profile = json.dumps([self.client.endpoint,self.client.model,self.client.temperature,self.client.max_tokens])
                db.execute("CREATE TABLE IF NOT EXISTS batches (name TEXT PRIMARY KEY, profile TEXT)")
                db.execute("INSERT OR IGNORE INTO batches VALUES (?,?)",(self.batch,profile))
                if db.execute("SELECT profile FROM batches WHERE name=?",(self.batch,)).fetchone()[0] != profile:
                    raise ValueError("model settings changed; use a separate B batch")
            hit = db.execute("SELECT value FROM variants WHERE key=?", (key,)).fetchone()
            if hit:
                self.memory[key] = json.loads(hit[0])["query"]
                return self.memory[key], {"task": task, "status": "cached", "calls": []}
            if self.client is None:
                return None, {"task": task, "status": "cache_miss", "calls": []}
            calls = []
            for attempt in range(2):
                try:
                    result = self.client.complete(prompt, {"question": text}).get("query")
                    if not isinstance(result,str) or not result.strip():
                        raise ValueError("missing query text")
                    result = result.strip()
                    calls.append(dict(self.client.calls[-1]))
                    saved = dict(query=result, signature=signature, model=self.client.model,
                                 endpoint=self.client.endpoint, calls=calls)
                    db.execute("INSERT INTO variants VALUES (?,?)",(key,json.dumps(saved)))
                    self.memory[key] = result
                    return result, {"task": task, "status": "live", "calls": calls}
                except (ModelError,ValueError) as exc:
                    calls.append(dict(self.client.calls[-1]))
                    if attempt or not any(str(code) in str(exc) for code in (429,502,503,504)):
                        return None, {"task":task, "status":"failed", "reason":str(exc), "calls":calls}


def from_environment():
    path = os.getenv("AIAA_B_CACHE")
    client = None
    if os.getenv("AIAA_B_MODE","replay") == "live" and os.getenv("AIAA_MODEL_API_KEY"):
        if not all(os.getenv(k) for k in ("AIAA_B_BATCH","AIAA_B_CACHE","AIAA_BUDGET_LEDGER")) or os.getenv("AIAA_BUDGET_MEMBER") != "B":
            raise ValueError("live B needs a versioned batch, cache and shared B budget ledger")
        client = ModelClient.from_env()
        client.max_tokens = min(200, client.max_tokens)
        client.timeout = min(8, client.timeout)
    return Variants(path,client)
